import os
import socket
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import pytest
from postgres import SCHEMA, connect, database_url
from psycopg import Connection, sql

# asyncio connects to itself on Windows.
_LOCAL = ("127.0.0.1", "::1", "localhost")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A test that reaches for the network fails, even if it catches the error."""
    tried: list[object] = []
    # psycopg looks the database's name up in Python, then connects in C.
    database = urlsplit(os.environ.get("TEST_DATABASE_URL", "")).hostname

    def guard(real: Any, host_of: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            host = host_of(args)
            if host not in (*_LOCAL, database):
                tried.append(host)
                raise OSError("tests may not use the network")
            return real(*args, **kwargs)

        return call

    for name in ("connect", "connect_ex"):
        real = getattr(socket.socket, name)
        monkeypatch.setattr(
            socket.socket,
            name,
            guard(real, lambda a: a[1][0] if isinstance(a[1], tuple) else "localhost"),
        )
    monkeypatch.setattr(
        socket, "getaddrinfo", guard(socket.getaddrinfo, lambda a: a[0])
    )
    for setting in ("STICKLER_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(setting, raising=False)
    yield
    assert not tried, f"the test tried to use the network: {tried}"


@pytest.fixture
def url() -> str:
    return database_url()


@pytest.fixture
def conn(url: str) -> Iterator[Connection]:
    name = sql.Identifier(SCHEMA)
    with connect(url) as conn:
        conn.execute(sql.SQL("create schema {}").format(name))
        try:
            yield conn
        finally:
            conn.execute(sql.SQL("drop schema {} cascade").format(name))
