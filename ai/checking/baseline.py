"""uv run --env-file .env.local python -m checking.baseline [--again] [NUMBER ...]

Checks the tuning invoices and compares the findings with their answer key. This
is the only code here that opens the key, and nothing from it goes to the checking.
"""

import sys
import time
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import psycopg

from checking.pipeline import Call, check_file
from llm import model
from reading.score import INVOICES, run, tuning
from stickler.findings import Finding, Outcome

ROW = "  {:>4}  {:12}  {:14}  {:12}  {:>8}"


def _expected(answer: dict[str, Any]) -> tuple[str, str | None, str | None, Any]:
    over = answer["overcharge_amount"]
    return (
        answer["outcome"],
        answer["reason"],
        answer["clause_id"],
        None if over is None else Decimal(over),
    )


def _got(finding: Finding) -> tuple[str, str | None, str | None, Any]:
    return (finding.outcome, finding.reason, finding.clause_id, finding.amount)


def _shown(values: tuple[Any, ...]) -> list[str]:
    return ["-" if value is None else str(value) for value in values]


def compare(
    answers: Sequence[dict[str, Any]], findings: Sequence[Finding]
) -> Counter[str]:
    """Prints each line, and counts it. A line with no finding matches nothing."""
    counts: Counter[str] = Counter()
    by_number = {finding.line_number: finding for finding in findings}
    for answer in answers:
        number = answer["line_number"]
        expected = _expected(answer)
        outcome, reason, clause, amount = expected
        finding = by_number.get(number)
        got = _got(finding) if finding else (None, None, None, None)
        counts["lines"] += 1
        counts["outcomes"] += got[:2] == (outcome, reason)
        counts["clauses"] += finding is not None and got[2] == clause
        counts["overcharges"] += outcome == Outcome.OVERCHARGE
        counts["found"] += outcome == got[0] == Outcome.OVERCHARGE and got[3] == amount
        counts["false"] += got[0] == Outcome.OVERCHARGE != outcome
        counts["unneeded"] += got[0] == Outcome.NEEDS_REVIEW != outcome
        differs = "" if got == expected else f"  | key: {' '.join(_shown(expected))}"
        print(ROW.format(number, *_shown(got)) + differs)
    return counts


def baseline(conn: psycopg.Connection, numbers: list[str], again: bool) -> None:
    entries = tuning(numbers)
    started = time.monotonic()
    counts: Counter[str] = Counter()
    calls: list[Call] = []
    for entry in entries:
        report = check_file(INVOICES / entry["file"], conn, again=again)
        calls += report.calls
        print(f"\n{entry['invoice']['invoice_number']} {report.problem or ''}")
        print(ROW.format("line", "outcome", "reason", "clause", "over"))
        counts += compare(entry["lines"], report.findings)
        sys.stdout.flush()
    records = [call.record for call in calls]
    out = sum(r.output_tokens + r.thinking_tokens for r in records)
    print(
        f"\n{counts['outcomes']} of {counts['lines']} outcomes and reasons match\n"
        f"{counts['clauses']} of {counts['lines']} clauses match\n"
        f"{counts['found']} of {counts['overcharges']} overcharges found\n"
        f"{counts['false']} false overcharges\n"
        f"{counts['unneeded']} lines sent to review that shouldn't be\n"
        f"{model.BUDGET.requests} requests sent, "
        f"{sum(call.reused for call in calls)} of {len(calls)} answers reused\n"
        f"{sum(r.input_tokens for r in records)} tokens in, {out} out (with "
        "thinking), reused answers included\n"
        f"{time.monotonic() - started:.0f} s"
    )


def main() -> int:
    return run(baseline)


if __name__ == "__main__":
    sys.exit(main())
