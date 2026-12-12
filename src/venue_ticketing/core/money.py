"""Exact money handling.

Amounts are whole numbers of the smallest currency unit (``amount_minor``) plus a currency
code. No floating point is ever used. Every amount shown to a person carries the tenant's
currency, such as ``Rs. 90.00``.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .currency import currency_exponent

SYMBOL_BEFORE = "before"
SYMBOL_AFTER = "after"


@dataclass(frozen=True)
class CurrencyFormat:
    """How a tenant wants amounts displayed."""

    code: str
    symbol: str
    symbol_position: str = SYMBOL_BEFORE
    symbol_space: bool = True
    thousands_separator: str = ","
    decimal_separator: str = "."

    @property
    def exponent(self) -> int:
        """Number of decimal places for this currency.

        Returns:
            Number of decimal places.
        """
        return currency_exponent(self.code)


def format_amount(amount_minor: int, fmt: CurrencyFormat) -> str:
    """Return an amount ready to show, such as ``Rs. 6,560.00`` or ``-Rs. 90.00``.

    Args:
        amount_minor: Amount in minor units.
        fmt: The currency format to use.

    Returns:
        The display text.
    """
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise TypeError("amount_minor must be an int (whole minor units)")

    sign = "-" if amount_minor < 0 else ""
    whole, fraction = divmod(abs(amount_minor), 10**fmt.exponent)
    number = f"{whole:,}".replace(",", fmt.thousands_separator)
    if fmt.exponent:
        number += fmt.decimal_separator + str(fraction).zfill(fmt.exponent)

    gap = " " if fmt.symbol_space else ""
    if fmt.symbol_position == SYMBOL_AFTER:
        return f"{sign}{number}{gap}{fmt.symbol}"
    return f"{sign}{fmt.symbol}{gap}{number}"


def to_minor(amount: str | Decimal, code: str) -> int:
    """Convert a decimal amount such as ``"90.00"`` into whole minor units.

    Raises ``ValueError`` when the amount is not a number or has more decimal places than the
    currency allows, so a value is never silently rounded.

    Args:
        amount: The decimal amount, as text or a Decimal.
        code: The currency code, which sets the decimal places.

    Returns:
        The amount in minor units.
    """
    exponent = currency_exponent(code)
    try:
        value = Decimal(amount)
    except InvalidOperation:
        raise ValueError(f"Not a valid amount: {amount!r}") from None
    if not value.is_finite():
        raise ValueError(f"Not a valid amount: {amount!r}")
    scaled = value * (10**exponent)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{amount} has more than {exponent} decimal places for {code}")
    return int(scaled)


def money_representation(amount_minor: int, fmt: CurrencyFormat) -> dict[str, int | str]:
    """Return the amount the way the API sends it: exact value, currency and display text.

    Args:
        amount_minor: Amount in minor units.
        fmt: The currency format to use.

    Returns:
        A dict with the exact minor amount, the currency and the display text.
    """
    return {
        "amount_minor": amount_minor,
        "currency": fmt.code,
        "display": format_amount(amount_minor, fmt),
    }
