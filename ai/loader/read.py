"""Reads contracts and their amendments from PDF files.

The text is data, never instructions. Anything that doesn't fit stops the load.
"""

import hashlib
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from loader.sources import Source
from stickler.contracts import Clause, Contract

# Where things sit on the page, in points from the bottom left.
HEADER_ABOVE, FOOTER_BELOW = 770, 45  # running headers and footers
LARGE = 12.5  # titles and section headings are bigger than this

_DATE = re.compile(
    r"\b\d{1,2} (?:January|February|March|April|May|June|July|August|September"
    r"|October|November|December) \d{4}\b"
)
_REPLACES = re.compile(r"Clause (\S+) is replaced by:")


class LoadError(Exception):
    pass


@dataclass(frozen=True)
class Document:
    file: str
    contract_id: str
    kind: str  # "contract" or "amendment"
    valid_from: date
    page_count: int
    sha256: str


@dataclass(frozen=True)
class LoadedClause:
    clause: Clause
    heading: str
    document: str  # the file name


@dataclass(frozen=True)
class Loaded:
    contracts: tuple[Contract, ...]
    documents: tuple[Document, ...]
    clauses: tuple[LoadedClause, ...]  # a replaced clause comes before its successor


@dataclass(frozen=True)
class _Fragment:
    x: float
    y: float
    size: float
    bold: bool
    text: str


@dataclass(frozen=True)
class _Printed:
    number: str
    heading: str
    text: str
    page: int


@dataclass(frozen=True)
class _File:
    intro: str
    clauses: list[_Printed]
    page_count: int
    sha256: str


def _join(parts: Sequence[str]) -> str:
    # Also turns the non-breaking space after "USD" into a normal one.
    return " ".join("".join(parts).split())


def _fragments(page: Any) -> list[_Fragment]:
    found: list[_Fragment] = []

    def visit(text: str, cm: Any, tm: Any, font: Any, size: float) -> None:
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        bold = "Bold" in str((font or {}).get("/BaseFont", ""))
        # Blank fragments report odd positions, but they separate words.
        if text and (not text.strip() or FOOTER_BELOW <= y <= HEADER_ABOVE):
            found.append(_Fragment(x, y, size, bold, text))

    page.extract_text(visitor_text=visit)
    return found


def _read_file(path: Path) -> _File:
    try:
        content = path.read_bytes()
        pages = [_fragments(page) for page in PdfReader(io.BytesIO(content)).pages]
    except Exception as error:
        raise LoadError(f"{path.name}: cannot be read ({error})") from error

    inked = [f for page in pages for f in page if f.text.strip()]
    if not inked:
        raise LoadError(f"{path.name} page 1: no text")
    margin = min(f.x for f in inked)  # clause numbers hang here

    intro: list[str] = []
    clauses: list[_Printed] = []
    started = False  # past the opening paragraph
    for number, page in enumerate(pages, 1):
        where = f"{path.name} page {number}"
        if not any(f.text.strip() for f in page):
            raise LoadError(f"{where}: no text")
        heading: list[str] = []
        body: list[str] = []
        for f in page:
            if not f.text.strip():
                for part in (heading, body, intro):
                    part.append(f.text)
            elif f.size > LARGE:
                if _join(heading + body):
                    raise LoadError(f"{where}: text with no clause number")
                started = started or bool(_join(intro))
            elif f.bold and f.x < margin + 1:
                if not (_join(heading) and _join(body)):
                    raise LoadError(f"{where}: {f.text.strip()} has no heading or text")
                title = _join(heading).removesuffix(".")  # a run-in heading's stop
                clauses.append(_Printed(f.text.strip(), title, _join(body), number))
                heading, body = [], []
            elif f.bold:
                if _join(body):
                    raise LoadError(f"{where}: text with no clause number")
                started = True
                heading.append(f.text)
            elif _join(heading):
                body.append(f.text)
            elif number == 1 and not started:
                intro.append(f.text)
            else:
                raise LoadError(f"{where}: text with no heading")
        if _join(heading + body):
            raise LoadError(f"{where}: text with no clause number")
    if not clauses:
        raise LoadError(f"{path.name} page 1: no clauses")
    digest = hashlib.sha256(content).hexdigest()
    return _File(_join(intro), clauses, len(pages), digest)


def _dates(file: str, intro: str, expected: int) -> list[date]:
    found = _DATE.findall(intro)
    if len(found) != expected:
        raise LoadError(
            f"{file} page 1: the opening paragraph has {len(found)} dates, "
            f"expected {expected}"
        )
    try:
        return [datetime.strptime(text, "%d %B %Y").date() for text in found]
    except ValueError as error:
        raise LoadError(f"{file} page 1: {error}") from error


def _read_contract(folder: Path, source: Source) -> Loaded:
    main = _read_file(folder / source.contract_file)
    start, end = _dates(source.contract_file, main.intro, 2)
    contract = Contract(
        id=source.contract_id,
        supplier=source.supplier,
        customer=source.customer,
        valid_from=start,
        valid_to=end,
    )
    amendments = [(name, _read_file(folder / name)) for name in source.amendment_files]
    dated = sorted(
        ((_dates(name, file.intro, 1)[0], name, file) for name, file in amendments),
        key=lambda entry: entry[0],
    )

    documents: list[Document] = []
    clauses: list[LoadedClause] = []
    numbers: set[str] = set()
    original: dict[str, str] = {}  # any version's number: the first one's
    latest: dict[str, Clause] = {}  # by the first version's number
    contract_file = (start, source.contract_file, main)
    for kind, (valid_from, name, file) in [
        ("contract", contract_file),
        *(("amendment", entry) for entry in dated),
    ]:
        documents.append(
            Document(name, contract.id, kind, valid_from, file.page_count, file.sha256)
        )
        for printed in file.clauses:
            where = f"{name} page {printed.page}"
            if printed.number in numbers:
                raise LoadError(f"{where}: number {printed.number} is used twice")
            numbers.add(printed.number)
            root, replaces = printed.number, None
            if kind == "amendment":
                named = _REPLACES.match(printed.text)
                if not named or named[1] not in original:
                    raise LoadError(f"{where}: does not replace a known clause")
                root = original[named[1]]
                if latest[root].valid_from >= valid_from:
                    raise LoadError(f"{where}: {named[1]} changes twice on one date")
                replaces = latest[root].id
            try:
                clause = Clause(
                    id=f"{contract.id}/{printed.number}",
                    contract_id=contract.id,
                    number=printed.number,
                    page=printed.page,
                    text=printed.text,
                    valid_from=valid_from,
                    valid_to=end,
                    replaces=replaces,
                )
            except ValueError as error:
                raise LoadError(f"{where}: {error}") from error
            original[printed.number] = root
            latest[root] = clause
            clauses.append(LoadedClause(clause, printed.heading, name))
    return Loaded((contract,), tuple(documents), tuple(clauses))


def read(folder: Path, sources: Sequence[Source]) -> Loaded:
    found = [_read_contract(folder, source) for source in sources]
    return Loaded(
        tuple(c for one in found for c in one.contracts),
        tuple(d for one in found for d in one.documents),
        tuple(c for one in found for c in one.clauses),
    )
