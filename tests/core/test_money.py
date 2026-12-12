"""Unit tests for exact money handling and display."""

from decimal import Decimal

import pytest

from venue_ticketing.core.currency import (
    UnknownCurrencyError,
    currency_exponent,
    is_supported_currency,
)
from venue_ticketing.core.money import (
    CurrencyFormat,
    format_amount,
    money_representation,
    to_minor,
)

LKR = CurrencyFormat(code="LKR", symbol="Rs.")


@pytest.mark.parametrize(
    ("minor", "expected"),
    [
        (9000, "Rs. 90.00"),
        (0, "Rs. 0.00"),
        (5, "Rs. 0.05"),
        (656000, "Rs. 6,560.00"),
        (3826000, "Rs. 38,260.00"),
        (123456789, "Rs. 1,234,567.89"),
        (-9000, "-Rs. 90.00"),
    ],
)
def test_format_amount_always_carries_the_currency(minor: int, expected: str) -> None:
    assert format_amount(minor, LKR) == expected


def test_format_amount_with_symbol_after_and_other_separators() -> None:
    fmt = CurrencyFormat(
        code="EUR",
        symbol="€",
        symbol_position="after",
        thousands_separator=".",
        decimal_separator=",",
    )
    assert format_amount(123456, fmt) == "1.234,56 €"


def test_format_amount_without_space() -> None:
    assert (
        format_amount(9000, CurrencyFormat(code="USD", symbol="$", symbol_space=False)) == "$90.00"
    )


def test_format_amount_respects_zero_and_three_decimal_currencies() -> None:
    assert format_amount(1500, CurrencyFormat(code="JPY", symbol="¥")) == "¥ 1,500"
    assert format_amount(1500, CurrencyFormat(code="KWD", symbol="KD")) == "KD 1.500"


@pytest.mark.parametrize("bad", [90.0, "90", None, True])
def test_format_amount_rejects_anything_but_whole_integers(bad: object) -> None:
    with pytest.raises(TypeError):
        format_amount(bad, LKR)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("amount", "code", "expected"),
    [
        ("90.00", "LKR", 9000),
        ("90", "LKR", 9000),
        (Decimal("0.05"), "USD", 5),
        ("1500", "JPY", 1500),
        ("1.500", "KWD", 1500),
        ("-12.50", "LKR", -1250),
    ],
)
def test_to_minor_is_exact(amount: str | Decimal, code: str, expected: int) -> None:
    assert to_minor(amount, code) == expected


@pytest.mark.parametrize("bad", ["abc", "", "NaN", "Infinity", "1.005"])
def test_to_minor_rejects_bad_or_too_precise_amounts(bad: str) -> None:
    with pytest.raises(ValueError, match=r"amount|decimal"):
        to_minor(bad, "LKR")


def test_to_minor_never_rounds_silently() -> None:
    with pytest.raises(ValueError, match="decimal places"):
        to_minor("1500.5", "JPY")


def test_unknown_currency_is_rejected() -> None:
    assert is_supported_currency("LKR")
    assert not is_supported_currency("XXX")
    with pytest.raises(UnknownCurrencyError):
        currency_exponent("XXX")
    with pytest.raises(UnknownCurrencyError):
        to_minor("1.00", "XXX")


def test_money_representation_has_exact_value_currency_and_display() -> None:
    assert money_representation(9000, LKR) == {
        "amount_minor": 9000,
        "currency": "LKR",
        "display": "Rs. 90.00",
    }
