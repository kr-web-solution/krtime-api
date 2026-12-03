"""Indian numbering system: amount in words (Rupees / Paise)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

_ONES = [
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
]
_TENS = [
    "",
    "",
    "Twenty",
    "Thirty",
    "Forty",
    "Fifty",
    "Sixty",
    "Seventy",
    "Eighty",
    "Ninety",
]


def _two_digits(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return f"{_TENS[n // 10]}{_ONES[n % 10] and ' ' + _ONES[n % 10] or ''}".strip()


def _three_digits(n: int) -> str:
    if n < 100:
        return _two_digits(n)
    hundred = _ONES[n // 100]
    rest = n % 100
    if rest:
        return f"{hundred} Hundred {_two_digits(rest)}"
    return f"{hundred} Hundred"


def _integer_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts: list[str] = []
    crore = n // 10_000_000
    n %= 10_000_000
    lakh = n // 100_000
    n %= 100_000
    thousand = n // 1000
    n %= 1000
    if crore:
        parts.append(f"{_integer_words(crore)} Crore")
    if lakh:
        parts.append(f"{_two_digits(lakh)} Lakh" if lakh < 100 else f"{_three_digits(lakh)} Lakh")
    if thousand:
        parts.append(
            f"{_two_digits(thousand)} Thousand"
            if thousand < 100
            else f"{_three_digits(thousand)} Thousand"
        )
    if n:
        parts.append(_three_digits(n))
    return " ".join(parts)


def amount_in_words_inr(amount: Decimal | int | str) -> str:
    """Return e.g. 'Rupees Forty Two Thousand Only' / with paise when needed."""
    value = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value < 0:
        raise ValueError("amount must be non-negative")
    rupees = int(value)
    paise = int((value - rupees) * 100)
    words = f"Rupees {_integer_words(rupees)}"
    if paise:
        words += f" and {_two_digits(paise)} Paise"
    return f"{words} Only"
