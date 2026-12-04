"""YES Bank account statement parser.

The YES Bank monthly e-statement is a combined statement. Its savings section
has a clean 7-column table:
- Transaction Date | Value Date | Description | Cheque No/Reference No. |
  Withdrawals | Deposits | Running Balance
- Date format: DD/MM/YYYY.
- The first row is "B/F ..." and carries the opening balance.
- Each row fills both amount columns. The unused one holds "0.00".
- The bank wraps a description at a fixed width, often inside a word or a
  reference. The parser joins the lines without a space, so references stay
  whole. A space that fell on a line break is lost.
- A row after the table holds "Opening Balance : X ... Closing Balance : Y".

Metadata:
- "Statement Of Transactions In Saving Account No: N For The Period Of
  DD-Mon-YYYY to DD-Mon-YYYY".
- "Primary Holder :NAME Product Code :...".
"""

import re
from typing import Any

from bank_statement_parser.models import BankTransaction, ParsedBankStatement
from bank_statement_parser.parsers.generic import GenericBankStatementParser
from bank_statement_parser.parsers.metadata import MetadataExtractor
from bank_statement_parser.parsers.reconciliation import build_reconciliation
from bank_statement_parser.parsers.utils import (
    detect_channel,
    extract_amount,
    extract_reference_number,
    parse_amount,
    parse_date_text,
)
from bank_statement_parser.parsers.utils.yesbank_counterparty import (
    extract_counterparty as extract_yesbank_counterparty,
)

_YES_DATE_HINTS = ["%d/%m/%Y"]
_YES_PERIOD_HINTS = ["%d-%b-%Y"]

_ACCOUNT_RE = re.compile(r"Account\s+No\s*:\s*(\d{9,})", re.IGNORECASE)
_PERIOD_RE = re.compile(
    r"For\s+The\s+Period\s+Of\s+(\d{2}-[A-Za-z]{3}-\d{4})\s+to\s+"
    r"(\d{2}-[A-Za-z]{3}-\d{4})",
    re.IGNORECASE,
)
_NAME_RE = re.compile(r"Primary\s+Holder\s*:\s*(.+?)\s+Product\s+Code", re.IGNORECASE)
_CREDIT_TRANSFER_RE = re.compile(r"^(?:NEFT|RTGS)\s+Cr-", re.IGNORECASE)


class YesMetadataExtractor(MetadataExtractor):
    """Read YES Bank statement metadata from the page text."""

    account_number_pattern = _ACCOUNT_RE
    period_pattern = _PERIOD_RE
    name_pattern = _NAME_RE

    def extract_period(self, full_text: str) -> tuple[str | None, str | None]:
        """Return the statement period as DD/MM/YYYY strings.

        Args:
            full_text: Text of all pages.

        Returns:
            Start and end dates, or (None, None) when absent.
        """
        match = _PERIOD_RE.search(full_text)
        if not match:
            return None, None
        return (
            parse_date_text(match.group(1), format_hints=_YES_PERIOD_HINTS),
            parse_date_text(match.group(2), format_hints=_YES_PERIOD_HINTS),
        )


class YesBankStatementParser(GenericBankStatementParser):
    """Parser for YES Bank savings account statements."""

    bank = "yesbank"
    metadata_extractor = YesMetadataExtractor()

    def parse(self, raw_data: dict[str, Any]) -> ParsedBankStatement:
        """Parse a YES Bank statement from the raw extraction payload.

        Args:
            raw_data: Raw extraction payload with pages, text and tables.

        Returns:
            The normalised statement.
        """
        pages = raw_data.get("pages", [])
        full_text = "\n".join(
            str(page.get("text", "")) for page in pages if isinstance(page, dict)
        )
        metadata = self.metadata_extractor.extract(full_text)

        transactions: list[BankTransaction] = []
        cols: dict[str, int] | None = None
        for page in pages:
            for table in page.get("tables", []):
                header_idx = _find_header(table)
                if header_idx is not None:
                    cols = _classify_columns(table[header_idx])
                    transactions.extend(_parse_rows(table[header_idx + 1 :], cols))
                elif cols is not None and _is_continuation(table, cols):
                    transactions.extend(_parse_rows(table, cols))

        transactions = self._post_process(transactions, raw_data)
        opening_balance = metadata["opening_balance"]
        closing_balance = metadata["closing_balance"]

        return self._build_statement(
            file_name=raw_data.get("file", ""),
            transactions=transactions,
            account_holder_name=metadata["account_holder_name"],
            account_number=metadata["account_number"],
            statement_period_start=metadata["period_start"],
            statement_period_end=metadata["period_end"],
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            reconciliation=build_reconciliation(
                transactions, opening_balance, closing_balance
            ),
        )


