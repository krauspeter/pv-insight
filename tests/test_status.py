"""Tests of `pv-insight status` against a real TimescaleDB."""

from __future__ import annotations

import io
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from conftest import database_outage

from pv_insight.cli import main
from pv_insight.status import Status, format_status, read_status, watch
from pv_insight.storage import Row, migrate, store_row

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def store(database_url: str, *times: datetime, **values: float | None) -> None:
    with psycopg.connect(database_url, autocommit=True) as connection:
        migrate(connection)
        for moment in times:
            store_row(connection, Row(moment, values, {}))


def status_text(database_url: str, now: datetime = NOW) -> str:
    with psycopg.connect(database_url, autocommit=True) as connection:
        return format_status(read_status(connection, now), now)


def read_status_of(database_url: str) -> Status:
    with psycopg.connect(database_url, autocommit=True) as connection:
        return read_status(connection, NOW)


def test_shows_the_latest_values_with_units(database_url: str) -> None:
    store(
        database_url,
        NOW - timedelta(seconds=35),
        pv_power_w=4321,
        grid_power_w=-2200,
        battery_charge_level_pct=87.5,
        house_consumption_w=None,
    )

    text = status_text(database_url)

    assert "(35 s ago)" in text
    assert "4321 W" in text
    assert "-2200 W" in text
    assert "87.5 %" in text
    assert "House consumption" in text  # empty: not measured
    assert "WARNING" not in text


def test_counts_the_rows_of_the_last_24_hours_and_finds_the_longest_gap(
    database_url: str,
) -> None:
    store(
        database_url,
        NOW - timedelta(hours=30),  # too old
        NOW - timedelta(hours=3),
        NOW - timedelta(hours=2, minutes=40),  # 20 minutes later
        NOW - timedelta(hours=2, minutes=39),
        NOW - timedelta(seconds=10),
    )

    status = read_status_of(database_url)
    text = status_text(database_url)

    assert status.rows_24h == 4
    assert status.longest_gap == timedelta(hours=2, minutes=39) - timedelta(seconds=10)
    assert "4 rows" in text
    assert "longest gap 2:38:50" in text
    assert "WARNING: a gap of more than 15 minutes" in text


def test_warns_when_no_new_row_arrives(database_url: str) -> None:
    store(database_url, NOW - timedelta(minutes=5), pv_power_w=0)

    text = status_text(database_url)

    assert "WARNING: no new row for 0:05:00" in text


def test_reports_an_empty_table(database_url: str) -> None:
    store(database_url)

    assert "No measurements yet" in status_text(database_url)


def test_command_succeeds_with_a_fresh_row(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store(database_url, datetime.now(UTC), pv_power_w=1500)
    monkeypatch.setenv("DATABASE_URL", database_url)

    code = main(["status"])

    assert code == 0
    assert "1500 W" in capsys.readouterr().out


def test_command_fails_without_a_fresh_row(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store(database_url)
    monkeypatch.setenv("DATABASE_URL", database_url)

    assert main(["status"]) == 1
    assert "No measurements yet" in capsys.readouterr().out


def test_command_needs_the_database_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert main(["status"]) == 2
    assert "DATABASE_URL is missing" in capsys.readouterr().err


def test_command_reports_an_unreachable_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Port 9 (discard) is not expected to run a database.
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@127.0.0.1:9/name")

    assert main(["status"]) == 1
    error = capsys.readouterr().err
    assert "ERROR: Database problem" in error
    assert "secret" not in error


def wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, "condition not reached in time"
        time.sleep(0.05)


def test_follow_shows_new_rows_and_survives_a_database_outage(database_url: str) -> None:
    store(database_url, datetime.now(UTC), pv_power_w=1111)
    out = io.StringIO()
    stop = threading.Event()
    with ThreadPoolExecutor(1) as executor:
        watcher = executor.submit(watch, database_url, stop, 0.1, out)
        try:
            wait_for(lambda: "1111 W" in out.getvalue())
            with database_outage(database_url):
                wait_for(lambda: "ERROR: Database problem" in out.getvalue())
            store(database_url, datetime.now(UTC), pv_power_w=2222)
            wait_for(lambda: "2222 W" in out.getvalue())
        finally:
            stop.set()
        watcher.result(timeout=30)
