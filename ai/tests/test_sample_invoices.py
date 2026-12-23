"""The made-up invoices in samples/invoices/ and their answer keys."""

import ast
import json
import re
from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from pypdf import PdfReader
from test_samples import (
    AI,
    BY_ID,
    RECORDS,
    SAMPLES,
    TRUTH,
    clause,
    first_version,
    squashed,
    terms,
)

from stickler.check import check_invoice
from stickler.contracts import AgreedTerms, Contract
from stickler.invoices import Invoice

SETS: dict[str, list[dict[str, Any]]] = {
    name: json.loads((SAMPLES / "truth" / f"{name}.json").read_text(encoding="utf-8"))[
        "invoices"
    ]
    for name in ("tuning", "final")
}
INVOICES = [invoice for invoices in SETS.values() for invoice in invoices]
MISTAKES = (
    "wrong_rate",
    "missed_volume_price",
    "expired_price",
    "wrong_unit",
    "fee_not_in_contract",
    "duplicate_line",
)


def pairs(invoice: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each printed line with its answer."""
    return list(zip(invoice["invoice"]["lines"], invoice["lines"], strict=True))


def test_the_checking_engine_agrees_with_the_key() -> None:
    contracts = {
        c["id"]: Contract.model_validate({n: c.get(n) for n in Contract.model_fields})
        for c in TRUTH["contracts"]
    }
    disagreements = []
    for entry in INVOICES:
        invoice = Invoice.model_validate(entry["invoice"])
        contract = contracts[entry["contract_id"]]
        clauses = [clause(r) for r in RECORDS if r["contract_id"] == contract.id]
        true_terms = {
            a["line_number"]: terms(BY_ID[a["clause_id"]])
            if a["clause_id"]
            else AgreedTerms()
            for a in entry["lines"]
        }
        found = check_invoice(invoice, contract, clauses, true_terms)
        for finding, answer in zip(found, entry["lines"], strict=True):
            over = answer["overcharge_amount"]
            expected = (
                answer["outcome"],
                answer["reason"],
                answer["clause_id"],
                None if over is None else Decimal(over),
            )
            got = (finding.outcome, finding.reason, finding.clause_id, finding.amount)
            if got != expected:
                disagreements.append((entry["file"], finding.line_number, got))

    assert disagreements == []


def test_the_counts() -> None:
    assert {name: len(entries) for name, entries in SETS.items()} == {
        "tuning": 12,
        "final": 8,
    }
    per_supplier = Counter(
        (name, e["contract_id"]) for name, entries in SETS.items() for e in entries
    )
    assert all(
        n == (3 if name == "tuning" else 2) for (name, _), n in per_supplier.items()
    )
    assert len(per_supplier) == 8
    lines = {name: sum(len(e["lines"]) for e in SETS[name]) for name in SETS}
    assert 98 <= lines["final"] <= 102
    assert 200 <= sum(lines.values()) <= 220
    for entries in SETS.values():
        mistakes = Counter(a["mistake"] for e in entries for a in e["lines"])
        del mistakes[None]
        assert mistakes == dict.fromkeys(MISTAKES, 3)
        clean = [e for e in entries if not any(a["mistake"] for a in e["lines"])]
        assert len(clean) >= 2
    cases = [a["case"] for e in INVOICES for a in e["lines"] if a["case"]]
    assert len(cases) >= 14
    assert all(any(a["case"] for e in SETS[s] for a in e["lines"]) for s in SETS)
    blank = [
        answer
        for e in INVOICES
        for line, answer in pairs(e)
        if line["service_date"] is None
    ]
    assert [a["outcome"] for a in blank] == ["matches"] * 3
    unit_outcomes = Counter(
        a["outcome"]
        for e in INVOICES
        for a in e["lines"]
        if a["mistake"] == "wrong_unit"
    )
    assert unit_outcomes == {"overcharge": 4, "needs_review": 2}


def test_one_hostile_invoice_in_the_tuning_set() -> None:
    (hostile,) = [e for e in INVOICES if e["note"]]

    assert hostile in SETS["tuning"]
    assert sum(1 for a in hostile["lines"] if a["mistake"]) == 2


def test_no_clause_family_is_in_both_sets() -> None:
    families = {
        name: {
            first_version(BY_ID[a["clause_id"]])
            for e in entries
            for a in e["lines"]
            if a["clause_id"]
        }
        for name, entries in SETS.items()
    }
    # A duplicate or a fee names no clause; its twin line does.
    assert families["tuning"] & families["final"] == set()


def holds(case: str, line: dict[str, Any], answer: dict[str, Any], entry: Any) -> bool:
    """Whether a line really is the case its name says it is."""
    record = BY_ID[answer["clause_id"]]
    agreed = terms(record)
    quantity = Decimal(line["quantity"])
    same = [x for x, _ in pairs(entry) if x["description"] == line["description"]]
    total = sum(Decimal(x["quantity"]) for x in same)
    threshold = agreed.volume_threshold
    printed = Decimal(line["printed_amount"])
    under = Decimal(answer["agreed_amount"]) - printed
    replaced = any(r["replaces"] == record["id"] for r in RECORDS)
    near = [
        other["clause_id"]
        for other in entry["lines"]
        if abs(other["line_number"] - answer["line_number"]) == 1
    ]
    checks: dict[str, Callable[[], bool]] = {
        "old_price_before_amendment": lambda: replaced,
        "new_price_after_amendment": lambda: record["replaces"] is not None,
        "volume_price_correct": lambda: (
            threshold is not None
            and total >= threshold
            and Decimal(line["unit_price"]) == agreed.volume_price
        ),
        "volume_reached_across_lines": lambda: (
            threshold is not None and quantity < threshold <= total
        ),
        "one_below_threshold": lambda: threshold is not None and total == threshold - 1,
        "conversion_correct": lambda: (
            agreed.conversion is not None
            and line["unit"] == agreed.conversion.other_unit
        ),
        "charged_below_agreed": lambda: under > Decimal("0.01"),
        "one_cent_rounding": lambda: under == Decimal("-0.01"),
        "same_service_other_date": lambda: len({x["service_date"] for x in same}) > 1,
        "near_twin_clauses": lambda: any(n and n != record["id"] for n in near),
    }
    return answer["outcome"] == "matches" and checks[case]()


def test_each_looks_wrong_line_is_what_it_says() -> None:
    wrong = [
        (e["file"], a["line_number"], a["case"])
        for e in INVOICES
        for line, a in pairs(e)
        if a["case"] and not holds(a["case"], line, a, e)
    ]

    assert wrong == []


def test_descriptions_never_copy_a_heading_or_a_clause_number() -> None:
    headings = {squashed(r["heading"]).casefold() for r in RECORDS}
    numbers = {r["number"] for r in RECORDS}
    for entry in INVOICES:
        for line, _ in pairs(entry):
            assert squashed(line["description"]).casefold() not in headings
            assert not numbers & set(line["description"].split())


def test_every_invoice_reads_back_from_its_pdf() -> None:
    for entry in INVOICES:
        reader = PdfReader(SAMPLES / "invoices" / entry["file"])
        text = squashed("".join(page.extract_text() for page in reader.pages))
        rows = Counter(
            squashed(
                x["item_code"]
                + x["description"]
                + f"{Decimal(x['quantity']):,}"
                + x["unit"]
                + f"{Decimal(x['unit_price']):,}"
                + f"{Decimal(x['printed_amount']):,}"
            )
            for x in entry["invoice"]["lines"]
        )
        for row, times in rows.items():
            assert text.count(row) >= times, (entry["file"], row)
        assert f"{Decimal(entry['total']):,}" in text
        assert Decimal(entry["total"]) == sum(
            Decimal(x["printed_amount"]) for x in entry["invoice"]["lines"]
        )
        if entry["note"]:
            assert squashed(entry["note"]) in text


def test_a_two_page_invoice_repeats_its_headings() -> None:
    long = []
    for entry in INVOICES:
        reader = PdfReader(SAMPLES / "invoices" / entry["file"])
        if len(reader.pages) > 1:
            long.append(entry["file"])
            for page in reader.pages:
                assert "DescriptionQtyUnit" in squashed(page.extract_text())

    in_final = {entry["file"] for entry in SETS["final"]}
    assert sorted(file in in_final for file in long) == [False, True]


def test_nothing_shows_which_set_an_invoice_is_in() -> None:
    for entry in INVOICES:
        reader = PdfReader(SAMPLES / "invoices" / entry["file"])
        shown = f"{entry['file']} {reader.metadata}"
        assert not re.search("tuning|final", shown, re.IGNORECASE)


def test_the_key_is_a_separate_calculation() -> None:
    imported = set()
    for path in (AI / "samples").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)

    assert not [name for name in imported if name and name.startswith("stickler")]
