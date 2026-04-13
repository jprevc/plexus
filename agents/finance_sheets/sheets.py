"""Google Sheets client for the finance_sheets agent.

Wraps gspread with async-friendly calls (sync run in a thread pool).
All mutations are on the 'Transactions' sheet; reads also hit 'Monthly Summary'.

Sheet columns (1-indexed):
  A=id  B=date  C=amount  D=description  E=category  F=source  G=reconciled
  H=receipt_id  I=items
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from datetime import date, timedelta
from functools import partial
from typing import Any

import gspread
from gspread import Spreadsheet, Worksheet
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

TRANSACTIONS_SHEET = "Transactions"
SUMMARY_SHEET = "Monthly Summary"

# Column indices (0-based for list access, 1-based for gspread API)
COL_ID = 0
COL_DATE = 1
COL_AMOUNT = 2
COL_DESCRIPTION = 3
COL_CATEGORY = 4
COL_SOURCE = 5
COL_RECONCILED = 6
COL_RECEIPT_ID = 7
COL_ITEMS = 8
HEADER = ["id", "date", "amount", "description", "category", "source", "reconciled", "receipt_id", "items"]


def _get_credentials() -> Credentials:
    """Build service account credentials from a file path or env-var JSON string."""
    file_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "")
    if file_path:
        return Credentials.from_service_account_file(file_path, scopes=SCOPES)
    json_content = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if not json_content:
        raise RuntimeError(
            "Either GOOGLE_SERVICE_ACCOUNT_FILE or GOOGLE_SERVICE_ACCOUNT_JSON must be set."
        )
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
        tmp.write(json_content)
        tmp_path = tmp.name
    return Credentials.from_service_account_file(tmp_path, scopes=SCOPES)


class GoogleSheetsClient:
    """Async-friendly wrapper around gspread for the finance spreadsheet."""

    def __init__(self) -> None:
        self._spreadsheet_id = os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID", "")
        if not self._spreadsheet_id:
            raise RuntimeError("GOOGLE_SHEETS_SPREADSHEET_ID environment variable is not set.")
        self._gc: gspread.Client | None = None
        self._spreadsheet: Spreadsheet | None = None
        self._row_cache: list[list[str]] | None = None

    # ------------------------------------------------------------------
    # Connection helpers
    # ------------------------------------------------------------------

    def _ensure_connected(self) -> Spreadsheet:
        if self._spreadsheet is None:
            creds = _get_credentials()
            self._gc = gspread.authorize(creds)
            self._spreadsheet = self._gc.open_by_key(self._spreadsheet_id)
        return self._spreadsheet

    def _txn_sheet(self) -> Worksheet:
        return self._ensure_connected().worksheet(TRANSACTIONS_SHEET)

    async def _run(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run a synchronous gspread call in the default thread-pool executor."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, partial(fn, *args, **kwargs))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _row_to_dict(self, row: list[str]) -> dict:
        """Convert a spreadsheet row (list of strings) to a transaction dict."""
        if len(row) < 9:
            row = row + [""] * (9 - len(row))
        return {
            "id": row[COL_ID],
            "date": row[COL_DATE],
            "amount": float(row[COL_AMOUNT]) if row[COL_AMOUNT] else 0.0,
            "description": row[COL_DESCRIPTION],
            "category": row[COL_CATEGORY],
            "source": row[COL_SOURCE],
            "reconciled": str(row[COL_RECONCILED]).upper() in ("TRUE", "1", "YES"),
            "receipt_id": row[COL_RECEIPT_ID],
            "items": row[COL_ITEMS],
        }

    def _dict_to_row(self, tx: dict) -> list[str]:
        return [
            tx.get("id", ""),
            tx.get("date", ""),
            str(tx.get("amount", 0.0)),
            tx.get("description", ""),
            tx.get("category", "Other"),
            tx.get("source", "manual"),
            "TRUE" if tx.get("reconciled", False) else "FALSE",
            tx.get("receipt_id", ""),
            tx.get("items", ""),
        ]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def create_transaction(
        self,
        *,
        tx_date: str,
        amount: float,
        description: str,
        category: str = "Other",
        source: str = "manual",
        reconciled: bool = False,
        receipt_id: str = "",
        items: str = "",
    ) -> dict:
        """Append a new transaction row and return the created record."""
        tx_id = str(uuid.uuid4())
        row_data = {
            "id": tx_id,
            "date": tx_date,
            "amount": amount,
            "description": description,
            "category": category,
            "source": source,
            "reconciled": reconciled,
            "receipt_id": receipt_id,
            "items": items,
        }
        sheet = await self._run(self._txn_sheet)
        await self._run(sheet.append_row, self._dict_to_row(row_data), value_input_option="USER_ENTERED")
        self._row_cache = None
        return row_data

    async def get_transactions(
        self,
        *,
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict]:
        """Return all transactions, optionally filtered by date range."""
        if self._row_cache is None:
            sheet = await self._run(self._txn_sheet)
            all_rows: list[list[str]] = await self._run(sheet.get_all_values)
            if all_rows and all_rows[0] == HEADER:
                all_rows = all_rows[1:]
            self._row_cache = all_rows
        all_rows = self._row_cache

        transactions = [self._row_to_dict(r) for r in all_rows if r and r[COL_ID]]

        if start:
            transactions = [t for t in transactions if t["date"] >= start]
        if end:
            transactions = [t for t in transactions if t["date"] <= end]

        return transactions

    async def search_transactions(
        self,
        *,
        description: str | None = None,
        amount: float | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        source: str | None = None,
        reconciled: bool | None = None,
    ) -> list[dict]:
        """Search transactions with optional filters (all are AND-combined)."""
        results = await self.get_transactions(start=date_from, end=date_to)

        if amount is not None:
            results = [t for t in results if abs(t["amount"] - amount) < 0.005]

        if description:
            lower = description.lower()
            results = [t for t in results if lower in t["description"].lower()]

        if source is not None:
            results = [t for t in results if t["source"] == source]

        if reconciled is not None:
            results = [t for t in results if t["reconciled"] == reconciled]

        return results

    async def update_transaction(
        self,
        tx_id: str,
        *,
        amount: float | None = None,
        description: str | None = None,
        category: str | None = None,
        tx_date: str | None = None,
        source: str | None = None,
        reconciled: bool | None = None,
    ) -> dict | None:
        """Update fields on a transaction identified by its UUID.

        Returns the updated record, or None if not found.
        """
        # Populate the row cache if needed (cache holds header-stripped rows).
        # Cache index i → sheet row i+2  (row 1 = header, row 2 = first data row).
        if self._row_cache is None:
            await self.get_transactions()
        cached_rows = self._row_cache or []

        sheet = await self._run(self._txn_sheet)

        for i, row in enumerate(cached_rows):
            if not row or row[COL_ID] != tx_id:
                continue
            tx = self._row_to_dict(row)
            if amount is not None:
                tx["amount"] = amount
            if description is not None:
                tx["description"] = description
            if category is not None:
                tx["category"] = category
            if tx_date is not None:
                tx["date"] = tx_date
            if source is not None:
                tx["source"] = source
            if reconciled is not None:
                tx["reconciled"] = reconciled

            # Cache is header-stripped, so cache row i maps to sheet row i+2
            # (row 1 = header, row 2 = first data row).
            sheet_row = i + 2
            await self._run(
                sheet.update,
                f"A{sheet_row}:I{sheet_row}",
                [self._dict_to_row(tx)],
                value_input_option="USER_ENTERED",
            )
            self._row_cache = None
            return tx

        return None

    async def delete_transaction(self, tx_id: str) -> bool:
        """Delete a transaction row by its UUID. Returns True if deleted, False if not found."""
        if self._row_cache is None:
            await self.get_transactions()
        cached_rows = self._row_cache or []

        sheet = await self._run(self._txn_sheet)

        # Cache is header-stripped: cache index i → sheet row i+2
        for i, row in enumerate(cached_rows):
            if row and row[COL_ID] == tx_id:
                sheet_row = i + 2
                await self._run(sheet.delete_rows, sheet_row)
                self._row_cache = None
                return True

        return False

    async def get_transactions_by_receipt_id(self, receipt_id: str) -> list[dict]:
        """Return all Transaction rows that share the given receipt_id."""
        all_tx = await self.get_transactions()
        return [t for t in all_tx if t.get("receipt_id") == receipt_id]

    async def search_receipt_groups(
        self,
        *,
        amount: float,
        date_from: str,
        date_to: str,
    ) -> list[str]:
        """Return receipt_ids whose Transaction row sum is within 0.01 of amount in the date window.

        Used by bank statement reconciliation to match a bank entry (showing the receipt
        total) against a group of per-category Transaction rows that share a receipt_id.
        Tolerance is 0.01 (not 0.005) to absorb floating-point accumulation across items.
        """
        transactions = await self.get_transactions(start=date_from, end=date_to)
        groups: dict[str, float] = {}
        for t in transactions:
            rid = t.get("receipt_id", "")
            if not rid:
                continue
            groups[rid] = groups.get(rid, 0.0) + t["amount"]
        return [rid for rid, total in groups.items() if abs(total - amount) < 0.01]

    async def get_accounts(self) -> list[dict]:
        """Return a synthetic account list derived from unique source values in transactions.

        The Sheets model has no separate Accounts sheet, so we report
        the distinct source labels as stand-ins for accounts.
        """
        transactions = await self.get_transactions()
        sources = sorted({t["source"] for t in transactions if t["source"]})
        return [{"id": s, "name": s, "type": "source_label"} for s in sources]

    async def get_monthly_summary(self) -> list[dict]:
        """Return rows from the Monthly Summary sheet as a list of dicts."""
        spreadsheet = await self._run(self._ensure_connected)
        try:
            sheet = await self._run(spreadsheet.worksheet, SUMMARY_SHEET)
        except gspread.exceptions.WorksheetNotFound:
            return []
        all_rows: list[list[str]] = await self._run(sheet.get_all_values)
        if not all_rows:
            return []
        headers = all_rows[0]
        return [dict(zip(headers, row)) for row in all_rows[1:] if any(row)]
