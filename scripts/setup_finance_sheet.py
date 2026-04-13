"""One-time provisioning script to create the Finance Google Spreadsheet template.

Creates a new Google Spreadsheet with two sheets:
  - Transactions: headers, dropdowns, checkbox, column widths, conditional formatting
  - Monthly Summary: 24-month SUMIFS dashboard (read-only, auto-calculated)

Usage:
    pip install "gspread>=6" gspread-formatting

    # Pass a path to the service-account JSON key file:
    GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/key.json python scripts/setup_finance_sheet.py

    # Or pass the raw JSON content directly:
    GOOGLE_SERVICE_ACCOUNT_JSON='{"type":"service_account",...}' python scripts/setup_finance_sheet.py

Prints the spreadsheet ID on success — add it to .env as GOOGLE_SHEETS_SPREADSHEET_ID.
Share the spreadsheet with the service-account email before running the agent.
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import date

import gspread
from gspread_formatting import (
    BooleanCondition,
    BooleanRule,
    CellFormat,
    Color,
    ConditionalFormatRule,
    DataValidationRule,
    GridRange,
    NumberFormat,
    TextFormat,
    batch_updater,
    get_conditional_format_rules,
    set_data_validation_for_cell_ranges,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SPREADSHEET_TITLE = "Finance"

TRANSACTION_HEADERS = [
    "id",
    "date",
    "amount",
    "description",
    "category",
    "source",
    "reconciled",
    "receipt_id",
    "items",
]
# Column letters:  A=id  B=date  C=amount  D=description  E=category  F=source  G=reconciled  H=receipt_id  I=items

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

SOURCES = ["manual", "bank_statement", "receipt"]

# (column letter, pixel width) pairs for the Transactions sheet
COLUMN_WIDTHS = [
    ("A", 260),  # id
    ("B", 110),  # date
    ("C", 90),   # amount
    ("D", 300),  # description
    ("E", 130),  # category
    ("F", 140),  # source
    ("G", 110),  # reconciled
    ("H", 260),  # receipt_id
    ("I", 400),  # items
]

# Data rows start at row 2; provision validation down to this row
DATA_LAST_ROW = 10001

# Amber fill for unreconciled receipt rows (R, G, B as 0–1 floats)
AMBER = Color(red=1.0, green=0.757, blue=0.027)


# ---------------------------------------------------------------------------
# Credentials helper
# ---------------------------------------------------------------------------


def _load_credentials() -> gspread.Client:
    """Build a gspread Client from the GOOGLE_SERVICE_ACCOUNT_JSON env var.

    The variable may contain either:
    - a filesystem path pointing to a service-account JSON file, or
    - the raw JSON content of the key (useful when injecting secrets via env).
    """
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        sys.exit(
            "ERROR: GOOGLE_SERVICE_ACCOUNT_JSON is not set.\n"
            "Set it to the path of your service-account key file or its raw JSON content."
        )

    if raw.startswith("{"):
        # Raw JSON — write to a temp file so gspread can load it
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
            tmp.write(raw)
            key_path = tmp.name
    else:
        key_path = raw
        if not os.path.isfile(key_path):
            sys.exit(f"ERROR: Service-account key file not found: {key_path}")

    return gspread.service_account(filename=key_path)


# ---------------------------------------------------------------------------
# Transactions sheet
# ---------------------------------------------------------------------------


def _setup_transactions(spreadsheet: gspread.Spreadsheet) -> gspread.Worksheet:
    """Rename Sheet1 → Transactions, write headers, apply formatting and validation."""
    ws = spreadsheet.sheet1
    ws.update_title("Transactions")

    # Write header row
    ws.update(range_name="A1:I1", values=[TRANSACTION_HEADERS])

    with batch_updater(spreadsheet) as batch:
        # Bold header row
        batch.format_cell_range(
            ws, "A1:I1", CellFormat(textFormat=TextFormat(bold=True))
        )
        # Freeze header row
        batch.set_frozen(ws, rows=1)
        # Column pixel widths
        batch.set_column_widths(ws, COLUMN_WIDTHS)

    # Data-validation rules -----------------------------------------------

    # Dropdown: category (column E)
    category_rule = DataValidationRule(
        BooleanCondition("ONE_OF_LIST", CATEGORIES),
        showCustomUi=True,
        strict=True,
    )
    # Dropdown: source (column F)
    source_rule = DataValidationRule(
        BooleanCondition("ONE_OF_LIST", SOURCES),
        showCustomUi=True,
        strict=True,
    )
    # Checkbox: reconciled (column G)
    checkbox_rule = DataValidationRule(
        BooleanCondition("BOOLEAN", []),
        showCustomUi=True,
    )

    set_data_validation_for_cell_ranges(
        ws,
        [
            (f"E2:E{DATA_LAST_ROW}", category_rule),
            (f"F2:F{DATA_LAST_ROW}", source_rule),
            (f"G2:G{DATA_LAST_ROW}", checkbox_rule),
        ],
    )

    # Conditional formatting: amber for unreconciled receipts -------------
    # Rule: source (F) = "receipt"  AND  reconciled (G) = FALSE
    try:
        amber_rule = ConditionalFormatRule(
            ranges=[GridRange.from_a1_range(f"A2:I{DATA_LAST_ROW}", ws)],
            booleanRule=BooleanRule(
                condition=BooleanCondition(
                    "CUSTOM_FORMULA",
                    ['=($F2="receipt")*($G2=FALSE)'],
                ),
                format=CellFormat(backgroundColor=AMBER),
            ),
        )
        rules = get_conditional_format_rules(ws)
        rules.clear()
        rules.append(amber_rule)
        rules.save()
    except Exception as e:
        print(f"  ⚠ Conditional formatting skipped ({e}). Add it manually in Sheets if needed.")

    print("  ✓ Transactions sheet configured")
    return ws


# ---------------------------------------------------------------------------
# Monthly Summary sheet
# ---------------------------------------------------------------------------


def _sumifs_formula(month_cell: str, category: str | None, amount_op: str | None) -> str:
    """Return a SUMIFS formula string for one cell of the Monthly Summary sheet.

    Dates in the Transactions sheet are stored as ISO text (YYYY-MM-DD).  Using
    TEXT(…,"YYYY-MM-DD") on the month boundaries guarantees correct lexicographic
    comparison inside SUMIFS.

    Args:
        month_cell:  Cell that holds the first-day-of-month date (e.g. "A2").
        category:    Category name to filter on, or None to skip.
        amount_op:   "<0" for expenses, ">0" for income, or None for any amount.
    """
    year = f"YEAR({month_cell})"
    month = f"MONTH({month_cell})"
    month_start = f'TEXT(DATE({year},{month},1),"YYYY-MM-DD")'
    month_end = f'TEXT(EOMONTH({month_cell},0),"YYYY-MM-DD")'

    args = [
        "Transactions!$C:$C",  # sum_range
        f'Transactions!$B:$B,">="&{month_start}',  # date ≥ start
        f'Transactions!$B:$B,"<="&{month_end}',    # date ≤ end
    ]
    if category is not None:
        args.append(f'Transactions!$E:$E,"{category}"')
    if amount_op is not None:
        args.append(f'Transactions!$C:$C,"{amount_op}"')

    return "=SUMIFS(" + ",".join(args) + ")"


def _setup_monthly_summary(spreadsheet: gspread.Spreadsheet) -> gspread.Worksheet:
    """Create (or replace) the Monthly Summary sheet with 24 months of SUMIFS formulas."""
    try:
        ws = spreadsheet.worksheet("Monthly Summary")
        ws.clear()
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(
            "Monthly Summary", rows=30, cols=len(CATEGORIES) + 3
        )

    num_months = 24
    start_year = date.today().year

    # Build header: Month | <category columns> | Total Expenses | Total Income
    header = ["Month"] + CATEGORIES + ["Total Expenses", "Total Income"]
    last_col = _col_letter(len(header))

    rows: list[list[str]] = [header]
    for i in range(num_months):
        month_num = i + 1                    # 1-based month offset from Jan of start_year
        year = start_year + (month_num - 1) // 12
        month = ((month_num - 1) % 12) + 1
        month_cell = f"A{i + 2}"            # row 1 = header → first data row = 2

        row: list[str] = [f"=DATE({year},{month},1)"]
        for cat in CATEGORIES:
            row.append(_sumifs_formula(month_cell, category=cat, amount_op=None))
        row.append(_sumifs_formula(month_cell, category=None, amount_op="<0"))  # Total Expenses
        row.append(_sumifs_formula(month_cell, category=None, amount_op=">0"))  # Total Income
        rows.append(row)

    ws.update(range_name="A1", values=rows, value_input_option="USER_ENTERED")

    data_rows = f"2:{1 + num_months}"

    with batch_updater(spreadsheet) as batch:
        # Bold header row + freeze row 1 and column A
        batch.format_cell_range(
            ws,
            f"A1:{last_col}1",
            CellFormat(textFormat=TextFormat(bold=True)),
        )
        batch.set_frozen(ws, rows=1, cols=1)

        # Month column: "Jan 2026" style date format
        batch.format_cell_range(
            ws,
            f"A{data_rows}",
            CellFormat(numberFormat=NumberFormat(type="DATE", pattern="MMM YYYY")),
        )

        # Numeric columns: thousands separator with 2 dp
        batch.format_cell_range(
            ws,
            f"B{data_rows}:{last_col}{1 + num_months}",
            CellFormat(numberFormat=NumberFormat(type="NUMBER", pattern="#,##0.00")),
        )

    print("  ✓ Monthly Summary sheet configured")
    return ws


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _col_letter(n: int) -> str:
    """Convert a 1-based column number to a spreadsheet column letter (A … Z, AA …)."""
    result = ""
    while n > 0:
        n, remainder = divmod(n - 1, 26)
        result = chr(65 + remainder) + result
    return result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    print("Authenticating with Google Sheets API…")
    gc = _load_credentials()

    existing_id = os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID")
    if existing_id:
        print(f"Opening existing spreadsheet '{existing_id}'…")
        spreadsheet = gc.open_by_key(existing_id)
    else:
        folder_id = os.environ.get("GOOGLE_DRIVE_FOLDER_ID")
        print(f"Creating spreadsheet '{SPREADSHEET_TITLE}'…")
        spreadsheet = gc.create(SPREADSHEET_TITLE, folder_id=folder_id)

    # Force locale to en_US so comma-separated SUMIFS formulas parse correctly
    # regardless of the spreadsheet's regional settings.
    spreadsheet.batch_update({
        "requests": [{
            "updateSpreadsheetProperties": {
                "properties": {"locale": "en_US"},
                "fields": "locale",
            }
        }]
    })

    print("Configuring sheets…")
    _setup_transactions(spreadsheet)
    _setup_monthly_summary(spreadsheet)

    spreadsheet_id = spreadsheet.id
    spreadsheet_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}"

    print()
    print("=" * 60)
    print(f"Spreadsheet ID : {spreadsheet_id}")
    print(f"URL            : {spreadsheet_url}")
    print("=" * 60)
    print()
    print("Next steps:")
    print("  1. Share the spreadsheet with your service-account email (if not done).")
    print("  2. Add to your .env:")
    print(f"       GOOGLE_SHEETS_SPREADSHEET_ID={spreadsheet_id}")


if __name__ == "__main__":
    main()
