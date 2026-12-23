from enum import StrEnum
from typing import Self

from pydantic import PositiveInt, model_validator

from stickler.base import Record, Text
from stickler.money import CENT, LineAmount


class Outcome(StrEnum):
    MATCHES = "matches"
    OVERCHARGE = "overcharge"
    NEEDS_REVIEW = "needs_review"


class ReviewReason(StrEnum):
    DUPLICATE = "duplicate"
    NO_CLAUSE = "no_clause"
    PROOF_FAILED = "proof_failed"
    NO_VALID_PRICE = "no_valid_price"
    UNIT_UNCLEAR = "unit_unclear"


class MistakeType(StrEnum):
    WRONG_RATE = "wrong_rate"
    MISSED_VOLUME_PRICE = "missed_volume_price"
    EXPIRED_PRICE = "expired_price"
    WRONG_UNIT = "wrong_unit"
    FEE_NOT_IN_CONTRACT = "fee_not_in_contract"
    DUPLICATE_LINE = "duplicate_line"


class Finding(Record):
    """The result for one invoice line. `amount` is the overcharged money."""

    line_number: PositiveInt
    outcome: Outcome
    clause_id: Text | None = None
    quote: Text | None = None
    amount: LineAmount | None = None
    reason: ReviewReason | None = None

    @model_validator(mode="after")
    def outcome_has_its_proof(self) -> Self:
        if self.outcome is Outcome.NEEDS_REVIEW:
            if self.reason is None:
                raise ValueError("needs_review needs a reason")
            if self.amount is not None:
                raise ValueError("needs_review never has an amount")
            no_clause_yet = (ReviewReason.NO_CLAUSE, ReviewReason.NO_VALID_PRICE)
            if self.reason in no_clause_yet and self.clause_id is not None:
                raise ValueError(f"{self.reason} cannot name a clause")
            return self
        if self.reason is not None:
            raise ValueError("only needs_review has a reason")
        if self.clause_id is None:
            raise ValueError(f"{self.outcome} needs a clause")
        if self.outcome is Outcome.MATCHES:
            if self.amount is not None:
                raise ValueError("matches has no overcharge amount")
            return self
        if self.quote is None:
            raise ValueError("overcharge needs a quote")
        if self.amount is None or self.amount <= CENT:
            raise ValueError("overcharge needs an amount above 0.01")
        return self
