from datetime import UTC, datetime

import psycopg

from pv_insight.storage import migrate, store_row

NOON = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def test_migrations_create_the_schema_once(database_url: str) -> None:
    with psycopg.connect(database_url, autocommit=True) as connection:
        first = migrate(connection)
        store_row(connection, NOON, {"pv_power_w": 4321})
        second = migrate(connection)

        hypertables = connection.execute(
            "SELECT hypertable_name FROM timescaledb_information.hypertables"
        ).fetchall()
        rows = connection.execute("SELECT time, pv_power_w FROM measurements").fetchall()

    assert first == ["0001_measurements"]
    assert second == []
    assert hypertables == [("measurements",)]
    assert rows == [(NOON, 4321)]


def test_second_write_for_the_same_time_creates_no_second_row(database_url: str) -> None:
    with psycopg.connect(database_url, autocommit=True) as connection:
        migrate(connection)
        store_row(connection, NOON, {"pv_power_w": 4321})
        store_row(connection, NOON, {"pv_power_w": 4321})
        rows = connection.execute("SELECT time, pv_power_w FROM measurements").fetchall()

    assert rows == [(NOON, 4321)]
