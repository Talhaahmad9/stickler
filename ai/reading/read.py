"""One invoice PDF in, a checked Invoice out, or the reason it can't be used.

pypdf takes the text out, the model sorts it into fields, and code checks that
the values really are on the page, each line's together as one row. Nothing is
ever repaired.
"""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from psycopg import Connection
from pydantic import Field, ValidationError
from pypdf import PdfReader

from llm.call import Answer, Prompt, ask
from llm.model import TRIES
from reading.rows import NUMBER, broken_line, words
from stickler.base import Record
from stickler.invoices import Invoice

# Google ignores a schema's pattern; ask() enforces it on the answer.
DIGITS = r"^\d+(\.\d+)?$"
DAY = r"^\d{4}-\d{2}-\d{2}$"
DAY_OR_EMPTY = r"^(\d{4}-\d{2}-\d{2})?$"
AS_DIGITS = "Digits with an optional decimal point. No commas, no currency."

PROMPT = Prompt(
    "read_invoice",
    "You read one supplier invoice, given as the text taken out of its PDF, and "
    "report what is printed on it. Never calculate, correct or guess a value.\n"
    "Report the invoice number, the supplier who sent the invoice, the customer "
    "it is billed to, the invoice date and the total the invoice prints.\n"
    "Report every charged line on every page, in the order printed, including a "
    "line that repeats an earlier one. Column headings, totals and notes are not "
    "lines.\n"
    "Copy item codes, descriptions and units exactly as printed. Join a "
    "description that wraps onto a second text line with one space.\n"
    "Write dates as YYYY-MM-DD, and numbers as digits with an optional decimal "
    "point, without commas or currency.\n"
    "Give null for an empty cell. A line's service date is only the date printed "
    "on that line: never fill it in from another line or from the invoice date.",
)


class LineAnswer(Record):
    item_code: str | None = Field(description="As printed, or null if there is none.")
    description: str | None = Field(description="As printed, or null if empty.")
    quantity: str = Field(pattern=DIGITS, description=AS_DIGITS)
    unit: str
    unit_price: str = Field(pattern=DIGITS, description=AS_DIGITS)
    amount: str = Field(pattern=DIGITS, description=AS_DIGITS)
    service_date: str | None = Field(
        pattern=DAY_OR_EMPTY,
        description="YYYY-MM-DD, or null if the line prints no date.",
    )


class InvoiceAnswer(Record):
    invoice_number: str
    supplier: str
    customer: str
    invoice_date: str = Field(pattern=DAY, description="YYYY-MM-DD")
    total: str = Field(pattern=DIGITS, description=f"The printed total. {AS_DIGITS}")
    lines: tuple[LineAnswer, ...]


class UnusableInvoice(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    """`invoice` is None exactly when `problem` says why."""

    answer: Answer[InvoiceAnswer]
    invoice: Invoice | None
    problem: str | None


def page_texts(path: Path) -> list[str]:
    try:
        pages = [page.extract_text() for page in PdfReader(path).pages]
    except Exception as error:
        raise UnusableInvoice(f"the PDF cannot be read ({error})") from error
    if not pages or not all(page.strip() for page in pages):
        raise UnusableInvoice("a page has no text")
    return pages


def marked(pages: Sequence[str]) -> str:
    """Every page in one piece of data, with a clear mark between them."""
    return "\n".join(
        f"===== page {number} of {len(pages)} =====\n{text}"
        for number, text in enumerate(pages, 1)
    )


def _on_the_page(invoice: Invoice, total: Decimal, pages: Sequence[str]) -> None:
    """The header and the total are on the page; each line is a whole row of it."""
    text = " ".join(" ".join(pages).split())
    for where, value in (
        ("invoice number", invoice.invoice_number),
        ("supplier", invoice.supplier),
        ("customer", invoice.customer),
    ):
        wanted = " ".join(value.split())
        if not re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", text):
            raise UnusableInvoice(f"{where} {value!r} is not in the text")
    if invoice.invoice_date not in words(text):
        raise UnusableInvoice(f"invoice date {invoice.invoice_date} is not in the text")
    if total not in {Decimal(n.replace(",", "")) for n in NUMBER.findall(text)}:
        raise UnusableInvoice(f"total {total} is not in the text")
    if (number := broken_line(invoice.lines, pages)) is not None:
        raise UnusableInvoice(f"line {number} is not a whole row of the page")


def check(answer: InvoiceAnswer, pages: Sequence[str]) -> Invoice:
    """Quantity x price against the amount is for the checking engine, not here."""
    lines = [
        {
            "line_number": number,
            "item_code": line.item_code or "",
            "description": line.description or "",
            "quantity": line.quantity,
            "unit": line.unit,
            "unit_price": line.unit_price,
            "printed_amount": line.amount,
            "service_date": line.service_date or None,
        }
        for number, line in enumerate(answer.lines, 1)
    ]
    try:
        invoice = Invoice.model_validate(
            {
                **answer.model_dump(
                    include={"invoice_number", "supplier", "customer", "invoice_date"}
                ),
                "lines": lines,
            }
        )
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise UnusableInvoice(f"does not fit the record: {where} {first['msg']}") from (
            error
        )
    total = Decimal(answer.total)
    _on_the_page(invoice, total, pages)
    added = sum((line.printed_amount for line in invoice.lines), Decimal(0))
    if added != total:
        raise UnusableInvoice(f"the lines add up to {added}, the total is {total}")
    return invoice


def read_invoice(
    path: Path,
    conn: Connection,
    *,
    again: bool = False,
    since: datetime | None = None,
    tries: int = TRIES,
    model: BaseChatModel | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Reading:
    pages = page_texts(path)
    answer = ask(
        PROMPT,
        marked(pages),
        InvoiceAnswer,
        conn,
        again=again,
        since=since,
        tries=tries,
        model=model,
        sleep=sleep,
    )
    try:
        return Reading(answer, check(answer.value, pages), None)
    except UnusableInvoice as error:
        return Reading(answer, None, str(error))
