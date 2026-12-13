"""End-to-end tests: the real logger, a simulated inverter and a real TimescaleDB."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from simulated_inverter import SimulatedInverter

from pv_insight.cli import main
from pv_insight.config import Settings
from pv_insight.logger import next_start, run_logger

LOGGED_COLUMNS = {
    "pv_power_w",
    "house_consumption_w",
    "grid_power_w",
    "battery_power_w",
    "battery_charge_level_pct",
}


@contextmanager
def running_logger(
    inverter: SimulatedInverter, database_url: str, interval_s: float = 0.2
) -> Iterator[Callable[[Callable[[], bool]], None]]:
    """Run the logger in a thread; yields a function that waits for a condition."""
    # Cycles this short are only possible because the settings are created directly.
    settings = Settings(
        inverter_host=inverter.host,
        modbus_port=inverter.port,
        database_url=database_url,
        poll_interval_s=interval_s,
    )
    stop = threading.Event()
    with ThreadPoolExecutor(1) as executor:
        logger = executor.submit(run_logger, settings, stop)

        def wait_for(condition: Callable[[], bool]) -> None:
            deadline = time.monotonic() + 15
            while not condition():
                if logger.done():
                    logger.result()  # raises the error that ended the logger
                    pytest.fail("the logger ended on its own")
                assert time.monotonic() < deadline, "timed out"
                time.sleep(0.05)

        try:
            yield wait_for
        finally:
            stop.set()
        logger.result()


def query(database_url: str, sql: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(database_url) as connection:
        return connection.execute(sql.encode()).fetchall()


def count_rows(database_url: str) -> int:
    try:
        ((count,),) = query(database_url, "SELECT count(*) FROM measurements")
    except psycopg.errors.UndefinedTable:
        return 0  # the logger has not applied the migrations yet
    return int(count)


def test_one_row_per_cycle_with_converted_values(database_url: str) -> None:
    words = {
        "pv_power_w": [4500, 0],
        "house_consumption_w": [800, 0],
        "grid_power_w": [2200, 0],  # the inverter sends feed-in as positive
        "battery_power_w": [0xFA24, 0xFFFF],  # charging with 1500 W
        "battery_charge_level_pct": [875],
    }
    before = datetime.now(UTC)
    with (
        SimulatedInverter(words) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 3)
    after = datetime.now(UTC)

    rows = query(
        database_url,
        "SELECT time, pv_power_w, house_consumption_w, grid_power_w, battery_power_w,"
        " battery_charge_level_pct FROM measurements ORDER BY time",
    )
    assert {row[1:] for row in rows} == {(4500, 800, -2200, -1500, 87.5)}
    times = [row[0] for row in rows]
    assert before <= times[0] < times[-1] <= after
    assert {request.function_code for request in inverter.requests} == {0x04}


def test_missing_value_is_stored_as_empty_and_zero_as_zero(database_url: str) -> None:
    with (
        SimulatedInverter(unanswered={"battery_charge_level_pct"}) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)

    rows = query(database_url, "SELECT battery_charge_level_pct, pv_power_w FROM measurements")
    assert set(rows) == {(None, 0)}
    # The refused block is not read again value by value: that would be too many requests.
    assert {(request.address, request.count) for request in inverter.requests} == {
        (5016, 2),
        (5213, 2),
        (13007, 16),
    }


def test_no_row_if_nothing_can_be_read(database_url: str) -> None:
    with (
        SimulatedInverter(unanswered=LOGGED_COLUMNS) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: len(inverter.requests) >= 10)  # several cycles

    assert count_rows(database_url) == 0


def test_slow_cycle_causes_no_overlapping_reads(database_url: str) -> None:
    with (
        SimulatedInverter(answer_delay_s=0.15) as inverter,
        running_logger(inverter, database_url, interval_s=0.2) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 3)

    assert inverter.max_parallel_requests == 1
    times = [time for (time,) in query(database_url, "SELECT time FROM measurements ORDER BY time")]
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert min(gaps) >= timedelta(seconds=0.45)  # three reads of 0.15 s each


def test_logger_waits_between_cycles(database_url: str) -> None:
    with (
        SimulatedInverter() as inverter,
        running_logger(inverter, database_url, interval_s=0.5) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 3)

    times = [time for (time,) in query(database_url, "SELECT time FROM measurements ORDER BY time")]
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert min(gaps) > timedelta(seconds=0.4)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (101, 130),  # normal cycle: the schedule does not drift by the duration of the cycle
        (130, 130),  # just in time
        (131, 160),  # one start missed
        (195, 220),  # several starts missed
    ],
)
def test_schedule_keeps_its_rhythm_and_skips_missed_starts(now: float, expected: float) -> None:
    assert next_start(previous=100, now=now, interval=30) == expected


def test_implausible_value_does_not_end_the_logger(database_url: str) -> None:
    with (
        SimulatedInverter({"pv_power_w": [0xFFFF, 0xFFFF]}) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 2)


def test_restart_continues_in_the_same_table(database_url: str) -> None:
    with SimulatedInverter() as inverter:
        with running_logger(inverter, database_url) as wait_for:
            wait_for(lambda: count_rows(database_url) >= 1)
        rows_before = count_rows(database_url)
        with running_logger(inverter, database_url) as wait_for:
            wait_for(lambda: count_rows(database_url) > rows_before)


def test_unreachable_database_ends_the_logger_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("INVERTER_HOST", "127.0.0.1")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret-word@127.0.0.1:1/none")

    assert main(["logger"]) == 1

    output = capsys.readouterr().err
    assert "ERROR: Database problem" in output
    assert "secret-word" not in output
