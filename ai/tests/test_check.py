from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from stickler.check import check_invoice
from stickler.contracts import AgreedTerms, Clause, Contract
from stickler.findings import Finding
from stickler.invoices import Invoice, InvoiceLine
from stickler.prices import agreed_amount

TEXT_31 = (
    "Pallet delivery is charged at USD 32.00 per pallet. Where 10 or more pallets "
    "are invoiced, all pallets are charged at USD 29.50 per pallet."
)
TEXT_41 = "Waiting time is charged at USD 40.00 per hour. One day is 8 hours."
TEXT_A1 = (
    "Clause 3.1 is replaced by: Pallet delivery is charged at USD 30.00 per pallet."
)


def clause(clause_id: str, text: str, **fields: Any) -> Clause:
    return Clause.model_validate(
        {
            "id": clause_id,
            "contract_id": "SH-OK",
            "number": clause_id,
            "page": 1,
            "text": text,
            "valid_from": date(2026, 1, 1),
            **fields,
        }
    )


C31 = clause("3.1", TEXT_31)
C41 = clause("4.1", TEXT_41)
A1 = clause("A1", TEXT_A1, valid_from=date(2026, 7, 1), replaces="3.1")
CLAUSES = (C31, C41, A1)

T31 = AgreedTerms(
    clause_id="3.1",
    quote="USD 32.00 per pallet",
    unit="pallet",
    unit_price="32.00",
    volume_threshold="10",
    volume_price="29.50",
)
T41 = AgreedTerms.model_validate(
    {
        "clause_id": "4.1",
        "quote": "USD 40.00 per hour",
        "unit": "hour",
        "unit_price": "40.00",
        "conversion": {"other_unit": "day", "factor": "8"},
    }
)
TA1 = AgreedTerms(
    clause_id="A1", quote="USD 30.00 per pallet", unit="pallet", unit_price="30.00"
)
NONE = AgreedTerms()

Result = tuple[str, str | None, str | None, Decimal | None]


def matches(clause_id: str) -> Result:
    return ("matches", None, clause_id, None)


def over(clause_id: str, amount: str) -> Result:
    return ("overcharge", None, clause_id, Decimal(amount))


def review(reason: str, clause_id: str | None = None) -> Result:
    return ("needs_review", reason, clause_id, None)


def line(number: int = 1, **fields: Any) -> InvoiceLine:
    return InvoiceLine.model_validate(
        {
            "line_number": number,
            "item_code": "PAL",
            "description": "Pallet delivery",
            "quantity": "4",
            "unit": "pallet",
            "unit_price": "32.00",
            "printed_amount": "128.00",
            "service_date": date(2026, 3, 10),
            **fields,
        }
    )


def findings_for(
    lines: list[InvoiceLine],
    terms: dict[int, AgreedTerms],
    clauses: tuple[Clause, ...] = CLAUSES,
    valid_to: date | None = None,
    names: dict[str, str] | None = None,
) -> tuple[Finding, ...]:
    invoice = Invoice.model_validate(
        {
            "invoice_number": "INV-1",
            "supplier": "Skelderwick Haulage",
            "customer": "Ostermere Kitchens",
            "invoice_date": date(2026, 8, 20),
            "lines": tuple(lines),
            **(names or {}),
        }
    )
    contract = Contract(
        id="SH-OK",
        supplier="Skelderwick Haulage",
        customer="Ostermere Kitchens",
        valid_from=date(2026, 1, 1),
        valid_to=valid_to,
    )
    return check_invoice(invoice, contract, clauses, terms)


def check(
    lines: list[InvoiceLine],
    terms: dict[int, AgreedTerms],
    clauses: tuple[Clause, ...] = CLAUSES,
    valid_to: date | None = None,
    names: dict[str, str] | None = None,
) -> list[Result]:
    findings = findings_for(lines, terms, clauses, valid_to, names)
    assert [f.line_number for f in findings] == sorted(x.line_number for x in lines)
    return [(f.outcome, f.reason, f.clause_id, f.amount) for f in findings]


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


# Amounts


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("128.01", matches("3.1")),
        ("128.02", over("3.1", "0.02")),
        ("100.00", matches("3.1")),
    ],
)
def test_difference(printed: str, expected: Result) -> None:
    assert check([line(printed_amount=printed)], {1: T31}) == [expected]


