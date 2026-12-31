"""Phone normalization — mobile number is the primary user identity."""

from __future__ import annotations

import re

GENDERS = frozenset({"male", "female", "other", "prefer_not"})


def normalize_phone(raw: str | None) -> str | None:
    """Normalize to a stable lookup key (digits, optional leading +)."""
    if raw is None:
        return None
    s = re.sub(r"[\s\-().]", "", str(raw).strip())
    if not s:
        return None
    if s.startswith("+"):
        digits = re.sub(r"\D", "", s[1:])
        return f"+{digits}" if digits else None
    digits = re.sub(r"\D", "", s)
    if not digits:
        return None
    # India 10-digit mobiles → +91
    if len(digits) == 10 and digits[0] in "6789":
        return f"+91{digits}"
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    return f"+{digits}" if len(digits) >= 10 else digits


def looks_like_phone(raw: str) -> bool:
    s = str(raw).strip()
    if "@" in s:
        return False
    return bool(re.search(r"\d{8,}", s))


def phone_as_email(phone: str) -> str:
    """Synthetic email when the user only registers with a phone number."""
    key = re.sub(r"\D", "", phone)
    return f"{key}@phone.krtime.local"


def validate_gender(raw: str | None) -> str | None:
    if raw is None or not str(raw).strip():
        return None
    g = str(raw).strip().lower()
    return g if g in GENDERS else None
