from datetime import UTC, datetime
from importlib import resources

import psycopg

from pv_insight.storage import migrate, store_row

NOON = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def test_migrations_create_the_schema_once(database_url: str) -> None:
    with psycopg.connect(database_url, autocommit=True) as connection:
        first = migrate(connection)
        store_row(connection, NOON, {"pv_power_w": 4321}, {5016: [4321, 0]})
        second = migrate(connection)

        hypertables = connection.execute(
            "SELECT hypertable_name FROM timescaledb_information.hypertables"
        ).fetchall()
        rows = connection.execute("SELECT time, pv_power_w FROM measurements").fetchall()

    assert first == ["0001_measurements", "0002_all_values"]
    assert second == []
    assert hypertables == [("measurements",)]
    assert rows == [(NOON, 4321)]


def test_second_write_for_the_same_time_creates_no_second_row(database_url: str) -> None:
    with psycopg.connect(database_url, autocommit=True) as connection:
        migrate(connection)
        store_row(connection, NOON, {"pv_power_w": 4321}, {5016: [4321, 0]})
        store_row(connection, NOON, {"pv_power_w": 4321}, {5016: [4321, 0]})
        rows = connection.execute("SELECT time, pv_power_w FROM measurements").fetchall()

    assert rows == [(NOON, 4321)]


def test_database_of_the_first_version_keeps_its_rows(database_url: str) -> None:
    first_version = resources.files("pv_insight") / "migrations" / "0001_measurements.sql"
    with psycopg.connect(database_url, autocommit=True) as connection:
        # What the first version of the logger has left behind
        connection.execute(first_version.read_bytes())
        connection.execute(
            "CREATE TABLE schema_migrations ("
            " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        connection.execute("INSERT INTO schema_migrations (name) VALUES ('0001_measurements')")
        connection.execute(
            "INSERT INTO measurements VALUES (%s, 4500, 800, -2200, -1500, 87.5)", [NOON]
        )

        applied = migrate(connection)
        rows = connection.execute(
            "SELECT time, pv_power_w, house_consumption_w, grid_power_w, battery_power_w,"
            " battery_charge_level_pct, feed_in_total_kwh, raw_words FROM measurements"
        ).fetchall()

    assert applied == ["0002_all_values"]
    assert rows == [(NOON, 4500, 800, -2200, -1500, 87.5, None, None)]
