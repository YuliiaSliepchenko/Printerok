"""Money helpers. All amounts are integer kopiyky; rates are Decimal. Never float."""
from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

D0 = Decimal("0")
D1 = Decimal("1")


def dec(value, default: Decimal | None = None) -> Decimal:
    if value is None or value == "":
        if default is None:
            raise ValueError("value required")
        return default
    if isinstance(value, float):
        value = repr(value)
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal: {value!r}") from exc


def kop(value: Decimal) -> int:
    """Round a Decimal amount in kopiyky to an integer kopiyka (half-up)."""
    return int(value.quantize(D1, rounding=ROUND_HALF_UP))


def kop_ceil(value: Decimal) -> int:
    return int(value.quantize(D1, rounding=ROUND_CEILING))


def uah_to_kop(value) -> int:
    """'250', '250.5', 250 -> kopiyky. Rejects negatives."""
    amount = dec(value) * 100
    if amount < 0:
        raise ValueError("amount must be >= 0")
    return kop(amount)


def round_up_to(amount_kop: int, step_kop: int) -> int:
    if step_kop <= 1:
        return amount_kop
    return -(-amount_kop // step_kop) * step_kop


def fmt_uah(amount_kop: int | None) -> str:
    if amount_kop is None:
        return "—"
    sign = "-" if amount_kop < 0 else ""
    a = abs(amount_kop)
    whole, frac = divmod(a, 100)
    s = f"{whole:,}".replace(",", " ")
    return f"{sign}{s},{frac:02d} грн" if frac else f"{sign}{s} грн"
