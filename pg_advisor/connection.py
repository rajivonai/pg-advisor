from __future__ import annotations

import psycopg
from psycopg.rows import dict_row


def connect(url: str | None = None, **kwargs: str | int) -> psycopg.Connection:
    """Return a psycopg3 connection with dict_row factory and read-committed isolation."""
    if url:
        conn = psycopg.connect(url, row_factory=dict_row)
    else:
        conn = psycopg.connect(row_factory=dict_row, **kwargs)
    conn.autocommit = True
    return conn


def fetch_version(conn: psycopg.Connection) -> str:
    row = conn.execute("SELECT version()").fetchone()
    return row["version"] if row else "unknown"


def fetch_one(conn: psycopg.Connection, sql: str, params: tuple = ()) -> dict | None:
    return conn.execute(sql, params).fetchone()


def fetch_all(conn: psycopg.Connection, sql: str, params: tuple = ()) -> list[dict]:
    return conn.execute(sql, params).fetchall()
