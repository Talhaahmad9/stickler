"""Invoice page design: one layout for each supplier."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from samples.billing import Bill, Line
from samples.model import CUSTOMER, Supplier
from samples.render import FOOTER, LOOKS, register

WIDTH, HEIGHT = A4
PAD = 1.8 * mm
BOTTOM = 34 * mm  # room under the table for a total, a note and the footer

# (heading, field, width in mm). Number columns line up on the decimal point.
Column = tuple[str, str, float]
NUMBERS = {"quantity", "unit_price", "amount"}


@dataclass(frozen=True)
class Form:
    margin: float
    size: float
    date_heading: str
    codes: bool
    rules: str  # "grid", "rows", "open" or "columns"
    paper: str | None = None
    date_width: float = 24
    unit_width: float = 20

    def columns(self) -> list[Column]:
        code = [("Item code", "item_code", 33.0)] if self.codes else []
        fixed: list[Column] = [
            ("Qty", "quantity", 15),
            ("Unit", "unit", self.unit_width),
            ("Unit price", "unit_price", 22),
            ("Amount", "amount", 25),
        ]
        date_column = (self.date_heading, "date", self.date_width)
        used = sum(w for _, _, w in [date_column, *code, *fixed])
        rest = (WIDTH - 2 * self.margin) / mm - used
        return [date_column, *code, ("Description", "description", rest), *fixed]


FORMS = {
    "skelderwick": Form(14 * mm, 9, "Service date", False, "grid", "#FBF2BE"),
    "quarnfold": Form(13 * mm, 9, "Delivery date", True, "rows"),
    "tolverrick": Form(13 * mm, 8.5, "Despatch date", True, "open", date_width=31),
    "ravelstrand": Form(18 * mm, 10, "Visit date", False, "columns", unit_width=25),
}


def written(day: date, slug: str) -> str:
    """Each supplier's billing system writes dates its own way."""
    return {
        "skelderwick": f"{day:%d %b %Y}",
        "quarnfold": day.isoformat(),
        "tolverrick": f"{day.day} {day:%B %Y}",
        "ravelstrand": f"{day.day}-{day:%b-%y}",
    }[slug]


def _cells(line: Line, slug: str) -> dict[str, str]:
    return {
        "date": written(line.day, slug) if "on" in line.spec else "",
        "item_code": line.item_code,
        "description": line.description,
        "quantity": f"{line.quantity:,}",
        "unit": line.unit,
        "unit_price": f"{line.unit_price:,}",
        "amount": f"{line.amount:,}",
    }


