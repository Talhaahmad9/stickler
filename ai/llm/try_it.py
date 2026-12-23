"""uv run --env-file .env.local python -m llm.try_it [--again]

Asks about one sample clause and runs the proof check on the answer.
"""

import os
import sys

import psycopg
from psycopg.rows import dict_row
from pydantic import Field

from llm.call import Prompt, ask
from llm.model import KEY_SETTING, ModelCallError
from loader.__main__ import SETTING, check_url, redact
from loader.read import LoadError
from stickler.base import Record, Text
from stickler.contracts import AgreedTerms, Clause
from stickler.proof import proof_holds

CLAUSE_ID = "SH-OK/9.14"
# Text, never a JSON number: a number can lose digits.
DIGITS = r"^\d+(\.\d+)?$"

PROMPT = Prompt(
    "try_it_clause_terms",
    "You read one clause of a supplier contract and report its price. "
    "Give the unit the price is for, as one word such as pallet; the unit price "
    "in US dollars; the quantity from which a volume price applies and that volume "
    "price, or null for both if there is none; and a quote. Write numbers as "
    "digits only, with no currency and no commas. The quote is the sentence that "
    "states the unit price, copied exactly from the clause.",
)


class ClauseAnswer(Record):
    unit: Text
    unit_price: str = Field(pattern=DIGITS)
    volume_threshold: str | None = Field(pattern=DIGITS)
    volume_price: str | None = Field(pattern=DIGITS)
    quote: Text


def read_clause(conn: psycopg.Connection) -> Clause:
    with conn.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(
            "select id, contract_id, number, page, text, valid_from, valid_to, "
            "replaces from clauses where id = %s",
            (CLAUSE_ID,),
        ).fetchone()
    if row is None:
        raise LoadError(f"clause {CLAUSE_ID} is not there: run python -m loader")
    return Clause.model_validate(row)


def main() -> int:
    url = os.environ.get(SETTING, "")
    try:
        check_url(url)
        with psycopg.connect(url, autocommit=True, connect_timeout=15) as conn:
            clause = read_clause(conn)
            answer = ask(
                PROMPT, clause.text, ClauseAnswer, conn, again="--again" in sys.argv
            )
        terms = AgreedTerms.model_validate(
            {"clause_id": clause.id, **answer.value.model_dump()}
        )
    except (LoadError, ModelCallError) as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - a traceback could show a secret
        text = redact(f"{type(error).__name__}: {error}", url)
        if key := os.environ.get(KEY_SETTING):
            text = text.replace(key, "[hidden]")
        print(text, file=sys.stderr)
        return 1
    record = answer.record
    print(answer.value.model_dump_json(indent=2))
    print(f"proof holds: {'yes' if proof_holds(terms, clause) else 'no'}")
    print(
        f"tokens: {record.input_tokens} in, {record.output_tokens} out, "
        f"{record.thinking_tokens} thinking"
    )
    print(f"time: {record.time_ms} ms")
    print(f"answer: {'reused' if answer.reused else 'new'} ({record.model_replied})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
