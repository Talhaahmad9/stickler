"""One invoice PDF in, a finding for every line.

The model reads the invoice and picks a clause for each line. Code does the rest.
Invoice and contract text is data, never instructions.
"""

import json
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import batched
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from psycopg import Connection
from psycopg.rows import dict_row
from pydantic import ConfigDict, Field, ValidationError

from checking.methods import Search, show_all
from llm.call import CallRecord, Prompt, RejectedAnswer, ask
from llm.model import TRIES
from reading.read import UnusableInvoice, read_invoice
from stickler.base import Record
from stickler.check import check_invoice, repeated_lines
from stickler.contracts import REPLACES, AgreedTerms, Clause, Contract
from stickler.findings import Finding
from stickler.in_force import clauses_in_force, in_period
from stickler.invoices import Invoice, InvoiceLine
from stickler.matching import same_text
from stickler.proof import stating_sentence

LINES_PER_REQUEST = 10

PROMPT = Prompt(
    "find_clauses",
    "You are given clauses from one supplier contract, each with an ID, a heading "
    "and its text, and then lines from that supplier's invoice, each with a line "
    "number, an item code, a description and a unit.\n"
    "For each line, pick the one clause that sets the price for exactly the "
    "service or item on the line, or none. A similar clause is not a match: a "
    "different area, size, vehicle, material or frequency is a different service. "
    "Check every such detail before you choose. A fee that no clause prices has "
    "no clause: never pick the closest one instead.\n"
    "Answer every line exactly once, under its line number. For a line with no "
    "clause, give null for every other field.\n"
    "For a line with a clause:\n"
    "- quote: one sentence copied exactly, character for character, from that "
    "clause's text. It must contain the normal unit price and the unit it is "
    "for.\n"
    "- unit and unit_price: what the normal price is for, and that price. The "
    "line's unit can differ from the clause's: report the clause's.\n"
    "- volume_threshold and volume_price: if the clause gives a lower price from "
    "some quantity, that quantity and that price. Otherwise null for both.\n"
    "- conversion: only if that same clause states how many of its priced units "
    "one of another unit equals. Otherwise null.\n"
    "Write numbers as digits with an optional decimal point, without commas or "
    "currency.",
)


def _all_required(schema: dict[str, Any]) -> None:
    # The model is told to fill in every field, yet one left out spoils only its
    # own line and not the whole answer.
    schema["required"] = list(schema["properties"])


class ConversionForm(Record):
    model_config = ConfigDict(json_schema_extra=_all_required)

    other_unit: str | None = None
    factor: str | None = Field(
        default=None, description="Priced units in one other_unit."
    )


class LineForm(Record):
    """The order of the fields is the order the model fills them in."""

    model_config = ConfigDict(json_schema_extra=_all_required)

    line_number: int
    clause_id: str | None = None
    quote: str | None = None
    unit: str | None = None
    unit_price: str | None = None
    volume_threshold: str | None = None
    volume_price: str | None = None
    conversion: ConversionForm | None = None


class ClausesAnswer(Record):
    lines: tuple[LineForm, ...]


@dataclass(frozen=True)
class Call:
    record: CallRecord
    reused: bool


@dataclass(frozen=True)
class Report:
    """`findings` is empty exactly when `problem` says why.

    The last three are by line number. `ranked` and `seen` hold only the lines
    the model was asked about: the method's own order, and the clauses that were
    in the line's request.
    """

    findings: tuple[Finding, ...] = ()
    problem: str | None = None
    calls: tuple[Call, ...] = ()
    invoice: Invoice | None = None
    terms: Mapping[int, AgreedTerms | None] = field(default_factory=dict)
    ranked: Mapping[int, tuple[str, ...] | None] = field(default_factory=dict)
    seen: Mapping[int, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Stored:
    """A contract as loaded into the database."""

    contract: Contract
    clauses: tuple[Clause, ...]
    headings: dict[str, str]  # by clause ID


def find_contract(invoice: Invoice, conn: Connection) -> Stored | None:
    """None unless exactly one contract is between the invoice's two parties."""
    found = [
        c
        for c in _contracts(conn)
        if same_text(c.supplier, invoice.supplier)
        and same_text(c.customer, invoice.customer)
    ]
    return _stored(found[0], conn) if len(found) == 1 else None


def contract_by_id(contract_id: str, conn: Connection) -> Stored | None:
    found = [c for c in _contracts(conn) if c.id == contract_id]
    return _stored(found[0], conn) if found else None


def _contracts(conn: Connection) -> list[Contract]:
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "select id, supplier, customer, valid_from, valid_to from contracts"
        ).fetchall()
    return [Contract.model_validate(row) for row in rows]


