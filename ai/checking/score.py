"""uv run --env-file .env.local python -m checking.score METHOD [--again | --resume]
uv run --env-file .env.local python -m checking.score METHOD --search-only
    [--contract ID] [--form NAME]

Checks the tuning invoices, picks clauses for the hard tuning lines, saves the run
and prints its scores beside the last run of every other method. This is the only
code here that opens the answers, and nothing from them goes to the checking.
"""

import argparse
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from statistics import median
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from psycopg import Connection
from psycopg.errors import UndefinedTable
from psycopg.types.json import Jsonb

from checking.methods import METHODS, Method, Search
from checking.pipeline import (
    PROMPT,
    Call,
    Report,
    check_file,
    check_lines,
    contract_by_id,
)
from llm import model as llm_model
from loader.read import LoadError
from reading.score import INVOICES, SAMPLES, connected, tuning
from search.embed import FORM, FORMS, Embedder
from stickler.check import repeated_lines
from stickler.findings import Finding, Outcome
from stickler.invoices import Invoice, InvoiceLine
from stickler.prices import agreed_amount

QUESTIONS = SAMPLES / "hard-lines"  # what the model may see
ANSWERS = SAMPLES / "truth"  # what it may not

# Claude Haiku 5.5, US dollars per million tokens, for prompts up to 100,000
# tokens, as given on 2026-12-24.
PRICE_IN, PRICE_OUT = Decimal("0.10"), Decimal("0.50")
PRICE_LIMIT = 100_000
COMMAND = "uv run --env-file .env.local python -m checking.score"

Totals = list[list[str]]  # [label, value], in the order printed


@dataclass(frozen=True)
class Row:
    """One line, what was done with it and what was right."""

    source: str  # "invoice" or "hard"
    ref: str  # the invoice number, or the hard line's ID
    supplier: str  # the contract's ID
    line_number: int
    right: str | None  # the clause that sets the price
    finding: Finding | None = None  # None if the invoice could not be checked
    ranked: tuple[str, ...] | None = ()  # None: all shown, in no order
    seen: frozenset[str] | None = None  # None: the model was not asked
    chosen: str | None = None  # what the model picked
    usable: bool = False  # it gave a complete answer for the line
    agreed: Decimal | None = None
    expected: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class Work:
    """Everything one run produced."""

    rows: list[Row] = field(default_factory=list)
    reading: list[Call] = field(default_factory=list)
    choosing: dict[str, list[Call]] = field(
        default_factory=lambda: {"invoice": [], "hard": []}
    )
    invoices: int = 0


def hard_lines(name: str = "tuning") -> list[dict[str, Any]]:
    """Each question joined with its answer by ID."""
    if name != "tuning":
        raise LoadError("the final hard lines are not read until step 17")
    asked = json.loads((QUESTIONS / "tuning.json").read_text(encoding="utf-8"))
    key = json.loads((ANSWERS / "hard-tuning.json").read_text(encoding="utf-8"))
    answers = {answer["id"]: answer for answer in key["lines"]}
    return [line | answers[line["id"]] for line in asked["lines"]]


def _asked_row(row: Row, report: Report) -> Row:
    """Adds what the model was shown and said about the line."""
    number = row.line_number
    if number not in report.seen:
        return row
    terms = report.terms[number]
    return replace(
        row,
        ranked=report.ranked[number],
        seen=report.seen[number],
        chosen=terms.clause_id if terms else None,
        usable=terms is not None,
    )


def _agreed(report: Report, number: int) -> Decimal | None:
    invoice, terms = report.invoice, report.terms.get(number)
    if invoice is None or terms is None:
        return None
    repeats = repeated_lines(invoice)
    counted = [x for x in invoice.lines if x.line_number not in repeats]
    line = next(x for x in invoice.lines if x.line_number == number)
    return agreed_amount(line, counted, terms)


def invoice_rows(entry: Mapping[str, Any], report: Report) -> list[Row]:
    findings = {finding.line_number: finding for finding in report.findings}
    rows = []
    for answer in entry["lines"]:
        number = answer["line_number"]
        finding = findings.get(number)
        confident = finding is not None and finding.outcome != Outcome.NEEDS_REVIEW
        row = Row(
            "invoice",
            entry["invoice"]["invoice_number"],
            entry["contract_id"],
            number,
            answer["clause_id"],
            finding,
            agreed=_agreed(report, number) if confident else None,
            expected=answer,
        )
        rows.append(_asked_row(row, report))
    return rows


