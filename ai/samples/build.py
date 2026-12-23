"""Writes the sample PDFs and the answer file: uv run python -m samples.build"""

import json
from pathlib import Path
from typing import Any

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


def build(out: Path) -> None:
    (out / "contracts").mkdir(parents=True, exist_ok=True)
    (out / "truth").mkdir(exist_ok=True)
    contracts, clauses = [], []
    for slug in SUPPLIERS:
        supplier = load(HERE / "source" / f"{slug}.toml")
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
    truth = json.dumps({"contracts": contracts, "clauses": clauses}, indent=1)
    (out / "truth" / "clauses.json").write_text(
        truth + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    build(HERE)
