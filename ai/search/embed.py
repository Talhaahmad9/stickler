"""uv run --env-file .env.local python -m search.embed [--contract ID] [--form NAME]

Embeds the priced clauses that have no embedding for their present text, a batch
at a time, so a stopped run goes on where it was. Clause text is data, never
instructions.
"""

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from itertools import batched
from typing import Any

from google.genai.types import EmbedContentConfig, HttpOptions
from langchain_core.embeddings import Embeddings
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_google_genai._common import GoogleGenerativeAIError
from psycopg import Connection

from llm.call import sha256
from llm.model import (
    BUSY_WAITS,
    TIMEOUT_SECONDS,
    DailyLimitReached,
    ModelCallError,
    TokenBudget,
    api_key,
    describe,
    wait_for_rate_limit,
)
from reading.score import connected
from stickler.contracts import REPLACES
from stickler.proof import dollar_sentence

MODEL = "gemini-embedding-2"
DIMENSIONS = 768
BATCH = 20
# Under the free tier's 100 requests and 30,000 tokens a minute, and 1,000 a day.
PER_MINUTE = 90
TOKENS_PER_MINUTE = 25_000
PER_DAY = 980
# What the per minute and per day limits count: "texts", or "requests" (batches)
# once AI Studio shows that a batch is one request.
COUNTED = "texts"
TODAY = "(now() at time zone 'America/Los_Angeles')::date"  # Google's day
COMMAND = "uv run --env-file .env.local python -m search.embed"

FORMS = ("whole", "price")
# The one the search uses: it found as many right clauses in the first 5 and 10 as
# "whole" on Skelderwick, and is shorter.
FORM = "price"


class _Gemini(GoogleGenerativeAIEmbeddings):
    def _build_config(
        self,
        *,
        task_type: str | None = None,
        title: str | None = None,
        output_dimensionality: int | None = None,
    ) -> EmbedContentConfig:
        """The library always sends a task_type, which this model can't take: the
        task goes in the text. It also has no timeout, so one is set here."""
        return EmbedContentConfig(
            output_dimensionality=DIMENSIONS,
            http_options=HttpOptions(timeout=TIMEOUT_SECONDS * 1000),
        )


def gemini_embeddings(**extra: Any) -> GoogleGenerativeAIEmbeddings:
    return _Gemini(model=MODEL, api_key=api_key(), **extra)


