"""The price maths. Nothing is rounded until the agreed amount is complete."""

from collections.abc import Sequence
from decimal import MAX_PREC, Decimal, localcontext

from stickler.contracts import AgreedTerms
from stickler.invoices import InvoiceLine
from stickler.matching import same_item, same_unit
from stickler.money import round_cents


def converted_quantity(line: InvoiceLine, terms: AgreedTerms) -> Decimal | None:
    """The quantity in the clause's unit, or None if it can't be converted."""
    if terms.unit is not None and same_unit(line.unit, terms.unit):
        return line.quantity
    conversion = terms.conversion
    if conversion is None or not same_unit(line.unit, conversion.other_unit):
        return None
    with localcontext(prec=MAX_PREC):
        return line.quantity * conversion.factor


def volume_total(
    line: InvoiceLine, counted: Sequence[InvoiceLine], terms: AgreedTerms
) -> tuple[Decimal, bool]:
    """The item's total quantity, and whether any line had to be left out."""
    quantities = [
        converted_quantity(other, terms) for other in counted if same_item(line, other)
    ]
    with localcontext(prec=MAX_PREC):
        total = sum((q for q in quantities if q is not None), Decimal(0))
    return total, None in quantities


def agreed_amount(
    line: InvoiceLine, counted: Sequence[InvoiceLine], terms: AgreedTerms
) -> Decimal | None:
    """None means a unit that can't be converted leaves the price open."""
    quantity = converted_quantity(line, terms)
    price = terms.unit_price
    if quantity is None or price is None:
        return None
    if terms.volume_threshold is not None and terms.volume_price is not None:
        total, left_out = volume_total(line, counted, terms)
        if total >= terms.volume_threshold:
            price = terms.volume_price
        elif left_out:
            return None
    # The default 28 digits can't hold quantity x conversion x price.
    with localcontext(prec=MAX_PREC):
        return round_cents(quantity * price)
