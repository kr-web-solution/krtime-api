"""Presence state-machine unit tests (Phase 3 gate)."""

from __future__ import annotations

import pytest

from app.modules.presence.state_machine import (
    apply_event,
    close_session,
    promote_possible_exit,
)


def test_inside_exit_possible_exit() -> None:
    tr = apply_event("INSIDE", "EXIT")
    assert tr.new_state == "POSSIBLE_EXIT"
    assert tr.changed


def test_possible_exit_enter_returned() -> None:
    tr = apply_event("POSSIBLE_EXIT", "ENTER")
    assert tr.new_state == "RETURNED"
    assert tr.changed


def test_returned_dwell_inside() -> None:
    tr = apply_event("RETURNED", "DWELL")
    assert tr.new_state == "INSIDE"


def test_promote_to_outside_suspected() -> None:
    tr = promote_possible_exit("POSSIBLE_EXIT")
    assert tr.new_state == "OUTSIDE_SUSPECTED"
    assert promote_possible_exit("INSIDE").changed is False


def test_outside_suspected_enter_returned() -> None:
    tr = apply_event("OUTSIDE_SUSPECTED", "ENTER")
    assert tr.new_state == "RETURNED"


def test_location_unavailable_then_signal_back() -> None:
    tr = apply_event("INSIDE", "LOCATION_UNAVAILABLE")
    assert tr.new_state == "LOCATION_UNAVAILABLE"
    tr2 = apply_event("LOCATION_UNAVAILABLE", "ENTER")
    assert tr2.new_state == "UNCERTAIN"
    tr3 = apply_event("UNCERTAIN", "ENTER")
    assert tr3.new_state == "INSIDE"
    tr4 = apply_event("UNCERTAIN", "EXIT")
    assert tr4.new_state == "POSSIBLE_EXIT"


def test_close_is_terminal() -> None:
    tr = close_session("INSIDE")
    assert tr.new_state == "SESSION_CLOSED"
    stuck = apply_event("SESSION_CLOSED", "EXIT")
    assert stuck.changed is False
    assert stuck.new_state == "SESSION_CLOSED"


def test_unknown_event_raises() -> None:
    with pytest.raises(ValueError):
        apply_event("INSIDE", "TELEPORT")


def test_still_inside_no_change() -> None:
    tr = apply_event("INSIDE", "DWELL")
    assert tr.new_state == "INSIDE"
    assert tr.changed is False
