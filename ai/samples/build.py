"""Writes the sample PDFs and the answer files: uv run python -m samples.build"""

import json
from pathlib import Path
from typing import Any

from samples.billing import bills, record
from samples.invoice_pdf import render_invoice
from samples.model import (
    CUSTOMER,
    SUPPLIERS,
    TERM_END,
    TERM_START,
    Document,
    SampleClause,
    Supplier,
    load,
)
from samples.render import render

HERE = Path(__file__).parent


def _record(
    supplier: Supplier, document: Document, clause: SampleClause, page: int
) -> dict[str, Any]:
    clause_id = f"{supplier.id}/{clause.number}"
    record: dict[str, Any] = {
        "id": clause_id,
        "contract_id": supplier.id,
        "number": clause.number,
        "heading": clause.heading,
        "file": document.file,
        "page": page,
        "text": clause.text,
        "valid_from": clause.valid_from.isoformat(),
        "valid_to": TERM_END.isoformat(),
        "replaces": clause.replaces,
    }
    offer = clause.offer
    if offer is None:
        return record
    threshold, volume_price = offer.volume or (None, None)
    conversion = offer.conversion
    return record | {
        "billing_name": offer.billing,
        "item_code": offer.code,
        "agreed_terms": {
            "clause_id": clause_id,
            "quote": clause.quote,
            "unit": offer.unit,
            "unit_price": str(offer.price),
            "volume_threshold": threshold,
            "volume_price": None if volume_price is None else str(volume_price),
            "conversion": None
            if conversion is None
            else {"other_unit": conversion[0], "factor": conversion[1]},
        },
    }


def _contracts(out: Path) -> list[Supplier]:
    (out / "contracts").mkdir(parents=True, exist_ok=True)
    (out / "truth").mkdir(exist_ok=True)
    suppliers, contracts, clauses = [], [], []
    for slug in SUPPLIERS:
        supplier = load(HERE / "source" / f"{slug}.toml")
        suppliers.append(supplier)
        amendments = [document for _, document in supplier.amendments]
        for document in (supplier.contract, *amendments):
            pages = render(supplier, document, out / "contracts" / document.file)
            clauses += [
                _record(supplier, document, clause, pages[clause.number])
                for section in document.sections
                for clause in section.clauses
            ]
        contracts.append(
            {
                "id": supplier.id,
                "supplier": supplier.name,
                "customer": CUSTOMER,
                "valid_from": TERM_START.isoformat(),
                "valid_to": TERM_END.isoformat(),
                "file": supplier.contract.file,
                "amendments": [
                    {"file": document.file, "valid_from": start.isoformat()}
                    for start, document in supplier.amendments
                ],
            }
        )
    _write(out / "truth" / "clauses.json", {"contracts": contracts, "clauses": clauses})
    return suppliers


def _write(path: Path, content: dict[str, Any]) -> None:
    text = json.dumps(content, indent=1) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _invoices(out: Path, suppliers: list[Supplier]) -> None:
    (out / "invoices").mkdir(exist_ok=True)
    keys: dict[str, list[dict[str, Any]]] = {"tuning": [], "final": []}
    for supplier in suppliers:
        source = HERE / "source" / "invoices" / f"{supplier.slug}.toml"
        for bill in bills(supplier, source):
            render_invoice(supplier, bill, out / "invoices" / f"{bill.number}.pdf")
            keys[bill.set].append(record(supplier, bill))
    for name, invoices in keys.items():
        _write(out / "truth" / f"{name}.json", {"invoices": invoices})


def build(out: Path) -> None:
    _invoices(out, _contracts(out))


if __name__ == "__main__":
    build(HERE)
