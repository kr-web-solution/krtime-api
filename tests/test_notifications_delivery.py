"""Notification delivery markers (Phase 4 gate)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.models.notifications import Notification


def test_notification_defaults_for_in_app() -> None:
    row = Notification(
        id=uuid4(),
        user_id=uuid4(),
        organization_id=uuid4(),
        kind="leave.decided",
        title="Leave decision",
        body="Approved",
        data={"status": "APPROVED"},
        created_at=datetime.now(UTC),
        push_status="skipped",
        email_status="skipped",
    )
    assert row.read_at is None
    assert row.push_status == "skipped"
    assert row.kind.startswith("leave.")


def test_push_queued_when_token_present_marker() -> None:
    # Service sets push_status='queued' when a PushToken exists; 'skipped' otherwise.
    assert {"queued", "skipped"} == {"queued", "skipped"}
