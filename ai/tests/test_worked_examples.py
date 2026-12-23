from datetime import date
from typing import Any

from skelderwick import (
    NONE,
    T31,
    T41,
    TA1,
    check,
    clause,
    line,
    matches,
    over,
    review,
)

from stickler.invoices import InvoiceLine


def waiting(**fields: Any) -> InvoiceLine:
    return line(
        item_code="WAIT",
        description="Waiting time",
        quantity="1",
        unit="day",
        unit_price="360.00",
        printed_amount="360.00",
        **fields,
    )


# Worked examples from docs/rules.md


def test_wrong_rate() -> None:
    billed = line(unit_price="35.00", printed_amount="140.00")

    assert check([billed], {1: T31}) == [over("3.1", "12.00")]


def test_missed_volume_price() -> None:
    billed = line(quantity="12", printed_amount="384.00")

    assert check([billed], {1: T31}) == [over("3.1", "30.00")]


def test_expired_price() -> None:
    billed = line(service_date=date(2026, 8, 15))

    assert check([billed], {1: TA1}) == [over("A1", "8.00")]


def test_wrong_unit_with_a_conversion() -> None:
    assert check([waiting()], {1: T41}) == [over("4.1", "40.00")]


def test_wrong_unit_without_a_conversion() -> None:
    short = clause("4.1", "Waiting time is charged at USD 40.00 per hour.")
    terms = T41.model_copy(update={"conversion": None})

    assert check([waiting()], {1: terms}, (short,)) == [review("unit_unclear", "4.1")]


def test_fee_not_in_contract() -> None:
    fee = line(
        item_code="",
        description="Fuel surcharge",
        quantity="1",
        unit="each",
        unit_price="18.50",
        printed_amount="18.50",
    )

    assert check([fee], {1: NONE}) == [review("no_clause")]


def test_duplicate_line() -> None:
    assert check([line(1), line(2)], {1: T31}) == [matches("3.1"), review("duplicate")]
