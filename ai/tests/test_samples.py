"""The made-up contracts in samples/, and the answers that go with them."""

import json
import re
from datetime import date, timedelta
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader

from samples.build import build
from stickler.contracts import AgreedTerms, Clause
from stickler.in_force import clauses_in_force
from stickler.proof import proof_holds, stating_sentence

AI = Path(__file__).parent.parent
SAMPLES = AI / "samples"
TRUTH = json.loads((SAMPLES / "truth" / "clauses.json").read_text(encoding="utf-8"))
RECORDS: list[dict[str, Any]] = TRUTH["clauses"]
BY_ID = {r["id"]: r for r in RECORDS}
PRICES = [r for r in RECORDS if "agreed_terms" in r]
CONTRACT_IDS = [c["id"] for c in TRUTH["contracts"]]


def clause(record: dict[str, Any]) -> Clause:
    return Clause.model_validate({name: record[name] for name in Clause.model_fields})


def terms(record: dict[str, Any]) -> AgreedTerms:
    return AgreedTerms.model_validate(record["agreed_terms"])


def squashed(text: str) -> str:
    return "".join(text.split())


@cache
def pages(file: str) -> list[str]:
    reader = PdfReader(SAMPLES / "contracts" / file)
    return [squashed(page.extract_text()) for page in reader.pages]


def first_version(record: dict[str, Any]) -> str:
    while record["replaces"]:
        record = BY_ID[record["replaces"]]
    return str(record["id"])


def test_every_price_clause_proves_its_own_terms() -> None:
    assert PRICES
    assert [r["id"] for r in PRICES if not proof_holds(terms(r), clause(r))] == []


def picked(record: dict[str, Any], agreed: AgreedTerms) -> bool:
    """Whether the proof holds with the quote code picks for these terms."""
    assert agreed.unit is not None and agreed.unit_price is not None
    quote = stating_sentence(record["text"], agreed.unit, agreed.unit_price)
    return proof_holds(agreed.model_copy(update={"quote": quote}), clause(record))


def wrong_terms(right: AgreedTerms) -> list[AgreedTerms]:
    assert right.unit_price is not None
    changes: list[dict[str, Any]] = [
        {"unit_price": right.unit_price + 1},
        {"unit_price": right.unit_price - Decimal("0.01")},
        {"unit": "crate"},
    ]
    if right.volume_threshold is not None and right.volume_price is not None:
        changes += [
            {"volume_threshold": right.volume_threshold + 1},
            {"volume_price": right.volume_price - Decimal("0.01")},
            {"unit_price": right.volume_price, "volume_price": right.unit_price},
            {"volume_threshold": None, "volume_price": None},
        ]
    if conversion := right.conversion:
        factor = conversion.factor + 1
        changes.append({"conversion": conversion.model_copy(update={"factor": factor})})
    return [right.model_copy(update=change) for change in changes]


def test_a_picked_quote_proves_the_right_terms_and_no_wrong_ones() -> None:
    wrong = [(r, bad) for r in PRICES for bad in wrong_terms(terms(r))]

    assert [r["id"] for r in PRICES if not picked(r, terms(r))] == []
    assert [(r["id"], bad) for r, bad in wrong if picked(r, bad)] == []
    assert (len(PRICES), len(wrong)) == (1418, 5711)


def test_every_clause_reads_back_from_its_page() -> None:
    lost = []
    for record in RECORDS:
        rest = pages(record["file"])[record["page"] - 1 :]
        found = "".join(rest).find(squashed(record["text"]))
        if not 0 <= found < len(rest[0]):
            lost.append(record["id"])

    assert lost == []


def test_one_version_of_a_clause_is_in_force_on_any_day() -> None:
    for contract_id in CONTRACT_IDS:
        clauses = [clause(r) for r in RECORDS if r["contract_id"] == contract_id]
        roots = {c.id: first_version(BY_ID[c.id]) for c in clauses}
        day = date(2026, 1, 1)
        while day.year == 2026:
            in_force = [roots[c.id] for c in clauses_in_force(clauses, day)]
            assert len(in_force) == len(set(in_force)), (contract_id, day)
            day += timedelta(days=1)


def test_ids_are_unique_and_replacements_are_real() -> None:
    assert len(BY_ID) == len(RECORDS)
    for record in RECORDS:
        assert record["id"] == f"{record['contract_id']}/{record['number']}"
        if record["replaces"]:
            assert BY_ID[record["replaces"]]["contract_id"] == record["contract_id"]


def test_no_two_price_clauses_say_the_same() -> None:
    lead_in = re.compile(r"^Clause \S+ is replaced by: ")
    texts = [(r["contract_id"], lead_in.sub("", r["text"])) for r in PRICES]

    assert len(texts) == len(set(texts))


def test_a_billing_name_picks_out_one_clause() -> None:
    names = [(r["contract_id"], r["billing_name"]) for r in PRICES if not r["replaces"]]

    assert len(names) == len(set(names))


@pytest.mark.parametrize(
    ("contract_id", "section", "low", "high"),
    [
        ("SH-OK", "12.", "30", "95"),  # waiting time
        ("RW-OK", "N", "10", "70"),  # container rental
        ("QB-OK", "15-", "0", "15"),  # cutting
        ("QB-OK", "16-", "0", "8"),  # edge banding
        ("QB-OK", "17-", "0", "2"),  # drilling
        ("QB-OK", "18-", "0", "8"),  # routing
    ],
)
def test_services_are_priced_as_services(
    contract_id: str, section: str, low: str, high: str
) -> None:
    prices = [
        Decimal(r["agreed_terms"]["unit_price"])
        for r in PRICES
        if r["contract_id"] == contract_id
        and BY_ID[first_version(r)]["number"].startswith(section)
    ]

    assert prices
    assert Decimal(low) <= min(prices) and max(prices) <= Decimal(high)


def test_the_amendments_include_the_hard_cases() -> None:
    changes = [(r, BY_ID[r["replaces"]]) for r in PRICES if r["replaces"]]

    assert any(old["replaces"] for _, old in changes)  # replaced twice
    assert any(terms(new).unit_price < terms(old).unit_price for new, old in changes)  # type: ignore[operator]
    assert any(
        terms(old).volume_price and not terms(new).volume_price for new, old in changes
    )


def test_the_committed_files_match_two_fresh_builds(tmp_path: Path) -> None:
    builds = [tmp_path / "first", tmp_path / "second"]
    for out in builds:
        build(out)

    for folder in ("contracts", "invoices", "truth"):
        committed = {
            f.name: f.read_bytes()
            for f in (SAMPLES / folder).iterdir()
            if not f.name.startswith("hard-")  # written by hand, not built
        }
        for out in builds:
            fresh = {f.name: f.read_bytes() for f in (out / folder).iterdir()}
            assert sorted(fresh) == sorted(committed)
            assert [name for name in fresh if fresh[name] != committed[name]] == []


def test_the_checking_code_never_sees_the_answers() -> None:
    scorers = {AI / "reading" / "score.py", AI / "checking" / "score.py"}
    sources = [AI / "main.py"]
    for folder in ("stickler", "llm", "reading", "checking", "loader"):
        sources += set((AI / folder).rglob("*.py")) - scorers
    for source in sources:
        text = source.read_text(encoding="utf-8")
        answers = r"\b(samples|truth)\b|hard-(tuning|final)"
        if source.parent.name == "loader":  # it loads the contracts from samples/
            answers = r"\btruth\b|hard-(tuning|final)"
        assert not re.search(answers, text), source