class _Sheet:
    def __init__(
        self, canvas: Canvas, supplier: Supplier, bill: Bill, rows: list[dict[str, str]]
    ) -> None:
        self.canvas, self.supplier, self.bill = canvas, supplier, bill
        self.slug = supplier.slug
        self.form = FORMS[self.slug]
        look = LOOKS[self.slug]
        self.font, self.bold, self.ink = look.font, f"{look.font}-Bold", look.ink
        self.left, self.right = self.form.margin, WIDTH - self.form.margin
        self.columns = self.form.columns()
        self.leading = self.form.size * 1.3
        # The widest decimal part in each number column sets where its point goes.
        self.tails = {
            field: max(self._width(_tail(row[field])) for row in rows)
            for field in NUMBERS
        }

    def _width(self, text: str, bold: bool = False, size: float | None = None) -> float:
        font = self.bold if bold else self.font
        return float(stringWidth(text, font, size or self.form.size))

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float | None = None,
        bold: bool = False,
        right: bool = False,
    ) -> None:
        self.canvas.setFont(self.bold if bold else self.font, size or self.form.size)
        draw = self.canvas.drawRightString if right else self.canvas.drawString
        draw(x, y, value)

    def rule(self, x1: float, y1: float, x2: float, y2: float, width: float) -> None:
        self.canvas.setStrokeColor(HexColor(self.ink))
        self.canvas.setLineWidth(width)
        self.canvas.line(x1, y1, x2, y2)

    def paper(self) -> None:
        if self.form.paper:
            self.canvas.setFillColor(HexColor(self.form.paper))
            self.canvas.rect(0, 0, WIDTH, HEIGHT, stroke=0, fill=1)
        self.canvas.setFillColor(black)

    def footer(self, page: int, pages: int) -> None:
        self.text(self.left, 11 * mm, FOOTER, size=8)
        if pages > 1:
            label = f"Page {page} of {pages}"
            self.text(self.right, 11 * mm, label, size=8, right=True)

    # ------------------------------------------------------------ headers

    def header(self) -> float:
        """Draws the top of the first page and returns where the table starts."""
        return float(getattr(self, f"_header_{self.slug}")())

    def _header_skelderwick(self) -> float:
        top = HEIGHT - 20 * mm
        self.text(self.left, top, self.supplier.name, size=19, bold=True)
        self.text(self.left, top - 9 * mm, "Invoice", size=13)
        # Number and date in a ruled box, as on a printed pad.
        x, y, w = self.right - 74 * mm, top - 11 * mm, 37 * mm
        self.canvas.setStrokeColor(HexColor(self.ink))
        self.canvas.setLineWidth(0.8)
        self.canvas.rect(x, y, 2 * w, 16 * mm)
        self.rule(x + w, y, x + w, y + 16 * mm, 0.8)
        self.text(x + PAD, y + 11 * mm, "Invoice number", size=8)
        self.text(x + PAD, y + 3.5 * mm, self.bill.number, size=12, bold=True)
        self.text(x + w + PAD, y + 11 * mm, "Invoice date", size=8)
        date_text = written(self.bill.issued, self.slug)
        self.text(x + w + PAD, y + 3.5 * mm, date_text, size=12, bold=True)
        self.text(self.left, top - 22 * mm, f"Customer: {CUSTOMER}", size=10)
        return float(top - 28 * mm)

    def _header_quarnfold(self) -> float:
        top = HEIGHT - 20 * mm
        self.canvas.setFont(self.bold, 22)
        self.canvas.drawCentredString(WIDTH / 2, top, self.supplier.name)
        self.rule(self.left, top - 6 * mm, self.right, top - 6 * mm, 0.5)
        y = top - 13 * mm
        self.text(self.left, y, f"Invoice {self.bill.number}", size=12, bold=True)
        dated = f"Dated {written(self.bill.issued, self.slug)}"
        self.text(self.right, y, dated, size=12, right=True)
        self.text(self.left, y - 8 * mm, f"Billed to {CUSTOMER}", size=10)
        return float(y - 15 * mm)

    def _header_tolverrick(self) -> float:
        top = HEIGHT - 18 * mm
        self.text(self.left, top, self.supplier.name, size=16, bold=True)
        self.text(self.left, top - 7 * mm, "Sold to", size=8)
        self.text(self.left, top - 11.5 * mm, CUSTOMER, size=10)
        # The amount due sits at the top, above the lines that make it up.
        x = self.right - 72 * mm
        facts = [
            ("Invoice number", self.bill.number),
            ("Invoice date", written(self.bill.issued, self.slug)),
            ("Total due (USD)", f"{self.bill.total:,}"),
        ]
        for row, (label, value) in enumerate(facts):
            y = top - row * 6.5 * mm
            big = row == 2
            self.text(x, y, label, size=9, bold=big)
            self.text(self.right, y, value, size=12 if big else 9, bold=big, right=True)
        self.rule(x, top - 16 * mm, self.right, top - 16 * mm, 1.2)
        return float(top - 24 * mm)

    def _header_ravelstrand(self) -> float:
        top = HEIGHT - 20 * mm
        self.text(self.left, top, f"Invoice {self.bill.number}", size=20, bold=True)
        dated = f"Date of invoice: {written(self.bill.issued, self.slug)}"
        self.text(self.left, top - 7 * mm, dated, size=11)
        self.text(self.right, top, self.supplier.name, size=13, bold=True, right=True)
        self.text(self.right, top - 7 * mm, f"For {CUSTOMER}", size=11, right=True)
        return float(top - 15 * mm)

    def continued(self) -> float:
        top = HEIGHT - 18 * mm
        label = f"{self.supplier.name}, invoice {self.bill.number}, continued"
        self.text(self.left, top, label, size=11, bold=True)
        return float(top - 7 * mm)

    # ------------------------------------------------------------ table

    def height(self, row: dict[str, str]) -> float:
        return len(self._wrapped(row["description"])) * self.leading + 2 * PAD

    def _wrapped(self, description: str) -> list[str]:
        width = {f: w for _, f, w in self.columns}["description"] * mm
        return list(
            simpleSplit(description, self.font, self.form.size, width - 2 * PAD)
        )

    def _across(self) -> list[tuple[str, str, float, float]]:
        """Each column with its left and right edge."""
        x, edges = self.left, []
        for heading, field, width in self.columns:
            edges.append((heading, field, x, x + width * mm))
            x += width * mm
        return edges

    def _fits(self, value: str, width: float, bold: bool = False) -> None:
        if self._width(value, bold) > width - 1.5 * PAD:
            raise ValueError(f"{self.bill.number}: {value!r} is wider than its column")

    def heading_row(self, top: float) -> float:
        low = top - self.leading - 2 * PAD
        price_headings = {"unit_price": "Price (USD)", "amount": "Amount (USD)"}
        for heading, field, x1, x2 in self._across():
            label = price_headings.get(field, heading)
            number = field in NUMBERS
            self._fits(label, x2 - x1, bold=True)
            x = x2 - PAD if number else x1 + PAD
            self.text(x, low + PAD + 2, label, bold=True, right=number)
        self.rule(self.left, low, self.right, low, 1.1)
        return float(low)

    def row(self, row: dict[str, str], top: float) -> float:
        low = top - self.height(row)
        first = top - PAD - self.form.size
        for _, field, x1, x2 in self._across():
            if field == "description":
                for n, part in enumerate(self._wrapped(row[field])):
                    self.text(x1 + PAD, first - n * self.leading, part)
                continue
            self._fits(row[field], x2 - x1)
            if field in NUMBERS:
                point = x2 - PAD - self.tails[field]
                whole = row[field].removesuffix(_tail(row[field]))
                self.text(point - self._width(whole), first, row[field])
            else:
                self.text(x1 + PAD, first, row[field])
        if self.form.rules in ("grid", "rows"):
            self.rule(self.left, low, self.right, low, 0.4)
        return float(low)

    def close_table(self, top: float, low: float) -> None:
        edges = [x1 for _, _, x1, _ in self._across()] + [self.right]
        if self.form.rules in ("grid", "columns"):
            for x in edges:
                self.rule(x, top, x, low, 0.5)
            self.rule(self.left, top, self.right, top, 0.5)
            self.rule(self.left, low, self.right, low, 0.5)
        elif self.form.rules == "open":
            self.rule(self.left, low, self.right, low, 0.6)

    def total(self, low: float) -> float:
        """Draws the total and returns the lowest point used."""
        amount = f"{self.bill.total:,}"
        point = self.right - PAD - self.tails["amount"]
        x = point - self._width(amount.removesuffix(_tail(amount)), True, 11)
        if self.slug == "skelderwick":
            y = low - 8 * mm
            self.canvas.rect(self.right - 52 * mm, y, 52 * mm, 8 * mm)
            self.text(self.right - 50 * mm, y + 2.6 * mm, "Total USD", bold=True)
            self.text(x, y + 2.6 * mm, amount, size=11, bold=True)
        elif self.slug == "quarnfold":
            y = low - 8 * mm
            self.text(self.right - 60 * mm, y, "Invoice total, USD", size=11, bold=True)
            self.text(x, y, amount, size=11, bold=True)
            for gap in (2.2 * mm, 3.2 * mm):
                self.rule(self.right - 60 * mm, y - gap, self.right, y - gap, 0.6)
        elif self.slug == "ravelstrand":
            y = low - 10 * mm
            label = f"Total to pay: USD {amount}"
            self.text(self.left, y, label, size=14, bold=True)
        else:
            y = low  # already in the header
        return float(y)


