"""Finance agent: ingests bank statements and receipts, queries Firefly III."""

from __future__ import annotations

import base64
import json
import logging
import os
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pdfplumber
from fastapi import FastAPI, Form, UploadFile
from openai import AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessagesTypeAdapter

from plexus_core.base_agent import BaseAgent, ChatRequest, ChatResponse

from firefly import FireflyClient

logger = logging.getLogger(__name__)

# Categories offered to the LLM for classification
CATEGORIES = [
    "Food",
    "Transport",
    "Housing",
    "Entertainment",
    "Health",
    "Shopping",
    "Subscriptions",
    "Income",
    "Other",
]


def _make_firefly_client() -> FireflyClient:
    url = os.environ.get("FIREFLY_URL", "http://firefly:8080")
    token = os.environ.get("FIREFLY_TOKEN", "")
    return FireflyClient(url, token)


class FinanceAgent(BaseAgent):
    def __init__(self) -> None:
        self._openai: AsyncOpenAI | None = None
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    # ------------------------------------------------------------------
    # Agent construction
    # ------------------------------------------------------------------

    def _build_agent(self) -> Agent:
        return Agent(
            model=self.config.agent.model,
            system_prompt=f"{self._static_system_prompt()}\n\n{self._config_system_prompt()}",
        )

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal finance assistant. You help the user track spending, "
            "log expenses, analyse bank statements, and understand their financial habits.\n\n"
            "HOW TO HANDLE USER MESSAGES:\n"
            "- If the user describes a purchase or expense (e.g. 'I bought X for Y euros at Z', "
            "'spent X on Y', 'paid X for Y') → call create_expense immediately. "
            "Extract amount, merchant/description, category, and date (default today). "
            "Do not ask for confirmation — just create it and confirm back.\n"
            "- If the user wants to delete or remove an expense → call delete_expense. "
            "Use the transaction ID if the user provides it; otherwise search by description/date/amount. "
            "If multiple matches are found, list them and ask the user to confirm which one.\n"
            "- If the user wants to edit, update, or correct an expense → call edit_expense. "
            "Identify the transaction the same way, then apply only the fields the user wants to change.\n"
            "- If the user asks about spending, budgets, or trends → call query_spending.\n"
            "- If the user asks for financial advice or savings tips → call get_financial_advice.\n"
            "- If the user asks what accounts exist → call list_accounts.\n\n"
            f"Today's date is {date.today().isoformat()}. "
            "Use this as the default transaction date unless the user specifies otherwise.\n\n"
            f"Valid categories: {', '.join(CATEGORIES)}.\n\n"
            "When a receipt image or bank statement PDF is sent via Telegram it is processed "
            "automatically — you do not need to handle raw files in conversation. "
            "After ingestion the user may ask follow-up questions about those transactions."
        )

    # ------------------------------------------------------------------
    # Tool registration
    # ------------------------------------------------------------------

    def _register_tools(self) -> None:
        agent_self = self  # captured for get_financial_advice which needs self._openai

        @self._register_shared_tool
        async def create_expense(
            amount: float,
            description: str,
            category: str = "Other",
            tx_date: str = "",
            account_name: str = "",
            notes: str = "",
        ) -> dict:
            """Record a manual expense in Firefly III.

            Call this whenever the user describes a purchase or payment in plain text.

            :param amount: Positive amount in the user's currency (e.g. 20.0 for "20 euros").
            :param description: Merchant or short description (e.g. "Lidl", "Netflix", "bus ticket").
            :param category: One of: Food, Transport, Housing, Entertainment, Health, Shopping, Subscriptions, Income, Other.
            :param tx_date: ISO date (YYYY-MM-DD). Defaults to today if empty.
            :param account_name: Source account name in Firefly III. Leave empty to use the default.
            :param notes: Optional extra context from the user.
            """
            resolved_date = tx_date or date.today().isoformat()
            firefly = _make_firefly_client()
            try:
                result = await firefly.create_transaction(
                    date=resolved_date,
                    amount=-abs(amount),
                    description=description,
                    source_account=account_name,
                    category=category,
                    tags=["source:manual"],
                    reconciled=False,
                    notes=notes,
                )
            except Exception as exc:
                return {"status": "error", "error": str(exc)}
            tx_id = result.get("data", {}).get("id", "?")
            return {
                "status": "created",
                "id": tx_id,
                "date": resolved_date,
                "amount": amount,
                "description": description,
                "category": category,
            }

        @self._register_shared_tool
        async def delete_expense(
            transaction_id: str = "",
            description: str = "",
            tx_date: str = "",
            amount: float = 0.0,
        ) -> dict:
            """Delete an existing expense from Firefly III.

            Identify the transaction either by its ID (preferred) or by searching
            with description / date / amount.  If more than one match is found the
            deletion is aborted and the matches are returned so the user can clarify.

            :param transaction_id: Firefly III transaction group ID (fastest lookup).
            :param description: Partial description to search for if ID is unknown.
            :param tx_date: ISO date (YYYY-MM-DD) to narrow the search.
            :param amount: Amount to narrow the search (positive value).
            """
            firefly = _make_firefly_client()
            if not transaction_id:
                matches = await firefly.search_transactions(
                    description=description or None,
                    amount=-abs(amount) if amount else None,
                    date_from=tx_date or None,
                    date_to=tx_date or None,
                )
                if not matches:
                    return {"status": "not_found", "message": "No matching transaction found."}
                if len(matches) > 1:
                    return {
                        "status": "ambiguous",
                        "message": f"Found {len(matches)} transactions — please provide the transaction ID.",
                        "matches": [
                            {
                                "id": m.get("id"),
                                "date": m.get("attributes", {}).get("transactions", [{}])[0].get("date", "")[:10],
                                "description": m.get("attributes", {}).get("transactions", [{}])[0].get("description", ""),
                                "amount": m.get("attributes", {}).get("transactions", [{}])[0].get("amount", ""),
                            }
                            for m in matches
                        ],
                    }
                transaction_id = matches[0].get("id", "")

            try:
                await firefly.delete_transaction(transaction_id)
            except Exception as exc:
                return {"status": "error", "error": str(exc)}
            return {"status": "deleted", "id": transaction_id}

        @self._register_shared_tool
        async def edit_expense(
            transaction_id: str = "",
            description_search: str = "",
            tx_date_search: str = "",
            amount_search: float = 0.0,
            new_amount: float = 0.0,
            new_description: str = "",
            new_category: str = "",
            new_date: str = "",
            new_notes: str = "",
        ) -> dict:
            """Edit an existing expense in Firefly III.

            Identify the transaction either by its ID or by searching with
            description_search / tx_date_search / amount_search.  Then apply any
            of the new_* fields that are provided (non-empty / non-zero).

            :param transaction_id: Firefly III transaction group ID (fastest lookup).
            :param description_search: Partial description to find the transaction.
            :param tx_date_search: ISO date (YYYY-MM-DD) to narrow the search.
            :param amount_search: Amount used only for searching (positive value).
            :param new_amount: New amount to set (positive value).
            :param new_description: New description / merchant name.
            :param new_category: New category (Food, Transport, Housing, Entertainment, Health, Shopping, Subscriptions, Income, Other).
            :param new_date: New ISO date (YYYY-MM-DD).
            :param new_notes: New notes to set.
            """
            firefly = _make_firefly_client()
            if not transaction_id:
                matches = await firefly.search_transactions(
                    description=description_search or None,
                    amount=-abs(amount_search) if amount_search else None,
                    date_from=tx_date_search or None,
                    date_to=tx_date_search or None,
                )
                if not matches:
                    return {"status": "not_found", "message": "No matching transaction found."}
                if len(matches) > 1:
                    return {
                        "status": "ambiguous",
                        "message": f"Found {len(matches)} transactions — please provide the transaction ID.",
                        "matches": [
                            {
                                "id": m.get("id"),
                                "date": m.get("attributes", {}).get("transactions", [{}])[0].get("date", "")[:10],
                                "description": m.get("attributes", {}).get("transactions", [{}])[0].get("description", ""),
                                "amount": m.get("attributes", {}).get("transactions", [{}])[0].get("amount", ""),
                            }
                            for m in matches
                        ],
                    }
                transaction_id = matches[0].get("id", "")

            kwargs: dict = {}
            if new_amount:
                kwargs["amount"] = -abs(new_amount)
            if new_description:
                kwargs["description"] = new_description
            if new_category:
                kwargs["category"] = new_category
            if new_date:
                kwargs["date"] = new_date
            if new_notes:
                kwargs["notes"] = new_notes

            if not kwargs:
                return {"status": "no_changes", "message": "No fields to update were provided."}

            try:
                await firefly.update_transaction(transaction_id, **kwargs)
            except Exception as exc:
                return {"status": "error", "error": str(exc)}
            return {"status": "updated", "id": transaction_id, "changes": kwargs}

        @self._register_shared_tool
        async def list_accounts() -> list[dict]:
            """List all financial accounts configured in Firefly III.

            Returns a list of accounts with their names, types, and current balances.
            """
            firefly = _make_firefly_client()
            accounts = await firefly.get_accounts()
            return [
                {
                    "id": a.get("id"),
                    "name": a.get("attributes", {}).get("name"),
                    "type": a.get("attributes", {}).get("type"),
                    "balance": a.get("attributes", {}).get("current_balance"),
                    "currency": a.get("attributes", {}).get("currency_code"),
                }
                for a in accounts
            ]

        @self._register_shared_tool
        async def query_spending(
            period: str,
            group_by: str = "category",
        ) -> dict:
            """Summarise transactions for a given period.

            :param period: Natural period string: 'this_month', 'last_month', 'last_7_days',
                           'last_30_days', or ISO date range 'YYYY-MM-DD:YYYY-MM-DD'.
            :param group_by: 'category' (default) or 'merchant'.
            """
            start, end = _resolve_period(period)
            firefly = _make_firefly_client()
            txs = await firefly.get_transactions(start=start, end=end)

            totals: dict[str, float] = defaultdict(float)
            for group in txs:
                for split in group.get("attributes", {}).get("transactions", []):
                    amount = float(split.get("amount", 0))
                    tx_type = split.get("type", "")
                    if tx_type not in ("withdrawal", "expense"):
                        continue
                    key = (
                        split.get("category_name") or "Uncategorised"
                        if group_by == "category"
                        else split.get("destination_name") or "Unknown"
                    )
                    totals[key] += amount

            sorted_totals = sorted(totals.items(), key=lambda x: x[1], reverse=True)
            return {
                "period": f"{start} to {end}",
                "group_by": group_by,
                "totals": [{"name": k, "total": round(v, 2)} for k, v in sorted_totals],
                "grand_total": round(sum(totals.values()), 2),
            }

        @self._register_shared_tool
        async def get_financial_advice() -> str:
            """Analyse the last 3 months of spending and return actionable savings advice.

            Computes month-over-month trends per category and identifies areas where
            spending is growing or unusually high.
            """
            today = date.today()
            months: list[tuple[str, str]] = []
            for offset in range(3, 0, -1):
                m = today.month - offset
                y = today.year + m // 12
                m = m % 12 or 12
                start = date(y, m, 1).isoformat()
                end = (
                    date(y + 1, 1, 1) - timedelta(days=1)
                    if m == 12
                    else date(y, m + 1, 1) - timedelta(days=1)
                )
                months.append((start, end.isoformat()))

            firefly = _make_firefly_client()
            monthly: list[dict[str, float]] = []
            for start, end in months:
                txs = await firefly.get_transactions(start=start, end=end)
                totals: dict[str, float] = defaultdict(float)
                for group in txs:
                    for split in group.get("attributes", {}).get("transactions", []):
                        if split.get("type", "") not in ("withdrawal", "expense"):
                            continue
                        key = split.get("category_name") or "Uncategorised"
                        totals[key] += float(split.get("amount", 0))
                monthly.append(dict(totals))

            if agent_self._openai is None:
                return "OpenAI client not initialised."

            summary = json.dumps(
                [{"month": months[i][0][:7], "spending": m} for i, m in enumerate(monthly)],
                indent=2,
            )
            response = await agent_self._openai.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a personal finance advisor. Analyse the provided 3-month "
                            "spending breakdown and give 3–5 concise, actionable tips to save money. "
                            "Highlight categories with high spend or upward trends. Be specific."
                        ),
                    },
                    {"role": "user", "content": f"My spending data:\n{summary}"},
                ],
            )
            return response.choices[0].message.content or ""

    # ------------------------------------------------------------------
    # FastAPI routes
    # ------------------------------------------------------------------

    def _register_routes(self, app: FastAPI) -> None:
        agent_self = self

        @app.get("/health")
        async def health() -> dict:
            return {"status": "ok", "agent": agent_self.config.agent.name}

        @app.post("/chat", response_model=ChatResponse)
        async def chat(req: ChatRequest) -> ChatResponse:
            memory_ctx = await agent_self._dynamic_system_prompt(req.user_id, req.message)

            message_history = None
            if req.history:
                try:
                    message_history = ModelMessagesTypeAdapter.validate_python(req.history)
                except Exception:
                    logger.warning("Failed to deserialise message history; ignoring.")

            prompt = req.message
            if memory_ctx:
                prompt = f"{memory_ctx}\n\n{req.message}"

            result = await agent_self.agent.run(prompt, message_history=message_history)
            reply = str(result.output)
            serialized_history = ModelMessagesTypeAdapter.dump_python(
                result.new_messages(), mode="json"
            )

            try:
                await agent_self.memory.add(
                    messages=[
                        {"role": "user", "content": req.message},
                        {"role": "assistant", "content": reply},
                    ],
                    user_id=req.user_id,
                )
            except Exception:
                logger.debug("mem0 unavailable; skipping memory write.")

            return ChatResponse(reply=reply, message_history=serialized_history)

        @app.post("/ingest/statement")
        async def ingest_statement(
            file: UploadFile,
            user_id: str = Form(...),
            account_name: str = Form(default=""),
        ) -> dict:
            """Ingest a bank statement PDF: extract transactions, deduplicate, store in Firefly III."""
            if agent_self._openai is None:
                return {"error": "OpenAI client not initialised."}

            pdf_bytes = await file.read()
            try:
                result = await _ingest_bank_statement(
                    pdf_bytes=pdf_bytes,
                    account_name=account_name,
                    openai_client=agent_self._openai,
                )
            except Exception as exc:
                logger.exception("Bank statement ingestion failed: %s", exc)
                return {"error": str(exc)}
            return result

        @app.post("/ingest/receipt")
        async def ingest_receipt(
            file: UploadFile,
            user_id: str = Form(...),
            account_name: str = Form(default=""),
            caption: str = Form(default=""),
        ) -> dict:
            """Ingest a receipt image: extract transaction details and store uncleared in Firefly III."""
            if agent_self._openai is None:
                return {"error": "OpenAI client not initialised."}

            image_bytes = await file.read()
            try:
                result = await _ingest_receipt(
                    image_bytes=image_bytes,
                    account_name=account_name,
                    caption=caption,
                    openai_client=agent_self._openai,
                )
            except Exception as exc:
                logger.exception("Receipt ingestion failed: %s", exc)
                return {"error": str(exc)}
            return result

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _on_startup(self) -> None:
        self._openai = AsyncOpenAI()
        await super()._on_startup()


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _resolve_period(period: str) -> tuple[str, str]:
    """Resolve a natural period string to (start, end) ISO date strings."""
    today = date.today()
    if period == "this_month":
        start = today.replace(day=1)
        end = today
    elif period == "last_month":
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        start = last_prev.replace(day=1)
        end = last_prev
    elif period == "last_7_days":
        start = today - timedelta(days=7)
        end = today
    elif period == "last_30_days":
        start = today - timedelta(days=30)
        end = today
    elif ":" in period:
        parts = period.split(":")
        start = date.fromisoformat(parts[0])
        end = date.fromisoformat(parts[1])
    else:
        # Default: last 30 days
        start = today - timedelta(days=30)
        end = today
    return start.isoformat(), end.isoformat()


