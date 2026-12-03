"""Leave balance derived from ledger entries (pure helpers)."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

REASON_OPENING = "OPENING"
REASON_ACCRUAL = "ACCRUAL"
REASON_USAGE = "USAGE"
REASON_ADJUSTMENT = "ADJUSTMENT"
REASON_CARRY_FORWARD = "CARRY_FORWARD"
REASON_LAPSE = "LAPSE"
REASON_REVERSAL = "REVERSAL"


def derive_balance(deltas: Iterable[Decimal]) -> Decimal:
    total = Decimal("0.00")
    for d in deltas:
        total += Decimal(d)
    return total.quantize(Decimal("0.01"))


def split_balance(entries: Iterable[tuple[str, Decimal]]) -> dict[str, Decimal]:
    """entries: (reason, delta). USAGE should be negative; closing = sum all."""
    opening = accrued = used = adjusted = Decimal("0.00")
    for reason, delta in entries:
        d = Decimal(delta)
        if reason == REASON_OPENING or reason == REASON_CARRY_FORWARD:
            opening += d
        elif reason == REASON_ACCRUAL:
            accrued += d
        elif reason in {REASON_USAGE, REASON_REVERSAL}:
            # usage negative; reversal positive
            if d < 0:
                used += -d
            else:
                used -= d
        elif reason in {REASON_ADJUSTMENT, REASON_LAPSE}:
            adjusted += d
        else:
            adjusted += d
    closing = derive_balance(d for _, d in entries)
    return {
        "opening": opening.quantize(Decimal("0.01")),
        "accrued": accrued.quantize(Decimal("0.01")),
        "used": used.quantize(Decimal("0.01")),
        "adjusted": adjusted.quantize(Decimal("0.01")),
        "closing": closing,
    }