def _tail(number: str) -> str:
    """The decimal point and what follows it."""
    _, point, decimals = number.partition(".")
    return point + decimals


def render_invoice(supplier: Supplier, bill: Bill, target: Path) -> None:
    register(LOOKS[supplier.slug])
    canvas = Canvas(str(target), pagesize=A4, invariant=1, pageCompression=0)
    canvas.setTitle(f"{supplier.name} invoice {bill.number}")
    canvas.setAuthor(supplier.name)
    rows = [_cells(line, supplier.slug) for line in bill.lines]
    sheet = _Sheet(canvas, supplier, bill, rows)

    # Split the rows into pages first, so the footer can say "of 2".
    pages: list[list[dict[str, str]]] = [[]]
    room = HEIGHT - 62 * mm - BOTTOM
    for row in rows:
        if sheet.height(row) > room:
            pages.append([])
            room = HEIGHT - 36 * mm - BOTTOM
        pages[-1].append(row)
        room -= sheet.height(row)

    for number, page in enumerate(pages, 1):
        sheet.paper()
        top = sheet.header() if number == 1 else sheet.continued()
        y = sheet.heading_row(top)
        for row in page:
            y = sheet.row(row, y)
        sheet.close_table(top, y)
        if number == len(pages):
            y = sheet.total(y)
            if bill.note:
                sheet.text(sheet.left, y - 10 * mm, bill.note, size=10)
        sheet.footer(number, len(pages))
        canvas.showPage()
    canvas.save()