def _cell(row: list[str | None], cols: dict[str, int], key: str) -> str:
    """Return one cell of a row as stripped text.

    Args:
        row: Table row.
        cols: Column index by role.
        key: Role of the cell to read.

    Returns:
        The cell text, or "" when the column is absent.
    """
    idx = cols.get(key)
    if idx is None or idx >= len(row):
        return ""
    return str(row[idx] or "").strip()


def _find_header(table: list[list[str | None]]) -> int | None:
    """Return the index of the transaction header row.

    Args:
        table: One extracted table.

    Returns:
        The header row index, or None when the table has no header.
    """
    for i, row in enumerate(table):
        text = " ".join(str(c or "") for c in row).upper()
        if "DESCRIPTION" in text and "WITHDRAWALS" in text and "DEPOSITS" in text:
            return i
    return None


def _classify_columns(header: list[str | None]) -> dict[str, int]:
    """Map each header cell to its role.

    Args:
        header: The transaction header row.

    Returns:
        Column index by role.
    """
    cols: dict[str, int] = {}
    for i, cell in enumerate(header):
        upper = " ".join(str(cell or "").upper().split())
        if upper == "TRANSACTION DATE":
            cols["date"] = i
        elif upper == "DESCRIPTION":
            cols["narration"] = i
        elif upper.startswith("CHEQUE"):
            cols["ref"] = i
        elif upper == "WITHDRAWALS":
            cols["debit"] = i
        elif upper == "DEPOSITS":
            cols["credit"] = i
        elif "BALANCE" in upper:
            cols["balance"] = i
    return cols


def _is_continuation(table: list[list[str | None]], cols: dict[str, int]) -> bool:
    """Return True when a headerless table continues the transaction table.

    Args:
        table: One extracted table.
        cols: Column index by role from the last header.

    Returns:
        True when the first row has a date in the date column.
    """
    return bool(table) and (
        parse_date_text(_cell(table[0], cols, "date"), format_hints=_YES_DATE_HINTS)
        is not None
    )


def _nonzero(text: str) -> str | None:
    """Return the amount in a cell, or None for an empty or zero cell.

    Args:
        text: Cell text.

    Returns:
        The amount string, or None.
    """
    amount = extract_amount(text) if text else None
    if amount is None or parse_amount(amount) == 0:
        return None
    return amount


def _reference(narration: str, channel: str | None, ref_cell: str) -> str | None:
    """Return the reference of a row.

    An inward NEFT or RTGS row ends with its UTR after the last "-". Other
    rows use the shared extractor, then the cheque/reference cell.

    Args:
        narration: Joined description.
        channel: Detected channel.
        ref_cell: Text of the cheque/reference cell.

    Returns:
        The reference, or None.
    """
    if _CREDIT_TRANSFER_RE.match(narration):
        return narration.rsplit("-", 1)[-1].strip() or None
    return extract_reference_number(narration, channel) or ref_cell or None


def _parse_rows(
    rows: list[list[str | None]], cols: dict[str, int]
) -> list[BankTransaction]:
    """Build transactions from table rows.

    Args:
        rows: Rows after the header.
        cols: Column index by role.

    Returns:
        Transactions in statement order. The B/F row and summary rows are
        skipped.
    """
    txns: list[BankTransaction] = []
    for row in rows:
        date = parse_date_text(_cell(row, cols, "date"), format_hints=_YES_DATE_HINTS)
        narration = _cell(row, cols, "narration").replace("\n", "")
        if date is None or narration.upper().startswith("B/F"):
            continue
        debit = _nonzero(_cell(row, cols, "debit"))
        credit = _nonzero(_cell(row, cols, "credit"))
        if (debit is None) == (credit is None):
            continue
        direction = "debit" if debit is not None else "credit"
        channel = detect_channel(narration)
        txns.append(
            BankTransaction(
                date=date,
                narration=narration,
                amount=debit or credit or "",
                transaction_type=direction,
                balance=extract_amount(_cell(row, cols, "balance")),
                reference_number=_reference(
                    narration, channel, _cell(row, cols, "ref").replace("\n", "")
                ),
                channel=channel,
                counterparty=extract_yesbank_counterparty(
                    narration, channel, direction
                ),
            )
        )
    return txns


__all__ = ["YesBankStatementParser", "YesMetadataExtractor"]
