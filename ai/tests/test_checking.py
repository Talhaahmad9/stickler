"""The first complete check, with a stand-in for Google and a made-up contract."""

import json
from datetime import date
from typing import Any

import pytest
from psycopg import Connection
from test_llm import Google, db, failure, google, quota, reply  # noqa: F401
from test_reading import answered, pdf

from checking.pipeline import Report, Stored, check_file, check_lines, find_contract
from llm.model import ModelCallError
from loader.database import save
from loader.read import Document, Loaded, LoadedClause
from stickler.contracts import Clause, Contract
from stickler.findings import Outcome, ReviewReason
from stickler.invoices import Invoice, InvoiceLine

CONTRACT = Contract(
    id="C", supplier="Anyco", customer="Buyer", valid_from=date(2026, 1, 1)
)


def clause(number: str, text: str, start: int, replaces: str | None = None) -> Clause:
    return Clause(
        id=f"C/{number}",
        contract_id="C",
        number=number,
        page=1,
        text=text,
        valid_from=date(2026, start, 1),
        replaces=replaces,
    )


CLAUSES = (
    clause("1", "A widget is USD 5.00 per box.", 1),
    clause("2", "A gadget is USD 8.00 per box.", 1),
    clause("3", "A widget is USD 6.00 per box.", 7, replaces="C/1"),
)
STORED = Stored(CONTRACT, CLAUSES, {c.id: f"Heading {c.number}" for c in CLAUSES})


def line(number: int, **change: Any) -> InvoiceLine:
    values = {
        "line_number": number,
        "item_code": f"W-{number}",
        "description": "widget",
        "quantity": "2",
        "unit": "box",
        "unit_price": "5.00",
        "printed_amount": "10.00",
        "service_date": "2026-03-01",
    }
    return InvoiceLine.model_validate({**values, **change})


def invoice(*lines: InvoiceLine) -> Invoice:
    return Invoice(
        invoice_number="1",
        supplier="Anyco",
        customer="Buyer",
        invoice_date=date(2026, 8, 1),
        lines=lines,
    )


def form(number: int, **change: Any) -> dict[str, Any]:
    return {
        "line_number": number,
        "clause_id": "C/1",
        "quote": "A widget is USD 5.00 per box.",
        "unit": "box",
        "unit_price": "5.00",
        "volume_threshold": None,
        "volume_price": None,
        "conversion": None,
        **change,
    }


def forms(*given: dict[str, Any]) -> Any:
    return reply(json.dumps({"lines": list(given)}))


def sent(google: Google) -> list[dict[str, Any]]:  # noqa: F811
    """The data of each request, without the tags around it."""
    return [
        json.loads(
            json.loads(request.content)["contents"][0]["parts"][0]["text"]
            .split("\n", 1)[1]
            .rsplit("\n", 1)[0]
        )
        for request in google.requests
    ]


def checked(google: Google, db: Connection, *lines: InvoiceLine) -> Report:  # noqa: F811
    return check_lines(
        invoice(*lines), STORED, db, model=google.model, sleep=google.waits.append
    )


def results(report: Report) -> list[tuple[str, str | None]]:
    return [(f.outcome, f.reason) for f in report.findings]


MATCH = (Outcome.MATCHES, None)
FAILED = (Outcome.NEEDS_REVIEW, ReviewReason.PROOF_FAILED)


def test_a_line_with_a_clause_and_a_line_without(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    empty = dict.fromkeys(("clause_id", "quote", "unit", "unit_price"))
    google.replies = [forms(form(1), form(2, **empty))]

    report = checked(google, db, line(1, printed_amount="12.00"), line(2))

    assert results(report) == [
        (Outcome.OVERCHARGE, None),
        (Outcome.NEEDS_REVIEW, ReviewReason.NO_CLAUSE),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"clause_id": "C/3", "quote": "A widget is USD 6.00 per box."},  # from July
        {"clause_id": "C/9"},
        {"unit_price": "7.00"},  # no sentence states it
        {"unit_price": None},
        {"unit_price": "1,5"},
        {"unit": " "},
        {"clause_id": None},  # no clause, yet a price
        {"volume_threshold": "10"},
        {"conversion": {"other_unit": "crate", "factor": None}},
    ],
)
def test_an_unusable_form_spoils_only_its_own_line(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    change: dict[str, Any],
) -> None:
    google.replies = [forms(form(1, **change), form(2))]

    assert results(checked(google, db, line(1), line(2))) == [FAILED, MATCH]


