"""The scoring command, with a stand-in for Google and a real Postgres."""

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from psycopg import Connection, errors
from test_checking import STORED, form, forms, invoice, line
from test_llm import Google, db, failure, google, reply  # noqa: F401
from test_reading import answered, pdf

from checking import score
from checking.methods import METHODS, Ranking
from checking.pipeline import Call, check_file, check_lines
from llm.call import CallRecord, Result
from llm.model import ModelCallError
from loader.__main__ import CONTRACTS
from loader.database import MIGRATIONS, migrate, save
from loader.read import LoadError, read
from loader.sources import SOURCES
from reading import read as reading
from reading.score import tuning
from stickler.findings import Finding, Outcome, ReviewReason

LOADED = read(CONTRACTS, SOURCES)


def row(right: str | None, listed: tuple[str, ...], **change: Any) -> score.Row:
    values = {"seen": frozenset(listed), "ranked": listed, **change}
    return score.Row("hard", "X", "C", 1, right, **values)


def test_the_search_score_counts_how_high_the_right_clause_came() -> None:
    ranked = tuple(f"C/{n}" for n in range(1, 13))
    rows = [
        row("C/1", ranked),
        row("C/4", ranked),
        row("C/7", ranked),
        row("C/99", ranked),  # not found at all
        row(None, ranked),  # no clause: left out
    ]

    assert score.search_score(rows) == "1 / 2 / 3 of 4"


def test_the_baseline_is_shown_everything() -> None:
    rows = [row("C/1", (), ranked=None, seen=frozenset({"C/1"})), row(None, ())]

    assert score.search_score(rows) == "all shown (1 of 1)"


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        # An honest quote from the wrong clause: the proof can't catch it.
        ({"clause_id": "C/2", "quote": STORED.clauses[1].text, "unit_price": "8.00"},
         (1, 0, 1)),
        (dict.fromkeys(("clause_id", "quote", "unit", "unit_price")), (1, 1, 0)),
    ],
)  # fmt: skip
def test_a_miss_ends_safely_or_not(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    choice: dict[str, Any],
    expected: tuple[int, int, int],
) -> None:
    def gadgets_only(clauses: Any, lines: Any) -> Ranking:
        return {x.line_number: [c for c in clauses if c.id == "C/2"] for x in lines}

    google.replies = [forms(form(1, **choice))]
    report = check_lines(
        invoice(line(1)), STORED, db, model=google.model, search=gadgets_only
    )
    number = report.findings[0].line_number
    one = score.Row(
        "hard",
        "X",
        "C",
        number,
        "C/1",
        report.findings[0],
        report.ranked[number],
        report.seen[number],
    )

    assert score.misses([one]) == expected
    assert score.confidently_wrong(one) == (expected[2] == 1)
    assert b"A widget is" not in google.requests[0].content  # really not shown


def call(tokens_in: int, out: int, thinking: int) -> Call:
    digest = "0" * 64
    record = CallRecord(
        digest,
        "p",
        digest,
        "m",
        "m",
        {},
        tokens_in,
        out,
        thinking,
        1500,
        Result.ACCEPTED,
        "{}",
    )
    return Call(record, reused=False)


def test_the_cost_is_tokens_at_the_listed_prices() -> None:
    calls = [call(1_000_000, 100_000, 100_000), call(500_000, 0, 0)]

    assert score.cost(calls) == Decimal("0.25")  # 1.5M x 0.10 + 0.2M x 0.50


def matched(number: int) -> score.Row:
    finding = Finding(line_number=number, outcome=Outcome.MATCHES, clause_id="C/1")
    return score.Row("invoice", "1", "C", number, "C/1", finding, ranked=None)


def test_a_run_is_saved_whole_or_not_at_all(db: Connection) -> None:  # noqa: F811
    with pytest.raises(errors.UniqueViolation):
        score.save_run(db, "baseline", [["a", "1"]], [matched(1), matched(1)])
    assert db.execute("select count(*) from runs").fetchone() == (0,)

    score.save_run(db, "baseline", [["a", "1"]], [matched(1), matched(2)])
    save(db, LOADED)
    save(db, LOADED)  # loading again keeps the runs

    assert db.execute("select count(*), count(shown) from findings").fetchone() == (
        2,
        0,
    )


