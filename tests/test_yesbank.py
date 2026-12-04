"""YES Bank rows: wrapped descriptions join whole, zero cells are empty."""

from bank_statement_parser.parsers.yesbank import YesBankStatementParser

_TEXT = (
    "Statement Of Transactions In Saving Account No: 000000000000000 For The "
    "Period Of 01-Nov-2026 to 30-Nov-2026\n"
    "Primary Holder :SAMPLE HOLDER Product Code :000\n"
    "Opening Balance : 100.00 Total Withdrawals : 300.00 Total Deposits: "
    "1,000.00 Closing Balance : 800.00\n"
)

_TABLE = [
    [
        "Transaction\nDate",
        "Value Date",
        "Description",
        "Cheque\nNo/Reference No.",
        "Withdrawals",
        "Deposits",
        "Running Balance",
    ],
    ["01/11/2026", "01/11/2026", "B/F ...", "", "", "", "100.00"],
    [
        "02/11/2026",
        "02/11/2026",
        "CHQ DEP SAMPLE BANK SAMPLE BRA\nNCH",
        "000000000001",
        "0.00",
        "1,000.00",
        "1,100.00",
    ],
    [
        "03/11/2026",
        "03/11/2026",
        "IMPS/NA/XXXX0000/RRN:100000\n000001/10000000000000000001/SAM\nPLE BANK/SAMPLE PAYEE/self",
        "",
        "300.00",
        "0.00",
        "800.00",
    ],
    ["Opening Balance : 100.00", "Total Withdrawals : 300.00", "", ""],
]


def test_wrapped_rows_join_whole_and_reconcile():
    raw = {"file": "yes.pdf", "pages": [{"text": _TEXT, "tables": [_TABLE]}]}

    statement = YesBankStatementParser().parse(raw)

    assert [
        (t.date, t.amount, t.transaction_type, t.reference_number, t.counterparty)
        for t in statement.transactions
    ] == [
        ("02/11/2026", "1,000.00", "credit", "000000000001", None),
        ("03/11/2026", "300.00", "debit", "100000000001", "SAMPLE PAYEE"),
    ]
    assert statement.transactions[0].narration == "CHQ DEP SAMPLE BANK SAMPLE BRANCH"
    assert (statement.account_holder_name, statement.statement_period_start) == (
        "SAMPLE HOLDER",
        "01/11/2026",
    )
    assert statement.reconciliation is not None
    assert statement.reconciliation.balance_delta == "0.00"
