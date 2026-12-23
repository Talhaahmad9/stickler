"""A real Postgres for tests, in a schema of its own."""

import os
import secrets
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg import Connection, sql

SCHEMA = f"test_{secrets.token_hex(8)}"


def database_of(url: str) -> tuple[str, int, str]:
    parts = urlsplit(url)
    host = (parts.hostname or "").replace("-pooler", "")
    return host, parts.port or 5432, parts.path


def database_url() -> str:
    """Only TEST_DATABASE_URL. Never the loader's database."""
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url:
        reason = "TEST_DATABASE_URL is not set"
        if os.environ.get("CI"):
            pytest.fail(reason)
        pytest.skip(reason)
    other = os.environ.get("LOADER_DATABASE_URL", "")
    if other and database_of(other) == database_of(url):
        pytest.fail("TEST_DATABASE_URL and LOADER_DATABASE_URL are the same database")
    return url


def connect(url: str) -> Connection:
    conn = psycopg.connect(url, autocommit=True, connect_timeout=15)
    conn.execute(sql.SQL("set search_path to {}").format(sql.Identifier(SCHEMA)))
    return conn