def test_two_methods_are_printed_side_by_side(db: Connection) -> None:  # noqa: F811
    score.save_run(db, "keywords", [["lines right", "1 of 9"]], [])
    score.save_run(db, "keywords", [["lines right", "7 of 9"], ["misses", "2"]], [])

    table = score.compared(db, "baseline", [["lines right", "9 of 9"]])

    assert [re.split(r"\s{2,}", x.strip()) for x in table.splitlines()] == [
        ["baseline", "keywords"],
        ["lines right", "9 of 9", "7 of 9"],
        ["misses", "-", "2"],
    ]


def test_an_existing_database_gets_the_new_tables_and_keeps_its_calls(
    conn: Connection, tmp_path: Path
) -> None:
    for name in ("0001_contracts_and_clauses.sql", "0002_model_calls.sql"):
        (tmp_path / name).write_bytes((MIGRATIONS / name).read_bytes())
    migrate(conn, tmp_path)
    conn.execute(
        "insert into model_calls (key, prompt_name, instructions_sha256, "
        "model_requested, model_replied, settings, input_tokens, output_tokens, "
        "thinking_tokens, time_ms, result, raw_answer) values "
        "(repeat('0', 64), 'p', repeat('0', 64), 'm', 'm', '{}', 1, 1, 1, 1, "
        "'accepted', '{}')"
    )

    migrate(conn)

    assert conn.execute("select count(*) from model_calls").fetchone() == (1,)
    assert conn.execute("select count(*) from runs").fetchone() == (0,)


def request_text(request: httpx.Request) -> str:
    return str(json.loads(request.content)["contents"][0]["parts"][0]["text"])


def data_of(request: httpx.Request) -> dict[str, Any]:
    text = request_text(request).split("\n", 1)[1].rsplit("\n", 1)[0]
    data: dict[str, Any] = json.loads(text)
    return data


