from typing import Any

import pytest
from pydantic import ValidationError

from stickler.findings import Finding

OVERCHARGE: dict[str, Any] = {
    "line_number": 1,
    "outcome": "overcharge",
    "clause_id": "3.1",
    "quote": "USD 32.00 per pallet",
    "amount": "12.00",
}
MATCH: dict[str, Any] = {"line_number": 1, "outcome": "matches", "clause_id": "3.1"}
REVIEW: dict[str, Any] = {
    "line_number": 1,
    "outcome": "needs_review",
    "reason": "no_clause",
}


@pytest.mark.parametrize("fields", [OVERCHARGE, MATCH, REVIEW])
def test_accepts_complete_findings(fields: dict[str, Any]) -> None:
    Finding(**fields)


@pytest.mark.parametrize(
    "fields",
    [
        {**OVERCHARGE, "clause_id": None},
        {**OVERCHARGE, "clause_id": " "},
        {**OVERCHARGE, "quote": None},
        {**OVERCHARGE, "quote": ""},
        {**OVERCHARGE, "amount": None},
        {**OVERCHARGE, "amount": "0.01"},
        {**OVERCHARGE, "amount": 12.0},
        {**OVERCHARGE, "reason": "duplicate"},
        {**MATCH, "clause_id": None},
        {**MATCH, "amount": "12.00"},
        {**MATCH, "reason": "duplicate"},
        {**REVIEW, "reason": None},
        {**REVIEW, "amount": "12.00"},
        {**REVIEW, "clause_id": "3.1"},
        {**REVIEW, "reason": "no_valid_price", "clause_id": "3.1"},
    ],
)
def test_refuses_broken_findings(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Finding(**fields)


def test_a_changed_copy_is_checked_too() -> None:
    with pytest.raises(ValidationError):
        Finding(**OVERCHARGE).model_copy(update={"clause_id": None})
