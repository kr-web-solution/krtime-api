"""Office assignment-by-date resolution (Phase 4 gate)."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4


def _active_on(rows: list, on_date: date):
    active = [
        r
        for r in rows
        if r.effective_from <= on_date
        and (r.effective_to is None or r.effective_to >= on_date)
    ]
    primary = next((r for r in active if r.kind == "PRIMARY"), None)
    return primary or (active[0] if active else None)


def test_transfer_closes_old_opens_new_by_date() -> None:
    emp = uuid4()
    office_a = uuid4()
    office_b = uuid4()
    start = date(2026, 1, 1)
    transfer = date(2026, 6, 1)
    rows = [
        SimpleNamespace(
            employee_id=emp,
            office_id=office_a,
            kind="PRIMARY",
            effective_from=start,
            effective_to=transfer - timedelta(days=1),
        ),
        SimpleNamespace(
            employee_id=emp,
            office_id=office_b,
            kind="PRIMARY",
            effective_from=transfer,
            effective_to=None,
        ),
    ]
    assert _active_on(rows, date(2026, 5, 31)).office_id == office_a
    assert _active_on(rows, transfer).office_id == office_b
    assert _active_on(rows, date(2026, 12, 1)).office_id == office_b
    assert _active_on(rows, date(2025, 12, 1)) is None


def test_future_dated_transfer_keeps_old_until_effective() -> None:
    office_a = uuid4()
    office_b = uuid4()
    today = date(2026, 11, 28)
    future = date(2027, 1, 1)
    rows = [
        SimpleNamespace(
            office_id=office_a,
            kind="PRIMARY",
            effective_from=date(2026, 1, 1),
            effective_to=future - timedelta(days=1),
        ),
        SimpleNamespace(
            office_id=office_b,
            kind="PRIMARY",
            effective_from=future,
            effective_to=None,
        ),
    ]
    assert _active_on(rows, today).office_id == office_a
    assert _active_on(rows, future).office_id == office_b
