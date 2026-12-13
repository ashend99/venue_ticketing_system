"""Currency facts: how many decimal places each supported currency has.

Money is stored as a whole number of the currency's smallest unit (for example cents), so
the number of decimal places decides how an amount is read and shown.
"""

# ISO 4217 code -> number of decimal places. Extend this table when a tenant needs another currency.
CURRENCY_EXPONENTS: dict[str, int] = {
    "LKR": 2,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "INR": 2,
    "AUD": 2,
    "CAD": 2,
    "SGD": 2,
    "AED": 2,
    "MYR": 2,
    "JPY": 0,
    "KRW": 0,
    "KWD": 3,
    "BHD": 3,
}


# The usual symbol for each supported currency, offered when a tenant picks the currency.
CURRENCY_SYMBOLS: dict[str, str] = {
    "LKR": "Rs.",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "INR": "₹",
    "AUD": "A$",
    "CAD": "C$",
    "SGD": "S$",
    "AED": "AED",
    "MYR": "RM",
    "JPY": "¥",
    "KRW": "₩",
    "KWD": "KD",
    "BHD": "BD",
}


def currency_options() -> list[dict[str, str]]:
    """The supported currencies, for a drop-down: code and the usual symbol.

    Returns:
        One entry per currency, sorted by code.
    """
    return [{"code": c, "symbol": CURRENCY_SYMBOLS.get(c, c)} for c in sorted(CURRENCY_EXPONENTS)]


class UnknownCurrencyError(ValueError):
    """Raised when a currency code is not in the supported table."""


def currency_exponent(code: str) -> int:
    """Return the number of decimal places for a currency code.

    Args:
        code: ISO currency code, for example "LKR".

    Returns:
        Number of decimal places.
    """
    try:
        return CURRENCY_EXPONENTS[code]
    except KeyError:
        raise UnknownCurrencyError(f"Unsupported currency code: {code!r}") from None


def is_supported_currency(code: str) -> bool:
    """Return True when the currency code is supported.

    Args:
        code: ISO currency code to test.

    Returns:
        True when supported.
    """
    return code in CURRENCY_EXPONENTS
