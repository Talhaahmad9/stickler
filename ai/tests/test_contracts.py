from typing import Any

import pytest
from pydantic import ValidationError

from stickler.contracts import AgreedTerms, Clause, Contract, UnitConversion

TERMS: dict[str, Any] = {
    "clause_id": "3.1",
    "quote": "USD 32.00 per pallet",
    "unit": "pallet",
    "unit_price": "32.00",
}
CONTRACT: dict[str, Any] = {
    "id": "SH-OK",
    "supplier": "Skelderwick Haulage",
    "customer": "Ostermere Kitchens",
    "valid_from": "2026-01-01",
}
CLAUSE: dict[str, Any] = {
    "id": "A1",
    "contract_id": "SH-OK",
    "number": "A1",
    "page": 1,
    "text": "Clause 3.1 is replaced by: USD 30.00 per pallet.",
    "valid_from": "2026-07-01",
    "replaces": "3.1",
}


def test_accepts_terms_with_and_without_a_clause() -> None:
    AgreedTerms()
    AgreedTerms(**TERMS)


@pytest.mark.parametrize(("model", "fields"), [(Contract, CONTRACT), (Clause, CLAUSE)])
def test_a_period_can_last_one_day_but_not_end_early(
    model: type[Contract | Clause], fields: dict[str, Any]
) -> None:
    model(**fields, valid_to=fields["valid_from"])

    with pytest.raises(ValidationError):
        model(**fields, valid_to="2025-12-31")


@pytest.mark.parametrize(
    "fields",
    [
        {"unit_price": "32.00"},
        {**TERMS, "clause_id": None},
        {**TERMS, "quote": None},
        {**TERMS, "unit": None},
        {**TERMS, "unit_price": None},
        {**TERMS, "valid_from": "2026-01-01"},
        {**TERMS, "volume_threshold": "10"},
        {**TERMS, "volume_price": "29.50"},
        {**TERMS, "volume_threshold": "0", "volume_price": "29.50"},
    ],
)
def test_refuses_terms_that_disagree(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgreedTerms(**fields)


def test_refuses_a_zero_conversion() -> None:
    with pytest.raises(ValidationError):
        UnitConversion(other_unit="day", factor="0")
