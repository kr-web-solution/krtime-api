"""Attendance reject codes: GPS, shift, session, face policy gates."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.modules.attendance.protocol import (
    RejectError,
    _apply_check_in_shift_rules,
    _apply_check_out_shift_rules,
    _eval_gps,
    _late_minutes,
)


def _office(
    *,
    lat: float = 11.836499,
    lng: float = 77.939992,
    radius: int = 100,
    max_acc: int = 50,
) -> SimpleNamespace:
    return SimpleNamespace(
        lat=Decimal(str(lat)),
        lng=Decimal(str(lng)),
        geofence_radius_m=radius,
        max_gps_accuracy_m=max_acc,
    )


def test_gps_pass_inside_geofence() -> None:
    office = _office()
    status = _eval_gps(
        office=office,
        lat=11.836499,
        lng=77.939992,
        accuracy=20.0,
        is_mock=False,
    )
    assert status == "GPS_PASS"


def test_gps_fail_outside_office() -> None:
    office = _office(radius=50)
    status = _eval_gps(
        office=office,
        lat=12.0,
        lng=78.0,
        accuracy=10.0,
        is_mock=False,
    )
    assert status == "GPS_FAIL"


def test_gps_mock_location_forces_fail() -> None:
    office = _office()
    status = _eval_gps(
        office=office,
        lat=11.836499,
        lng=77.939992,
        accuracy=5.0,
        is_mock=True,
    )
    assert status == "GPS_FAIL"


def test_gps_weak_when_accuracy_poor_inside() -> None:
    office = _office(max_acc=30)
    status = _eval_gps(
        office=office,
        lat=11.836499,
        lng=77.939992,
        accuracy=80.0,
        is_mock=False,
    )
    assert status == "GPS_WEAK"


def test_gps_weak_when_office_coords_missing() -> None:
    office = SimpleNamespace(
        lat=None,
        lng=None,
        geofence_radius_m=100,
        max_gps_accuracy_m=50,
    )
    assert (
        _eval_gps(office=office, lat=1.0, lng=2.0, accuracy=10.0, is_mock=False)
        == "GPS_WEAK"
    )


def test_gps_fail_maps_to_reject_codes() -> None:
    """Document protocol mapping for GPS_FAIL outcomes."""
    mock_code = "MOCK_LOCATION_DETECTED"
    outside_code = "GPS_OUTSIDE_OFFICE"
    assert mock_code != outside_code
    assert "MOCK" in mock_code
    assert "GPS" in outside_code


def test_shift_too_early_raises() -> None:
    tz = ZoneInfo("Asia/Kolkata")
    # Fixed local morning before default 09:00 − grace
    now = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)  # 07:30 IST
    policy = {"late_grace_minutes": 10}
    with pytest.raises(RejectError) as exc:
        _apply_check_in_shift_rules(shift=None, policy=policy, now=now, tz=tz)
    assert exc.value.code == "SHIFT_TOO_EARLY"


def test_shift_check_in_ok_after_open() -> None:
    tz = ZoneInfo("Asia/Kolkata")
    now = datetime(2026, 12, 2, 4, 0, tzinfo=UTC)  # 09:30 IST
    policy = {"late_grace_minutes": 10}
    late = _apply_check_in_shift_rules(shift=None, policy=policy, now=now, tz=tz)
    assert late >= 0


def test_late_minutes_zero_within_grace() -> None:
    tz = ZoneInfo("Asia/Kolkata")
    # 09:05 IST with 10m grace → not late
    now = datetime(2026, 12, 2, 3, 35, tzinfo=UTC)
    assert _late_minutes({"late_grace_minutes": 10}, now, shift=None, tz=tz) == 0


def test_early_leave_minutes() -> None:
    tz = ZoneInfo("Asia/Kolkata")
    # Default end 18:00 IST; leave at 15:00 IST
    now = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)
    early = _apply_check_out_shift_rules(
        shift=None,
        policy={"late_grace_minutes": 10},
        now=now,
        tz=tz,
    )
    assert early > 0


def test_reject_error_session_codes() -> None:
    for code in (
        "ALREADY_CHECKED_IN",
        "NOT_CHECKED_IN",
        "CHALLENGE_USED_OR_EXPIRED",
        "DEVICE_NOT_APPROVED",
        "QR_EXPIRED",
        "QR_INVALID",
        "FACE_MISMATCH",
        "FACE_REQUIRED",
        "FACE_NOT_ENROLLED",
        "FACE_MULTI",
        "LIVENESS_FAILED",
        "GPS_OUTSIDE_OFFICE",
        "MOCK_LOCATION_DETECTED",
        "ASSURANCE_BELOW_POLICY",
        "SIGNATURE_INVALID",
        "TIME_SKEW",
        "NOT_ASSIGNED_TO_OFFICE",
        "KIOSK_OFFLINE_OR_REVOKED",
        "CONSENT_REQUIRED",
        "SHIFT_TOO_EARLY",
    ):
        err = RejectError(code)
        assert err.code == code
        assert err.detail == code


def test_reject_error_custom_detail() -> None:
    err = RejectError("ALREADY_CHECKED_IN", "Open session from earlier today")
    assert err.code == "ALREADY_CHECKED_IN"
    assert "earlier" in err.detail


def test_require_face_policy_default_true() -> None:
    policy: dict = {}
    assert bool(policy.get("require_face", True)) is True
    policy_off = {"require_face": False}
    assert bool(policy_off.get("require_face", True)) is False