def check_invoices(
    conn: Connection,
    search: Search,
    work: Work,
    *,
    since: datetime | None,
    model: BaseChatModel | None,
    sleep: Callable[[float], None],
    only: str | None = None,
    choose: bool = True,
) -> None:
    entries = [e for e in tuning([]) if only in (None, e["contract_id"])]
    work.invoices = len(entries)
    for entry in entries:
        report = check_file(
            INVOICES / entry["file"],
            conn,
            since=since,
            tries=llm_model.PATIENT_TRIES,
            model=model,
            sleep=sleep,
            search=search,
            choose=choose,
        )
        if report.problem:
            number = entry["invoice"]["invoice_number"]
            print(f"{number} not checked: {report.problem}", flush=True)
        # The reading is the first call; every later one chose clauses.
        work.reading += report.calls[:1]
        work.choosing["invoice"] += report.calls[1:]
        work.rows += invoice_rows(entry, report)


def check_hard_lines(
    conn: Connection,
    search: Search,
    work: Work,
    *,
    since: datetime | None,
    model: BaseChatModel | None,
    sleep: Callable[[float], None],
    only: str | None = None,
    choose: bool = True,
) -> None:
    """One made-up invoice per supplier. Only a description, a unit, a date and a
    number given here reach the request: never an ID or an item code."""
    entries = [e for e in hard_lines() if only in (None, e["contract_id"])]
    for contract_id in dict.fromkeys(entry["contract_id"] for entry in entries):
        stored = contract_by_id(contract_id, conn)
        if stored is None:
            raise LoadError(f"no contract {contract_id}; run python -m loader")
        mine = [e for e in entries if e["contract_id"] == contract_id]
        lines = [
            InvoiceLine.model_validate(
                {
                    "line_number": number,
                    "item_code": "",
                    "description": entry["description"],
                    "unit": entry["unit"],
                    "service_date": entry["service_date"],
                    # Never sent. One unit, printed as nothing.
                    "quantity": "1",
                    "unit_price": "0",
                    "printed_amount": "0",
                }
            )
            for number, entry in enumerate(mine, 1)
        ]
        invoice = Invoice(
            invoice_number="hard lines",
            supplier=stored.contract.supplier,
            customer=stored.contract.customer,
            invoice_date=stored.contract.valid_from,
            lines=tuple(lines),
        )
        report = check_lines(
            invoice,
            stored,
            conn,
            since=since,
            tries=llm_model.PATIENT_TRIES,
            model=model,
            sleep=sleep,
            search=search,
            choose=choose,
        )
        work.choosing["hard"] += report.calls
        for entry, finding in zip(mine, report.findings, strict=True):
            row = Row(
                "hard",
                entry["id"],
                contract_id,
                finding.line_number,
                entry["clause_id"],
                finding,
            )
            work.rows.append(_asked_row(row, report))


def search_score(rows: Sequence[Row]) -> str:
    """How high the right clause came. Lines without one don't count."""
    wanted = [row for row in rows if row.right]
    asked = [row for row in wanted if row.seen is not None]
    if asked and all(row.ranked is None for row in asked):
        return f"all shown ({len(asked)} of {len(wanted)})"
    ranks = [
        row.ranked.index(row.right) + 1
        for row in wanted
        if row.ranked and row.right in row.ranked
    ]
    tops = [sum(rank <= top for rank in ranks) for top in (1, 5, 10)]
    return f"{tops[0]} / {tops[1]} / {tops[2]} of {len(wanted)}"


def misses(rows: Sequence[Row]) -> tuple[int, int, int]:
    """Lines whose right clause was not in the request: how many, how many went
    to a person, and how many got a confident finding from the wrong clause."""
    missed = [
        row
        for row in rows
        if row.right and row.seen is not None and row.right not in row.seen
    ]
    safe = sum(
        row.finding is not None and row.finding.outcome == Outcome.NEEDS_REVIEW
        for row in missed
    )
    return len(missed), safe, len(missed) - safe


def confidently_wrong(row: Row) -> bool:
    """A finding nobody will look at, from a clause that isn't the right one."""
    got = row.finding
    return (
        got is not None
        and got.outcome != Outcome.NEEDS_REVIEW
        and got.clause_id != row.right
    )


