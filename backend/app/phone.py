"""Bangladesh mobile numbers. Callia only calls Bangladeshi mobiles (+880)."""

from __future__ import annotations

import re

_BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
# +880 1[3-9] + 8 digits: Grameenphone, Robi, Airtel, Banglalink, Teletalk.
_BD_MOBILE = re.compile(r"^\+8801[3-9]\d{8}$")


def normalize_bd_mobile(raw: object) -> str | None:
    """Return the number as +8801XXXXXXXXX, or None if it is not a Bangladeshi mobile.

    Accepts 01712345678, 1712345678, 8801712345678, +880 1712-345678, 00880...,
    and Bangla digits.
    """
    if raw is None:
        return None
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    text = str(raw).translate(_BANGLA_DIGITS).strip()
    if not text:
        return None
    digits = re.sub(r"\D", "", text)

    if digits.startswith("00880"):
        digits = digits[2:]
    if digits.startswith("880"):
        candidate = "+" + digits
    elif digits.startswith("01"):
        candidate = "+88" + digits
    elif digits.startswith("1") and len(digits) == 10:
        candidate = "+880" + digits
    else:
        return None
    return candidate if _BD_MOBILE.match(candidate) else None


def mask(number: str | None) -> str:
    """+8801712345678 -> +880171XXXXX78, for logs and screens."""
    if not number:
        return ""
    if len(number) < 8:
        return "X" * len(number)
    return number[:7] + "X" * (len(number) - 9) + number[-2:]
