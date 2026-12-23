from typing import Any

import pytest
from pydantic import ValidationError

from stickler.invoices import Invoice, InvoiceLine

LINE: dict[str, Any] = {
    "line_number": 1,
    "item_code": "PAL",
    "description": "Pallet delivery",
    "quantity": "4",
    "unit": "pallet",
    "unit_price": "32.00",
    "printed_amount": "128.00",
}
INVOICE: dict[str, Any] = {
    "invoice_number": "SH-1",
    "supplier": "Skelderwick Haulage",
    "customer": "Ostermere Kitchens",
    "invoice_date": "2026-03-10",
}


def test_refuses_a_zero_quantity() -> None:
    with pytest.raises(ValidationError):
        InvoiceLine(**{**LINE, "quantity": "0"})


def test_refuses_an_invoice_without_lines() -> None:
    with pytest.raises(ValidationError):
        Invoice(**INVOICE, lines=())


def test_refuses_a_repeated_line_number() -> None:
    line = InvoiceLine(**LINE)

    with pytest.raises(ValidationError):
        Invoice(**INVOICE, lines=(line, line))


@pytest.mark.parametrize("blank", ["", "   "])
def test_refuses_a_line_without_a_code_or_description(blank: str) -> None:
    with pytest.raises(ValidationError):
        InvoiceLine(**{**LINE, "item_code": blank, "description": blank})


@pytest.mark.parametrize("field", ["item_code", "description"])
def test_a_line_needs_only_a_code_or_a_description(field: str) -> None:
    InvoiceLine(**{**LINE, field: ""})