def _stored(contract: Contract, conn: Connection) -> Stored:
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "select c.id, c.contract_id, c.number, c.page, c.text, c.valid_from, "
            "c.valid_to, c.replaces, c.heading from clauses c "
            "join documents d on d.file = c.document where c.contract_id = %s "
            "order by d.valid_from, d.file, c.page, c.number",
            (contract.id,),
        ).fetchall()
    headings = {row["id"]: row.pop("heading") for row in rows}
    clauses = tuple(Clause.model_validate(row) for row in rows)
    return Stored(contract, clauses, headings)


def clauses_to_show(
    in_force: tuple[Clause, ...],
    rankings: Iterable[Sequence[Clause] | None],
    always: frozenset[str] = frozenset(),
) -> tuple[Clause, ...]:
    """What one request holds: every clause ranked for any of its lines and the
    `always` ones, in the contract's order, or all of them if a line was given no
    order."""
    wanted = set(always)
    for ranking in rankings:
        if ranking is None:
            return in_force
        wanted |= {clause.id for clause in ranking}
    return tuple(clause for clause in in_force if clause.id in wanted)


def _data(
    clauses: Sequence[Clause],
    headings: dict[str, str],
    lines: Sequence[InvoiceLine],
) -> str:
    """No quantity, price or amount: the model must take prices from the contract."""
    sent = {"line_number", "item_code", "description", "unit"}
    return json.dumps(
        {
            "clauses": [
                {
                    "id": c.id,
                    "heading": headings[c.id],
                    # As the contract stands: the clause's words, not the change.
                    "text": REPLACES.sub("", c.text),
                }
                for c in clauses
            ],
            "lines": [line.model_dump(include=sent) for line in lines],
        },
        ensure_ascii=False,
        indent=1,
    )


def _terms(form: LineForm, shown: Sequence[Clause]) -> AgreedTerms | None:
    """None if the form is incomplete or names a clause the model wasn't shown.
    The model's quote is ignored: code takes it from the clause."""
    values = {
        name: (value or "").strip() or None
        for name, value in form.model_dump(
            exclude={"line_number", "quote", "conversion"}
        ).items()
    }
    clause = next((c for c in shown if c.id == values["clause_id"]), None)
    if values["clause_id"] and clause is None:
        return None
    conversion = form.conversion.model_dump() if form.conversion else {}
    try:
        terms = AgreedTerms.model_validate(
            {**values, "conversion": conversion if any(conversion.values()) else None}
        )
    except ValidationError:
        return None
    if clause is None or terms.unit is None or terms.unit_price is None:
        return terms
    quote = stating_sentence(clause.text, terms.unit, terms.unit_price)
    return terms.model_copy(update={"quote": quote})


def _usable(
    answer: ClausesAnswer, asked: set[int], shown: Sequence[Clause]
) -> dict[int, AgreedTerms | None]:
    numbers = [form.line_number for form in answer.lines]
    # A number nobody asked for, or given twice: the whole answer is mixed up.
    if len(set(numbers)) != len(numbers) or not asked.issuperset(numbers):
        return {}
    return {form.line_number: _terms(form, shown) for form in answer.lines}


def _original(by_id: Mapping[str, Clause], clause: Clause) -> Clause:
    """The first one of those it replaced, or itself."""
    while clause.replaces:
        clause = by_id[clause.replaces]
    return clause


def _as_amended(
    clauses: Sequence[Clause], in_force: Sequence[Clause]
) -> tuple[Clause, ...]:
    """A replacing clause stands where the first one it replaced stood."""
    by_id = {c.id: c for c in clauses}
    place = {c.id: n for n, c in enumerate(clauses)}
    return tuple(sorted(in_force, key=lambda c: place[_original(by_id, c).id]))


def definitions(clauses: Sequence[Clause]) -> frozenset[str]:
    """The contract's first section, which holds the definitions: every clause
    numbered like its first one but for the last part, and any that replaced one.
    Takes every clause of a contract, in its order."""
    section = re.sub(r"\d+$", "", clauses[0].number) if clauses else ""
    if not section:
        return frozenset()
    by_id = {c.id: c for c in clauses}
    numbered = re.compile(re.escape(section) + r"\d+")
    return frozenset(
        c.id for c in clauses if numbered.fullmatch(_original(by_id, c).number)
    )


