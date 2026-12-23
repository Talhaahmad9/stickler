"""The loader against a real Postgres, in a schema of its own.

uv run --env-file .env.local pytest
"""

import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import psycopg
import pytest
from postgres import connect
from psycopg import Connection, sql
from psycopg.rows import dict_row

from loader.database import MIGRATIONS, Counts, lock, migrate, save
from loader.read import Loaded, LoadError, read
from loader.sources import SOURCES
from stickler.contracts import Clause
from stickler.in_force import clauses_in_force

CONTRACTS = Path(__file__).parent.parent / "samples" / "contracts"
ROWS = {"contracts": 4, "documents": 14, "clauses": 1632}


@pytest.fixture(scope="module")
def loaded() -> Loaded:
    return read(CONTRACTS, SOURCES)


def count(conn: Connection, table: str) -> int:
    query = sql.SQL("select count(*) from {}").format(sql.Identifier(table))
    row = conn.execute(query).fetchone()
    assert row is not None
    return int(row[0])


def test_an_empty_database_is_filled_and_a_second_run_changes_nothing(
    conn: Connection, loaded: Loaded
) -> None:
    migrate(conn)
    first = save(conn, loaded)
    migrate(conn)
    second = save(conn, loaded)

    assert first == {table: Counts(n, 0, 0) for table, n in ROWS.items()}
    assert second == {table: Counts(0, 0, n) for table, n in ROWS.items()}
    assert {table: count(conn, table) for table in ROWS} == ROWS

    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "select id, contract_id, number, page, text, valid_from, valid_to, "
            "replaces from clauses where contract_id = %s",
            ("SH-OK",),
        ).fetchall()
    clauses = [Clause.model_validate(row) for row in rows]
    in_force = [
        [
            c.id
            for c in clauses_in_force(clauses, day)
            if c.id in {"SH-OK/9.14", "SH-OK/A1.1", "SH-OK/A2.1"}
        ]
        for day in (date(2026, 3, 31), date(2026, 4, 1), date(2026, 7, 1))
    ]
    assert in_force == [["SH-OK/9.14"], ["SH-OK/A1.1"], ["SH-OK/A2.1"]]


def test_a_changed_clause_is_updated_and_a_missing_one_stops_the_load(
    conn: Connection, loaded: Loaded
) -> None:
    migrate(conn)
    save(conn, loaded)
    first, *rest = loaded.clauses
    edited = replace(first, heading="A new heading")

    counts = save(conn, replace(loaded, clauses=(edited, *rest)))

    assert counts["clauses"] == Counts(0, 1, 1631)
    with pytest.raises(LoadError, match="1 clauses that the PDFs no longer have"):
        save(conn, replace(loaded, clauses=loaded.clauses[:-1]))
    assert count(conn, "clauses") == 1632


def test_a_failure_halfway_leaves_nothing_behind(
    conn: Connection, loaded: Loaded
) -> None:
    migrate(conn)
    *rest, last = loaded.clauses
    bad = replace(loaded, clauses=(*rest, replace(last, heading=" ")))

    with pytest.raises(psycopg.errors.CheckViolation, match="clauses_heading_not"):
        save(conn, bad)

    assert [count(conn, table) for table in ROWS] == [0, 0, 0]


def test_a_clause_cannot_replace_one_from_another_contract(
    conn: Connection, loaded: Loaded
) -> None:
    migrate(conn)
    save(conn, loaded)

    with pytest.raises(
        psycopg.errors.ForeignKeyViolation, match="replaces_same_contract"
    ):
        conn.execute(
            "update clauses set replaces = %s where id = %s",
            ("QB-OK/10-01", "SH-OK/A1.1"),
        )


def test_a_changed_migration_file_stops_the_run(
    conn: Connection, tmp_path: Path
) -> None:
    folder = Path(shutil.copytree(MIGRATIONS, tmp_path / "migrations"))
    migrate(conn, folder)
    path = next(folder.glob("0001_*.sql"))
    path.write_bytes(path.read_bytes() + b"-- edited\n")

    with pytest.raises(LoadError, match=f"{path.name} was applied"):
        migrate(conn, folder)


def test_two_runs_cannot_overlap(conn: Connection, url: str) -> None:
    lock(conn)

    with connect(url) as other, pytest.raises(LoadError, match="another load"):
        lock(other)
