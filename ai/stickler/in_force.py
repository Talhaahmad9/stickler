"""Which contracts and clauses are in force on a date."""

from collections.abc import Sequence
from datetime import date

from stickler.contracts import Clause, Period


def in_period(period: Period, day: date) -> bool:
    return period.valid_from <= day and (
        period.valid_to is None or day <= period.valid_to
    )


def clauses_in_force(clauses: Sequence[Clause], day: date) -> tuple[Clause, ...]:
    """Pass every clause of one contract, or a replacement can be missed."""
    # A replacement that has ended still counts: the old clause never comes back.
    replaced = {clause.replaces for clause in clauses if clause.valid_from <= day}
    return tuple(
        clause
        for clause in clauses
        if in_period(clause, day) and clause.id not in replaced
    )
