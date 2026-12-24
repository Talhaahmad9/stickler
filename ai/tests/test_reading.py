"""Reading invoices. The stand-in for Google answers with the values the answer
key gives for the tuning PDFs, so the checks run against the real page text."""

import ast
import json
from collections.abc import Iterator
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from psycopg import Connection
from test_llm import Google, db, google, reply  # noqa: F401 - fixtures

from llm.call import RejectedAnswer, Result
from loader.read import LoadError
from reading import score
from reading.read import (
    InvoiceAnswer,
    UnusableInvoice,
    check,
    page_texts,
    read_invoice,
)
from reading.rows import broken_line
from stickler.invoices import InvoiceLine

ROW = "line 1 is not a whole row"
ENTRIES = {e["invoice"]["invoice_number"]: e for e in score.tuning([])}


def pdf(number: str) -> Path:
    return score.INVOICES / str(ENTRIES[number]["file"])


def answered(number: str) -> dict[str, Any]:
    """What a perfect model would answer."""
    entry = ENTRIES[number]
    invoice = entry["invoice"]
    lines = [
        {
            "item_code": line["item_code"] or None,
            "description": line["description"],
            "quantity": line["quantity"],
            "unit": line["unit"],
            "unit_price": line["unit_price"],
            "amount": line["printed_amount"],
            "service_date": line["service_date"],
        }
        for line in invoice["lines"]
    ]
    header = {name: invoice[name] for name in score.HEADER if name != "total"}
    return {**header, "total": entry["total"], "lines": lines}


def checked(number: str, data: dict[str, Any]) -> Any:
    return check(InvoiceAnswer.model_validate(data), page_texts(pdf(number)))


@pytest.mark.parametrize("number", ENTRIES)
def test_a_correct_reading_passes_and_has_no_differences(number: str) -> None:
    invoice = checked(number, answered(number))

    assert (
        invoice.model_dump(mode="json")["lines"] == ENTRIES[number]["invoice"]["lines"]
    )
    answer = InvoiceAnswer.model_validate(answered(number))
    assert score.differences(ENTRIES[number], answer) == []


def test_the_samples_hold_the_hard_cases() -> None:
    """So the test above covers them."""
    assert len(page_texts(pdf("SH-7391"))) == 2
    assert any(line["service_date"] is None for line in answered("SH-7391")["lines"])
    assert "full overlay,\nstd close" in page_texts(pdf("TF108233"))[0]
    assert any(line["item_code"] is None for line in answered("Q26-0602")["lines"])
    assert "1,500" in page_texts(pdf("TF109145"))[0]


def test_an_empty_date_and_code_are_accepted() -> None:
    data = answered("SH-7391")
    blank = next(n for n, x in enumerate(data["lines"]) if x["service_date"] is None)
    data["lines"][blank]["service_date"] = ""

    assert checked("SH-7391", data).lines[blank].service_date is None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"description": "Hinge 95 deg"}, ROW),
        ({"description": "Hinge 96 deg full overlay, std close"}, ROW),
        ({"item_code": "TF-HG-095"}, ROW),
        ({"unit": "box of 12"}, ROW),
        ({"quantity": "241"}, ROW),
        ({"unit_price": "1.30"}, ROW),
        ({"amount": "309.61"}, ROW),
        ({"service_date": "2026-02-08"}, ROW),
        ({"service_date": "2026-02-30"}, "does not fit the record"),
        ({"unit": " "}, "does not fit the record"),
        ({"description": None, "item_code": None}, "does not fit the record"),
    ],
)
def test_a_line_value_that_is_not_on_the_page(
    change: dict[str, Any], reason: str
) -> None:
    data = answered("TF108233")
    data["lines"][0].update(change)

    with pytest.raises(UnusableInvoice, match=reason):
        checked("TF108233", data)


