"""Attendance crypto: QR HMAC, BLE proof, ECDSA verify, Haversine, secret wrap."""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import secrets
from uuid import UUID

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings


def _aes_key() -> bytes:
    raw = get_settings().data_encryption_key
    try:
        key = base64.b64decode(raw)
    except Exception:  # noqa: BLE001
        key = hashlib.sha256(raw.encode()).digest()
    if len(key) != 32:
        key = hashlib.sha256(key).digest()
    return key


def encrypt_secret(plain: bytes) -> str:
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_aes_key()).encrypt(nonce, plain, None)
    return base64.urlsafe_b64encode(nonce + ct).decode()


def decrypt_secret(blob: str) -> bytes:
    raw = base64.urlsafe_b64decode(blob.encode())
    nonce, ct = raw[:12], raw[12:]
    return AESGCM(_aes_key()).decrypt(nonce, ct, None)


def new_kiosk_secret() -> bytes:
    return secrets.token_bytes(32)


def qr_window(now_seconds: int, window_seconds: int) -> int:
    return now_seconds // window_seconds


def qr_hmac_code(
    secret: bytes, kiosk_id: UUID, window: int, *, serial: int = 0
) -> bytes:
    # serial bumps after each successful scan so the next QR is immediately different
    msg = (
        b"QR1"
        + str(kiosk_id).encode()
        + str(window).encode()
        + b":"
        + str(serial).encode()
    )
    digest = hmac.new(secret, msg, hashlib.sha256).digest()
    return digest[:16]


def build_qr_payload(
    kiosk_id: UUID, window: int, code: bytes, *, serial: int = 0
) -> str:
    enc = base64.urlsafe_b64encode(code).decode().rstrip("=")
    return f"v2.{kiosk_id}.{window}.{serial}.{enc}"


def parse_qr_payload(payload: str) -> tuple[UUID, int, bytes, int]:
    """Returns (kiosk_id, window, code, serial)."""
    parts = payload.strip().split(".")
    if parts[0] == "v2" and len(parts) == 5:
        kiosk_id = UUID(parts[1])
        window = int(parts[2])
        serial = int(parts[3])
        pad = "=" * (-len(parts[4]) % 4)
        code = base64.urlsafe_b64decode(parts[4] + pad)
        return kiosk_id, window, code, serial
    if parts[0] == "v1" and len(parts) == 4:
        kiosk_id = UUID(parts[1])
        window = int(parts[2])
        pad = "=" * (-len(parts[3]) % 4)
        code = base64.urlsafe_b64decode(parts[3] + pad)
        return kiosk_id, window, code, 0
    raise ValueError("QR_INVALID")


def verify_qr_code(
    secret: bytes,
    kiosk_id: UUID,
    window: int,
    code: bytes,
    *,
    now_seconds: int,
    window_seconds: int,
    serial: int = 0,
) -> bool:
    current = qr_window(now_seconds, window_seconds)
    if window not in {current, current - 1, current + 1}:
        return False
    expected = qr_hmac_code(secret, kiosk_id, window, serial=serial)
    return hmac.compare_digest(expected, code)


def ble_proof(
    secret: bytes,
    *,
    challenge_id: UUID,
    server_nonce: str,
    device_id: UUID,
    kiosk_nonce: str,
) -> bytes:
    msg = (
        b"BLE1"
        + str(challenge_id).encode()
        + server_nonce.encode()
        + str(device_id).encode()
        + kiosk_nonce.encode()
    )
    return hmac.new(secret, msg, hashlib.sha256).digest()


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def build_canon(
    *,
    challenge_id: UUID,
    server_nonce: str,
    purpose: str,
    client_ts_ms: int,
    lat: float,
    lng: float,
    accuracy: float,
    kiosk_nonce: str,
    ble_proof_b64: str,
    rssi: int,
    app_version: str,
) -> bytes:
    return (
        f"ATT1\n{challenge_id}\n{server_nonce}\n{purpose}\n"
        f"{client_ts_ms}\n{lat},{lng},{accuracy}\n"
        f"{kiosk_nonce}\n{ble_proof_b64}\n{rssi}\n{app_version}"
    ).encode()


def verify_ecdsa_p256_signature(
    public_key_pem_or_b64: str, message: bytes, signature_b64: str
) -> bool:
    try:
        sig_raw = base64.b64decode(signature_b64)
        if "BEGIN" in public_key_pem_or_b64:
            pub = serialization.load_pem_public_key(public_key_pem_or_b64.encode())
        else:
            der = base64.b64decode(public_key_pem_or_b64)
            pub = serialization.load_der_public_key(der)
        if not isinstance(pub, ec.EllipticCurvePublicKey):
            return False
        # Accept raw r||s (64 bytes) or DER
        if len(sig_raw) == 64:
            r = int.from_bytes(sig_raw[:32], "big")
            s = int.from_bytes(sig_raw[32:], "big")
            sig_der = encode_dss_signature(r, s)
        else:
            sig_der = sig_raw
        pub.verify(sig_der, message, ec.ECDSA(hashes.SHA256()))
        return True
    except Exception:  # noqa: BLE001
        return False


ASSURANCE_RANK = {"REJECT": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}


def compute_assurance(
    *,
    signature_ok: bool,
    ble_ok: bool | None,
    gps_status: str,
    ble_required: bool,
    kiosk_ble_capable: bool,
) -> str:
    if not signature_ok:
        return "REJECT"
    if gps_status == "GPS_FAIL" and not ble_ok:
        return "REJECT"
    if ble_ok and gps_status == "GPS_PASS":
        return "HIGH"
    if ble_ok and gps_status == "GPS_WEAK":
        return "MEDIUM"
    if (not kiosk_ble_capable or not ble_required) and gps_status == "GPS_PASS":
        return "MEDIUM"
    if gps_status == "GPS_WEAK" and not ble_ok:
        return "LOW"
    if ble_required and kiosk_ble_capable and not ble_ok:
        return "REJECT"
    return "LOW"


def meets_min_assurance(got: str, minimum: str) -> bool:
    return ASSURANCE_RANK.get(got, 0) >= ASSURANCE_RANK.get(minimum, 0)
