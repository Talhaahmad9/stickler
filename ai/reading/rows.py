"""Checks that every line the model reported is a whole row of the page.

A page is a list of words: a number is a Decimal and a written date is one date.
"""

import re
from collections.abc import Iterator, Sequence
from datetime import date, datetime
from decimal import Decimal
from itertools import permutations

from stickler.invoices import InvoiceLine

NUMBER = re.compile(r"(?<![\w.,-])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w-]|[.,]\d)")
_DATE = re.compile(
    r"(?<![\w-])(?:\d{4}-\d{2}-\d{2}|\d{1,2}[ -]"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
    r"[ -](?:\d{4}|\d{2}))(?![\w-])"
)
# A date written any other way is not found, so its invoice is not used.
_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%d-%b-%y")

Word = str | Decimal | date
# A value of a line, named if its column must keep its place: "d" date, "q"
# quantity, "p" price, "a" amount. The others are "".
_Cell = tuple[str, list[Word]]


def _day(written: str) -> date | None:
    for form in _DATE_FORMATS:
        try:
            return datetime.strptime(written, form).date()
        except ValueError:
            continue
    return None


def _plain(text: str) -> list[Word]:
    return [
        Decimal(word.replace(",", "")) if NUMBER.fullmatch(word) else word
        for word in text.split()
    ]


def words(text: str) -> list[Word]:
    text = " ".join(text.split())
    found: list[Word] = []
    end = 0
    for match in _DATE.finditer(text):
        if day := _day(match.group()):
            found += [*_plain(text[end : match.start()]), day]
            end = match.end()
    return found + _plain(text[end:])


def _cells(line: InvoiceLine) -> list[_Cell]:
    cells: list[_Cell] = [
        ("d", [line.service_date] if line.service_date else []),
        ("", words(line.item_code)),
        ("", words(line.description)),
        ("", words(line.unit)),
        ("q", [line.quantity]),
        ("p", [line.unit_price]),
        ("a", [line.printed_amount]),
    ]
    return [cell for cell in cells if cell[1]]


def _runs(
    page: list[Word], start: int, cells: list[_Cell], order: str = ""
) -> Iterator[tuple[int, str]]:
    """(end, order of the named cells) of each way the cells, in any column order,
    fill the words from `start` with nothing between them."""
    if not cells:
        yield start, order
        return
    for index, (name, value) in enumerate(cells):
        end = start + len(value)
        if page[start:end] == value:
            rest = cells[:index] + cells[index + 1 :]
            yield from _runs(page, end, rest, order + name)


def broken_line(lines: Sequence[InvoiceLine], pages: Sequence[str]) -> int | None:
    """The number of the first line that is not a whole row in its place."""
    split = [words(page) for page in pages]

    def dated(page: int, index: int) -> bool:
        return (
            page >= 0
            and 0 <= index < len(split[page])
            and isinstance(split[page][index], date)
        )

    # (page, where the run ended, column order), for every way the lines so far fit.
    reached = {(-1, 0, "".join(order)) for order in permutations("dqpa")}
    for line in lines:
        cells = _cells(line)
        runs = {
            (number, start, end, order)
            for number, page in enumerate(split)
            for start in range(len(page))
            for end, order in _runs(page, start, cells)
        }
        # A date beside a page's first or last run was dropped from that line.
        reached = {
            (number, end, known)
            for number, start, end, order in runs
            for page, stop, known in reached
            # A line without a date has no "d" to compare.
            if order == "".join(name for name in known if name in order)
            and (
                (number, start) == (page, stop)
                or (
                    number > page
                    and not dated(number, start - 1)
                    and not dated(page, stop)
                )
            )
        }
        if not reached:
            return line.line_number
    if all(dated(page, stop) for page, stop, _ in reached):
        return lines[-1].line_number
    return None
