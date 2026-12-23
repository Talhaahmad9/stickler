"""Page design: one look for each supplier."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    PageBreak,
    PageTemplate,
    Paragraph,
)

from samples.model import Document, SampleClause, Supplier

FONTS = Path(__file__).parent / "fonts"
FOOTER = "Sample document. All names and prices are made up."
WIDTH, HEIGHT = A4


@dataclass(frozen=True)
class Look:
    font: str
    files: tuple[str, str]  # regular and bold
    size: float
    leading: float
    left: float  # where the hanging number starts
    hang: float  # from the number to the text
    right: float
    top: float
    bottom: float
    ink: str  # numbers and headings
    header: str
    run_in: bool = False  # the clause heading opens the paragraph
    centred_sections: bool = False


LOOKS = {
    "skelderwick": Look(
        "Barlow",
        ("barlow/Barlow-Regular.ttf", "barlow/Barlow-Bold.ttf"),
        size=10.5,
        leading=14.5,
        left=20 * mm,
        hang=15 * mm,
        right=30 * mm,
        top=27 * mm,
        bottom=22 * mm,
        ink="#17375E",
        header="heavy_rule",
    ),
    "quarnfold": Look(
        "ZillaSlab",
        ("zillaslab/ZillaSlab-Regular.ttf", "zillaslab/ZillaSlab-Bold.ttf"),
        size=10.5,
        leading=14.5,
        left=26 * mm,
        hang=17 * mm,
        right=26 * mm,
        top=28 * mm,
        bottom=24 * mm,
        ink="#5A3A1B",
        header="centred",
        centred_sections=True,
    ),
    "tolverrick": Look(
        "PTSerif",
        ("ptserif/PT_Serif-Web-Regular.ttf", "ptserif/PT_Serif-Web-Bold.ttf"),
        size=10,
        leading=14.5,
        left=24 * mm,
        hang=20 * mm,
        right=22 * mm,
        top=30 * mm,
        bottom=22 * mm,
        ink="#6B1F2A",
        header="flush_right",
        run_in=True,
    ),
    "ravelstrand": Look(
        "AlegreyaSans",
        (
            "alegreyasans/AlegreyaSans-Regular.ttf",
            "alegreyasans/AlegreyaSans-Bold.ttf",
        ),
        size=11.5,
        leading=15,
        left=18 * mm,
        hang=13 * mm,
        right=40 * mm,
        top=28 * mm,
        bottom=20 * mm,
        ink="#1F4D3A",
        header="rule_above",
    ),
}


def _register(look: Look) -> None:
    bold = f"{look.font}-Bold"
    pdfmetrics.registerFont(TTFont(look.font, FONTS / look.files[0]))
    pdfmetrics.registerFont(TTFont(bold, FONTS / look.files[1]))
    pdfmetrics.registerFontFamily(
        look.font, normal=look.font, bold=bold, italic=look.font, boldItalic=bold
    )


class ClauseBlock(Flowable):
    """A clause kept whole on one page, its number hanging in the margin."""

    def __init__(
        self, look: Look, clause: SampleClause, seen: Callable[[str, int], None]
    ) -> None:
        super().__init__()
        self.look, self.clause, self.seen = look, clause, seen
        body = ParagraphStyle(
            "body", fontName=look.font, fontSize=look.size, leading=look.leading
        )
        heading = ParagraphStyle(
            "heading",
            parent=body,
            fontName=f"{look.font}-Bold",
            textColor=HexColor(look.ink),
        )
        # A currency code never sits at the end of a line without its number.
        text = escape(clause.text).replace("USD ", "USD\u00a0")
        if look.run_in:
            title = f'<font color="{look.ink}"><b>{escape(clause.heading)}.</b></font>'
            self.parts = [Paragraph(f"{title} {text}", body)]
        else:
            self.parts = [
                Paragraph(escape(clause.heading), heading),
                Paragraph(text, body),
            ]
        self.spaceAfter = look.leading * 0.75

    def wrap(self, availWidth: float, availHeight: float) -> tuple[float, float]:
        self.width = availWidth
        inner = availWidth - self.look.hang
        self.heights = [part.wrap(inner, availHeight)[1] for part in self.parts]
        self.height = sum(self.heights)
        return availWidth, self.height

    def draw(self) -> None:
        look, canvas = self.look, self.canv
        y = self.height
        for part, height in zip(self.parts, self.heights, strict=True):
            y -= height
            part.drawOn(canvas, look.hang, y)
        canvas.setFont(f"{look.font}-Bold", look.size)
        canvas.setFillColor(HexColor(look.ink))
        # Level with the first line of text.
        canvas.drawString(0, self.height - look.size, self.clause.number)
        self.seen(self.clause.number, canvas.getPageNumber())


def _page(look: Look, supplier: Supplier, title: str, canvas: Canvas) -> None:
    bold = f"{look.font}-Bold"
    left, right = look.left, WIDTH - look.right
    top = HEIGHT - 15 * mm
    page = f"Page {canvas.getPageNumber()}"
    canvas.saveState()
    canvas.setStrokeColor(HexColor(look.ink))
    canvas.setFillColor(black)
    if look.header == "heavy_rule":
        canvas.setFont(bold, 10)
        canvas.drawString(left, top, supplier.name)
        canvas.setFont(look.font, 9)
        canvas.drawRightString(right, top, title)
        canvas.setLineWidth(2.2)
        canvas.line(left, top - 7, right, top - 7)
        canvas.drawRightString(right, 11 * mm, page)
    elif look.header == "centred":
        canvas.setFont(bold, 10.5)
        canvas.drawCentredString(WIDTH / 2, top, supplier.name)
        canvas.setFont(look.font, 9)
        canvas.drawCentredString(WIDTH / 2, top - 12, title)
        canvas.setLineWidth(0.5)
        canvas.line(left, top - 20, right, top - 20)
        canvas.drawRightString(right, 11 * mm, page)
    elif look.header == "flush_right":
        canvas.setFont(bold, 10)
        canvas.drawRightString(right, top, supplier.name)
        canvas.setFont(look.font, 8.5)
        canvas.drawRightString(right, top - 12, f"{title}, {page.lower()}")
    else:
        canvas.setLineWidth(1)
        canvas.line(left, top + 12, right, top + 12)
        canvas.setFont(bold, 10)
        canvas.drawString(left, top, f"{supplier.name}: {title}")
        canvas.setFont(look.font, 9.5)
        canvas.drawRightString(right, top, page)
    canvas.setFont(look.font, 8)
    canvas.drawString(left, 11 * mm, FOOTER)
    canvas.restoreState()


class _Heading(Paragraph):
    keepWithNext = 1


def _story(
    look: Look,
    supplier: Supplier,
    document: Document,
    seen: Callable[[str, int], None],
) -> list[Flowable]:
    body = ParagraphStyle(
        "intro",
        fontName=look.font,
        fontSize=look.size,
        leading=look.leading,
        leftIndent=look.hang,
        spaceAfter=look.leading,
    )
    bold = f"{look.font}-Bold"
    title = ParagraphStyle(
        "title",
        parent=body,
        fontName=bold,
        fontSize=19,
        leading=23,
        textColor=HexColor(look.ink),
    )
    section = ParagraphStyle(
        "section",
        parent=body,
        fontName=bold,
        fontSize=13,
        leading=17,
        leftIndent=0,
        spaceBefore=look.leading,
        spaceAfter=look.leading * 0.7,
        textColor=HexColor(look.ink),
        alignment=1 if look.centred_sections else 0,
    )
    story: list[Flowable] = [
        Paragraph(escape(document.title), title),
        Paragraph(escape(document.intro), body),
    ]
    for part in document.sections:
        # The schedule of charges starts on a fresh page, as a schedule does.
        if part is supplier.schedule[0]:
            story.append(PageBreak())
        if part.title:
            story.append(
                _Heading(escape(f"{part.label}\u00a0\u00a0{part.title}"), section)
            )
        story.extend(ClauseBlock(look, clause, seen) for clause in part.clauses)
    return story


def render(supplier: Supplier, document: Document, target: Path) -> dict[str, int]:
    """Writes the PDF and returns the page each clause number starts on."""
    look = LOOKS[supplier.slug]
    _register(look)
    pages: dict[str, int] = {}
    template = BaseDocTemplate(
        str(target),
        pagesize=A4,
        title=f"{supplier.name}: {document.title}",
        author=supplier.name,
        # The same bytes on every run and every machine: no clock, and no zlib,
        # whose output differs between platforms.
        invariant=1,
        pageCompression=0,
    )
    frame = Frame(
        look.left,
        look.bottom,
        WIDTH - look.left - look.right,
        HEIGHT - look.top - look.bottom,
        leftPadding=0,
        rightPadding=0,
        topPadding=0,
        bottomPadding=0,
    )
    template.addPageTemplates(
        PageTemplate(
            frames=[frame],
            onPage=lambda c, _: _page(look, supplier, document.title, c),
        )
    )
    template.build(_story(look, supplier, document, pages.__setitem__))
    return pages
