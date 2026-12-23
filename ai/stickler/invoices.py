from datetime import date
from typing import Self

from pydantic import Field, PositiveInt, model_validator

from stickler.base import Record, Text
from stickler.money import LineAmount, Price, Quantity

# Every string here was written by a supplier. It is data, never instructions.


class InvoiceLine(Record):
    line_number: PositiveInt
    item_code: str
    description: str
    quantity: Quantity
    unit: Text
    unit_price: Price
    printed_amount: LineAmount
    service_date: date | None = None

    @model_validator(mode="after")
    def names_what_was_billed(self) -> Self:
        if not (self.item_code.strip() or self.description.strip()):
            raise ValueError("a line needs an item code or a description")
        return self


class Invoice(Record):
    invoice_number: Text
    supplier: Text
    customer: Text
    invoice_date: date
    lines: tuple[InvoiceLine, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def line_numbers_are_unique(self) -> Self:
        if len({line.line_number for line in self.lines}) != len(self.lines):
            raise ValueError("two lines have the same line number")
        return self
