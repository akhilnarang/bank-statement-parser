"""AU-specific counterparty extraction from statement narrations.

AU Small Finance Bank layouts:

- `IMPS-<rrn> -<NAME> -<IFSC> -<account> -<remark>`
- `NEFT DR-<utr> -<NAME> -<IFSC> -<remark>` (also `NEFT CR-` and `RTGS`)

The fields are joined by " -". The counterparty is the second field.

Returns None when the narration does not match a known layout.
"""

_TRANSFER_HEADS = ("IMPS-", "NEFT", "RTGS")


def extract_counterparty(
    narration: str,
    channel: str | None = None,
    direction: str | None = None,
) -> str | None:
    """Derive the counterparty from an AU statement narration.

    Args:
        narration: Narration text of one statement row.
        channel: Detected channel. Not used.
        direction: Debit or credit. Not used.

    Returns:
        The counterparty name, or None for an unknown layout.
    """
    del channel, direction
    if not narration.lstrip().upper().startswith(_TRANSFER_HEADS):
        return None
    fields = [field.strip() for field in narration.split(" -")]
    if len(fields) < 3 or not fields[1]:
        return None
    return fields[1]


__all__ = ["extract_counterparty"]