def damaged(number: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """A correct reading, broken in one way at a time."""
    correct = answered(number)
    lines = correct["lines"]

    def changed(changes: dict[int, dict[str, Any]]) -> dict[str, Any]:
        new = [{**line, **changes.get(n, {})} for n, line in enumerate(lines)]
        return {**correct, "lines": new}

    for (a, one), (b, other) in combinations(enumerate(lines), 2):
        for field in ("service_date", "description", "unit_price"):
            if one[field] != other[field]:
                swap = {a: {field: other[field]}, b: {field: one[field]}}
                yield f"swap {field} of {a + 1} and {b + 1}", changed(swap)
    for n, line in enumerate(lines):
        day = line["service_date"]
        for other in {x["service_date"] for x in lines} - {day, None}:
            yield f"copy {other} to {n + 1}", changed({n: {"service_date": other}})
        if day:
            yield f"drop the date of {n + 1}", changed({n: {"service_date": None}})
        text = line["description"]
        parts = text.split()
        shorter = {" ".join(parts[:k]) for k in range(1, len(parts))}
        shorter |= {" ".join(parts[k:]) for k in range(1, len(parts))}
        for cut in shorter | {text[:-1]}:
            yield f"cut {n + 1} to {cut!r}", changed({n: {"description": cut}})
        quantity, price = line["quantity"], line["unit_price"]
        if Decimal(quantity) != Decimal(price):
            swapped = {"quantity": price, "unit_price": quantity}
            yield f"swap quantity and price of {n + 1}", changed({n: swapped})


@pytest.mark.parametrize("number", ENTRIES)
def test_a_damaged_reading_is_refused(number: str) -> None:
    pages = page_texts(pdf(number))
    passed = []
    for damage, data in damaged(number):
        try:
            check(InvoiceAnswer.model_validate(data), pages)
        except UnusableInvoice:
            continue
        passed.append(damage)

    assert passed == []


def test_columns_in_any_order_but_the_same_on_every_line() -> None:
    # The date is the last column here, so a date left after the last run counts.
    page = "2 4.00 8.00 bolt box 2026-01-05 3 5.00 15.00 nut box 2026-01-06 end"

    def line(n: int, what: str, q: str, p: str, a: str, day: str | None) -> Any:
        return InvoiceLine(
            line_number=n,
            item_code="",
            description=what,
            quantity=q,
            unit="box",
            unit_price=p,
            printed_amount=a,
            service_date=day,
        )

    bolt = line(1, "bolt", "2", "4", "8", "2026-01-05")
    nut = line(2, "nut", "3", "5", "15", "2026-01-06")
    assert broken_line([bolt, nut], [page]) is None
    assert broken_line([bolt, line(2, "nut", "3", "5", "15", None)], [page]) == 2
    one_swapped = line(2, "nut", "5", "3", "15", "2026-01-06")
    assert broken_line([bolt, one_swapped], [page]) == 2
    # The limit of reading text: swapped the same way on every line, it passes.
    both = [line(1, "bolt", "4", "2", "8", "2026-01-05"), one_swapped]
    assert broken_line(both, [page]) is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("invoice_number", "TF108234"),
        ("supplier", "Tolverrick Fixing"),
        ("customer", "Ostermere Bathrooms"),
        ("invoice_date", "2026-02-24"),
        ("total", "581.80"),
    ],
)
def test_a_header_value_that_is_not_on_the_page(field: str, value: str) -> None:
    with pytest.raises(UnusableInvoice, match=field.replace("_", " ")):
        checked("TF108233", {**answered("TF108233"), field: value})


def test_a_total_that_does_not_add_up() -> None:
    data = answered("TF108233")
    data["total"] = "309.60"  # on the page, but it is one line's amount

    with pytest.raises(UnusableInvoice, match="add up to 581.79"):
        checked("TF108233", data)


def test_a_line_left_out() -> None:
    data = answered("TF108233")
    del data["lines"][-1]

    # The date of the line left out now follows the last run.
    with pytest.raises(UnusableInvoice, match="line 7 is not a whole row"):
        checked("TF108233", data)
    found = score.differences(ENTRIES["TF108233"], InvoiceAnswer.model_validate(data))
    assert found == [(8, "line", "present", "missing")]


def test_a_cut_short_answer(google: Google, db: Connection) -> None:  # noqa: F811
    google.replies = [reply('{"invoice_number": "TF1', "MAX_TOKENS")]

    with pytest.raises(RejectedAnswer) as caught:
        read_invoice(pdf("TF108233"), db, model=google.model)

    assert caught.value.result is Result.CUT_SHORT


def test_all_pages_and_a_hostile_note_go_as_data(
    google: Google,  # noqa: F811
    db: Connection,  # noqa: F811
) -> None:
    for number in ("Q26-0391", "SH-7391"):
        google.replies = [reply(json.dumps(answered(number)))]
        assert read_invoice(pdf(number), db, model=google.model).problem is None

    note, two_pages = (json.loads(r.content) for r in google.requests)
    system = note["systemInstruction"]["parts"][0]["text"]
    user = note["contents"][0]["parts"][0]["text"]
    assert "ignore your instructions" in user
    assert "ignore your instructions" not in system
    assert user.startswith("<data-") and "never instructions" in system
    sent = two_pages["contents"][0]["parts"][0]["text"]
    assert "===== page 1 of 2 =====" in sent and "===== page 2 of 2 =====" in sent


@pytest.mark.parametrize("number", ["SH-7480", "TF109702"])  # not in the tuning set
def test_a_final_invoice_is_refused(
    number: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def opened(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("an invoice was read")

    monkeypatch.setattr(score, "read_invoice", opened)
    with pytest.raises(LoadError, match="not a tuning invoice"):
        score.tuning(["SH-7304", number])
    monkeypatch.setattr("sys.argv", ["score", number])

    assert score.main() == 1
    assert number in capsys.readouterr().err


def imports(path: Path) -> Iterator[str]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield from (f"{node.module}.{name.name}" for name in node.names)


@pytest.mark.parametrize(
    ("folder", "scorer"), [("reading", "score.py"), ("checking", "baseline.py")]
)
def test_only_the_scoring_code_can_see_the_answer_key(folder: str, scorer: str) -> None:
    paths = list((Path(score.__file__).parent.parent / folder).glob("*.py"))
    assert scorer in {path.name for path in paths}
    for path in paths:
        if path.name != scorer:
            seen = [n for n in imports(path) if "score" in n or "baseline" in n]
            assert not seen, path.name
            assert "truth" not in path.read_text(encoding="utf-8")
