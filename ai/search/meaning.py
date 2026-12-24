"""Ranks a line's clauses by meaning: the closest embeddings first.

The caller gives only the clauses in force on the line's date for its contract, so
that filter always comes before the ranking. Line text is data, never
instructions.
"""

from collections.abc import Callable, Sequence
from itertools import batched

from llm.call import sha256
from loader.read import LoadError
from search.embed import BATCH, COMMAND, MODEL, Embedder, missing_clauses
from stickler.contracts import Clause
from stickler.invoices import InvoiceLine
from stickler.proof import dollar_sentence


def line_text(line: InvoiceLine) -> str:
    """A line as it is embedded: no quantity, price or amount."""
    words = (line.description, line.unit, line.item_code)
    return f"task: search result | query: {' '.join(filter(None, words))}"


def embed_lines(embedder: Embedder, texts: Sequence[str]) -> None:
    """Saves the embedding of each text that has none, so it is sent once."""
    conn = embedder.conn
    rows = conn.execute(
        "select text_sha256 from line_embeddings "
        "where model = %s and text_sha256 = any(%s)",
        (MODEL, [sha256(text) for text in texts]),
    ).fetchall()
    have = {row[0] for row in rows}
    missing = [text for text in dict.fromkeys(texts) if sha256(text) not in have]
    for batch in batched(missing, BATCH):
        vectors = embedder.embed(batch)
        with conn.transaction():
            conn.cursor().executemany(
                "insert into line_embeddings (text_sha256, model, embedding) "
                "values (%s, %s, %s::public.vector)",
                [
                    (sha256(text), MODEL, str(vector))
                    for text, vector in zip(batch, vectors, strict=True)
                ],
            )


def ranker(
    embedder: Embedder, form: str, top: int
) -> Callable[[Sequence[Clause], Sequence[InvoiceLine]], dict[int, tuple[Clause, ...]]]:
    """A search that gives each line its `top` closest priced clauses."""
    conn = embedder.conn
    stale = {clause_id for clause_id, _ in missing_clauses(conn, form)}

    def search(
        clauses: Sequence[Clause], lines: Sequence[InvoiceLine]
    ) -> dict[int, tuple[Clause, ...]]:
        priced = {c.id: c for c in clauses if dollar_sentence(c.text) is not None}
        # A clause left out would be missed without anyone knowing.
        if waiting := stale & priced.keys():
            raise LoadError(
                f"{len(waiting)} clauses have no embedding; run: "
                f"{COMMAND} --form {form}"
            )
        texts = {line.line_number: line_text(line) for line in lines}
        embed_lines(embedder, list(texts.values()))
        ranked = {}
        for number, text in texts.items():
            # Compared with every one of them: too few to need an index.
            rows = conn.execute(
                "select clause_id from clause_embeddings "
                "where model = %s and form = %s and clause_id = any(%s) "
                "order by embedding operator(public.<=>) (select embedding from "
                "line_embeddings where text_sha256 = %s and model = %s), clause_id "
                "limit %s",
                (MODEL, form, list(priced), sha256(text), MODEL, top),
            ).fetchall()
            ranked[number] = tuple(priced[row[0]] for row in rows)
        return ranked

    return search
