"""Checks an invoice against its contract, in the order set by docs/rules.md."""

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import MAX_PREC, localcontext

from stickler.contracts import AgreedTerms, Clause, Contract
from stickler.findings import Finding, Outcome, ReviewReason
from stickler.in_force import clauses_in_force, in_period
from stickler.invoices import Invoice, InvoiceLine
from stickler.matching import same_text, same_unit
from stickler.money import CENT
from stickler.prices import agreed_amount
from stickler.proof import proof_holds


def check_invoice(
    invoice: Invoice,
    contract: Contract,
    clauses: Sequence[Clause],
    terms: Mapping[int, AgreedTerms | None],
) -> tuple[Finding, ...]:
    """Terms of None mean the AI gave no usable answer for that line."""
    _require_same_parties(invoice, contract)
    lines = sorted(invoice.lines, key=lambda line: line.line_number)
    repeats = repeated_lines(invoice)
    counted = [line for line in lines if line.line_number not in repeats]
    own_clauses = [clause for clause in clauses if clause.contract_id == contract.id]

    findings = []
    for line in lines:
        day = line.service_date or invoice.invoice_date
        if line.line_number in repeats:
            finding = _review(line, ReviewReason.DUPLICATE)
        elif not in_period(contract, day):
            finding = _review(line, ReviewReason.NO_VALID_PRICE)
        elif line.line_number not in terms:
            raise ValueError(f"no terms for line {line.line_number}")
        elif (agreed := terms[line.line_number]) is None:
            finding = _review(line, ReviewReason.PROOF_FAILED)
        else:
            shown = clauses_in_force(own_clauses, day)
            finding = _check_price(line, agreed, shown, counted)
        findings.append(finding)
    return tuple(findings)


def repeated_lines(invoice: Invoice) -> set[int]:
    """The numbers of the lines that repeat an earlier one."""
    lines = sorted(invoice.lines, key=lambda line: line.line_number)
    return {
        line.line_number
        for position, line in enumerate(lines)
        if any(
            _repeats(line, earlier, invoice.invoice_date)
            for earlier in lines[:position]
        )
    }


def _require_same_parties(invoice: Invoice, contract: Contract) -> None:
    if not same_text(invoice.supplier, contract.supplier):
        raise ValueError("the invoice and contract name a different supplier")
    if not same_text(invoice.customer, contract.customer):
        raise ValueError("the invoice and contract name a different customer")


def _repeats(line: InvoiceLine, earlier: InvoiceLine, invoice_date: date) -> bool:
    return (
        same_text(line.item_code, earlier.item_code)
        and same_text(line.description, earlier.description)
        and same_unit(line.unit, earlier.unit)
        and line.quantity == earlier.quantity
        and line.unit_price == earlier.unit_price
        and (line.service_date or invoice_date)
        == (earlier.service_date or invoice_date)
    )


def _check_price(
    line: InvoiceLine,
    terms: AgreedTerms,
    shown: Sequence[Clause],
    counted: Sequence[InvoiceLine],
) -> Finding:
    if terms.clause_id is None:
        return _review(line, ReviewReason.NO_CLAUSE)
    clause = next((c for c in shown if c.id == terms.clause_id), None)
    if clause is None:
        return _review(line, ReviewReason.PROOF_FAILED)
    if not proof_holds(terms, clause):
        return _review(line, ReviewReason.PROOF_FAILED, clause.id)
    agreed = agreed_amount(line, counted, terms)
    if agreed is None:
        return _review(line, ReviewReason.UNIT_UNCLEAR, clause.id, terms.quote)
    with localcontext(prec=MAX_PREC):
        difference = line.printed_amount - agreed
    overcharged = difference > CENT
    return Finding(
        line_number=line.line_number,
        outcome=Outcome.OVERCHARGE if overcharged else Outcome.MATCHES,
        clause_id=clause.id,
        quote=terms.quote,
        amount=difference if overcharged else None,
    )


def _review(
    line: InvoiceLine,
    reason: ReviewReason,
    clause_id: str | None = None,
    quote: str | None = None,
) -> Finding:
    return Finding(
        line_number=line.line_number,
        outcome=Outcome.NEEDS_REVIEW,
        reason=reason,
        clause_id=clause_id,
        quote=quote,
    )