async def _extract_transactions_from_pdf(
    pdf_bytes: bytes,
    openai_client: AsyncOpenAI,
) -> list[dict]:
    """Use pdfplumber to extract text, then ask the LLM to parse transactions."""
    text_pages = []
    with pdfplumber.open(pdf_bytes) as pdf:  # type: ignore[arg-type]
        for page in pdf.pages:
            text_pages.append(page.extract_text() or "")
    full_text = "\n".join(text_pages)

    if not full_text.strip():
        # Fallback: encode first page as image and use vision
        return await _extract_transactions_vision(pdf_bytes, openai_client)

    categories_str = ", ".join(CATEGORIES)
    response = await openai_client.chat.completions.create(
        model="gpt-4o-mini",
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a bank statement parser. Extract all transactions from the text. "
                    f"For each transaction return a JSON object with keys: date (ISO YYYY-MM-DD), "
                    f"amount (negative=expense, positive=income as float), description (string), "
                    f"category (one of: {categories_str}). "
                    "Return {\"transactions\": [...]}"
                ),
            },
            {"role": "user", "content": full_text[:8000]},
        ],
    )
    content = response.choices[0].message.content or "{}"
    data = json.loads(content)
    return data.get("transactions", [])


async def _extract_transactions_vision(
    pdf_bytes: bytes,
    openai_client: AsyncOpenAI,
) -> list[dict]:
    """Use OpenAI vision on a base64-encoded PDF for scanned statements."""
    b64 = base64.b64encode(pdf_bytes).decode()
    categories_str = ", ".join(CATEGORIES)
    response = await openai_client.chat.completions.create(
        model="gpt-4o",
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a bank statement parser. Extract all transactions visible in the image. "
                    f"For each return: date (ISO), amount (negative=expense, positive=income), "
                    f"description, category (one of: {categories_str}). "
                    "Return {\"transactions\": [...]}"
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:application/pdf;base64,{b64}"},
                    }
                ],
            },
        ],
    )
    content = response.choices[0].message.content or "{}"
    data = json.loads(content)
    return data.get("transactions", [])


