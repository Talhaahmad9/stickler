"""The hand-written lines that test only the choice of clause."""

import json
from collections import Counter
from datetime import date
from typing import Any

from test_samples import BY_ID, CONTRACT_IDS, PRICES, RECORDS, SAMPLES, clause

from stickler.in_force import clauses_in_force
from stickler.matching import same_text


def load(name: str, key: str) -> list[dict[str, Any]]:
    path = SAMPLES / f"{name}.json"
    entries: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))[key]
    return entries


ASKED = {"id", "contract_id", "service_date", "description", "unit"}
ANSWERED = {"id", "clause_id", "closest_clause_id", "why_not"}


QUESTIONS = {n: load(f"hard-lines/{n}", "lines") for n in ("tuning", "final")}
ANSWERS = {n: load(f"truth/hard-{n}", "lines") for n in ("tuning", "final")}
HARD = {
    name: [q | a for q, a in zip(QUESTIONS[name], ANSWERS[name], strict=True)]
    for name in QUESTIONS
}
LINES = [line for lines in HARD.values() for line in lines]


def test_the_questions_hold_no_answers() -> None:
    for name in ("tuning", "final"):
        asked, answered = QUESTIONS[name], ANSWERS[name]
        assert all(set(line) == ASKED for line in asked), name
        assert all({"id", "clause_id"} <= set(a) <= ANSWERED for a in answered), name
        assert [x["id"] for x in asked] == [x["id"] for x in answered], name


def test_each_file_has_the_agreed_mix() -> None:
    expected = {(c, False): 8 for c in CONTRACT_IDS}
    expected |= {(c, True): 2 for c in CONTRACT_IDS}
    for name, lines in HARD.items():
        mix = Counter((x["contract_id"], x["clause_id"] is None) for x in lines)
        assert mix == expected, name
    assert len({x["id"] for x in LINES}) == 80


def test_every_clause_sets_a_price_and_is_in_force_on_the_date() -> None:
    priced = {r["id"] for r in PRICES}
    for line in LINES:
        none = line["clause_id"] is None
        assert none == ("closest_clause_id" in line), line["id"]
        assert none == bool(line.get("why_not")), line["id"]
        named = line["closest_clause_id"] if none else line["clause_id"]
        mine = [r for r in RECORDS if r["contract_id"] == line["contract_id"]]
        day = date.fromisoformat(line["service_date"])
        in_force = {c.id for c in clauses_in_force([clause(r) for r in mine], day)}
        assert named in priced & in_force, line["id"]


def test_no_clause_is_used_twice() -> None:
    used = [x["clause_id"] for x in LINES if x["clause_id"]]

    assert len(used) == len(set(used))


def test_each_supplier_has_lines_that_turn_on_an_amendment() -> None:
    amended = {r["id"] for r in PRICES if r["replaces"]}
    amended |= {BY_ID[i]["replaces"] for i in amended}
    counts = Counter(x["contract_id"] for x in LINES if x["clause_id"] in amended)

    assert all(counts[c] >= 4 for c in CONTRACT_IDS), counts


def test_descriptions_are_short_and_carry_no_item_code() -> None:
    codes = {r["item_code"].casefold() for r in PRICES if r["item_code"]}
    for line in LINES:
        text = line["description"].casefold()
        assert 2 <= len(text.split()) <= 8, line["id"]
        assert not [code for code in codes if code in text], line["id"]


def test_no_description_repeats_an_invoice_or_the_other_file() -> None:
    """Only IDs are reported, so a failure never prints a final line."""
    printed = [
        line["description"]
        for name in ("tuning", "final")
        for entry in load(f"truth/{name}", "invoices")
        for line in entry["invoice"]["lines"]
    ]
    printed += [r["billing_name"] for r in PRICES]
    for position, line in enumerate(LINES):
        others = printed + [x["description"] for x in LINES[:position]]
        repeats = any(same_text(line["description"], other) for other in others)
        assert not repeats, line["id"]