@pytest.mark.parametrize(
    ("quantity", "printed", "expected"),
    [("9", "288.00", matches("3.1")), ("10", "320.00", over("3.1", "25.00"))],
)
def test_volume_threshold(quantity: str, printed: str, expected: Result) -> None:
    billed = line(quantity=quantity, printed_amount=printed)

    assert check([billed], {1: T31}) == [expected]


def test_more_than_28_digits_stays_exact() -> None:
    # 999999999999 days x 999999999999 x 99999999.9999 has 36 digits.
    price = "99999999.9999"
    text = f"999999999999 hours a day at USD {price} per hour."
    terms = AgreedTerms.model_validate(
        {
            "clause_id": "4.1",
            "quote": text,
            "unit": "hour",
            "unit_price": price,
            "conversion": {"other_unit": "day", "factor": "999999999999"},
        }
    )
    billed = line(unit="day", quantity="999999999999")

    assert check([billed], {1: terms}, (clause("4.1", text),)) == [matches("4.1")]
    assert agreed_amount(billed, [billed], terms) == Decimal(
        "99999999999700000000000300000000.00"
    )


def test_rounds_half_up_once() -> None:
    # 2.05 x 1.30 = 2.665, which becomes 2.67.
    billed = line(quantity="2.05")
    terms = T41.model_copy(update={"unit": "pallet", "unit_price": "1.30"})

    assert agreed_amount(billed, [billed], terms) == Decimal("2.67")


# Volume totals


def test_volume_total_of_two_lines() -> None:
    first = line(1, quantity="6", printed_amount="192.00")
    second = line(2, service_date=date(2026, 3, 11))

    assert check([second, first], {1: T31, 2: T31}) == [
        over("3.1", "15.00"),
        over("3.1", "10.00"),
    ]


def test_duplicate_does_not_count_towards_the_total() -> None:
    billed = {"quantity": "5", "printed_amount": "160.00"}

    assert check([line(1, **billed), line(2, **billed)], {1: T31}) == [
        matches("3.1"),
        review("duplicate"),
    ]


def test_a_line_outside_the_contract_still_counts() -> None:
    old = line(1, quantity="6", service_date=date(2025, 12, 1))
    new = line(2, printed_amount="128.00")

    assert check([old, new], {2: T31}) == [
        review("no_valid_price"),
        over("3.1", "10.00"),
    ]


def test_unconvertible_line_is_ignored_once_the_threshold_is_reached() -> None:
    pallets = line(1, quantity="10", printed_amount="295.00")
    crate = line(2, unit="crate")

    assert check([pallets, crate], {1: T31, 2: T31}) == [
        matches("3.1"),
        review("unit_unclear", "3.1"),
    ]


def test_unconvertible_line_that_could_change_the_answer() -> None:
    crate = line(2, unit="crate")

    assert check([line(1), crate], {1: T31, 2: T31}) == [
        review("unit_unclear", "3.1"),
        review("unit_unclear", "3.1"),
    ]


def test_unconvertible_line_does_not_matter_without_a_volume_price() -> None:
    august = date(2026, 8, 15)
    pallets = line(1, printed_amount="120.00", service_date=august)
    crate = line(2, unit="crate", service_date=august)

    assert check([pallets, crate], {1: TA1, 2: TA1}) == [
        matches("A1"),
        review("unit_unclear", "A1"),
    ]


# Duplicates


def test_duplicate_ignores_case_spaces_plural_and_number_format() -> None:
    again = line(
        2,
        item_code=" pal ",
        description="pallet   DELIVERY",
        unit="Pallets",
        quantity="4.0",
        unit_price="32",
        printed_amount="999.00",
    )

    assert check([line(1), again], {1: T31}) == [matches("3.1"), review("duplicate")]


def test_missing_date_repeats_the_invoice_date() -> None:
    dated = line(1, service_date=date(2026, 8, 20), printed_amount="120.00")
    undated = line(2, service_date=None)

    assert check([dated, undated], {1: TA1})[1] == review("duplicate")


# Dates


@pytest.mark.parametrize(
    ("day", "terms", "expected"),
    [
        (date(2026, 1, 1), T31, matches("3.1")),
        (date(2026, 6, 30), T31, matches("3.1")),
        (date(2026, 7, 1), T31, review("proof_failed")),
        (date(2026, 7, 1), TA1, over("A1", "8.00")),
        (date(2026, 12, 31), TA1, over("A1", "8.00")),
    ],
)
def test_dates(day: date, terms: AgreedTerms, expected: Result) -> None:
    result = check([line(service_date=day)], {1: terms}, valid_to=date(2026, 12, 31))

    assert result == [expected]


