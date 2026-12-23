from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import BeforeValidator, Field

CENT = Decimal("0.01")


def _text_or_decimal(value: object) -> object:
    # A plain number may already have lost precision, so only "32.00" is taken.
    if not isinstance(value, str | Decimal):
        # Pydantic reports a ValueError as a validation error, not a TypeError.
        raise ValueError('write the number as a string, such as "32.00"')  # noqa: TRY004
    return value


_exact = BeforeValidator(_text_or_decimal)

# 12 digits keeps quantity x price exact within Decimal's default 28.
Price = Annotated[Decimal, _exact, Field(ge=0, max_digits=12, decimal_places=4)]
LineAmount = Annotated[Decimal, _exact, Field(ge=0, max_digits=12, decimal_places=2)]
Quantity = Annotated[Decimal, _exact, Field(gt=0, max_digits=12)]


def round_cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)
