"""Reading the PDFs, and the checks that need no database."""

import ast
import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from loader.__main__ import check_url, main, redact
from loader.read import Loaded, LoadError, read
from loader.sources import SOURCES, Source

AI = Path(__file__).parent.parent
TRUTH = json.loads((AI / "samples/truth/clauses.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def loaded(tmp_path_factory: pytest.TempPathFactory) -> Loaded:
    """Read from a folder that holds the PDFs and nothing else."""
    folder = tmp_path_factory.mktemp("pdfs")
    for path in (AI / "samples" / "contracts").glob("*.pdf"):
        shutil.copy(path, folder)
    return read(folder, SOURCES)


def test_every_clause_matches_the_answers(loaded: Loaded) -> None:
    names: tuple[str, ...] = (
        "id",
        "contract_id",
        "number",
        "heading",
        "page",
        "text",
        "file",
    )
    names += ("valid_from", "valid_to", "replaces")
    expected = {r["id"]: {n: r[n] for n in names} for r in TRUTH["clauses"]}
    got = {
        c.clause.id: c.clause.model_dump(mode="json")
        | {"heading": c.heading, "file": c.document}
        for c in loaded.clauses
    }

    assert len(loaded.clauses) == len(got) == 1632
    assert got == expected


def test_contracts_and_amendment_dates_match(loaded: Loaded) -> None:
    for contract, expected in zip(loaded.contracts, TRUTH["contracts"], strict=True):
        mine = [d for d in loaded.documents if d.contract_id == contract.id]
        got = contract.model_dump(mode="json") | {
            "file": mine[0].file,
            "amendments": [
                {"file": d.file, "valid_from": d.valid_from.isoformat()}
                for d in mine[1:]
            ],
        }
        assert got == expected


def test_the_loader_takes_nothing_from_samples() -> None:
    imported = set()
    for path in (AI / "loader").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)

    assert not [name for name in imported if name and name.startswith("samples")]


# Small PDFs, laid out like the real ones: a number hangs left of its clause.

INTRO = "It runs from 1 January 2026 to 31 December 2026."
AMENDED = "It takes effect on 1 April 2026."


def pdf(path: Path, intro: str, *clauses: tuple[str | None, str]) -> None:
    canvas = Canvas(str(path))
    canvas.setFont("Helvetica-Bold", 19)
    canvas.drawString(100, 750, "Agreement")
    canvas.setFont("Helvetica", 10)
    canvas.drawString(100, 720, intro)
    for n, (number, text) in enumerate(clauses):
        y = 680 - 60 * n
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(100, y, "Heading")
        canvas.setFont("Helvetica", 10)
        canvas.drawString(100, y - 15, text)
        if number:
            canvas.setFont("Helvetica-Bold", 10)
            canvas.drawString(60, y - 15, number)
    canvas.save()


def read_pair(folder: Path) -> Loaded:
    source = Source("X", "Supplier", "Customer", "c.pdf", ("a.pdf",))
    return read(folder, [source])


def test_a_small_contract_reads(tmp_path: Path) -> None:
    pdf(tmp_path / "c.pdf", INTRO, ("1.1", "USD 1.00 per box."))
    pdf(tmp_path / "a.pdf", AMENDED, ("A1", "Clause 1.1 is replaced by: none."))

    old, new = read_pair(tmp_path).clauses

    assert (old.clause.number, old.heading) == ("1.1", "Heading")
    assert (new.clause.replaces, new.clause.valid_from) == ("X/1.1", date(2026, 4, 1))


GOOD = ("1.1", "Text.")
CHANGE = ("A1", "Clause 1.1 is replaced by: more.")


@pytest.mark.parametrize(
    ("intro", "clauses", "amended", "change", "message"),
    [
        ("No date.", [GOOD], AMENDED, CHANGE, "c.pdf page 1: .* 0 dates"),
        (INTRO, [GOOD], "No date.", CHANGE, "a.pdf page 1: .* 0 dates"),
        (INTRO, [GOOD], INTRO, CHANGE, "a.pdf page 1: .* 2 dates"),
        (INTRO, [GOOD, GOOD], AMENDED, CHANGE, "c.pdf page 1: number 1.1 is used"),
        (INTRO, [GOOD, (None, "Lost.")], AMENDED, CHANGE, "c.pdf page 1: text with no"),
        (INTRO, [(None, "Lost."), GOOD], AMENDED, CHANGE, "c.pdf page 1: text with no"),
        (
            INTRO,
            [GOOD],
            AMENDED,
            ("A1", "Clause 9.9 is replaced by: x."),
            "a.pdf page 1: does not replace a known clause",
        ),
    ],
)
def test_what_does_not_fit_stops_the_load(
    tmp_path: Path,
    intro: str,
    clauses: list[tuple[str | None, str]],
    amended: str,
    change: tuple[str, str],
    message: str,
) -> None:
    pdf(tmp_path / "c.pdf", intro, *clauses)
    pdf(tmp_path / "a.pdf", amended, change)

    with pytest.raises(LoadError, match=message):
        read_pair(tmp_path)


def test_errors_hide_the_address_and_password() -> None:
    url = "postgresql://me:p%40ss@db.example/x"

    assert redact(f"{url} p%40ss p@ss", url) == "[hidden] [hidden] [hidden]"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "host=db password=secret",
        "postgresql://me:secret@ep-x-pooler.neon.tech/db",
        "postgresql://me:secret@host:notaport/db",
    ],
)
def test_a_bad_setting_is_refused_without_showing_it(url: str) -> None:
    with pytest.raises(LoadError) as error:
        check_url(url)

    assert "LOADER_DATABASE_URL" in str(error.value)
    assert "secret" not in str(error.value)


def test_a_failed_connection_shows_nothing_of_the_address(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "postgresql://me:s3cret@127.0.0.1:1/db"
    monkeypatch.setenv("LOADER_DATABASE_URL", url)

    assert main() == 1
    assert capsys.readouterr().err.strip() == (
        "could not connect; check LOADER_DATABASE_URL"
    )