def invoice_answers(rows: Sequence[Row]) -> Totals:
    counts = dict.fromkeys(
        ("outcomes", "clauses", "overcharges", "found", "false", "unneeded"), 0
    )
    for row in rows:
        key, got = row.expected, row.finding
        outcome = got.outcome if got else None
        over = key["overcharge_amount"]
        counts["outcomes"] += got is not None and (got.outcome, got.reason) == (
            key["outcome"],
            key["reason"],
        )
        counts["clauses"] += got is not None and got.clause_id == key["clause_id"]
        counts["overcharges"] += key["outcome"] == Outcome.OVERCHARGE
        counts["found"] += (
            got is not None
            and outcome == key["outcome"] == Outcome.OVERCHARGE
            and got.amount == Decimal(over)
        )
        counts["false"] += outcome == Outcome.OVERCHARGE != key["outcome"]
        counts["unneeded"] += outcome == Outcome.NEEDS_REVIEW != key["outcome"]
    n = len(rows)
    return [
        ["invoices: outcomes and reasons right", f"{counts['outcomes']} of {n}"],
        ["invoices: clauses right", f"{counts['clauses']} of {n}"],
        [
            "invoices: overcharges found",
            f"{counts['found']} of {counts['overcharges']}",
        ],
        ["invoices: false overcharges", str(counts["false"])],
        ["invoices: sent to review needlessly", str(counts["unneeded"])],
    ]


def right_choice(row: Row) -> bool:
    return row.usable and row.chosen == row.right


def held_back(rows: Sequence[Row]) -> list[Row]:
    """Hard lines with the right clause that still went to a person."""
    return [
        row
        for row in rows
        if row.source == "hard"
        and row.right
        and right_choice(row)
        and row.finding is not None
        and row.finding.outcome == Outcome.NEEDS_REVIEW
    ]


def hard_answers(rows: Sequence[Row]) -> Totals:
    priced = [row for row in rows if row.right]
    unpriced = [row for row in rows if not row.right]
    return [
        [
            "hard: right clause chosen",
            f"{sum(map(right_choice, priced))} of {len(priced)}",
        ],
        [
            "hard: said none where there is none",
            f"{sum(map(right_choice, unpriced))} of {len(unpriced)}",
        ],
        ["hard: right clause, yet to a person", str(len(held_back(rows)))],
    ]


def cost(calls: Sequence[Call]) -> Decimal:
    """In US dollars. An estimate: Gemini counts tokens differently."""
    tokens_in, tokens_out = tokens(calls)
    return (tokens_in * PRICE_IN + tokens_out * PRICE_OUT) / 1_000_000


def tokens(calls: Sequence[Call]) -> tuple[int, int]:
    """In, and out with thinking."""
    records = [call.record for call in calls]
    return (
        sum(r.input_tokens for r in records),
        sum(r.output_tokens + r.thinking_tokens for r in records),
    )


def _spending(name: str, calls: Sequence[Call]) -> Totals:
    tokens_in, tokens_out = tokens(calls)
    seconds = [call.record.time_ms / 1000 for call in calls] or [0.0]
    return [
        [f"{name}: clause requests", str(len(calls))],
        [f"{name}: tokens in / out", f"{tokens_in} / {tokens_out}"],
        [
            f"{name}: request time, middle / slowest",
            f"{median(seconds):.1f} / {max(seconds):.1f} s",
        ],
    ]


def totals(work: Work) -> Totals:
    by_source = {
        name: [row for row in work.rows if row.source == source]
        for name, source in (("invoices", "invoice"), ("hard", "hard"))
    }
    table = invoice_answers(by_source["invoices"]) + hard_answers(by_source["hard"])
    for name, rows in by_source.items():
        suppliers = sorted({row.supplier for row in rows})
        table.append([f"{name}: search 1st / top 5 / top 10", search_score(rows)])
        table += [
            [f"{name}: search, {s}", search_score([r for r in rows if r.supplier == s])]
            for s in suppliers
        ]
        missed, safe, unsafe = misses(rows)
        table += [
            [f"{name}: right clause not shown", str(missed)],
            [f"{name}: of those, to a person (safe)", str(safe)],
            [
                f"{name}: confident, from the wrong clause",
                str(sum(map(confidently_wrong, rows))),
            ],
            [f"{name}: of those, right clause not shown (unsafe)", str(unsafe)],
        ]
    table += _spending("invoices", work.choosing["invoice"])
    table += _spending("hard", work.choosing["hard"])
    each = max(work.invoices, 1)
    reading = cost(work.reading) / each
    choosing = cost(work.choosing["invoice"]) / each
    return table + [
        ["est. cost per invoice: reading", f"${reading:.6f}"],
        ["est. cost per invoice: choosing", f"${choosing:.6f}"],
        ["est. cost per invoice: both", f"${reading + choosing:.6f}"],
        ["est. cost of the hard lines", f"${cost(work.choosing['hard']):.6f}"],
    ]


