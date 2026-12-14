"""Store measurements in TimescaleDB (ADR 0002)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from importlib import resources

from psycopg import Connection, sql
from psycopg.types.json import Jsonb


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


def store_row(
    connection: Connection,
    time: datetime,
    values: Mapping[str, float | None],
    raw_words: Mapping[int, list[int]],
) -> None:
    """Store one cycle: `values` by column name, `raw_words` by register address.

    The raw words make it possible to correct a wrong sign or scaling later.

    A second write for the same time changes nothing, so it is safe to repeat a write.
    """
    row = {"time": time, **values, "raw_words": Jsonb(dict(raw_words))}
    connection.execute(
        sql.SQL(
            "INSERT INTO measurements ({columns}) VALUES ({values}) ON CONFLICT (time) DO NOTHING"
        ).format(
            columns=sql.SQL(", ").join(map(sql.Identifier, row)),
            values=sql.SQL(", ").join([sql.Placeholder()] * len(row)),
        ),
        list(row.values()),
    )