async def _ingest_bank_statement(
    *,
    pdf_bytes: bytes,
    account_name: str,
    openai_client: AsyncOpenAI,
) -> dict:
    """Extract, deduplicate, and store bank statement transactions."""
    firefly = _make_firefly_client()
    transactions = await _extract_transactions_from_pdf(pdf_bytes, openai_client)

    imported = 0
    matched = 0
    warnings: list[str] = []

    for tx in transactions:
        tx_date: str = tx.get("date", date.today().isoformat())
        amount: float = float(tx.get("amount", 0))
        description: str = tx.get("description", "Unknown")
        category: str = tx.get("category", "Other")

        # Deduplication: search ±3 days, same amount
        from datetime import datetime
        d = datetime.fromisoformat(tx_date).date()
        date_from = (d - timedelta(days=3)).isoformat()
        date_to = (d + timedelta(days=3)).isoformat()

        existing = await firefly.search_transactions(
            amount=amount,
            date_from=date_from,
            date_to=date_to,
        )

        if len(existing) == 1:
            # Exactly one match — reconcile it
            tx_id = existing[0]["id"]
            existing_tags = (
                existing[0].get("attributes", {}).get("transactions", [{}])[0].get("tags", [])
            )
            new_tags = list(set(existing_tags) | {"source:bank_statement"})
            await firefly.update_transaction(
                tx_id,
                reconciled=True,
                description=f"{description} [bank]",
                tags=new_tags,
            )
            matched += 1
        elif len(existing) > 1:
            warnings.append(
                f"Multiple matches for '{description}' ({amount}) on {tx_date} — manual review needed."
            )
        else:
            # New transaction
            await firefly.create_transaction(
                date=tx_date,
                amount=amount,
                description=description,
                source_account=account_name,
                category=category,
                tags=["source:bank_statement"],
                reconciled=True,
            )
            imported += 1

    # Check for uncleared receipt transactions older than 5 days
    old_cutoff = (date.today() - timedelta(days=5)).isoformat()
    old_uncleared = await firefly.search_transactions(date_to=old_cutoff)
    unmatched_receipts = [
        g for g in old_uncleared
        if any(
            "source:receipt" in split.get("tags", [])
            and not split.get("reconciled", True)
            for split in g.get("attributes", {}).get("transactions", [])
        )
    ]

    return {
        "imported": imported,
        "matched": matched,
        "total": len(transactions),
        "warnings": warnings,
        "unmatched_receipts": len(unmatched_receipts),
        "message": (
            f"Processed {len(transactions)} transaction(s): "
            f"{imported} new, {matched} matched to existing receipts."
            + (f" {len(unmatched_receipts)} receipt(s) older than 5 days remain unmatched." if unmatched_receipts else "")
            + (f" Warnings: {'; '.join(warnings)}" if warnings else "")
        ),
    }


