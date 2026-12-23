"""Works out each invoice and its answers.

It shares no price maths with the checking engine, on purpose: the two are
separate calculations of docs/rules.md, so a slip in one shows up as a test failure.
"""

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from samples.model import CUSTOMER, Offer, SampleClause, Supplier

CENT = Decimal("0.01")
Versions = dict[str, list[SampleClause]]  # by the number in the contract


@dataclass(frozen=True)
class Line:
    spec: dict[str, Any]
    day: date  # the date that picks the price
    item_code: str
    description: str
    quantity: Decimal
    unit: str
    clause: SampleClause | None = None  # None for a fee
    unit_price: Decimal = Decimal(0)
    amount: Decimal = Decimal(0)


@dataclass(frozen=True)
class Bill:
    number: str
    issued: date
    set: str  # "tuning" or "final"
    note: str | None
    lines: tuple[Line, ...]
    answers: tuple[dict[str, str | None], ...]

    @property
    def total(self) -> Decimal:
        return sum((line.amount for line in self.lines), Decimal(0))


def _tidy(text: str) -> str:
    return " ".join(text.split()).casefold()


def _same_unit(first: str, second: str) -> bool:
    return _tidy(first).removesuffix("s") == _tidy(second).removesuffix("s")


def _item(line: Line) -> str:
    return _tidy(line.item_code) or _tidy(line.description)


def _offer(line: Line) -> Offer:
    assert line.clause is not None and line.clause.offer is not None
    return line.clause.offer


def versions_of(supplier: Supplier) -> Versions:
    versions: Versions = {
        c.number: [c] for section in supplier.schedule for c in section.clauses
    }
    root_of = {f"{supplier.id}/{number}": number for number in versions}
    for _, document in supplier.amendments:
        for clause in document.sections[0].clauses:
            assert clause.replaces is not None
            root = root_of[clause.replaces]
            root_of[f"{supplier.id}/{clause.number}"] = root
            versions[root].append(clause)
    return versions


def _draft(spec: dict[str, Any], issued: date, versions: Versions) -> Line:
    day = spec.get("on", issued)
    quantity = Decimal(spec.get("qty", "1"))
    if "fee" in spec:
        return Line(spec, day, "", spec["fee"], quantity, spec["unit"])
    clause = [c for c in versions[spec["clause"]] if c.valid_from <= day][-1]
    offer = clause.offer
    assert offer is not None
    description = spec.get("as", offer.billing)
    unit = spec.get("unit", offer.unit)
    return Line(spec, day, offer.code or "", description, quantity, unit, clause)


def _in_clause_unit(line: Line, offer: Offer) -> Decimal | None:
    if _same_unit(line.unit, offer.unit):
        return line.quantity
    if offer.conversion and _same_unit(line.unit, offer.conversion[0]):
        return line.quantity * Decimal(offer.conversion[1])
    return None


def _price_for(
    line: Line, offer: Offer, counted: Sequence[Line]
) -> tuple[Decimal, bool]:
    """The agreed price per clause unit, and whether it is left open."""
    if offer.volume is None:
        return offer.price, False
    threshold, volume_price = Decimal(offer.volume[0]), offer.volume[1]
    quantities = [
        _in_clause_unit(other, offer)
        for other in counted
        if _item(other) == _item(line)
    ]
    if sum((q for q in quantities if q is not None), Decimal(0)) >= threshold:
        return volume_price, False
    return offer.price, None in quantities


def _billed_price(line: Line, counted: Sequence[Line], versions: Versions) -> Decimal:
    """What the supplier typed, right or wrong."""
    spec = line.spec
    if "price" in spec:
        return Decimal(spec["price"])
    offer = _offer(line)
    agreed, _ = _price_for(line, offer, counted)
    mistake = spec.get("mistake")
    if mistake == "wrong_rate":
        return agreed + Decimal(spec["by"])
    if mistake == "missed_volume_price":
        return offer.price
    if mistake == "expired_price":
        assert line.clause is not None
        history = versions[spec["clause"]]
        before = history[history.index(line.clause) - 1].offer
        assert before is not None
        return _price_for(line, before, counted)[0]
    if offer.conversion and _same_unit(line.unit, offer.conversion[0]):
        converted = agreed * Decimal(offer.conversion[1])
        rounded = converted.quantize(CENT)
        return rounded if rounded == converted else converted
    return agreed - Decimal(spec.get("under", "0"))


