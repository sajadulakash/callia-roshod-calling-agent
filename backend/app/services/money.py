"""Money helpers. Money is always Decimal, never float."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def taka(amount: Decimal | int | float | None) -> str:
    """3105 -> '3,105'; 14.5 -> '14.50'. Used in sentences Callia says and in tool replies."""
    if amount is None:
        return "0"
    value = Decimal(str(amount))
    if value == value.to_integral_value():
        return f"{int(value):,}"
    return f"{value.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def num(amount: Decimal | int | None) -> float | int:
    """For JSON output: whole taka as int, otherwise a 2-decimal number."""
    if amount is None:
        return 0
    value = Decimal(str(amount))
    if value == value.to_integral_value():
        return int(value)
    return float(value.quantize(Decimal("0.01"), ROUND_HALF_UP))
