"""uv run --env-file .env.local python -m loader"""

import os
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg

from loader.database import lock, migrate, save
from loader.read import LoadError, read
from loader.sources import SOURCES

SETTING = "LOADER_DATABASE_URL"
CONTRACTS = Path(__file__).parent.parent / "samples" / "contracts"


def redact(text: str, url: str) -> str:
    password = urlsplit(url).password or ""
    for secret in (url, password, unquote(password)):
        if secret:
            text = text.replace(secret, "[hidden]")
    return text


def check_url(url: str) -> None:
    """The messages never repeat any part of the value."""
    if not url:
        raise LoadError(f"{SETTING} is not set")
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host or parts.scheme not in ("postgres", "postgresql"):
        raise LoadError(f"{SETTING} is not a postgresql:// address")
    if "-pooler" in host:
        raise LoadError(
            f"{SETTING} is a pooled connection; use the direct one (pooling off)"
        )


def main() -> int:
    url = os.environ.get(SETTING, "")
    started = time.monotonic()
    try:
        check_url(url)
        loaded = read(CONTRACTS, SOURCES)
        try:
            conn = psycopg.connect(url, autocommit=True, connect_timeout=15)
        except psycopg.Error:
            # libpq can quote pieces of a badly formed address, so say nothing more.
            raise LoadError(f"could not connect; check {SETTING}") from None
        with conn:
            lock(conn)
            migrate(conn)
            counts = save(conn, loaded)
    except LoadError as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - a traceback could show the address
        print(redact(f"{type(error).__name__}: {error}", url), file=sys.stderr)
        return 1
    for table, c in counts.items():
        print(
            f"{table:10} added {c.added}, changed {c.changed}, unchanged {c.unchanged}"
        )
    print(f"done in {time.monotonic() - started:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