def test_a_whole_run_twice(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save(db, LOADED)
    number = "TF108233"
    [entry] = tuning([number])
    monkeypatch.setattr(score, "tuning", lambda numbers: [entry])
    opened: list[str] = []
    real = Path.read_text

    def read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        opened.append(f"{path.parent.name}/{path.name}")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    # The reading, then answers that don't fit, so no clause choice is reused.
    google.replies = [reply(json.dumps(answered(number)))]
    wait = google.waits.append  # never wait for the real limits

    score.score(db, METHODS["baseline"], False, model=google.model, sleep=wait)
    first = len(google.requests)
    score.score(db, METHODS["baseline"], True, model=google.model, sleep=wait)

    asks = reading.PROMPT.instructions
    readings = [
        r for r in google.requests if asks in r.content.decode("unicode_escape")
    ]
    assert len(readings) == 1 and len(google.requests) == 2 * first - 1
    choosing = [r for r in google.requests if r not in readings]
    hard = [x for r in choosing for x in data_of(r)["lines"] if x["item_code"] == ""]
    assert len(hard) == 80  # 40 in each run
    assert all(len(data_of(r)["lines"]) <= 10 for r in choosing)
    for request in choosing:
        assert not re.search(r"H[TF]\d\d", request_text(request))
        assert all(
            set(x) == {"line_number", "item_code", "description", "unit"}
            for x in data_of(request)["lines"]
        )
    assert "hard-lines/tuning.json" in opened
    assert not [name for name in opened if "final" in name]
    assert db.execute("select count(*) from runs").fetchone() == (2,)
    assert db.execute(
        "select count(*) from findings where source = 'hard' and shown is null"
    ).fetchone() == (80,)
    assert "hard: right clause chosen" in capsys.readouterr().out


def test_again_reuses_the_saved_reading(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [reply(json.dumps(answered("TF108233")))]
    check_file(pdf("TF108233"), db, model=google.model)
    since = score.run_start(db, "baseline", again=True, resume=False)

    report = check_file(pdf("TF108233"), db, since=since, model=google.model)

    assert len(google.requests) == 1
    assert [c.reused for c in report.calls] == [True]


def test_a_final_hard_line_or_invoice_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def touched(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("something was opened")

    monkeypatch.setattr(score, "connected", touched)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", touched)
        with pytest.raises(LoadError, match="step 17"):
            score.hard_lines("final")

    monkeypatch.setattr("sys.argv", ["score", "baseline", "SH-7304", "SH-7480"])
    assert score.main() == 1
    assert "not a tuning invoice, so not read: SH-7480" in capsys.readouterr().err


def test_a_wrong_line_is_listed() -> None:
    finding = Finding(
        line_number=1, outcome=Outcome.NEEDS_REVIEW, reason=ReviewReason.NO_CLAUSE
    )
    wrong = score.Row("hard", "X", "C", 1, "C/1", finding, usable=True)

    assert score.wrong_lines([wrong]) == ["X: chose none, right is C/1; needs_review"]


def test_the_invoice_answers_count_each_kind_of_miss() -> None:
    key = {"reason": None, "clause_id": "C/1", "overcharge_amount": None}
    matches = Finding(line_number=1, outcome=Outcome.MATCHES, clause_id="C/1")
    over = Finding(
        line_number=1,
        outcome=Outcome.OVERCHARGE,
        clause_id="C/1",
        quote="q",
        amount=Decimal("2.00"),
    )
    failed = Finding(
        line_number=1,
        outcome=Outcome.NEEDS_REVIEW,
        reason=ReviewReason.PROOF_FAILED,
        clause_id="C/1",
    )
    wanted_over = key | {"outcome": "overcharge", "overcharge_amount": "2.00"}
    wanted_match = key | {"outcome": "matches"}
    rows = [
        score.Row("invoice", "1", "C", 1, "C/1", got, expected=expected)
        for got, expected in (
            (over, wanted_over),  # found
            (matches, wanted_over),  # missed
            (over, wanted_match),  # false
            (failed, wanted_match),  # needless
            (None, wanted_match),  # never checked
        )
    ]

    assert [value for _, value in score.invoice_answers(rows)] == [
        "1 of 5",
        "4 of 5",
        "1 of 2",
        "1",
        "1",
    ]


def test_confident_and_held_back_lines_are_counted() -> None:
    matches = Finding(line_number=1, outcome=Outcome.MATCHES, clause_id="C/1")
    failed = Finding(
        line_number=1,
        outcome=Outcome.NEEDS_REVIEW,
        reason=ReviewReason.PROOF_FAILED,
        clause_id="C/1",
    )
    where_none_is_right = score.Row("hard", "X", "C", 1, None, matches)
    held = score.Row("hard", "Y", "C", 1, "C/1", failed, chosen="C/1", usable=True)

    assert score.confidently_wrong(where_none_is_right)
    assert not score.confidently_wrong(held)
    assert score.held_back([where_none_is_right, held]) == [held]


def findings_of_last_run(conn: Connection) -> list[tuple[Any, ...]]:
    return conn.execute(
        "select source, ref, line_number, outcome, reason, clause_id, quote, "
        "agreed_amount, overcharge from findings "
        "where run_id = (select max(id) from runs) order by 1, 2, 3"
    ).fetchall()


def totals_of_last_run(conn: Connection) -> list[list[str]]:
    row = conn.execute("select totals from runs order by id desc limit 1").fetchone()
    assert row is not None
    return [x for x in row[0] if "request time" not in x[0]]  # the clock's, not ours


def test_a_stopped_run_resumes_with_the_same_scores(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save(db, LOADED)
    [entry] = tuning(["TF108233"])
    monkeypatch.setattr(score, "tuning", lambda numbers: [entry])
    none = dict.fromkeys(("clause_id", "quote", "unit", "unit_price"))
    # Every other answer is accepted; the rest don't fit and are rejected.
    answers = [forms(form(1, **none)), reply("no")] * 50

    def run(*replies: httpx.Response, again: bool, resume: bool = False) -> int:
        before = len(google.requests)
        google.replies = list(replies)
        score.score(
            db,
            METHODS["baseline"],
            again,
            resume=resume,
            model=google.model,
            sleep=google.waits.append,
        )
        return len(google.requests) - before

    read_first = reply(json.dumps(answered("TF108233")))
    every = run(read_first, *answers, again=True) - 1
    unbroken = findings_of_last_run(db), totals_of_last_run(db)
    half = every // 2
    assert half > 1  # so both an accepted and a rejected answer come before the stop

    with pytest.raises(ModelCallError):
        run(*answers[:half], failure(400), again=True)

    assert db.execute("select count(*) from runs").fetchone() == (1,)
    assert "checking.score baseline --resume" in capsys.readouterr().err
    assert run(*answers[half:], again=False, resume=True) == every - half
    assert (findings_of_last_run(db), totals_of_last_run(db)) == unbroken
    assert db.execute("select count(*) from unfinished_runs").fetchone() == (0,)

    sent_so_far = len(google.requests)
    with pytest.raises(LoadError, match="nothing sent"):
        run(again=False, resume=True)
    assert len(google.requests) == sent_so_far


def test_a_run_cannot_be_both_new_and_resumed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["score", "baseline", "--again", "--resume"])

    assert score.main() == 1
    assert "--resume" in capsys.readouterr().err
