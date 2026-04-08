"""Thin async httpx wrapper around the Firefly III REST API."""

from __future__ import annotations

from typing import Any

import httpx


class FireflyClient:
    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base_url, headers=self._headers, timeout=30.0)

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------

    async def get_accounts(self, account_type: str = "") -> list[dict]:
        """Return accounts from Firefly III, optionally filtered by type (e.g. 'asset')."""
        params = {"type": account_type} if account_type else {}
        async with self._client() as c:
            resp = await c.get("/api/v1/accounts", params=params)
            resp.raise_for_status()
            return resp.json().get("data", [])

    async def get_default_asset_account_name(self) -> str | None:
        """Return the name of the first available asset account, or None if none exist."""
        accounts = await self.get_accounts(account_type="asset")
        if accounts:
            return accounts[0].get("attributes", {}).get("name")
        return None

    async def resolve_account_id(self, name: str) -> str | None:
        """Return the Firefly III account ID whose name matches (case-insensitive)."""
        accounts = await self.get_accounts()
        for acc in accounts:
            if acc.get("attributes", {}).get("name", "").lower() == name.lower():
                return acc.get("id")
        return None

    # ------------------------------------------------------------------
    # Transactions
    # ------------------------------------------------------------------

    async def create_transaction(
        self,
        *,
        date: str,
        amount: float,
        description: str,
        source_account: str = "",
        destination_account: str = "",
        category: str = "",
        tags: list[str] | None = None,
        reconciled: bool = False,
        notes: str = "",
    ) -> dict:
        """Create a new transaction in Firefly III.

        :param date: ISO date string (YYYY-MM-DD).
        :param amount: Positive float (Firefly III always uses positive amounts; direction is set by account type).
        :param description: Transaction description.
        :param source_account: Name or ID of the source account (bank account for expenses).
        :param destination_account: Name or ID of the destination account (expense account / merchant).
        :param category: Optional category name.
        :param tags: Optional list of tags (e.g. ['source:receipt']).
        :param reconciled: Whether the transaction has been cleared/reconciled.
        :param notes: Optional free-text notes.
        """
        tx_type = "withdrawal" if amount < 0 else "deposit"

        resolved_source = source_account
        if tx_type == "withdrawal" and not resolved_source:
            resolved_source = await self.get_default_asset_account_name() or ""

        split: dict[str, Any] = {
            "type": tx_type,
            "date": date,
            "amount": str(abs(amount)),
            "description": description,
            "tags": tags or [],
            "reconciled": reconciled,
        }
        if resolved_source:
            split["source_name"] = resolved_source
        if destination_account:
            split["destination_name"] = destination_account
        if category:
            split["category_name"] = category
        if notes:
            split["notes"] = notes
        payload: dict[str, Any] = {"transactions": [split]}
        async with self._client() as c:
            resp = await c.post("/api/v1/transactions", json=payload)
            if not resp.is_success:
                raise httpx.HTTPStatusError(
                    f"{resp.status_code} {resp.reason_phrase} — body: {resp.text}",
                    request=resp.request,
                    response=resp,
                )
            return resp.json()

    async def search_transactions(
        self,
        *,
        amount: float | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        account_id: str | None = None,
        description: str | None = None,
    ) -> list[dict]:
        """Search transactions with optional filters.

        Returns a list of transaction group dicts from Firefly III.
        """
        params: dict[str, str] = {}
        if date_from:
            params["start"] = date_from
        if date_to:
            params["end"] = date_to
        if account_id:
            params["account_id"] = account_id
        # Firefly III does not support amount filtering natively — we post-filter below.
        async with self._client() as c:
            resp = await c.get("/api/v1/transactions", params=params)
            resp.raise_for_status()
            results = resp.json().get("data", [])

        if amount is not None:
            results = [
                tx for tx in results
                if any(
                    abs(float(split.get("amount", 0))) == abs(amount)
                    for split in tx.get("attributes", {}).get("transactions", [])
                )
            ]

        if description:
            lower = description.lower()
            results = [
                tx for tx in results
                if any(
                    lower in split.get("description", "").lower()
                    for split in tx.get("attributes", {}).get("transactions", [])
                )
            ]

        return results

    async def update_transaction(
        self,
        transaction_id: str,
        *,
        amount: float | None = None,
        date: str | None = None,
        description: str | None = None,
        category: str | None = None,
        source_account: str | None = None,
        destination_account: str | None = None,
        reconciled: bool | None = None,
        tags: list[str] | None = None,
        notes: str | None = None,
    ) -> dict:
        """Update an existing transaction by its group ID."""
        split: dict[str, Any] = {}
        if amount is not None:
            split["amount"] = str(abs(amount))
            split["type"] = "withdrawal" if amount < 0 else "deposit"
        if date is not None:
            split["date"] = date
        if description is not None:
            split["description"] = description
        if category is not None:
            split["category_name"] = category
        if source_account is not None:
            split["source_name"] = source_account
        if destination_account is not None:
            split["destination_name"] = destination_account
        if reconciled is not None:
            split["reconciled"] = reconciled
        if tags is not None:
            split["tags"] = tags
        if notes is not None:
            split["notes"] = notes

        async with self._client() as c:
            resp = await c.put(f"/api/v1/transactions/{transaction_id}", json={"transactions": [split]})
            resp.raise_for_status()
            return resp.json()

    async def delete_transaction(self, transaction_id: str) -> None:
        """Delete a transaction group by its ID."""
        async with self._client() as c:
            resp = await c.delete(f"/api/v1/transactions/{transaction_id}")
            resp.raise_for_status()

    async def get_transactions(
        self,
        *,
        start: str | None = None,
        end: str | None = None,
        account_id: str | None = None,
    ) -> list[dict]:
        """Fetch all transactions in a date range."""
        params: dict[str, str] = {}
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        if account_id:
            params["account_id"] = account_id

        results: list[dict] = []
        page = 1
        async with self._client() as c:
            while True:
                params["page"] = str(page)
                resp = await c.get("/api/v1/transactions", params=params)
                resp.raise_for_status()
                body = resp.json()
                data = body.get("data", [])
                results.extend(data)
                meta = body.get("meta", {}).get("pagination", {})
                if page >= meta.get("total_pages", 1):
                    break
                page += 1

        return results
