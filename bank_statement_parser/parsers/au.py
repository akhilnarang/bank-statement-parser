"""AU Small Finance Bank account statement parser.

AU statements have one 7-column table per page:
- Date | Description/Narration | Value Date | Chq./Ref. No. | Withdrawals |
  Deposits | Balance
- Date format: DD-MM-YYYY.
- pdfplumber packs page-1 rows into one cell, so the parser reads word
  positions on every page instead of tables.
- Each row is centred on its date line. Narration and reference lines sit
  above and below that line. A line belongs to the nearest date line.
- Amounts are right-aligned. The right edge of an amount gives its column.

Metadata:
- Holder name is on the first line, before "Customer ID:".
- The account number is masked, e.g. "(XXXXXXXXXXXXX000)".
- "Statement Period: DD-MM-YYYY to DD-MM-YYYY".
- Opening and closing balances are the two amounts on the line after the
  "Opening Balance ... Closing Balance" summary header.
"""

import re
from typing import Any, NamedTuple

from bank_statement_parser.models import BankTransaction, ParsedBankStatement
from bank_statement_parser.parsers.extractors.wordlines import group_words_into_lines
from bank_statement_parser.parsers.generic import GenericBankStatementParser
from bank_statement_parser.parsers.metadata import MetadataExtractor
from bank_statement_parser.parsers.reconciliation import build_reconciliation
from bank_statement_parser.parsers.utils import (
    detect_channel,
    extract_amount,
    extract_reference_number,
    parse_date_text,
)
from bank_statement_parser.parsers.utils.au_counterparty import (
    extract_counterparty as extract_au_counterparty,
)

_AU_DATE_HINTS = ["%d-%m-%Y"]
_DATE_TOKEN_RE = re.compile(r"\d{2}-\d{2}-\d{4}")
_COLUMN_SLACK = 6.0
_TABLE_END_PREFIXES = ("NEED HELP", "INTEREST EARNED")

_ACCOUNT_RE = re.compile(r"\((X+\d{3,})\)")
_PERIOD_RE = re.compile(
    r"Statement\s+Period\s*:\s*(\d{2}-\d{2}-\d{4})\s+to\s+(\d{2}-\d{2}-\d{4})",
    re.IGNORECASE,
)
_NAME_RE = re.compile(r"^(.+?)\s+Customer\s+ID\s*:", re.MULTILINE)
_BALANCES_RE = re.compile(
    r"Opening\s+Balance.*?Closing\s+Balance\s*\n[^\n]*\n"
    r"\s*`?\s*([\d,]+\.\d{2})\s*`?\s*([\d,]+\.\d{2})",
    re.IGNORECASE,
)


class _Columns(NamedTuple):
    """Left edges of the transaction table columns on one page."""

    narration: float
    value_date: float
    reference: float
    withdrawals: float
    deposits: float
    balance: float


class AuMetadataExtractor(MetadataExtractor):
    """Read AU statement metadata from the page text."""

    account_number_pattern = _ACCOUNT_RE
    period_pattern = _PERIOD_RE
    name_pattern = _NAME_RE
    opening_balance_pattern = _BALANCES_RE
    closing_balance_pattern = _BALANCES_RE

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
            parse_date_text(match.group(1), format_hints=_AU_DATE_HINTS),
            parse_date_text(match.group(2), format_hints=_AU_DATE_HINTS),
        )

    def extract_closing_balance(self, full_text: str) -> str | None:
        """Return the closing balance from the summary block.

        Args:
            full_text: Text of all pages.

        Returns:
            The second summary amount, or None when absent.
        """
        match = _BALANCES_RE.search(full_text)
        return match.group(2) if match else None


class AuBankStatementParser(GenericBankStatementParser):
    """Parser for AU Small Finance Bank savings account statements."""

    bank = "au"
    metadata_extractor = AuMetadataExtractor()

    def parse(self, raw_data: dict[str, Any]) -> ParsedBankStatement:
        """Parse an AU statement from the raw extraction payload.

        Args:
            raw_data: Raw extraction payload with pages, text and words.

        Returns:
            The normalised statement.
        """
        pages = raw_data.get("pages", [])
        full_text = "\n".join(
            str(page.get("text", "")) for page in pages if isinstance(page, dict)
        )
        metadata = self.metadata_extractor.extract(full_text)

        transactions = self._post_process(
            self._extract_au_transactions(pages), raw_data
        )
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

    def _extract_au_transactions(
        self, pages: list[dict[str, Any]]
    ) -> list[BankTransaction]:
        """Build transactions from the word positions of each page.

        Args:
            pages: Raw extraction pages with words.

        Returns:
            Transactions in statement order.
        """
        transactions: list[BankTransaction] = []
        for page in pages:
            lines = group_words_into_lines(page.get("words", []))
            found = _table_lines(lines)
            if found is None:
                continue
            columns, body = found
            for row in _rows(body, columns):
                if (txn := _transaction(row, columns)) is not None:
                    transactions.append(txn)
        return transactions


def _line_text(line: list[dict[str, Any]]) -> str:
    """Return the words of a line joined by spaces.

    Args:
        line: Words of one visual line.

    Returns:
        The line text.
    """
    return " ".join(str(word["text"]) for word in line)


