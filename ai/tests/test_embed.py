"""Embedding clauses, with a stand-in for Google and a real Postgres."""

import json
from datetime import date
from typing import Any

import httpx
import pytest
from psycopg import Connection
from test_llm import KEY, db, failure, quota  # noqa: F401

from llm.model import DailyLimitReached, ModelCallError
from loader.__main__ import CONTRACTS
from loader.database import save
from loader.read import Document, Loaded, LoadedClause, read
from loader.sources import SOURCES
from search import embed
from stickler.contracts import Clause, Contract
from stickler.proof import dollar_sentence

CONTRACT = Contract(
    id="C", supplier="Anyco", customer="Buyer", valid_from=date(2026, 1, 1)
)


def vector(x: float, y: float = 0.0) -> list[float]:
    """A made-up embedding: only the first two numbers matter."""
    return [x, y, *[0.0] * (embed.DIMENSIONS - 2)]


class Google:
    """Gives every text a small embedding, unless a reply is queued."""

    def __init__(self) -> None:
        self.replies: list[httpx.Response] = []
        self.requests: list[dict[str, Any]] = []
        self.urls: list[str] = []
        self.waits: list[float] = []
        self.model = embed.gemini_embeddings(
            client_args={"transport": httpx.MockTransport(self._handle)}
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.urls.append(str(request.url))
        if self.replies:
            return self.replies.pop(0)
        return embeddings(*(vector(1.0) for _ in body["requests"]))

    def embedder(self, conn: Connection) -> embed.Embedder:
        return embed.Embedder(conn, model=self.model, sleep=self.waits.append)

    def texts(self) -> list[str]:
        return [
            r["content"]["parts"][0]["text"]
            for body in self.requests
            for r in body["requests"]
        ]


def embeddings(*vectors: list[float]) -> httpx.Response:
    return httpx.Response(200, json={"embeddings": [{"values": v} for v in vectors]})


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Google:
    monkeypatch.setenv("STICKLER_GEMINI_API_KEY", KEY)
    return Google()


def clause(number: int, text: str) -> Clause:
    return Clause(
        id=f"C/{number}",
        contract_id="C",
        number=str(number),
        page=1,
        text=text,
        valid_from=date(2026, 1, 1),
    )


def loaded(*clauses: Clause) -> Loaded:
    document = Document("c.pdf", "C", "contract", date(2026, 1, 1), 1, "0" * 64)
    return Loaded(
        (CONTRACT,),
        (document,),
        tuple(LoadedClause(c, f"Heading {c.number}", "c.pdf") for c in clauses),
    )


def priced(count: int) -> list[Clause]:
    return [clause(n, f"Item {n} is USD {n}.00 per box.") for n in range(1, count + 1)]


def stored(conn: Connection) -> int:
    row = conn.execute("select count(*) from clause_embeddings").fetchone()
    assert row is not None
    return int(row[0])


def test_the_priced_clauses_are_the_ones_with_a_dollar_amount() -> None:
    clauses = read(CONTRACTS, SOURCES).clauses

    with_amount = [c for c in clauses if dollar_sentence(c.clause.text)]
    assert len(with_amount) == 1436


def test_the_two_forms_of_a_clause() -> None:
    text = "Clause 1 is replaced by: Boxes move. A box is USD 5.00. Ask first."

    assert embed.clause_text("whole", "Boxes", text) == (
        "title: Boxes | text: Boxes move. A box is USD 5.00. Ask first."
    )
    assert embed.clause_text("price", "Boxes", text) == (
        "title: Boxes | text: A box is USD 5.00."
    )


def test_one_content_per_text_and_no_task_type(
    google: Google,
    db: Connection,  # noqa: F811
) -> None:
    google.embedder(db).embed(["one", "two"])

    [url], [body] = google.urls, google.requests
    assert url.endswith("models/gemini-embedding-2:batchEmbedContents")
    assert google.texts() == ["one", "two"]
    for request in body["requests"]:
        assert request["outputDimensionality"] == 768
        assert "taskType" not in request
        assert len(request["content"]["parts"]) == 1


@pytest.mark.parametrize(
    "vectors",
    [[vector(1.0)], [vector(1.0), [1.0, 2.0]]],  # too few, the wrong size
)
def test_a_bad_reply_is_refused_and_nothing_is_saved(
    google: Google,
    db: Connection,  # noqa: F811
    vectors: list[list[float]],
) -> None:
    save(db, loaded(*priced(2)))
    google.replies = [embeddings(*vectors)]

    with pytest.raises(ModelCallError, match="expected 2 embeddings"):
        embed.embed_clauses(google.embedder(db), "whole")

    assert stored(db) == 0


def test_only_a_clause_whose_text_changed_is_embedded_again(
    google: Google,
    db: Connection,  # noqa: F811
) -> None:
    first, second = priced(2)
    free = clause(3, "Nothing here has a price.")
    save(db, loaded(first, second, free))
    assert embed.embed_clauses(google.embedder(db), "whole") == 2

    save(db, loaded(first, second, free))  # loading again keeps the embeddings
    assert embed.embed_clauses(google.embedder(db), "whole") == 0
    assert stored(db) == 2

    changed = second.model_copy(update={"text": "Item 2 is USD 9.00 per box."})
    save(db, loaded(first, changed, free))
    assert embed.embed_clauses(google.embedder(db), "whole") == 1
    assert google.texts()[2:] == [
        "title: Heading 2 | text: Item 2 is USD 9.00 per box."
    ]


def test_a_stopped_run_continues(
    google: Google,
    db: Connection,  # noqa: F811
) -> None:
    save(db, loaded(*priced(25)))
    google.replies = [embeddings(*[vector(1.0)] * 20), failure(400)]

    with pytest.raises(ModelCallError):
        embed.embed_clauses(google.embedder(db), "whole")
    assert stored(db) == 20

    assert embed.embed_clauses(google.embedder(db), "whole") == 5
    assert stored(db) == 25
    assert len(google.requests[-1]["requests"]) == 5


def test_a_busy_google_is_sent_the_batch_again(
    google: Google,
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [failure(503)]

    google.embedder(db).embed(["one"])

    assert (len(google.requests), google.waits) == (2, [5])


def used(conn: Connection) -> list[tuple[Any, ...]]:
    return conn.execute(
        "select day = (now() at time zone 'America/Los_Angeles')::date, texts "
        "from embedding_usage order by day"
    ).fetchall()


def test_the_day_stops_at_980_and_the_next_pacific_day_starts_again(
    google: Google,
    db: Connection,  # noqa: F811
) -> None:
    save(db, loaded(*priced(25)))
    db.execute(
        "insert into embedding_usage (day, texts, requests) values "
        "((now() at time zone 'America/Los_Angeles')::date, 960, 48)"
    )

    with pytest.raises(DailyLimitReached, match="5 clauses still to embed"):
        embed.embed_clauses(google.embedder(db), "whole")
    assert (used(db), stored(db), len(google.requests)) == ([(True, 980)], 20, 1)

    db.execute("update embedding_usage set day = day - 1")  # as if it were tomorrow
    assert embed.embed_clauses(google.embedder(db), "whole") == 5
    assert used(db) == [(False, 980), (True, 5)]


def test_google_saying_the_day_is_used_up_stops_for_the_day(
    google: Google,
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [failure(429, quota("EmbedContentRequestsPerDay-FreeTier"))]

    with pytest.raises(DailyLimitReached, match="daily limit"):
        google.embedder(db).embed(["one"])
    with pytest.raises(DailyLimitReached):
        google.embedder(db).embed(["one"])

    assert (len(google.requests), google.waits) == (1, [])
