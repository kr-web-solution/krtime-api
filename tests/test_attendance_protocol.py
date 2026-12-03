"""Protocol-level unit tests for QR/BLE/GPS/assurance (Phase 2 gate)."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app.core.crypto_attendance import (
    ble_proof,
    build_canon,
    build_qr_payload,
    compute_assurance,
    haversine_m,
    meets_min_assurance,
    parse_qr_payload,
    qr_hmac_code,
    qr_window,
    verify_ecdsa_p256_signature,
    verify_qr_code,
)


def test_qr_roundtrip_and_window() -> None:
    secret = b"\x01" * 32
    kiosk_id = uuid4()
    now = int(datetime.now(UTC).timestamp())
    w = 15
    window = qr_window(now, w)
    code = qr_hmac_code(secret, kiosk_id, window, serial=3)
    payload = build_qr_payload(kiosk_id, window, code, serial=3)
    parsed_id, parsed_w, parsed_code, parsed_serial = parse_qr_payload(payload)
    assert parsed_id == kiosk_id
    assert parsed_w == window
    assert parsed_code == code
    assert parsed_serial == 3
    assert verify_qr_code(
        secret, kiosk_id, window, code, now_seconds=now, window_seconds=w, serial=3
    )


def test_qr_expired_window_rejected() -> None:
    secret = b"\x02" * 32
    kiosk_id = uuid4()
    now = 1_700_000_000
    w = 15
    old_window = qr_window(now, w) - 5
    code = qr_hmac_code(secret, kiosk_id, old_window)
    assert not verify_qr_code(
        secret, kiosk_id, old_window, code, now_seconds=now, window_seconds=w
    )


def test_qr_tampered_code_rejected() -> None:
    secret = b"\x03" * 32
    kiosk_id = uuid4()
    now = int(datetime.now(UTC).timestamp())
    w = 15
    window = qr_window(now, w)
    bad = b"\xff" * 16
    assert not verify_qr_code(secret, kiosk_id, window, bad, now_seconds=now, window_seconds=w)


def test_wrong_kiosk_secret_fails() -> None:
    kiosk_id = uuid4()
    now = int(datetime.now(UTC).timestamp())
    w = 15
    window = qr_window(now, w)
    code = qr_hmac_code(b"\x0a" * 32, kiosk_id, window)
    assert not verify_qr_code(
        b"\x0b" * 32, kiosk_id, window, code, now_seconds=now, window_seconds=w
    )


def test_ble_proof_constant_compare() -> None:
    secret = b"\x04" * 32
    challenge_id = uuid4()
    device_id = uuid4()
    proof = ble_proof(
        secret,
        challenge_id=challenge_id,
        server_nonce="abc",
        device_id=device_id,
        kiosk_nonce="xyz",
    )
    other = ble_proof(
        secret,
        challenge_id=challenge_id,
        server_nonce="abc",
        device_id=device_id,
        kiosk_nonce="wrong",
    )
    assert proof != other
    assert len(proof) == 32


def test_haversine_near_zero() -> None:
    d = haversine_m(13.0827, 80.2707, 13.0827, 80.2707)
    assert d < 1.0


def test_assurance_matrix() -> None:
    assert (
        compute_assurance(
            signature_ok=True,
            ble_ok=True,
            gps_status="GPS_PASS",
            ble_required=True,
            kiosk_ble_capable=True,
        )
        == "HIGH"
    )
    assert (
        compute_assurance(
            signature_ok=True,
            ble_ok=True,
            gps_status="GPS_WEAK",
            ble_required=True,
            kiosk_ble_capable=True,
        )
        == "MEDIUM"
    )
    assert (
        compute_assurance(
            signature_ok=True,
            ble_ok=None,
            gps_status="GPS_PASS",
            ble_required=False,
            kiosk_ble_capable=False,
        )
        == "MEDIUM"
    )
    assert (
        compute_assurance(
            signature_ok=True,
            ble_ok=None,
            gps_status="GPS_WEAK",
            ble_required=False,
            kiosk_ble_capable=False,
        )
        == "LOW"
    )
    assert (
        compute_assurance(
            signature_ok=True,
            ble_ok=None,
            gps_status="GPS_FAIL",
            ble_required=False,
            kiosk_ble_capable=False,
        )
        == "REJECT"
    )
    assert (
        compute_assurance(
            signature_ok=False,
            ble_ok=True,
            gps_status="GPS_PASS",
            ble_required=True,
            kiosk_ble_capable=True,
        )
        == "REJECT"
    )
    assert meets_min_assurance("HIGH", "MEDIUM")
    assert not meets_min_assurance("LOW", "MEDIUM")


def test_ecdsa_sign_verify_and_tamper() -> None:
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    challenge_id = uuid4()
    canon = build_canon(
        challenge_id=challenge_id,
        server_nonce="nonce1",
        purpose="CHECKIN",
        client_ts_ms=1_700_000_000_000,
        lat=13.08,
        lng=80.27,
        accuracy=12.0,
        kiosk_nonce="kn",
        ble_proof_b64="",
        rssi=-60,
        app_version="1.0.0",
    )
    der_sig = private_key.sign(canon, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    sig_b64 = base64.b64encode(raw).decode()
    assert verify_ecdsa_p256_signature(public_pem, canon, sig_b64)

    tampered = build_canon(
        challenge_id=challenge_id,
        server_nonce="nonce1",
        purpose="CHECKIN",
        client_ts_ms=1_700_000_000_000,
        lat=99.0,
        lng=80.27,
        accuracy=12.0,
        kiosk_nonce="kn",
        ble_proof_b64="",
        rssi=-60,
        app_version="1.0.0",
    )
    assert not verify_ecdsa_p256_signature(public_pem, tampered, sig_b64)


def test_mock_location_forces_reject_without_ble() -> None:
    level = compute_assurance(
        signature_ok=True,
        ble_ok=False,
        gps_status="GPS_FAIL",
        ble_required=False,
        kiosk_ble_capable=True,
    )
    assert level == "REJECT"