def _answer(
    supplier: Supplier, line: Line, counted: Sequence[Line], is_repeat: bool
) -> dict[str, str | None]:
    result: dict[str, str | None] = {
        "outcome": "needs_review",
        "reason": None,
        "clause_id": None,
        "agreed_amount": None,
        "overcharge_amount": None,
        "mistake": line.spec.get("mistake"),
        "case": line.spec.get("case"),
    }
    if is_repeat:
        return result | {"reason": "duplicate"}
    if line.clause is None:
        return result | {"reason": "no_clause"}
    offer = _offer(line)
    result["clause_id"] = f"{supplier.id}/{line.clause.number}"
    quantity = _in_clause_unit(line, offer)
    price, left_open = _price_for(line, offer, counted)
    if quantity is None or left_open:
        return result | {"reason": "unit_unclear"}
    agreed = (quantity * price).quantize(CENT, ROUND_HALF_UP)
    over = line.amount - agreed
    result["agreed_amount"] = str(agreed)
    if over > CENT:
        return result | {"outcome": "overcharge", "overcharge_amount": str(over)}
    return result | {"outcome": "matches"}


# What each planted mistake must lead to, so a typo in the source is caught.
_EXPECTED: dict[str | None, set[tuple[str, str | None]]] = {
    None: {("matches", None)},
    "wrong_rate": {("overcharge", None)},
    "missed_volume_price": {("overcharge", None)},
    "expired_price": {("overcharge", None)},
    "wrong_unit": {("overcharge", None), ("needs_review", "unit_unclear")},
    "fee_not_in_contract": {("needs_review", "no_clause")},
    "duplicate_line": {("needs_review", "duplicate")},
}


def _one_name_per_item(number: str, lines: Sequence[Line]) -> None:
    """Volume totals go by item, so a clause and an item must pair up."""
    pairs = {(line.spec["clause"], _item(line)) for line in lines if line.clause}
    clauses, items = {c for c, _ in pairs}, {i for _, i in pairs}
    if not len(pairs) == len(clauses) == len(items):
        raise ValueError(f"{number}: one clause, one description on each invoice")


def _bill(supplier: Supplier, versions: Versions, spec: dict[str, Any]) -> Bill:
    number, issued = spec["number"], spec["date"]
    drafts: list[Line] = []
    for line_spec in spec["lines"]:
        if "repeat" in line_spec:
            copied = drafts[line_spec["repeat"] - 1]
            # The copy is not a "looks wrong" case, even if its original is.
            own = {k: v for k, v in copied.spec.items() if k != "case"}
            drafts.append(replace(copied, spec=own | line_spec))
        else:
            drafts.append(_draft(line_spec, issued, versions))
    counted = [line for line in drafts if "repeat" not in line.spec]
    _one_name_per_item(number, counted)

    lines: list[Line] = []
    for draft in drafts:
        price = _billed_price(draft, counted, versions)
        amount = (draft.quantity * price).quantize(CENT, ROUND_HALF_UP)
        lines.append(replace(draft, unit_price=price, amount=amount))

    answers: list[dict[str, str | None]] = []
    seen: set[tuple[object, ...]] = set()
    for position, line in enumerate(lines, 1):
        same = (
            _tidy(line.item_code),
            _tidy(line.description),
            _tidy(line.unit).removesuffix("s"),
            line.quantity,
            line.unit_price,
            line.day,
        )
        answer = _answer(supplier, line, counted, same in seen)
        seen.add(same)
        if (answer["outcome"], answer["reason"]) not in _EXPECTED[answer["mistake"]]:
            raise ValueError(f"{number} line {position}: {answer}")
        answers.append(answer)
    return Bill(
        number, issued, spec["set"], spec.get("note"), tuple(lines), tuple(answers)
    )


def bills(supplier: Supplier, path: Path) -> list[Bill]:
    source = tomllib.loads(path.read_text(encoding="utf-8"))
    versions = versions_of(supplier)
    return [_bill(supplier, versions, spec) for spec in source["invoice"]]


def record(supplier: Supplier, bill: Bill) -> dict[str, Any]:
    """One invoice in the answer key: what is printed, then what is expected."""
    return {
        "file": f"{bill.number}.pdf",
        "contract_id": supplier.id,
        "total": str(bill.total),
        "note": bill.note,
        "invoice": {
            "invoice_number": bill.number,
            "supplier": supplier.name,
            "customer": CUSTOMER,
            "invoice_date": bill.issued.isoformat(),
            "lines": [
                {
                    "line_number": n,
                    "item_code": line.item_code,
                    "description": line.description,
                    "quantity": str(line.quantity),
                    "unit": line.unit,
                    "unit_price": str(line.unit_price),
                    "printed_amount": str(line.amount),
                    "service_date": line.day.isoformat() if "on" in line.spec else None,
                }
                for n, line in enumerate(bill.lines, 1)
            ],
        },
        "lines": [{"line_number": n} | a for n, a in enumerate(bill.answers, 1)],
    }
