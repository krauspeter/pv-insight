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
from psycopg.rows import dict_row
from simulated_inverter import EXAMPLE_WORDS, SimulatedInverter

from pv_insight.cli import main
from pv_insight.config import Settings
from pv_insight.logger import next_start, run_logger
from pv_insight.registers import MEASUREMENTS

ONE_VALUE_PER_BLOCK = {"pv_power_w", "battery_power_w", "grid_power_w"}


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


def test_one_row_per_cycle_with_all_converted_values(database_url: str) -> None:
    before = datetime.now(UTC)
    with (
        SimulatedInverter(EXAMPLE_WORDS) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 3)
    after = datetime.now(UTC)

    with psycopg.connect(database_url, row_factory=dict_row) as connection:
        rows = connection.execute("SELECT * FROM measurements ORDER BY time").fetchall()
    times = [row.pop("time") for row in rows]
    assert before <= times[0] < times[-1] <= after
    for row in rows:
        del row["raw_words"]  # has its own test
        assert row == {
            "mppt1_voltage_v": 400.1,
            "mppt1_current_a": 5.2,
            "mppt2_voltage_v": 399.9,
            "mppt2_current_a": 4.8,
            "pv_power_w": 70000,
            "battery_power_w": -1500,
            "operating_state": 64,
            "power_flow_status": 13,
            "pv_yield_today_kwh": 12.3,
            "pv_yield_total_kwh": 26843545.5,
            "house_consumption_w": -10,
            "grid_power_w": 200,  # the inverter sends import as negative
            "battery_charge_level_pct": 87.5,
            "battery_state_of_health_pct": 99.0,
            "battery_temperature_c": -3.5,
            "battery_discharge_today_kwh": 3.1,
            "battery_discharge_total_kwh": 6553.7,
            "grid_import_today_kwh": 4.2,
            "grid_import_total_kwh": 6553.8,
            "battery_charge_today_kwh": 5.3,
            "battery_charge_total_kwh": 6553.9,
            "feed_in_today_kwh": 6.5,
            "feed_in_total_kwh": 6554.0,
        }
    assert {request.function_code for request in inverter.requests} == {0x04}


def test_raw_words_are_stored_with_the_row(database_url: str) -> None:
    words = EXAMPLE_WORDS | {"house_consumption_w": [0xFFFF, 0x7FFF]}  # marker: not available
    with (
        SimulatedInverter(words) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)

    (raw, house), *_ = query(
        database_url, "SELECT raw_words, house_consumption_w FROM measurements"
    )
    assert len(raw) == 23
    assert raw["13009"] == [0xFF38, 0xFFFF]
    assert raw["13024"] == [0xFFDD]
    # The value is empty, but the words still show what the inverter has sent.
    assert house is None
    assert raw["13007"] == [0xFFFF, 0x7FFF]


def test_failed_block_leads_to_empty_columns_for_that_block_only(database_url: str) -> None:
    with (
        SimulatedInverter(EXAMPLE_WORDS, unanswered={"battery_charge_level_pct"}) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)

    (row, *_) = query(
        database_url,
        "SELECT pv_power_w, battery_power_w, battery_charge_level_pct, house_consumption_w,"
        " feed_in_total_kwh, raw_words FROM measurements",
    )
    assert row[:5] == (70000, -1500, None, None, None)
    assert set(row[5]) == {"5010", "5011", "5012", "5013", "5016", "5213"}
    # The refused block is not read again value by value: that would be too many requests.
    assert {(request.address, request.count) for request in inverter.requests} == {
        (5010, 8),
        (5213, 2),
        (12999, 48),
    }


def test_blocks_after_a_failed_block_are_still_read(database_url: str) -> None:
    with (
        SimulatedInverter(EXAMPLE_WORDS, unanswered={"pv_power_w"}) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)

    rows = query(
        database_url,
        "SELECT DISTINCT pv_power_w, mppt1_voltage_v, battery_power_w, grid_power_w"
        " FROM measurements",
    )
    assert rows == [(None, None, -1500, 200)]


def test_serial_number_is_never_requested_or_stored(database_url: str) -> None:
    with (
        SimulatedInverter(EXAMPLE_WORDS) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)

    serial_registers = range(4989, 4999)
    for request in inverter.requests:
        requested = range(request.address, request.address + request.count)
        assert set(requested).isdisjoint(serial_registers)
    stored = query(database_url, "SELECT DISTINCT jsonb_object_keys(raw_words) FROM measurements")
    assert {int(address) for (address,) in stored}.isdisjoint(serial_registers)


def test_zero_is_stored_as_zero(database_url: str) -> None:
    with SimulatedInverter() as inverter, running_logger(inverter, database_url) as wait_for:
        wait_for(lambda: count_rows(database_url) >= 1)

    rows = query(database_url, "SELECT pv_power_w, grid_power_w FROM measurements")
    assert set(rows) == {(0, 0)}


def test_no_row_if_nothing_can_be_read(database_url: str) -> None:
    with (
        SimulatedInverter(unanswered=ONE_VALUE_PER_BLOCK) as inverter,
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


@pytest.mark.parametrize("high_word", [0xFFFF, 0x8000, 0x7FFF])
def test_implausible_values_do_not_end_the_logger(database_url: str, high_word: int) -> None:
    low_word = 0 if high_word == 0x8000 else 0xFFFF
    words = {
        str(spec.column): [low_word, high_word] if spec.count == 2 else [high_word]
        for spec in MEASUREMENTS
    }
    with SimulatedInverter(words) as inverter, running_logger(inverter, database_url) as wait_for:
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
