from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from stickler.money import LineAmount, Price, Quantity, round_cents


@pytest.mark.parametrize("kind", [Price, LineAmount, Quantity])
@pytest.mark.parametrize("number", [32.0, 32, True])
def test_refuses_numbers_that_are_not_text(kind: Any, number: object) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(kind).validate_python(number)


@pytest.mark.parametrize("json", ["32.00", "32"])
def test_refuses_plain_json_numbers(json: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Price).validate_json(json)


def test_reads_a_price_from_a_json_string() -> None:
    assert TypeAdapter(Price).validate_json('"32.00"') == Decimal("32.00")


@pytest.mark.parametrize("text", ["-0.01", "NaN", "Infinity", "1.00001"])
def test_refuses_prices_outside_the_rules(text: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Price).validate_python(text)


def test_line_amount_has_at_most_two_decimal_places() -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(LineAmount).validate_python("1.005")


@pytest.mark.parametrize(
    ("exact", "rounded"),
    [("2.665", "2.67"), ("2.675", "2.68"), ("0.005", "0.01"), ("2.6649", "2.66")],
)
def test_rounds_half_a_cent_up(exact: str, rounded: str) -> None:
    assert round_cents(Decimal(exact)) == Decimal(rounded)