def run_start(
    conn: Connection, method: str, again: bool, resume: bool
) -> datetime | None:
    """When an --again run started, by the database's clock. None for a plain run."""
    if again:
        row = conn.execute(
            "insert into unfinished_runs (method) values (%s) on conflict (method) "
            "do update set started_at = excluded.started_at returning started_at",
            (method,),
        ).fetchone()
    elif resume:
        row = conn.execute(
            "select started_at from unfinished_runs where method = %s", (method,)
        ).fetchone()
        if row is None:
            raise LoadError(f"no unfinished --again run of {method}; nothing sent")
    else:
        return None
    assert row is not None
    started_at: datetime = row[0]
    return started_at


def save_run(
    conn: Connection,
    method: str,
    table: Totals,
    rows: list[Row],
    since: datetime | None = None,
) -> None:
    """The run and all its findings, or nothing. `since` marks the unfinished run
    that this one finishes."""
    with conn.transaction():
        conn.execute(
            "delete from unfinished_runs where method = %s and started_at = %s",
            (method, since),
        )
        saved = conn.execute(
            "insert into runs (method, instructions_sha256, model, settings, "
            "totals) values (%s, encode(sha256(convert_to(%s, 'UTF8')), 'hex'), "
            "%s, %s, %s) returning id",
            (
                method,
                PROMPT.instructions,
                llm_model.MODEL,
                Jsonb(llm_model.SETTINGS),
                Jsonb(table),
            ),
        ).fetchone()
        assert saved is not None
        conn.cursor().executemany(
            "insert into findings (run_id, source, ref, line_number, shown, "
            "outcome, reason, clause_id, quote, agreed_amount, overcharge) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    saved[0],
                    row.source,
                    row.ref,
                    row.line_number,
                    None if row.ranked is None else list(row.ranked),
                    row.finding.outcome,
                    row.finding.reason,
                    row.finding.clause_id,
                    row.finding.quote,
                    row.agreed if row.source == "invoice" else None,
                    row.finding.amount if row.source == "invoice" else None,
                )
                for row in rows
                if row.finding
            ],
        )


def compared(conn: Connection, method: str, table: Totals) -> str:
    """This run's totals, beside the last run of every other method."""
    others = conn.execute(
        "select distinct on (method) method, totals from runs "
        "where method <> %s order by method, id desc",
        (method,),
    ).fetchall()
    columns = [(method, dict(table)), *((name, dict(t)) for name, t in others)]
    labels = dict.fromkeys(label for _, values in columns for label in values)
    lines = [["", *(name for name, _ in columns)]]
    lines += [
        [label, *(values.get(label, "-") for _, values in columns)] for label in labels
    ]
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True))
        for line in lines
    )


def search_only(
    conn: Connection,
    method: Method,
    form: str,
    contract_id: str | None = None,
    *,
    model: BaseChatModel | None = None,
    sleep: Callable[[float], None] = time.sleep,
    embeddings: Embeddings | None = None,
) -> None:
    """How high the right clauses come. No model chooses and no run is saved."""
    search = method.search(Embedder(conn, model=embeddings, sleep=sleep), form)
    work = Work()
    for check in (check_invoices, check_hard_lines):
        check(
            conn,
            search,
            work,
            since=None,
            model=model,
            sleep=sleep,
            only=contract_id,
            choose=False,
        )
    print(f"{method.name}, form {form}, {contract_id or 'every contract'}")
    for name, sources in (
        ("invoices", ("invoice",)),
        ("hard", ("hard",)),
        ("both", ("invoice", "hard")),
    ):
        rows = [row for row in work.rows if row.source in sources]
        print(f"{name}: search 1st / top 5 / top 10: {search_score(rows)}")
    print(
        "\nright clause not in the first 10:",
        *(unfound(work.rows) or ["none"]),
        sep="\n  ",
    )


def unfound(rows: Sequence[Row]) -> list[str]:
    return [
        f"{row.ref} line {row.line_number}: {row.right}"
        for row in rows
        if row.right
        and row.seen is not None
        and row.right not in (row.ranked or ())[:10]
    ]