@pytest.mark.parametrize("day", [date(2025, 12, 31), date(2027, 1, 1)])
def test_outside_the_contract_needs_no_terms(day: date) -> None:
    result = check([line(service_date=day)], {}, valid_to=date(2026, 12, 31))

    assert result == [review("no_valid_price")]


def test_missing_service_date_uses_the_invoice_date() -> None:
    billed = line(service_date=None)

    assert check([billed], {1: TA1}) == [over("A1", "8.00")]


def test_an_ended_amendment_does_not_bring_the_old_clause_back() -> None:
    ended = A1.model_copy(update={"valid_to": date(2026, 7, 31)})
    billed = line(service_date=date(2026, 8, 15))

    assert check([billed], {1: T31}, (C31, ended)) == [review("proof_failed")]


# Proof


@pytest.mark.parametrize("clause_id", ["9.9", "OTHER"])
def test_a_clause_that_was_not_shown(clause_id: str) -> None:
    other = clause("OTHER", TEXT_31, contract_id="ANOTHER")
    terms = T31.model_copy(update={"clause_id": clause_id})

    result = check([line()], {1: terms}, (*CLAUSES, other))

    assert result == [review("proof_failed")]


@pytest.mark.parametrize(
    "change",
    [
        {"quote": "USD 31.00 per pallet"},
        {"unit_price": "31.00"},
        {"volume_threshold": "11"},
        {"volume_price": "28.00"},
    ],
)
def test_proof_failed(change: dict[str, str]) -> None:
    terms = T31.model_copy(update=change)

    assert check([line()], {1: terms}) == [review("proof_failed", "3.1")]


def test_missing_terms_are_an_error() -> None:
    with pytest.raises(ValueError, match="no terms for line 1"):
        check([line()], {})


# The earlier check wins


def test_duplicate_wins_over_no_valid_price() -> None:
    old = date(2025, 12, 1)

    assert check([line(1, service_date=old), line(2, service_date=old)], {}) == [
        review("no_valid_price"),
        review("duplicate"),
    ]


def test_proof_failed_wins_over_unit_unclear() -> None:
    terms = T31.model_copy(update={"unit_price": "31.00"})

    assert check([line(unit="crate")], {1: terms}) == [review("proof_failed", "3.1")]


def test_a_volume_price_of_zero_is_used() -> None:
    free = clause("3.1", "USD 32.00 per pallet. From 10 pallets USD 0.00 each.")
    terms = T31.model_copy(update={"volume_price": "0.00"})
    billed = line(quantity="10", printed_amount="320.00")

    assert check([billed], {1: terms}, (free,)) == [over("3.1", "320.00")]


# 10. The invoice belongs to the contract


@pytest.mark.parametrize("party", ["supplier", "customer"])
def test_another_supplier_or_customer_is_an_error(party: str) -> None:
    with pytest.raises(ValueError, match=party):
        check([line()], {1: T31}, names={party: "Someone Else"})


def test_names_ignore_case_and_spaces() -> None:
    names = {"supplier": " SKELDERWICK  haulage "}

    assert check([line()], {1: T31}, names=names) == [matches("3.1")]


# 12. Other lines use the checked line's conversion


def test_volume_total_uses_the_checked_lines_conversion() -> None:
    text = "USD 32.00 per pallet. From 10 pallets USD 29.50. A stack is 6 pallets."
    stacked = AgreedTerms.model_validate(
        {**dict(T31), "conversion": {"other_unit": "stack", "factor": "6"}}
    )
    first = line(1, printed_amount="128.00")
    stack = line(2, quantity="1", unit="stack", service_date=date(2026, 8, 15))

    result = check([first, stack], {1: stacked, 2: TA1}, (clause("3.1", text), A1))

    assert result == [over("3.1", "10.00"), review("unit_unclear", "A1")]


# 13. What a needs_review result shows


@pytest.mark.parametrize(
    ("unit", "terms", "shown"),
    [
        ("crate", T31, ("3.1", "USD 32.00 per pallet")),
        ("pallet", T31.model_copy(update={"unit_price": "31.00"}), ("3.1", None)),
        ("pallet", T31.model_copy(update={"clause_id": "9.9"}), (None, None)),
    ],
)
def test_what_needs_review_shows(
    unit: str, terms: AgreedTerms, shown: tuple[str | None, str | None]
) -> None:
    [finding] = findings_for([line(unit=unit)], {1: terms})

    assert (finding.clause_id, finding.quote) == shown