def _columns(lines: list[list[dict[str, Any]]], header_idx: int) -> _Columns | None:
    """Read the column edges from the header words around a header line.

    Args:
        lines: Visual lines of one page.
        header_idx: Index of the line that holds "Description/Narration".

    Returns:
        The column edges, or None when a header word is missing.
    """
    header_y = float(lines[header_idx][0]["doctop"])
    words = [
        word
        for line in lines
        for word in line
        if abs(float(word["doctop"]) - header_y) <= 8
    ]
    edges: dict[str, float] = {}
    for word in words:
        text = str(word["text"]).upper()
        for key, prefix in (
            ("narration", "DESCRIPTION"),
            ("value_date", "VALUE"),
            ("reference", "CHQ"),
            ("withdrawals", "WITHDRAWAL"),
            ("deposits", "DEPOSIT"),
            ("balance", "BALANCE"),
        ):
            if text.startswith(prefix):
                edges.setdefault(key, float(word["x0"]))
    if len(edges) < len(_Columns._fields):
        return None
    return _Columns(**edges)


def _table_lines(
    lines: list[list[dict[str, Any]]],
) -> tuple[_Columns, list[list[dict[str, Any]]]] | None:
    """Return the column edges and the body lines of the page's table.

    Args:
        lines: Visual lines of one page.

    Returns:
        The columns and the lines between the header and the table end, or
        None when the page has no transaction table.
    """
    header_idx = next(
        (
            i
            for i, line in enumerate(lines)
            if "DESCRIPTION/NARRATION" in _line_text(line).upper()
        ),
        None,
    )
    if header_idx is None or (columns := _columns(lines, header_idx)) is None:
        return None
    header_y = float(lines[header_idx][0]["doctop"])
    body: list[list[dict[str, Any]]] = []
    for line in lines[header_idx + 1 :]:
        if float(line[0]["doctop"]) - header_y <= 8:
            continue
        if _line_text(line).upper().startswith(_TABLE_END_PREFIXES):
            break
        body.append(line)
    return columns, body


def _is_anchor(line: list[dict[str, Any]], columns: _Columns) -> bool:
    """Return True when a line starts a row with a date in the Date column.

    Args:
        line: Words of one visual line.
        columns: Column edges of the page.

    Returns:
        True for a row's date line.
    """
    first = line[0]
    return float(first["x0"]) < columns.narration - _COLUMN_SLACK and bool(
        _DATE_TOKEN_RE.fullmatch(str(first["text"]))
    )


def _rows(
    body: list[list[dict[str, Any]]], columns: _Columns
) -> list[list[list[dict[str, Any]]]]:
    """Group body lines into rows around their nearest date line.

    Args:
        body: Lines of the table body, top to bottom.
        columns: Column edges of the page.

    Returns:
        One list of lines per row, top to bottom.
    """
    anchors = [i for i, line in enumerate(body) if _is_anchor(line, columns)]
    rows: list[list[list[dict[str, Any]]]] = [[] for _ in anchors]
    if not anchors:
        return rows
    for line in body:
        y = float(line[0]["doctop"])
        nearest = min(
            range(len(anchors)),
            key=lambda k: abs(float(body[anchors[k]][0]["doctop"]) - y),
        )
        rows[nearest].append(line)
    return rows


def _transaction(
    row: list[list[dict[str, Any]]], columns: _Columns
) -> BankTransaction | None:
    """Build one transaction from the lines of a row.

    Args:
        row: Lines of one row, top to bottom.
        columns: Column edges of the page.

    Returns:
        The transaction, or None when the row has no date or amount.
    """
    anchor = next(line for line in row if _is_anchor(line, columns))
    date = parse_date_text(str(anchor[0]["text"]), format_hints=_AU_DATE_HINTS)
    narration_words: list[str] = []
    reference = ""
    withdrawal = deposit = balance = None
    for line in row:
        for word in line:
            if word is anchor[0]:
                continue
            text = str(word["text"])
            x0 = float(word["x0"])
            if x0 < columns.value_date - _COLUMN_SLACK:
                narration_words.append(text)
            elif x0 < columns.reference - _COLUMN_SLACK:
                continue
            elif x0 < columns.withdrawals - _COLUMN_SLACK and not (
                float(word["x1"]) > columns.withdrawals
            ):
                reference += text
            elif (amount := extract_amount(text)) is not None:
                x1 = float(word["x1"])
                if x1 < columns.deposits:
                    withdrawal = amount
                elif x1 < columns.balance:
                    deposit = amount
                else:
                    balance = amount
    if date is None or (withdrawal is None and deposit is None):
        return None

    narration = " ".join(narration_words)
    channel = detect_channel(narration)
    direction = "debit" if withdrawal is not None else "credit"
    return BankTransaction(
        date=date,
        narration=narration,
        amount=withdrawal if withdrawal is not None else deposit or "",
        transaction_type=direction,
        balance=balance,
        reference_number=extract_reference_number(narration, channel)
        or reference
        or None,
        channel=channel,
        counterparty=extract_au_counterparty(narration, channel, direction),
    )


__all__ = ["AuBankStatementParser", "AuMetadataExtractor"]