def test_a_field_left_out_and_empty_text_for_nothing(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    short = form(1)
    del short["unit_price"]
    blank = form(2, volume_threshold="", volume_price="")
    blank["conversion"] = {"other_unit": "", "factor": None}
    google.replies = [forms(short, blank)]

    assert results(checked(google, db, line(1), line(2))) == [FAILED, MATCH]


def test_a_missing_line(google: Google, db: Connection) -> None:  # noqa: F811
    google.replies = [forms(form(2))]

    assert results(checked(google, db, line(1), line(2))) == [FAILED, MATCH]


@pytest.mark.parametrize("extra", [3, 1])  # not asked for, given twice
def test_a_mixed_up_answer_is_not_used_at_all(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    extra: int,
) -> None:
    google.replies = [forms(form(1), form(2), form(extra))]

    assert results(checked(google, db, line(1), line(2))) == [FAILED, FAILED]


def test_a_rejected_answer(google: Google, db: Connection) -> None:  # noqa: F811
    google.replies = [reply("no")]

    report = checked(google, db, line(1), line(2))

    assert results(report) == [FAILED, FAILED]
    assert len(report.calls) == 1


@pytest.mark.parametrize(
    "response", [failure(400), failure(429, quota("RequestsPerDay-FreeTier"))]
)
def test_no_answer_from_google_is_never_a_finding(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
    response: Any,
) -> None:
    google.replies = [response]

    with pytest.raises(ModelCallError):
        checked(google, db, line(1))


def test_each_side_of_an_amendment_sees_only_its_own_price(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    new = {"clause_id": "C/3", "quote": CLAUSES[2].text, "unit_price": "6.00"}
    google.replies = [forms(form(1)), forms(form(2, **new), form(3, **new))]
    after = {"unit_price": "6.00", "printed_amount": "12.00"}

    report = checked(
        google,
        db,
        line(1),
        line(2, service_date="2026-07-01", **after),
        line(3, service_date=None, **after),  # takes the invoice date, in August
    )

    assert results(report) == [MATCH, MATCH, MATCH]
    before, later = sent(google)
    assert [c["id"] for c in before["clauses"]] == ["C/1", "C/2"]
    assert [c["id"] for c in later["clauses"]] == ["C/3", "C/2"]
    assert [x["line_number"] for x in later["lines"]] == [2, 3]


def test_at_most_ten_lines_in_a_request(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [
        forms(*(form(n) for n in range(1, 11))),
        forms(form(11), form(12)),
    ]

    report = checked(google, db, *(line(n) for n in range(1, 13)))

    assert results(report) == [MATCH] * 12
    assert [len(data["lines"]) for data in sent(google)] == [10, 2]


def test_repeats_and_dates_outside_the_contract_are_never_sent(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [forms(form(1))]

    report = checked(
        google,
        db,
        line(1),
        line(2, item_code="W-1"),
        line(3, service_date="2025-12-31"),
    )

    assert results(report) == [
        MATCH,
        (Outcome.NEEDS_REVIEW, ReviewReason.DUPLICATE),
        (Outcome.NEEDS_REVIEW, ReviewReason.NO_VALID_PRICE),
    ]
    assert [x["line_number"] for x in sent(google)[0]["lines"]] == [1]


def test_no_quantity_price_or_amount_is_sent(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [forms(form(1))]

    checked(
        google,
        db,
        line(1, quantity="77", unit_price="4.3219", printed_amount="332.79"),
    )

    [data] = sent(google)
    assert data["lines"] == [
        {
            "line_number": 1,
            "item_code": "W-1",
            "description": "widget",
            "unit": "box",
        }
    ]
    assert data["clauses"][0] == {
        "id": "C/1",
        "heading": "Heading 1",
        "text": CLAUSES[0].text,
    }
    body = google.requests[0].content.decode()
    assert not [x for x in ("77", "4.3219", "332.79") if x in body]


def test_the_contract_is_found_by_both_names(db: Connection) -> None:  # noqa: F811
    document = Document("c.pdf", "C", "contract", date(2026, 1, 1), 1, "0" * 64)
    loaded = tuple(LoadedClause(c, f"Heading {c.number}", "c.pdf") for c in CLAUSES)
    save(db, Loaded((CONTRACT,), (document,), loaded))
    asked = invoice(line(1)).model_copy(update={"supplier": " ANYCO "})

    assert find_contract(asked, db) == STORED
    for change in ({"supplier": "Other"}, {"customer": "Other"}):
        assert find_contract(asked.model_copy(update=change), db) is None


def test_a_supplier_with_no_contract_is_not_checked(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [reply(json.dumps(answered("TF108233")))]

    report = check_file(pdf("TF108233"), db, model=google.model)

    assert report.findings == ()
    assert report.problem is not None and "no single contract" in report.problem
    assert len(google.requests) == 1


def test_an_unusable_invoice_is_not_checked(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    wrong = {**answered("TF108233"), "total": "1.00"}
    google.replies = [reply(json.dumps(wrong))]

    report = check_file(pdf("TF108233"), db, model=google.model)

    assert report.findings == ()
    assert report.problem is not None and "total" in report.problem


def test_code_picks_the_quote_and_ignores_the_models(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    google.replies = [
        forms(form(1, quote="W-1"), form(2, quote=None), form(3, unit_price="7.00"))
    ]

    report = checked(google, db, line(1), line(2), line(3))

    assert [(f.clause_id, f.quote) for f in report.findings] == [
        ("C/1", CLAUSES[0].text),
        ("C/1", CLAUSES[0].text),
        ("C/1", None),
    ]


def test_the_model_sees_the_contract_as_it_stands(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    said = "A widget is USD 7.00 per box."
    twice = clause("4", f"Clause 3 is replaced by: {said}", 8, replaces="C/3")
    once = CLAUSES[2].model_copy(update={"text": f"Clause 1 is replaced by: {said}"})
    stored = Stored(
        CONTRACT,
        (*CLAUSES[:2], once, twice),
        {f"C/{n}": "Heading" for n in (1, 2, 3, 4)},
    )
    new = form(1, clause_id="C/4", unit_price="7.00")
    google.replies = [forms(new)]

    report = check_lines(
        invoice(line(1, service_date="2026-09-01")), stored, db, model=google.model
    )

    [data] = sent(google)
    assert [(c["id"], c["text"]) for c in data["clauses"]] == [
        ("C/4", said),  # where C/1 stood
        ("C/2", CLAUSES[1].text),
    ]
    assert report.findings[0].quote == said
    assert stored.clauses[3].text.startswith("Clause 3 is replaced by:")
