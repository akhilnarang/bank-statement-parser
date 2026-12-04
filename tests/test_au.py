"""AU rows come from word positions: each line joins its nearest date line."""

from bank_statement_parser.parsers.au import AuBankStatementParser

_TEXT = """MR. SAMPLE HOLDER Customer ID: XXXXX000
Statement Period: 01-11-2026 to 30-11-2026
Account Details
(XXXXXXXXXXXXX000)
Opening Balance Total Deposits Total Withdrawals Closing Balance
as on 01-11-2026 a 1,000.00 a 400.00 as on 30-11-2026
` 100.00 ` 700.00
"""


def _word(text: str, x0: float, y: float, width: float = 20) -> dict:
    return {"text": text, "x0": x0, "x1": x0 + width, "doctop": y}


def _header(y: float) -> list[dict]:
    return [
        _word("Value", 227, y - 5),
        _word("Chq./Ref.", 285, y - 5),
        _word("Date", 14, y),
        _word("Description/Narration", 70, y),
        _word("Withdrawals", 355, y),
        _word("(a)", 421, y, 14),
        _word("Deposits", 446, y),
        _word("(a)", 493, y, 13),
        _word("Balance", 526, y),
        _word("(a)", 569, y, 14),
        _word("Date", 227, y + 5),
        _word("No.", 285, y + 5),
    ]


def _amount(text: str, right: float, y: float) -> dict:
    return _word(text, right - 40, y, 40)


def test_rows_join_their_nearest_date_line_and_reconcile():
    words = [
        *_header(100),
        _word("IMPS-100000000001", 70, 120),
        _word("-SAMPLE", 150, 120),
        _word("01-11-2026", 13, 128),
        _word("PAYER", 70, 128),
        _word("-SAMP0000001", 110, 128),
        _word("01-11-2026", 225, 128),
        _word("100000000001", 285, 128),
        _amount("1,000.00", 505, 128),
        _amount("1,100.00", 583, 128),
        _word("-XXXX0000", 70, 136),
        _word("-SELF", 120, 136),
        _word("SAMPLEREF0001-INTERNATIO", 70, 150),
        _word("SAMPLEREF0", 285, 150),
        _word("15-11-2026", 13, 154),
        _word("15-11-2026", 225, 154),
        _amount("400.00", 434, 154),
        _amount("700.00", 583, 154),
        _word("NAL", 70, 158),
        _word("TRANSFER", 90, 158),
        _word("001", 285, 158),
        _word("Need", 18, 200),
        _word("Help?", 41, 200),
        _word("9,999.00", 400, 205),
    ]
    raw = {"file": "au.pdf", "pages": [{"text": _TEXT, "words": words}]}

    statement = AuBankStatementParser().parse(raw)

    assert [
        (t.date, t.amount, t.transaction_type, t.reference_number, t.counterparty)
        for t in statement.transactions
    ] == [
        ("01/11/2026", "1,000.00", "credit", "100000000001", "SAMPLE PAYER"),
        ("15/11/2026", "400.00", "debit", "SAMPLEREF0001", None),
    ]
    assert statement.transactions[1].narration == (
        "SAMPLEREF0001-INTERNATIO NAL TRANSFER"
    )
    assert (statement.account_number, statement.statement_period_end) == (
        "XXXXXXXXXXXXX000",
        "30/11/2026",
    )
    assert statement.reconciliation is not None
    assert statement.reconciliation.balance_delta == "0.00"
