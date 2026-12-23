"""The made-up contract from docs/rules.md, and helpers to check lines against it."""

from datetime import date
from decimal import Decimal
from typing import Any

from stickler.check import check_invoice
from stickler.contracts import AgreedTerms, Clause, Contract
from stickler.findings import Finding
from stickler.invoices import Invoice, InvoiceLine

TEXT_31 = (
    "Pallet delivery is charged at USD 32.00 per pallet. Where 10 or more pallets "
    "are invoiced, all pallets are charged at USD 29.50 per pallet."
)
TEXT_41 = "Waiting time is charged at USD 40.00 per hour. One day is 8 hours."
TEXT_A1 = (
    "Clause 3.1 is replaced by: Pallet delivery is charged at USD 30.00 per pallet."
)


def clause(clause_id: str, text: str, **fields: Any) -> Clause:
    return Clause.model_validate(
        {
            "id": clause_id,
            "contract_id": "SH-OK",
            "number": clause_id,
            "page": 1,
            "text": text,
            "valid_from": date(2026, 1, 1),
            **fields,
        }
    )


C31 = clause("3.1", TEXT_31)
C41 = clause("4.1", TEXT_41)
A1 = clause("A1", TEXT_A1, valid_from=date(2026, 7, 1), replaces="3.1")
CLAUSES = (C31, C41, A1)

T31 = AgreedTerms(
    clause_id="3.1",
    quote="USD 32.00 per pallet",
    unit="pallet",
    unit_price="32.00",
    volume_threshold="10",
    volume_price="29.50",
)
T41 = AgreedTerms.model_validate(
    {
        "clause_id": "4.1",
        "quote": "USD 40.00 per hour",
        "unit": "hour",
        "unit_price": "40.00",
        "conversion": {"other_unit": "day", "factor": "8"},
    }
)
TA1 = AgreedTerms(
    clause_id="A1", quote="USD 30.00 per pallet", unit="pallet", unit_price="30.00"
)
NONE = AgreedTerms()

Result = tuple[str, str | None, str | None, Decimal | None]


def matches(clause_id: str) -> Result:
    return ("matches", None, clause_id, None)


def over(clause_id: str, amount: str) -> Result:
    return ("overcharge", None, clause_id, Decimal(amount))


def review(reason: str, clause_id: str | None = None) -> Result:
    return ("needs_review", reason, clause_id, None)


def line(number: int = 1, **fields: Any) -> InvoiceLine:
    return InvoiceLine.model_validate(
        {
            "line_number": number,
            "item_code": "PAL",
            "description": "Pallet delivery",
            "quantity": "4",
            "unit": "pallet",
            "unit_price": "32.00",
            "printed_amount": "128.00",
            "service_date": date(2026, 3, 10),
            **fields,
        }
    )


def findings_for(
    lines: list[InvoiceLine],
    terms: dict[int, AgreedTerms],
    clauses: tuple[Clause, ...] = CLAUSES,
    valid_to: date | None = None,
    names: dict[str, str] | None = None,
) -> tuple[Finding, ...]:
    invoice = Invoice.model_validate(
        {
            "invoice_number": "INV-1",
            "supplier": "Skelderwick Haulage",
            "customer": "Ostermere Kitchens",
            "invoice_date": date(2026, 8, 20),
            "lines": tuple(lines),
            **(names or {}),
        }
    )
    contract = Contract(
        id="SH-OK",
        supplier="Skelderwick Haulage",
        customer="Ostermere Kitchens",
        valid_from=date(2026, 1, 1),
        valid_to=valid_to,
    )
    return check_invoice(invoice, contract, clauses, terms)


def check(
    lines: list[InvoiceLine],
    terms: dict[int, AgreedTerms],
    clauses: tuple[Clause, ...] = CLAUSES,
    valid_to: date | None = None,
    names: dict[str, str] | None = None,
) -> list[Result]:
    findings = findings_for(lines, terms, clauses, valid_to, names)
    assert [f.line_number for f in findings] == sorted(x.line_number for x in lines)
    return [(f.outcome, f.reason, f.clause_id, f.amount) for f in findings]