class Embedder:
    """Sends one batch at a time, within the free limits."""

    def __init__(
        self,
        conn: Connection,
        *,
        model: Embeddings | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.conn = conn
        self.model = model
        self.sleep = sleep
        # shortcut: the minute is counted per process, so two commands run back to
        # back can pass it. Google then asks for a wait, and it is waited once.
        self.per_minute = TokenBudget(PER_MINUTE)
        self.tokens = TokenBudget(TOKENS_PER_MINUTE)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """At most BATCH texts, one embedding each, or an error."""
        if not 0 < len(texts) <= BATCH:
            raise ValueError(f"a batch holds 1 to {BATCH} texts, not {len(texts)}")
        model = self.model = self.model or gemini_embeddings()
        busy_waits = iter(BUSY_WAITS)
        rate_limited = False
        while True:
            self._count(len(texts))
            self.per_minute.spend(len(texts) if COUNTED == "texts" else 1, self.sleep)
            # About 3 characters a token, as for the other model.
            self.tokens.spend(sum(map(len, texts)) // 3, self.sleep)
            try:
                vectors = model.embed_documents(list(texts))
            except GoogleGenerativeAIError as error:
                cause = error.__cause__
                code = getattr(cause, "code", None)
                timed_out = any(
                    c.__name__ == "TimeoutException" for c in type(cause).__mro__
                )
                wait = None
                if code == 429 and not rate_limited:
                    rate_limited = True
                    try:
                        wait = wait_for_rate_limit(error)  # type: ignore[arg-type]
                    except DailyLimitReached:
                        self.conn.execute(
                            "update embedding_usage set refused = true "
                            f"where day = {TODAY}"
                        )
                        raise
                elif timed_out or (isinstance(code, int) and code >= 500):
                    wait = next(busy_waits, None)
                if wait is None:
                    raise ModelCallError(f"failed: {describe(error)}") from None
                print(f"sending again in {wait:.0f} s: {describe(error)}", flush=True)
                self.sleep(wait)
                continue
            if len(vectors) != len(texts) or any(
                len(vector) != DIMENSIONS for vector in vectors
            ):
                raise ModelCallError(
                    f"expected {len(texts)} embeddings of {DIMENSIONS} numbers, got "
                    f"{len(vectors)} of {sorted({len(v) for v in vectors})}"
                )
            return vectors

    def _count(self, texts: int) -> None:
        """Counts a batch before it is sent, or refuses it."""
        row = self.conn.execute(
            "insert into embedding_usage as u (day, texts, requests) "
            f"values ({TODAY}, %s, 1) on conflict (day) do update set "
            "texts = u.texts + excluded.texts, requests = u.requests + 1 "
            f"where not u.refused and u.{COUNTED} + excluded.{COUNTED} <= %s "
            "returning day",
            (texts, PER_DAY),
        ).fetchone()
        if row is None:
            raise DailyLimitReached(
                f"the day's limit is reached ({PER_DAY} {COUNTED}, or Google said "
                "so); it starts again at midnight Pacific time"
            )


def clause_text(form: str, heading: str, text: str) -> str:
    """A clause as it is embedded: its text as the model sees it, or only the
    sentence with the price."""
    text = REPLACES.sub("", text)
    if form == "price":
        text = dollar_sentence(text) or text
    return f"title: {heading} | text: {text}"


def priced_clauses(
    conn: Connection, form: str, contract_id: str | None = None
) -> dict[str, str]:
    """Each clause that states a dollar amount, by ID, as it is embedded."""
    rows = conn.execute(
        "select id, heading, text from clauses "
        "where %(id)s::text is null or contract_id = %(id)s order by id",
        {"id": contract_id},
    ).fetchall()
    return {
        clause_id: clause_text(form, heading, text)
        for clause_id, heading, text in rows
        if dollar_sentence(text) is not None
    }


def missing_clauses(
    conn: Connection, form: str, contract_id: str | None = None
) -> list[tuple[str, str]]:
    """The priced clauses with no embedding for their present text."""
    have: dict[str, str] = dict(
        conn.execute(
            "select clause_id, text_sha256 from clause_embeddings "
            "where model = %s and form = %s",
            (MODEL, form),
        ).fetchall()
    )
    return [
        (clause_id, text)
        for clause_id, text in priced_clauses(conn, form, contract_id).items()
        if have.get(clause_id) != sha256(text)
    ]


def save_clauses(
    embedder: Embedder, form: str, batch: Sequence[tuple[str, str]]
) -> None:
    vectors = embedder.embed([text for _, text in batch])
    with embedder.conn.transaction():
        embedder.conn.cursor().executemany(
            "insert into clause_embeddings "
            "(clause_id, model, form, text_sha256, embedding) "
            "values (%s, %s, %s, %s, %s::public.vector) "
            "on conflict (clause_id, model, form) do update set "
            "text_sha256 = excluded.text_sha256, embedding = excluded.embedding",
            [
                (clause_id, MODEL, form, sha256(text), str(vector))
                for (clause_id, text), vector in zip(batch, vectors, strict=True)
            ],
        )


def embed_clauses(embedder: Embedder, form: str, contract_id: str | None = None) -> int:
    """Embeds what is missing, saving each batch. Returns how many."""
    missing = missing_clauses(embedder.conn, form, contract_id)
    done = 0
    for batch in batched(missing, BATCH):
        try:
            save_clauses(embedder, form, batch)
        except DailyLimitReached as error:
            flags = f" --contract {contract_id}" if contract_id else ""
            raise DailyLimitReached(
                f"{error}\n{len(missing) - done} clauses still to embed. Continue "
                f"with: {COMMAND}{flags} --form {form}"
            ) from None
        done += len(batch)
        print(f"{done} of {len(missing)} clauses embedded", flush=True)
    return done


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m search.embed")
    parser.add_argument("--contract", help="only this contract's clauses")
    parser.add_argument("--form", choices=FORMS, default=FORM)
    args = parser.parse_args()

    def work(conn: Connection) -> None:
        started = time.monotonic()
        done = embed_clauses(Embedder(conn), args.form, args.contract)
        row = conn.execute(
            f"select texts, requests from embedding_usage where day = {TODAY}"
        ).fetchone()
        texts, requests = row or (0, 0)
        print(
            f"{done} clauses embedded in {time.monotonic() - started:.0f} s\n"
            f"today (Pacific): {texts} texts in {requests} requests"
        )

    return connected(work)


if __name__ == "__main__":
    sys.exit(main())
