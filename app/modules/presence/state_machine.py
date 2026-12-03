"""Pure presence state machine (Part 8.7) — unit-testable without DB."""

from __future__ import annotations

from dataclasses import dataclass

TERMINAL = frozenset({"SESSION_CLOSED"})

EVENT_TYPES = frozenset({"ENTER", "EXIT", "DWELL", "LOCATION_UNAVAILABLE"})

STATES = frozenset(
    {
        "INSIDE",
        "POSSIBLE_EXIT",
        "RETURNED",
        "OUTSIDE_SUSPECTED",
        "LOCATION_UNAVAILABLE",
        "UNCERTAIN",
        "SESSION_CLOSED",
    }
)


@dataclass(frozen=True)
class Transition:
    new_state: str
    changed: bool
    reason: str


def apply_event(current: str, event_type: str) -> Transition:
    """Apply a geofence/client event to the current presence state."""
    if current in TERMINAL:
        return Transition(current, False, "terminal")
    if event_type not in EVENT_TYPES:
        raise ValueError(f"Unknown event_type: {event_type}")

    if event_type == "LOCATION_UNAVAILABLE":
        if current == "LOCATION_UNAVAILABLE":
            return Transition(current, False, "already_unavailable")
        return Transition("LOCATION_UNAVAILABLE", True, "gps_or_permission_off")

    # Signal restored from LOCATION_UNAVAILABLE
    if current == "LOCATION_UNAVAILABLE":
        if event_type == "ENTER":
            return Transition("UNCERTAIN", True, "signal_back_enter")
        if event_type == "EXIT":
            return Transition("UNCERTAIN", True, "signal_back_exit")
        return Transition("UNCERTAIN", True, "signal_back")

    if current == "UNCERTAIN":
        if event_type == "ENTER" or event_type == "DWELL":
            return Transition("INSIDE", True, "uncertain_resolved_inside")
        if event_type == "EXIT":
            return Transition("POSSIBLE_EXIT", True, "uncertain_resolved_exit")
        return Transition(current, False, "no_op")

    if current == "INSIDE":
        if event_type == "EXIT":
            return Transition("POSSIBLE_EXIT", True, "exit_detected")
        if event_type in {"ENTER", "DWELL"}:
            return Transition("INSIDE", False, "still_inside")
        return Transition(current, False, "no_op")

    if current == "POSSIBLE_EXIT":
        if event_type == "ENTER":
            return Transition("RETURNED", True, "re_entered")
        if event_type == "DWELL":
            return Transition("INSIDE", True, "dwell_after_possible_exit")
        if event_type == "EXIT":
            return Transition("POSSIBLE_EXIT", False, "still_outside")
        return Transition(current, False, "no_op")

    if current == "RETURNED":
        # Any dwell/event settles back to INSIDE
        if event_type in {"DWELL", "ENTER"}:
            return Transition("INSIDE", True, "settled_inside")
        if event_type == "EXIT":
            return Transition("POSSIBLE_EXIT", True, "exit_again")
        return Transition(current, False, "no_op")

    if current == "OUTSIDE_SUSPECTED":
        if event_type == "ENTER":
            return Transition("RETURNED", True, "returned_from_suspected")
        if event_type == "DWELL":
            return Transition("INSIDE", True, "dwell_from_suspected")
        if event_type == "EXIT":
            return Transition("OUTSIDE_SUSPECTED", False, "still_suspected")
        return Transition(current, False, "no_op")

    return Transition(current, False, "no_op")


def promote_possible_exit(current: str) -> Transition:
    """Scheduler promotion: POSSIBLE_EXIT → OUTSIDE_SUSPECTED."""
    if current == "POSSIBLE_EXIT":
        return Transition("OUTSIDE_SUSPECTED", True, "exit_minutes_elapsed")
    return Transition(current, False, "not_promotable")


def close_session(current: str) -> Transition:
    if current == "SESSION_CLOSED":
        return Transition(current, False, "already_closed")
    return Transition("SESSION_CLOSED", True, "session_ended")
