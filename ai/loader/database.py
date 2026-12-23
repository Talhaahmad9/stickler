"""Migrations, and saving what was read. Needs a direct, autocommit connection."""

import hashlib
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from psycopg import Connection, sql

from loader.read import Loaded, LoadError

MIGRATIONS = Path(__file__).parent / "migrations"

Row = dict[str, Any]


@dataclass(frozen=True)
class Counts:
    added: int
    changed: int
    unchanged: int


def lock(conn: Connection) -> None:
    """Held until the connection closes. One per schema."""
    row = conn.execute(
        "select pg_try_advisory_lock("
        "hashtext('stickler loader'), hashtext(current_schema()))"
    ).fetchone()
    if row is None or not row[0]:
        raise LoadError("another load is running")


def migrate(conn: Connection, folder: Path = MIGRATIONS) -> None:
    conn.execute(
        "create table if not exists schema_migrations ("
        "name text constraint schema_migrations_pkey primary key, "
        "checksum text not null, "
        "applied_at timestamptz not null default now())"
    )
    applied: dict[str, str] = dict(
        conn.execute("select name, checksum from schema_migrations").fetchall()
    )
    files = {
        # The same checksum whatever line endings the checkout used.
        path.name: path.read_bytes().replace(b"\r\n", b"\n")
        for path in sorted(folder.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    }
    checksums = {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}
    for name, checksum in applied.items():
        if checksums.get(name) != checksum:
            raise LoadError(
                f"migration {name} was applied, but its file has changed or is gone. "
                "Put it back, and make the change in a new migration."
            )
    for name, body in files.items():
        if name not in applied:
            with conn.transaction():
                conn.execute(body)
                conn.execute(
                    "insert into schema_migrations (name, checksum) values (%s, %s)",
                    (name, checksums[name]),
                )


def _tables(loaded: Loaded) -> list[tuple[str, str, list[Row]]]:
    """Table, key column and rows, in the order they can be inserted."""
    clauses = [
        {**dict(c.clause), "heading": c.heading, "document": c.document}
        for c in loaded.clauses
    ]
    return [
        ("contracts", "id", [dict(c) for c in loaded.contracts]),
        ("documents", "file", [asdict(d) for d in loaded.documents]),
        ("clauses", "id", clauses),
    ]


def _stored(conn: Connection, table: str, key: str) -> dict[str, Row]:
    query = sql.SQL("select * from {}").format(sql.Identifier(table))
    cursor = conn.execute(query)
    names = [column.name for column in cursor.description or ()]
    rows = (dict(zip(names, values, strict=True)) for values in cursor)
    return {row[key]: row for row in rows}


def _write(
    conn: Connection, table: str, key: str, new: Sequence[Row], changed: Sequence[Row]
) -> None:
    columns = list((new or changed or [{}])[0])
    if new:
        insert = sql.SQL("insert into {} ({}) values ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(map(sql.Placeholder, columns)),
        )
        conn.cursor().executemany(insert, new)
    if changed:
        update = sql.SQL("update {} set {} where {} = {}").format(
            sql.Identifier(table),
            sql.SQL(", ").join(
                sql.SQL("{} = {}").format(sql.Identifier(c), sql.Placeholder(c))
                for c in columns
                if c != key
            ),
            sql.Identifier(key),
            sql.Placeholder(key),
        )
        conn.cursor().executemany(update, changed)


def save(conn: Connection, loaded: Loaded) -> dict[str, Counts]:
    """Everything or nothing. Never deletes."""
    counts = {}
    with conn.transaction():
        plan = []
        for table, key, rows in _tables(loaded):
            stored = _stored(conn, table, key)
            gone = sorted(stored.keys() - {row[key] for row in rows})
            if gone:
                raise LoadError(
                    f"the database holds {len(gone)} {table} that the PDFs no longer "
                    f"have, such as {gone[0]}. Nothing was changed."
                )
            new = [row for row in rows if row[key] not in stored]
            changed = [
                row
                for row in rows
                if row[key] in stored
                and any(stored[row[key]][name] != value for name, value in row.items())
            ]
            plan.append((table, key, new, changed))
            unchanged = len(rows) - len(new) - len(changed)
            counts[table] = Counts(len(new), len(changed), unchanged)
        for table, key, new, changed in plan:
            _write(conn, table, key, new, changed)
    return counts
