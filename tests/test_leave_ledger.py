"""Leave ledger consistency (Phase 4 gate)."""

from __future__ import annotations

from decimal import Decimal

from app.modules.leave.ledger import (
    REASON_ACCRUAL,
    REASON_ADJUSTMENT,
    REASON_OPENING,
    REASON_REVERSAL,
    REASON_USAGE,
    derive_balance,
    split_balance,
)
from app.modules.leave.service import count_leave_days
from datetime import date


def test_derive_balance_sums() -> None:
    assert derive_balance([Decimal("12"), Decimal("-2"), Decimal("1.5")]) == Decimal("11.50")


def test_split_and_closing_reconcile() -> None:
    entries = [
        (REASON_OPENING, Decimal("5")),
        (REASON_ACCRUAL, Decimal("1")),
        (REASON_USAGE, Decimal("-2")),
        (REASON_ADJUSTMENT, Decimal("0.5")),
        (REASON_REVERSAL, Decimal("1")),
    ]
    split = split_balance(entries)
    assert split["closing"] == derive_balance(d for _, d in entries)
    assert split["used"] == Decimal("1.00")  # 2 used - 1 reversal
    assert split["opening"] == Decimal("5.00")
    assert split["accrued"] == Decimal("1.00")


def test_count_leave_days_skips_weekend() -> None:
    # Mon 2026-11-30 to Fri 2026-12-04 = 5 weekdays
    days = count_leave_days(date(2026, 11, 30), date(2026, 12, 4), half_day=False)
    assert days == Decimal("5.00")
    # include Sat-Sun
    days2 = count_leave_days(date(2026, 11, 28), date(2026, 11, 29), half_day=False)
    assert days2 == Decimal("0.00")
    assert count_leave_days(date(2026, 12, 1), date(2026, 12, 1), half_day=True) == Decimal(
        "0.50"
    )