async def _ingest_receipt(
    *,
    image_bytes: bytes,
    account_name: str,
    openai_client: AsyncOpenAI,
    caption: str = "",
) -> dict:
    """Extract transaction details from a receipt image and store uncleared in Firefly III."""
    b64 = base64.b64encode(image_bytes).decode()
    caption_hint = f"\n\nAdditional context from the user: {caption}" if caption else ""
    response = await openai_client.chat.completions.create(
        model="gpt-4o",
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "Extract receipt details from the image. Return JSON with keys: "
                    "merchant (string), total (float, the total amount paid), "
                    "date (ISO YYYY-MM-DD or today if not visible), "
                    "items (list of {name, price} objects), "
                    "category (one of: Food, Transport, Housing, Entertainment, Health, Shopping, Subscriptions, Other)."
                    f"{caption_hint}"
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    }
                ],
            },
        ],
    )
    content = response.choices[0].message.content or "{}"
    data = json.loads(content)

    merchant = data.get("merchant", "Unknown merchant")
    total = float(data.get("total", 0))
    tx_date = data.get("date", date.today().isoformat())
    category = data.get("category", "Other")
    items = data.get("items", [])
    notes = ", ".join(f"{i.get('name')} ({i.get('price')})" for i in items[:10])

    firefly = _make_firefly_client()
    await firefly.create_transaction(
        date=tx_date,
        amount=-abs(total),  # receipts are always expenses
        description=merchant,
        source_account=account_name,
        category=category,
        tags=["source:receipt"],
        reconciled=False,
        notes=notes,
    )

    return {
        "merchant": merchant,
        "total": total,
        "date": tx_date,
        "category": category,
        "item_count": len(items),
        "message": f"Receipt from {merchant} ({total:.2f}) stored and awaiting bank statement reconciliation.",
    }
