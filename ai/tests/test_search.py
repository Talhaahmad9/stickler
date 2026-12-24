"""Search by meaning, with small made-up embeddings and a real Postgres."""

import json
from datetime import date
from typing import Any

import pytest
from langchain_core.embeddings import Embeddings
from psycopg import Connection
from test_checking import form, forms, invoice, line, sent
from test_llm import Google, db, google, reply  # noqa: F401
from test_reading import answered

from checking import score
from checking.methods import METHODS
from checking.pipeline import Stored, check_lines, definitions
from llm.call import sha256
from loader.__main__ import CONTRACTS
from loader.database import save
from loader.read import Document, Loaded, LoadedClause, LoadError, read
from loader.sources import SOURCES
from reading.score import tuning
from search import embed, meaning
from stickler.contracts import Clause, Contract
from stickler.in_force import clauses_in_force

LOADED = read(CONTRACTS, SOURCES)


class Fake(Embeddings):
    """An embedding from the first marker found in a text: the closer its number
    is to 0, the closer it is to every line."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.sent += texts
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        away = next((n for n in range(1, 10) if f"mark{n}" in text), 0)
        return [1.0, float(away), *[0.0] * (embed.DIMENSIONS - 2)]


def clause(number: str, text: str, contract: str = "C", **change: Any) -> Clause:
    return Clause.model_validate(
        {
            "id": f"{contract}/{number}",
            "contract_id": contract,
            "number": number,
            "page": 1,
            "text": text,
            "valid_from": date(2026, 1, 1),
            **change,
        }
    )


def price(mark: int) -> str:
    return f"A widget mark{mark} is USD 5.00 per box."


OURS = (
    clause("1.1", "A box holds widgets. mark0"),  # a definition
    clause("2.1", price(3)),
    clause("2.2", price(1)),
    clause("2.3", price(2)),
    clause("2.4", price(0), valid_from=date(2026, 7, 1)),  # closest, but later
    clause("2.5", "Nothing here is priced. mark0"),
)
THEIRS = (clause("2.1", price(0), "D"),)  # closest, but another supplier's


def keep(conn: Connection) -> Stored:
    contracts = [
        Contract(id=name, supplier=name, customer="Buyer", valid_from=date(2026, 1, 1))
        for name in ("C", "D")
    ]
    documents = [
        Document(f"{name}.pdf", name, "contract", date(2026, 1, 1), 1, "0" * 64)
        for name in ("C", "D")
    ]
    clauses = [
        LoadedClause(c, f"Heading {c.number}", f"{c.contract_id}.pdf")
        for c in (*OURS, *THEIRS)
    ]
    save(conn, Loaded(tuple(contracts), tuple(documents), tuple(clauses)))
    anyco = contracts[0].model_copy(update={"supplier": "Anyco"})
    return Stored(anyco, OURS, {c.id: "Heading" for c in OURS})


def embedded(conn: Connection) -> tuple[embed.Embedder, Fake]:
    fake = Fake()
    embedder = embed.Embedder(conn, model=fake, sleep=lambda seconds: None)
    embed.embed_clauses(embedder, "whole")
    fake.sent.clear()
    return embedder, fake


def test_the_closest_of_those_in_force_comes_first(
    db: Connection,  # noqa: F811
) -> None:
    keep(db)
    embedder, _ = embedded(db)
    in_force = clauses_in_force(OURS, date(2026, 3, 1))

    ranked = meaning.ranker(embedder, "whole", 10)(in_force, [line(1)])

    assert [c.id for c in ranked[1]] == ["C/2.2", "C/2.3", "C/2.1"]


def test_definitions_are_shown_and_never_ranked(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    stored = keep(db)
    embedder, _ = embedded(db)
    search = meaning.ranker(embedder, "whole", 1)
    google.replies = [forms(form(1, clause_id="C/2.2", unit_price="5.00"))]

    report = check_lines(
        invoice(line(1)), stored, db, model=google.model, search=search
    )

    assert report.ranked[1] == ("C/2.2",)
    [data] = sent(google)
    assert [c["id"] for c in data["clauses"]] == ["C/1.1", "C/2.2"]


def test_each_contracts_definitions_are_its_first_section() -> None:
    found = []
    for source in SOURCES:
        mine = [
            c.clause
            for c in LOADED.clauses
            if c.clause.contract_id == source.contract_id
        ]
        ids = definitions(mine)
        found.append([c.number for c in mine if c.id in ids])

    assert sorted(found) == sorted(
        [
            [f"A{n}" for n in range(1, 7)],
            [f"1.{n}" for n in range(1, 7)],
            [f"1-0{n}" for n in range(1, 7)],
            [f"1.1.{n}" for n in range(1, 7)],
        ]
    )


def test_a_line_is_embedded_once_and_without_its_numbers(
    db: Connection,  # noqa: F811
) -> None:
    keep(db)
    embedder, fake = embedded(db)
    search = meaning.ranker(embedder, "whole", 10)
    asked = [line(1, quantity="77", unit_price="4.3219"), line(2, item_code="W-1")]

    search(OURS, asked)
    search(OURS, asked)

    assert fake.sent == ["task: search result | query: widget box W-1"]
    assert meaning.line_text(line(1, item_code="")) == (
        "task: search result | query: widget box"
    )


def test_a_clause_with_no_present_embedding_stops_the_search(
    db: Connection,  # noqa: F811
) -> None:
    keep(db)
    embedder, _ = embedded(db)
    db.execute(
        "update clause_embeddings set text_sha256 = %s where clause_id = 'C/2.1'",
        (sha256("an older text"),),
    )

    with pytest.raises(LoadError, match="1 clauses have no embedding"):
        meaning.ranker(embedder, "whole", 10)(OURS, [line(1)])


def test_search_only_asks_no_model(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save(db, LOADED)
    [entry] = tuning(["TF108233"])
    monkeypatch.setattr(score, "tuning", lambda numbers: [entry])
    fake = Fake()
    embedder = embed.Embedder(db, model=fake, sleep=lambda seconds: None)
    embed.embed_clauses(embedder, "whole", "TF-OK")
    google.replies = [reply(json.dumps(answered("TF108233")))]

    score.search_only(
        db,
        METHODS["meaning"],
        "whole",
        "TF-OK",
        model=google.model,
        sleep=lambda seconds: None,
        embeddings=fake,
    )

    assert len(google.requests) == 1  # the reading of the invoice, nothing else
    assert db.execute("select count(*) from runs").fetchone() == (0,)
    printed = capsys.readouterr().out
    assert "both: search 1st / top 5 / top 10:" in printed
    assert "right clause not in the first 10:" in printed
