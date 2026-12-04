"""YES Bank-specific counterparty extraction from statement narrations.

YES Bank layouts:

- `RTGS-<utr>-<sender ref>-<NAME>-<remark>` (outward RTGS): the name is
  field 3.
- `NEFT Cr-<IFSC>-<SENDER>-<beneficiary>-<utr>` (also `RTGS Cr-`): the
  sender is field 2 when the head "NEFT Cr" counts as field 0.
- `IMPS/NA/<account>/RRN:<rrn>/<ref>/<BANK>/<NAME>/<remark>` (outward IMPS):
  the name is field 6.
- `IMPS/<NAME>/<account>/RRN:<rrn>/` (inward IMPS): the name is field 1.

Returns None when the narration does not match a known layout.
"""

import re

_CREDIT_TRANSFER_RE = re.compile(r"^(?:NEFT|RTGS)\s+Cr-", re.IGNORECASE)


def _field(fields: list[str], index: int) -> str | None:
    """Return one stripped field, or None when it is absent or empty.

    Args:
        fields: Split narration fields.
        index: Field to return.

    Returns:
        The field text, or None.
    """
    if index >= len(fields):
        return None
    return fields[index].strip() or None


def extract_counterparty(
    narration: str,
    channel: str | None = None,
    direction: str | None = None,
) -> str | None:
    """Derive the counterparty from a YES Bank statement narration.

    Args:
        narration: Narration text of one statement row.
        channel: Detected channel. Not used.
        direction: Debit or credit. Not used.

    Returns:
        The counterparty name, or None for an unknown layout.
    """
    del channel, direction
    text = narration.strip()
    upper = text.upper()
    if _CREDIT_TRANSFER_RE.match(text):
        return _field(text.split("-"), 2)
    if upper.startswith("RTGS-"):
        return _field(text.split("-"), 3)
    if upper.startswith("IMPS/"):
        fields = text.split("/")
        if (_field(fields, 1) or "").upper() == "NA":
            return _field(fields, 6)
        return _field(fields, 1)
    return None


__all__ = ["extract_counterparty"]
