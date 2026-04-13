"""Finance Sheets agent: ingests bank statements and receipts, queries Google Sheets."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import uuid
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pdfplumber
from fastapi import FastAPI, Form, UploadFile
from openai import AsyncOpenAI
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessagesTypeAdapter

from plexus_core.base_agent import BaseAgent, ChatRequest, ChatResponse

from sheets import GoogleSheetsClient

logger = logging.getLogger(__name__)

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


class _ReceiptItem(BaseModel):
    name: str
    price: float
    category: str


class _ReceiptData(BaseModel):
    merchant: str
    date: str
    total: float
    items: list[_ReceiptItem]


class _StatementTransaction(BaseModel):
    date: str
    amount: float
    description: str
    category: str


class _StatementData(BaseModel):
    transactions: list[_StatementTransaction]


def _make_sheets_client() -> GoogleSheetsClient:
    return GoogleSheetsClient()


class FinanceSheetsAgent(BaseAgent):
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
        agent_self = self

        @self._register_shared_tool
        async def create_expense(
            amount: float,
            description: str,
            category: str = "Other",
            tx_date: str = "",
            notes: str = "",
        ) -> dict:
            """Record a manual expense in the Google Sheets finance tracker.

            Call this whenever the user describes a purchase or payment in plain text.

            :param amount: Positive amount in the user's currency (e.g. 20.0 for "20 euros").
            :param description: Merchant or short description (e.g. "Lidl", "Netflix", "bus ticket").
            :param category: One of: Food, Transport, Housing, Entertainment, Health, Shopping, Subscriptions, Income, Other.
            :param tx_date: ISO date (YYYY-MM-DD). Defaults to today if empty.
            :param notes: Optional extra context (stored appended to description).
            """
            resolved_date = tx_date or date.today().isoformat()
            full_description = f"{description} — {notes}" if notes else description
            sheets = _make_sheets_client()
            try:
                result = await sheets.create_transaction(
                    tx_date=resolved_date,
                    amount=-abs(amount),
                    description=full_description,
                    category=category,
                    source="manual",
                    reconciled=False,
                )
            except Exception as exc:
                return {"status": "error", "error": str(exc)}
            return {
                "status": "created",
                "id": result["id"],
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
            """Delete an existing expense from the Google Sheets finance tracker.

            Identify the transaction either by its UUID (preferred) or by searching
            with description / date / amount.  If more than one match is found the
            deletion is aborted and the matches are returned so the user can clarify.

            :param transaction_id: UUID of the transaction (fastest lookup).
            :param description: Partial description to search for if ID is unknown.
            :param tx_date: ISO date (YYYY-MM-DD) to narrow the search.
            :param amount: Amount to narrow the search (positive value).
            """
            sheets = _make_sheets_client()
            if not transaction_id:
                matches = await sheets.search_transactions(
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
                            {"id": m["id"], "date": m["date"], "description": m["description"], "amount": m["amount"]}
                            for m in matches
                        ],
                    }
                transaction_id = matches[0]["id"]

            deleted = await sheets.delete_transaction(transaction_id)
            if not deleted:
                return {"status": "not_found", "message": f"Transaction {transaction_id} not found."}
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
        ) -> dict:
            """Edit an existing expense in the Google Sheets finance tracker.

            Identify the transaction either by its UUID or by searching with
            description_search / tx_date_search / amount_search.  Then apply any
            of the new_* fields that are provided (non-empty / non-zero).

            :param transaction_id: UUID of the transaction (fastest lookup).
            :param description_search: Partial description to find the transaction.
            :param tx_date_search: ISO date (YYYY-MM-DD) to narrow the search.
            :param amount_search: Amount used only for searching (positive value).
            :param new_amount: New amount to set (positive value).
            :param new_description: New description / merchant name.
            :param new_category: New category (Food, Transport, Housing, Entertainment, Health, Shopping, Subscriptions, Income, Other).
            :param new_date: New ISO date (YYYY-MM-DD).
            """
            sheets = _make_sheets_client()
            if not transaction_id:
                matches = await sheets.search_transactions(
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
                            {"id": m["id"], "date": m["date"], "description": m["description"], "amount": m["amount"]}
                            for m in matches
                        ],
                    }
                transaction_id = matches[0]["id"]

            kwargs: dict = {}
            if new_amount:
                kwargs["amount"] = -abs(new_amount)
            if new_description:
                kwargs["description"] = new_description
            if new_category:
                kwargs["category"] = new_category
            if new_date:
                kwargs["tx_date"] = new_date

            if not kwargs:
                return {"status": "no_changes", "message": "No fields to update were provided."}

            updated = await sheets.update_transaction(transaction_id, **kwargs)
            if updated is None:
                return {"status": "not_found", "message": f"Transaction {transaction_id} not found."}
            return {"status": "updated", "id": transaction_id, "changes": kwargs}

        @self._register_shared_tool
        async def list_accounts() -> list[dict]:
            """List source labels used as account identifiers in the finance spreadsheet.

            Returns a list of unique source values seen in the Transactions sheet.
            """
            sheets = _make_sheets_client()
            return await sheets.get_accounts()

        @self._register_shared_tool
        async def query_spending(
            period: str,
            group_by: str = "category",
        ) -> dict:
            """Summarise transactions for a given period.

            :param period: Natural period string: 'this_month', 'last_month', 'last_7_days',
                           'last_30_days', or ISO date range 'YYYY-MM-DD:YYYY-MM-DD'.
            :param group_by: 'category' (default) or 'description'.
            """
            start, end = _resolve_period(period)
            sheets = _make_sheets_client()
            txs = await sheets.get_transactions(start=start, end=end)

            totals: dict[str, float] = defaultdict(float)
            for tx in txs:
                amount = tx["amount"]
                if amount >= 0:
                    continue  # skip income
                key = tx.get("category", "Uncategorised") if group_by == "category" else tx.get("description", "Unknown")
                totals[key] += abs(amount)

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
            if agent_self._openai is None:
                return "OpenAI client not initialised."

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

            sheets = _make_sheets_client()
            monthly: list[dict[str, float]] = []
            for start, end in months:
                txs = await sheets.get_transactions(start=start, end=end)
                totals: dict[str, float] = defaultdict(float)
                for tx in txs:
                    if tx["amount"] >= 0:
                        continue
                    key = tx.get("category") or "Uncategorised"
                    totals[key] += abs(tx["amount"])
                monthly.append(dict(totals))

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
    # MCP tools (callable by orchestrator via MCP)
    # ------------------------------------------------------------------

    def _register_mcp_tools(self) -> None:
        super()._register_mcp_tools()
        agent_self = self

        @self.mcp.tool(
            name="preview_receipt_text",
            description=(
                "Parse pre-transcribed receipt text and return a structured preview of what would be saved, "
                "WITHOUT writing anything to Google Sheets. Use this first to show the user the parsed "
                "categories and amounts so they can correct mistakes before saving."
            ),
        )
        async def mcp_preview_receipt_text(text: str, caption: str = "", account_name: str = "") -> dict:
            try:
                return await _preview_receipt_from_text(
                    text=text, caption=caption, model=agent_self.config.agent.model
                )
            except Exception as exc:
                logger.exception("Receipt preview failed: %s", exc)
                return {"error": str(exc)}

        @self.mcp.tool(
            name="ingest_receipt_text",
            description=(
                "Parse pre-transcribed receipt text and store category-grouped expense rows in Google Sheets. "
                "Only call this AFTER the user has confirmed the preview shown by preview_receipt_text."
            ),
        )
        async def mcp_ingest_receipt_text(text: str, caption: str = "", account_name: str = "") -> dict:
            try:
                return await _ingest_receipt_from_text(
                    text=text, caption=caption, model=agent_self.config.agent.model
                )
            except Exception as exc:
                logger.exception("Receipt text ingestion failed: %s", exc)
                return {"error": str(exc)}

        @self.mcp.tool(
            name="ingest_statement_text",
            description=(
                "Parse pre-transcribed bank statement text, deduplicate against existing receipts, "
                "and store/reconcile transactions in Google Sheets. "
                "Use this when you already have the text content of a bank statement."
            ),
        )
        async def mcp_ingest_statement_text(text: str, account_name: str = "") -> dict:
            try:
                return await _ingest_statement_from_text(
                    text=text, account_name=account_name, model=agent_self.config.agent.model
                )
            except Exception as exc:
                logger.exception("Statement text ingestion failed: %s", exc)
                return {"error": str(exc)}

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
            """Ingest a bank statement PDF: extract transactions, deduplicate, store in Google Sheets."""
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
            """Ingest a receipt image: extract transaction details and store unreconciled in Google Sheets."""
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

def _to_jpeg(image_bytes: bytes) -> bytes:
    """Convert any image format (including HEIC) to JPEG for OpenAI vision compatibility."""
    from PIL import Image
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        img = Image.open(io.BytesIO(image_bytes))
    except Exception as exc:
        raise ValueError(
            "Could not read this image. Please send it as JPEG, PNG, or WebP. "
            f"(Error: {exc})"
        ) from exc
    if img.mode in ("RGBA", "P", "LA"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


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
                    'Return {"transactions": [...]}'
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
                    'Return {"transactions": [...]}'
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


async def _parse_receipt_from_text(text: str, caption: str, model: str) -> _ReceiptData:
    """Parse receipt text into structured data without writing to sheets."""
    categories_str = ", ".join(CATEGORIES)
    caption_hint = f"\n\nAdditional context: {caption}" if caption else ""
    parser = Agent(
        model=model,
        output_type=_ReceiptData,
        system_prompt=(
            "Extract receipt details from the text. "
            f"Valid categories: {categories_str}. "
            "Assign category per item based on what it IS, not the store name. "
            "A book is Entertainment. Bread is Food. "
            "If the text does not look like a receipt, return an empty items list and total 0. "
            f"Use today's date ({date.today().isoformat()}) if the date is not visible."
        ),
    )
    result = await parser.run((text + caption_hint)[:8000])
    return result.output


async def _preview_receipt_from_text(*, text: str, caption: str, model: str) -> dict:
    """Parse receipt text and return a preview dict without writing to Google Sheets."""
    data = await _parse_receipt_from_text(text, caption, model)

    by_category: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "items": []})
    for item in data.items:
        if item.price > 0:
            by_category[item.category]["total"] += item.price
            by_category[item.category]["items"].append(f"{item.name} (€{item.price:.2f})")

    return {
        "merchant": data.merchant,
        "date": data.date,
        "total": data.total,
        "categories": [
            {"category": cat, "amount": round(g["total"], 2), "items": g["items"]}
            for cat, g in by_category.items()
        ],
    }


async def _ingest_receipt_from_text(*, text: str, caption: str, model: str) -> dict:
    """Parse pre-transcribed receipt text and store category-grouped rows in Google Sheets."""
    data = await _parse_receipt_from_text(text, caption, model)

    merchant: str = data.merchant
    total: float = data.total
    tx_date: str = data.date
    items = data.items

    receipt_id = str(uuid.uuid4())
    sheets = _make_sheets_client()
    rows_written = 0

    if items:
        by_category: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "labels": []})
        for item in items:
            if item.price > 0:
                by_category[item.category]["total"] += item.price
                by_category[item.category]["labels"].append(f"{item.name} €{item.price:.2f}")

        for category, group in by_category.items():
            items_str = "; ".join(group["labels"])
            await sheets.create_transaction(
                tx_date=tx_date,
                amount=-abs(group["total"]),
                description=merchant,
                category=category,
                source="receipt",
                reconciled=False,
                receipt_id=receipt_id,
                items=items_str,
            )
            rows_written += 1
    else:
        await sheets.create_transaction(
            tx_date=tx_date,
            amount=-abs(total),
            description=merchant,
            category="Other",
            source="receipt",
            reconciled=False,
            receipt_id=receipt_id,
        )
        rows_written = 1

    return {
        "merchant": merchant,
        "total": total,
        "date": tx_date,
        "receipt_id": receipt_id,
        "item_count": len(items),
        "rows_written": rows_written,
        "message": (
            f"Receipt from {merchant} ({total:.2f}) stored as {rows_written} category row(s) "
            f"awaiting bank statement reconciliation."
        ),
    }


async def _ingest_statement_from_text(
    *,
    text: str,
    account_name: str,
    model: str,
) -> dict:
    """Parse pre-transcribed bank statement text, deduplicate, and store in Google Sheets."""
    categories_str = ", ".join(CATEGORIES)
    parser = Agent(
        model=model,
        output_type=_StatementData,
        system_prompt=(
            "You are a bank statement parser. Extract all transactions from the text. "
            f"Valid categories: {categories_str}. "
            "Amount should be negative for expenses and positive for income."
        ),
    )
    result = await parser.run(text[:8000])
    transactions = result.output.transactions

    sheets = _make_sheets_client()
    imported = 0
    matched = 0
    warnings: list[str] = []

    for tx in transactions:
        tx_date = tx.date
        amount = tx.amount
        description = tx.description
        category = tx.category

        d = date.fromisoformat(tx_date)
        date_from = (d - timedelta(days=3)).isoformat()
        date_to = (d + timedelta(days=3)).isoformat()

        existing = await sheets.search_transactions(
            amount=amount,
            date_from=date_from,
            date_to=date_to,
        )
        existing = [t for t in existing if not t.get("receipt_id")]

        if len(existing) == 1:
            await sheets.update_transaction(
                existing[0]["id"],
                reconciled=True,
                description=f"{description} [bank]",
                source="bank_statement",
            )
            matched += 1
            continue
        elif len(existing) > 1:
            warnings.append(
                f"Multiple matches for '{description}' ({amount}) on {tx_date} — manual review needed."
            )
            continue

        matched_receipt_ids = await sheets.search_receipt_groups(
            amount=amount,
            date_from=date_from,
            date_to=date_to,
        )

        if len(matched_receipt_ids) == 1:
            group_rows = await sheets.get_transactions_by_receipt_id(matched_receipt_ids[0])
            for item_row in group_rows:
                await sheets.update_transaction(item_row["id"], reconciled=True, source="bank_statement")
            matched += 1
            continue
        elif len(matched_receipt_ids) > 1:
            warnings.append(
                f"Multiple receipt groups match '{description}' ({amount}) on {tx_date} — manual review needed."
            )
            continue

        await sheets.create_transaction(
            tx_date=tx_date,
            amount=amount,
            description=description,
            category=category,
            source=account_name or "bank_statement",
            reconciled=True,
        )
        imported += 1

    old_cutoff = (date.today() - timedelta(days=5)).isoformat()
    old_unmatched = await sheets.search_transactions(source="receipt", reconciled=False, date_to=old_cutoff)

    return {
        "imported": imported,
        "matched": matched,
        "total": len(transactions),
        "warnings": warnings,
        "unmatched_receipts": len(old_unmatched),
        "message": (
            f"Processed {len(transactions)} transaction(s): "
            f"{imported} new, {matched} matched to existing receipts."
            + (f" {len(old_unmatched)} receipt(s) older than 5 days remain unmatched." if old_unmatched else "")
            + (f" Warnings: {'; '.join(warnings)}" if warnings else "")
        ),
    }


async def _ingest_bank_statement(
    *,
    pdf_bytes: bytes,
    account_name: str,
    openai_client: AsyncOpenAI,
) -> dict:
    """Extract, deduplicate, and store bank statement transactions in Google Sheets."""
    sheets = _make_sheets_client()
    transactions = await _extract_transactions_from_pdf(pdf_bytes, openai_client)

    imported = 0
    matched = 0
    warnings: list[str] = []

    for tx in transactions:
        tx_date: str = tx.get("date", date.today().isoformat())
        amount: float = float(tx.get("amount", 0))
        description: str = tx.get("description", "Unknown")
        category: str = tx.get("category", "Other")

        d = date.fromisoformat(tx_date)
        date_from = (d - timedelta(days=3)).isoformat()
        date_to = (d + timedelta(days=3)).isoformat()

        # Phase 1: look for a single non-receipt-group row matching by amount
        existing = await sheets.search_transactions(
            amount=amount,
            date_from=date_from,
            date_to=date_to,
        )
        # Exclude receipt-group rows — their individual amounts won't match the bank total
        existing = [t for t in existing if not t.get("receipt_id")]

        if len(existing) == 1:
            await sheets.update_transaction(
                existing[0]["id"],
                reconciled=True,
                description=f"{description} [bank]",
                source="bank_statement",
            )
            matched += 1
            continue
        elif len(existing) > 1:
            warnings.append(
                f"Multiple matches for '{description}' ({amount}) on {tx_date} — manual review needed."
            )
            continue

        # Phase 2: look for a receipt group whose category rows sum to the bank amount
        matched_receipt_ids = await sheets.search_receipt_groups(
            amount=amount,
            date_from=date_from,
            date_to=date_to,
        )

        if len(matched_receipt_ids) == 1:
            group_rows = await sheets.get_transactions_by_receipt_id(matched_receipt_ids[0])
            for item_row in group_rows:
                await sheets.update_transaction(
                    item_row["id"],
                    reconciled=True,
                    source="bank_statement",
                )
            matched += 1
            continue
        elif len(matched_receipt_ids) > 1:
            warnings.append(
                f"Multiple receipt groups match '{description}' ({amount}) on {tx_date} — manual review needed."
            )
            continue

        # Phase 3: no match found — create a new row from the bank statement
        await sheets.create_transaction(
            tx_date=tx_date,
            amount=amount,
            description=description,
            category=category,
            source="bank_statement",
            reconciled=True,
        )
        imported += 1

    # Surface unmatched receipts older than 5 days
    old_cutoff = (date.today() - timedelta(days=5)).isoformat()
    old_unmatched = await sheets.search_transactions(
        source="receipt",
        reconciled=False,
        date_to=old_cutoff,
    )

    return {
        "imported": imported,
        "matched": matched,
        "total": len(transactions),
        "warnings": warnings,
        "unmatched_receipts": len(old_unmatched),
        "message": (
            f"Processed {len(transactions)} transaction(s): "
            f"{imported} new, {matched} matched to existing receipts."
            + (f" {len(old_unmatched)} receipt(s) older than 5 days remain unmatched." if old_unmatched else "")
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
    """Extract per-item details from a receipt image and store category-grouped rows in Google Sheets.

    Each receipt generates:
    - One Transaction row per category found on the receipt (amount = sum of items in that category)
    - All rows share a receipt_id UUID for bank reconciliation
    - Each row's 'items' column lists the individual items in that category
    """
    # Normalise to JPEG so OpenAI always receives a supported format
    image_bytes = _to_jpeg(image_bytes)
    b64 = base64.b64encode(image_bytes).decode()
    caption_hint = f"\n\nAdditional context from the user: {caption}" if caption else ""
    response = await openai_client.chat.completions.create(
        model="gpt-4o",
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "Extract receipt details from the image. Return JSON with exactly these keys:\n"
                    "  merchant  (string — store name)\n"
                    "  date      (ISO YYYY-MM-DD, or today if not visible)\n"
                    "  total     (float — the grand total actually paid)\n"
                    "  items     (list of objects, one per line item, each with:\n"
                    "               name       (string — product name)\n"
                    "               price      (float — line-item price, positive)\n"
                    "               category   (one of: Food, Transport, Housing, Entertainment,\n"
                    "                           Health, Shopping, Subscriptions, Other)\n"
                    "            )\n"
                    "Assign category per item based on what it IS, not the store name.\n"
                    "A book at a supermarket is Entertainment. Bread is Food.\n"
                    f"If you cannot read the receipt clearly, return items: [] and total: 0.{caption_hint}"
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

    merchant: str = data.get("merchant", "Unknown merchant")
    total: float = float(data.get("total", 0))
    tx_date: str = data.get("date", date.today().isoformat())
    items: list[dict] = data.get("items", [])

    receipt_id = str(uuid.uuid4())
    sheets = _make_sheets_client()
    rows_written = 0

    if items:
        # Group items by category, summing prices and collecting item labels
        by_category: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "labels": []})
        for item in items:
            cat = item.get("category", "Other")
            price = float(item.get("price", 0.0))
            name = item.get("name", "Unknown item")
            if price > 0:
                by_category[cat]["total"] += price
                by_category[cat]["labels"].append(f"{name} €{price:.2f}")

        for category, group in by_category.items():
            items_str = "; ".join(group["labels"])
            await sheets.create_transaction(
                tx_date=tx_date,
                amount=-abs(group["total"]),
                description=merchant,
                category=category,
                source="receipt",
                reconciled=False,
                receipt_id=receipt_id,
                items=items_str,
            )
            rows_written += 1
    else:
        # OCR failed or no items found — fall back to a single row for the total
        await sheets.create_transaction(
            tx_date=tx_date,
            amount=-abs(total),
            description=merchant,
            category="Other",
            source="receipt",
            reconciled=False,
            receipt_id=receipt_id,
        )
        rows_written = 1

    return {
        "merchant": merchant,
        "total": total,
        "date": tx_date,
        "receipt_id": receipt_id,
        "item_count": len(items),
        "rows_written": rows_written,
        "message": (
            f"Receipt from {merchant} ({total:.2f}) stored as {rows_written} category row(s) "
            f"awaiting bank statement reconciliation."
        ),
    }
