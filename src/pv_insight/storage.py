"""Store measurements in TimescaleDB (ADR 0002)."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from importlib import resources

import psycopg
from psycopg import Connection, sql
from psycopg.abc import PQGen
from psycopg.types.json import Jsonb

CONNECT_TIMEOUT_S = 5


@dataclass(frozen=True)
class Row:
    """One cycle: `values` by column name, `raw_words` by register address.

    The raw words make it possible to correct a wrong sign or scaling later.
    """

    time: datetime
    values: Mapping[str, float | None]
    raw_words: Mapping[int, list[int]]


class LimitedConnection(Connection):
    """A connection that can give up waiting for an answer.

    psycopg itself waits without a limit, for example if the server is frozen or another
    connection has locked the table.
    """

    _deadline = math.inf

    def limit(self, seconds: float) -> None:
        """Close the connection and raise an `OperationalError` after this time."""
        self._seconds = seconds
        self._deadline = time.monotonic() + seconds

    def wait[T](self, gen: PQGen[T], interval: float = 0.1, timeout: float | None = None) -> T:
        if self._deadline < math.inf:
            timeout = max(0.0, self._deadline - time.monotonic())
        try:
            return super().wait(gen, interval, timeout)
        except psycopg.OperationalError as exc:
            if time.monotonic() < self._deadline:
                raise
            # Closing at once avoids a rollback, which would have to wait as well.
            self.close()
            raise psycopg.OperationalError(f"no answer within {self._seconds:g} s") from exc


def connect(database_url: str) -> LimitedConnection:
    """Open a connection in autocommit mode; gives up after a few seconds."""
    return LimitedConnection.connect(
        database_url, autocommit=True, connect_timeout=CONNECT_TIMEOUT_S
    )


def migrate(connection: Connection) -> list[str]:
    """Apply all pending migrations in order and return their names.

    Each `migrations/NNNN_name.sql` runs once per database, in its own transaction. Never
    change a released migration, add a new one. The connection has to be in autocommit mode.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    applied = {name for (name,) in connection.execute("SELECT name FROM schema_migrations")}
    scripts = {
        file.name.removesuffix(".sql"): file
        for file in (resources.files("pv_insight") / "migrations").iterdir()
        if file.name.endswith(".sql")
    }
    pending = sorted(scripts.keys() - applied)
    for name in pending:
        with connection.transaction():
            connection.execute(scripts[name].read_bytes())
            connection.execute("INSERT INTO schema_migrations (name) VALUES (%s)", [name])
    return pending


def store_row(connection: Connection, row: Row) -> None:
    """Store one cycle.

    A second write for the same time changes nothing, so it is safe to repeat a write.
    """
    fields = {"time": row.time, **row.values, "raw_words": Jsonb(dict(row.raw_words))}
    connection.execute(
        sql.SQL(
            "INSERT INTO measurements ({columns}) VALUES ({values}) ON CONFLICT (time) DO NOTHING"
        ).format(
            columns=sql.SQL(", ").join(map(sql.Identifier, fields)),
            values=sql.SQL(", ").join([sql.Placeholder()] * len(fields)),
        ),
        list(fields.values()),
    )