def wrong_lines(rows: Sequence[Row]) -> list[str]:
    """Invoice lines that differ from the key, and wrong hard lines."""
    listed = []
    for row in rows:
        got = row.finding
        if row.source == "hard":
            if right_choice(row):
                continue
            chosen = row.chosen if row.usable else "no usable answer"
            listed.append(
                f"{row.ref}: chose {chosen or 'none'}, right is "
                f"{row.right or 'none'}; {got.outcome if got else 'not checked'}"
            )
            continue
        key = row.expected
        over = key["overcharge_amount"]
        expected = (
            key["outcome"],
            key["reason"],
            key["clause_id"],
            None if over is None else Decimal(over),
        )
        values = (
            (got.outcome, got.reason, got.clause_id, got.amount)
            if got
            else (None, None, None, None)
        )
        if values != expected:
            listed.append(
                f"{row.ref} line {row.line_number}: got {_shown(values)}, "
                f"key {_shown(expected)}"
            )
    return listed


def _shown(values: tuple[Any, ...]) -> str:
    return " ".join("-" if value is None else str(value) for value in values)


def score(
    conn: Connection,
    method: Method,
    again: bool,
    *,
    resume: bool = False,
    model: BaseChatModel | None = None,
    sleep: Callable[[float], None] = time.sleep,
    embeddings: Embeddings | None = None,
) -> None:
    try:
        # Before spending any request.
        conn.execute("select from runs, unfinished_runs limit 0")
    except UndefinedTable:
        raise LoadError("a table is missing; run python -m loader first") from None
    since = run_start(conn, method.name, again, resume)
    embedder = Embedder(conn, model=embeddings, sleep=sleep)
    started = time.monotonic()
    sent, waited = llm_model.BUDGET.requests, llm_model.BUDGET.waited
    work = Work()
    try:
        search = method.search(embedder, FORM)
        check_invoices(conn, search, work, since=since, model=model, sleep=sleep)
        check_hard_lines(conn, search, work, since=since, model=model, sleep=sleep)
        table = totals(work)
        save_run(conn, method.name, table, work.rows, since)
    except BaseException:  # also Ctrl+C: say how to go on, then stop as before
        flag = " --resume" if since else ""
        print(f"stopped. Continue with: {COMMAND} {method.name}{flag}", file=sys.stderr)
        raise

    print("\nwrong lines:", *(wrong_lines(work.rows) or ["none"]), sep="\n  ")
    held = [
        f"{row.ref}: {row.finding.reason}"
        for row in held_back(work.rows)
        if row.finding
    ]
    print("\nright clause, yet to a person:", *(held or ["none"]), sep="\n  ")
    print(f"\n{compared(conn, method.name, table)}")
    calls = work.reading + work.choosing["invoice"] + work.choosing["hard"]
    largest = max((call.record.input_tokens for call in calls), default=0)
    if largest > PRICE_LIMIT:
        print(f"the prices don't cover a prompt of {largest} tokens")
    print(
        f"\ncosts are estimates: Gemini counts tokens differently; largest prompt "
        f"{largest} tokens\n"
        f"this run: {llm_model.BUDGET.requests - sent} requests sent, "
        f"{sum(call.reused for call in calls)} of {len(calls)} answers reused\n"
        f"waiting for the free limits: {llm_model.BUDGET.waited - waited:.0f} s\n"
        f"whole run: {time.monotonic() - started:.0f} s"
    )


def method_named(args: Sequence[str]) -> Method:
    if not args or args[0] not in METHODS:
        raise LoadError(f"name a method: {', '.join(METHODS)}")
    if args[1:]:
        tuning(args[1:])  # refuses a final invoice by name
        raise LoadError("a run always covers the whole tuning set")
    return METHODS[args[0]]


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m checking.score")
    parser.add_argument("names", nargs="*", metavar="METHOD")
    parser.add_argument("--again", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--search-only", action="store_true")
    parser.add_argument("--contract", help="with --search-only: only this one")
    parser.add_argument("--form", choices=FORMS, help="with --search-only")
    args = parser.parse_args()
    try:
        if args.again and args.resume:
            raise LoadError("use --again to start a run or --resume to continue it")
        if args.search_only and (args.again or args.resume):
            raise LoadError("--search-only saves no run to repeat or continue")
        if not args.search_only and (args.contract or args.form):
            raise LoadError("--contract and --form go with --search-only")
        method = method_named(args.names)  # refuse before connecting
    except LoadError as error:
        print(error, file=sys.stderr)
        return 1
    if args.search_only:
        return connected(
            lambda conn: search_only(conn, method, args.form or FORM, args.contract)
        )
    return connected(lambda conn: score(conn, method, args.again, resume=args.resume))


if __name__ == "__main__":
    sys.exit(main())