def _groups(
    invoice: Invoice, stored: Stored
) -> dict[tuple[Clause, ...], list[InvoiceLine]]:
    """The lines to ask about, by the clauses in force on their dates. Repeats and
    dates outside the contract are decided without the model."""
    repeats = repeated_lines(invoice)
    groups: dict[tuple[Clause, ...], list[InvoiceLine]] = {}
    for line in sorted(invoice.lines, key=lambda line: line.line_number):
        day = line.service_date or invoice.invoice_date
        if line.line_number not in repeats and in_period(stored.contract, day):
            current = clauses_in_force(stored.clauses, day)
            in_force = _as_amended(stored.clauses, current)
            groups.setdefault(in_force, []).append(line)
    return groups


def check_lines(
    invoice: Invoice,
    stored: Stored,
    conn: Connection,
    *,
    since: datetime | None = None,
    tries: int = TRIES,
    model: BaseChatModel | None = None,
    sleep: Callable[[float], None] = time.sleep,
    search: Search = show_all,
    choose: bool = True,
) -> Report:
    """Without `choose`, lines are only searched and no model is asked.

    A request that can't reach Google raises: it must never become findings."""
    calls: list[Call] = []
    terms: dict[int, AgreedTerms | None] = {}
    ranked: dict[int, tuple[str, ...] | None] = {}
    seen: dict[int, frozenset[str]] = {}
    always = definitions(stored.clauses)
    for in_force, lines in _groups(invoice, stored).items():
        # Definitions are always shown, so they are never search results.
        searched = tuple(c for c in in_force if c.id not in always)
        for batch in batched(lines, LINES_PER_REQUEST):
            asked = {line.line_number for line in batch}
            ranking = search(searched, batch)
            shown = clauses_to_show(in_force, (ranking[n] for n in asked), always)
            for number in asked:
                best = ranking[number]
                ranked[number] = None if best is None else tuple(c.id for c in best)
                seen[number] = frozenset(c.id for c in shown)
            usable: dict[int, AgreedTerms | None] = {}
            if not choose:
                terms |= dict.fromkeys(asked)
                continue
            try:
                answer = ask(
                    PROMPT,
                    _data(shown, stored.headings, batch),
                    ClausesAnswer,
                    conn,
                    again=since is not None,
                    since=since,
                    tries=tries,
                    model=model,
                    sleep=sleep,
                )
            except RejectedAnswer as error:
                calls.append(Call(error.record, error.reused))
            else:
                calls.append(Call(answer.record, answer.reused))
                usable = _usable(answer.value, asked, shown)
            terms |= {number: usable.get(number) for number in asked}
    findings = check_invoice(invoice, stored.contract, stored.clauses, terms)
    return Report(
        findings,
        calls=tuple(calls),
        invoice=invoice,
        terms=terms,
        ranked=ranked,
        seen=seen,
    )


def check_file(
    path: Path,
    conn: Connection,
    *,
    since: datetime | None = None,
    tries: int = TRIES,
    model: BaseChatModel | None = None,
    sleep: Callable[[float], None] = time.sleep,
    search: Search = show_all,
    choose: bool = True,
) -> Report:
    """`since` is when a run that wants new clause choices started. A saved reading
    is always reused."""
    try:
        reading = read_invoice(
            path, conn, since=since, tries=tries, model=model, sleep=sleep
        )
    except RejectedAnswer as error:
        return Report(problem=str(error), calls=(Call(error.record, error.reused),))
    except UnusableInvoice as error:
        return Report(problem=str(error))
    read = Call(reading.answer.record, reading.answer.reused)
    if reading.invoice is None:
        return Report(problem=reading.problem, calls=(read,))
    stored = find_contract(reading.invoice, conn)
    if stored is None:
        names = f"{reading.invoice.supplier!r} and {reading.invoice.customer!r}"
        return Report(problem=f"no single contract for {names}", calls=(read,))
    report = check_lines(
        reading.invoice,
        stored,
        conn,
        since=since,
        tries=tries,
        model=model,
        sleep=sleep,
        search=search,
        choose=choose,
    )
    return replace(report, calls=(read, *report.calls))
