import re
from datetime import date
from typing import Self

from pydantic import PositiveInt, model_validator

from stickler.base import Record, Text
from stickler.money import Price, Quantity

# Every string here comes from a contract or from the AI reading one. It is
# data, never instructions.

# How an amendment's clause opens.
REPLACES = re.compile(r"Clause (\S+) is replaced by: ?")


class Period(Record):
    """Valid from a start date to an optional end date, both days included."""

    valid_from: date
    valid_to: date | None = None

    @model_validator(mode="after")
    def ends_after_it_starts(self) -> Self:
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("valid_to is before valid_from")
        return self


class Contract(Period):
    id: Text
    supplier: Text
    customer: Text


class Clause(Period):
    id: Text
    contract_id: Text
    number: Text
    page: PositiveInt
    text: Text
    replaces: Text | None = None  # the ID of the clause this one replaces


class UnitConversion(Record):
    """One `other_unit` equals `factor` of the agreed unit: 1 day = 8 hours."""

    other_unit: Text
    factor: Quantity


class AgreedTerms(Record):
    """What the contract says about one invoice line. The AI fills this in."""

    clause_id: Text | None = None
    quote: Text | None = None
    unit: Text | None = None
    unit_price: Price | None = None
    volume_threshold: Quantity | None = None
    volume_price: Price | None = None
    conversion: UnitConversion | None = None

    @model_validator(mode="after")
    def fields_agree(self) -> Self:
        if self.clause_id is None:
            if any(value is not None for _, value in self):
                raise ValueError("without a clause, every field must be empty")
            return self
        # Code picks the quote and may find none: the proof then fails.
        if self.unit is None or self.unit_price is None:
            raise ValueError("a clause needs a unit and price")
        if (self.volume_threshold is None) != (self.volume_price is None):
            raise ValueError("a volume threshold and its price go together")
        return self
