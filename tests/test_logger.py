"""End-to-end tests: the real logger, a simulated inverter and a real TimescaleDB."""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from conftest import DatabaseServer, database_outage, frozen_database
from heartbeat_receiver import HeartbeatReceiver, ReceivedCall
from psycopg.rows import dict_row
from pymodbus.client import ModbusTcpClient
from simulated_inverter import EXAMPLE_WORDS, SimulatedInverter

from pv_insight.cli import main
from pv_insight.config import Settings
from pv_insight.logger import next_start, run_logger
from pv_insight.registers import MEASUREMENTS

ONE_VALUE_PER_BLOCK = {"pv_power_w", "battery_power_w", "grid_power_w"}


@contextmanager
def running_logger(
    inverter: SimulatedInverter,
    database_url: str,
    interval_s: float = 0.2,
    buffer_s: float = 60,
    heartbeat_url: str = "",
    heartbeat_interval_s: float = 0.5,
) -> Iterator[Callable[[Callable[[], bool]], None]]:
    """Run the logger in a thread; yields a function that waits for a condition."""
    # Cycles this short are only possible because the settings are created directly.
    settings = Settings(
        inverter_host=inverter.host,
        modbus_port=inverter.port,
        database_url=database_url,
        poll_interval_s=interval_s,
        buffer_s=buffer_s,
        heartbeat_url=heartbeat_url,
        heartbeat_interval_s=heartbeat_interval_s,
    )
    stop = threading.Event()
    with ThreadPoolExecutor(1) as executor:
        logger = executor.submit(run_logger, settings, stop)

        def wait_for(condition: Callable[[], bool]) -> None:
            deadline = time.monotonic() + 40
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


def count_cycles(inverter: SimulatedInverter) -> int:
    """Cycles the inverter has seen: each one starts with the same block."""
    return sum(request.address == 5010 for request in inverter.requests)


def log_lines(caplog: pytest.LogCaptureFixture, text: str) -> list[str]:
    return [line for line in caplog.messages if text in line]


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


def test_inverter_outage_ends_by_itself(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="pv_insight")
    with (
        SimulatedInverter(EXAMPLE_WORDS) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)
        inverter.switch_off()
        wait_for(lambda: bool(log_lines(caplog, "Inverter outage")))
        rows_before = count_rows(database_url)
        inverter.switch_on()
        wait_for(lambda: count_rows(database_url) >= rows_before + 2)

    assert len(log_lines(caplog, "Inverter outage")) == 1
    assert len(log_lines(caplog, "Inverter is back")) == 1
    incomplete = query(database_url, "SELECT time FROM measurements WHERE grid_power_w IS NULL")
    assert len(incomplete) <= 1  # only the cycle in which the inverter was switched off


def test_unreachable_inverter_gets_one_connection_attempt_per_cycle(
    database_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    attempts = []
    connect = ModbusTcpClient.connect

    def counting_connect(client: ModbusTcpClient) -> bool:
        attempts.append(client)
        return bool(connect(client))

    monkeypatch.setattr(ModbusTcpClient, "connect", counting_connect)
    with SimulatedInverter() as inverter:
        inverter.switch_off()
        # The interval is so long that there is only one cycle.
        with running_logger(inverter, database_url, interval_s=60) as wait_for:
            wait_for(lambda: bool(log_lines(caplog, "Inverter outage")))

    assert len(attempts) == 1


def test_long_inverter_outage_does_not_flood_the_log(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        SimulatedInverter(unanswered=ONE_VALUE_PER_BLOCK) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_cycles(inverter) >= 5)

    assert len(log_lines(caplog, "Inverter outage")) == 1
    assert [line for line in caplog.messages if "Cycle took" not in line] == log_lines(
        caplog, "Inverter outage"
    )


def test_value_that_stays_missing_is_logged_once(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        SimulatedInverter(unanswered={"battery_power_w"}) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 5)

    assert len(log_lines(caplog, "battery_power_w")) == 1


def test_database_outage_leaves_no_gap_and_no_duplicates(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="pv_insight")
    with (
        SimulatedInverter(EXAMPLE_WORDS) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 2)
        with database_outage(database_url):
            outage_start = datetime.now(UTC)
            cycles_before = count_cycles(inverter)
            wait_for(lambda: count_cycles(inverter) >= cycles_before + 5)
            outage_end = datetime.now(UTC)
        wait_for(lambda: bool(log_lines(caplog, "Database is back")))

    # Every cycle the inverter has answered is there exactly once, with its own time.
    ((rows, times),) = query(
        database_url, "SELECT count(*), count(DISTINCT time) FROM measurements"
    )
    assert rows == times == count_cycles(inverter)
    assert query(database_url, "SELECT DISTINCT grid_power_w FROM measurements") == [(200,)]
    stored = [time for (time,) in query(database_url, "SELECT time FROM measurements ORDER BY 1")]
    # The time of the measurement, not of the write
    assert sum(outage_start < time < outage_end for time in stored) >= 4

    assert len(log_lines(caplog, "Database outage")) == 1
    assert len(log_lines(caplog, "Database is back")) == 1


def test_frozen_database_does_not_stop_the_measurements(
    database_url: str, database_server: DatabaseServer
) -> None:
    with (
        SimulatedInverter() as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)
        with frozen_database(database_server):
            cycles_before = count_cycles(inverter)
            # The second one can only start after the first write has given up.
            wait_for(lambda: count_cycles(inverter) >= cycles_before + 2)
        wait_for(lambda: count_rows(database_url) >= cycles_before + 2)

    assert count_rows(database_url) == count_cycles(inverter)


def test_full_buffer_drops_the_oldest_rows(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="pv_insight")
    with (
        SimulatedInverter() as inverter,
        running_logger(inverter, database_url, interval_s=0.2, buffer_s=0.6) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)
        with database_outage(database_url):
            outage_start = datetime.now(UTC)
            cycles_before = count_cycles(inverter)
            wait_for(lambda: count_cycles(inverter) >= cycles_before + 8)
            outage_end = datetime.now(UTC)
        wait_for(lambda: bool(log_lines(caplog, "Database is back")))

    times = [time for (time,) in query(database_url, "SELECT time FROM measurements ORDER BY time")]
    kept = [time for time in times if outage_start < time < outage_end]
    # Three rows fit. Cycles right after the outage can take the place of some of them.
    assert 1 <= len(kept) <= 3
    assert kept[0] - outage_start > timedelta(seconds=0.8)  # the latest ones, not the first ones
    assert len(log_lines(caplog, "Buffer is full")) == 1
    (back,) = log_lines(caplog, "Database is back")
    assert f"{count_cycles(inverter) - len(times)} dropped" in back


def test_stop_finishes_the_running_cycle(database_url: str) -> None:
    with (
        SimulatedInverter(EXAMPLE_WORDS, answer_delay_s=0.2) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_cycles(inverter) >= 1)  # stop after the first of three blocks

    rows = query(database_url, "SELECT pv_power_w, battery_power_w, grid_power_w FROM measurements")
    assert rows == [(70000, -1500, 200)]


def test_stop_writes_the_buffered_rows(database_url: str, caplog: pytest.LogCaptureFixture) -> None:
    with SimulatedInverter() as inverter:
        with running_logger(inverter, database_url, interval_s=3) as wait_for:
            wait_for(lambda: count_rows(database_url) == 1)
            with database_outage(database_url):
                wait_for(lambda: bool(log_lines(caplog, "Database outage")))
            # Stop before the next cycle, which would have written the row as well.
        assert count_cycles(inverter) == 2

    assert count_rows(database_url) == 2


def test_stop_during_a_database_outage_says_what_is_lost(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        SimulatedInverter() as inverter,
        ExitStack() as outage,  # ends after the logger
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)
        outage.enter_context(database_outage(database_url))
        wait_for(lambda: bool(log_lines(caplog, "Database outage")))

    assert log_lines(caplog, "lost")


def run_program(
    monkeypatch: pytest.MonkeyPatch,
    inverter: SimulatedInverter,
    database_url: str,
    stop_signal: signal.Signals,
    stop_when: Callable[[], bool],
) -> int:
    """Run `pv-insight logger` and send it a signal as soon as the condition is true."""
    monkeypatch.setenv("INVERTER_HOST", inverter.host)
    monkeypatch.setenv("MODBUS_PORT", str(inverter.port))
    monkeypatch.setenv("DATABASE_URL", database_url)
    ended = threading.Event()

    def send_signal() -> None:
        deadline = time.monotonic() + 20
        try:
            while not ended.wait(0.05) and time.monotonic() < deadline and not stop_when():
                pass
        finally:
            if not ended.is_set():  # otherwise the signal would end pytest
                signal.raise_signal(stop_signal)

    with ThreadPoolExecutor(1) as executor:
        sender = executor.submit(send_signal)
        try:
            code = main(["logger"])
        finally:
            ended.set()
        sender.result()
    return code


@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
def test_stop_signal_ends_the_program_cleanly(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stop_signal: signal.Signals,
) -> None:
    caplog.set_level(logging.INFO)
    handler_before = signal.getsignal(stop_signal)
    with SimulatedInverter() as inverter:
        code = run_program(
            monkeypatch, inverter, database_url, stop_signal, lambda: count_rows(database_url) >= 1
        )

    assert code == 0
    assert count_rows(database_url) == 1  # does not wait for the next cycle after 30 s
    assert log_lines(caplog, "Logger stopped")
    assert signal.getsignal(stop_signal) is handler_before


def test_program_logs_an_unreachable_inverter_only_once(
    database_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with SimulatedInverter() as inverter:
        inverter.switch_off()
        code = run_program(
            monkeypatch,
            inverter,
            database_url,
            signal.SIGTERM,
            lambda: bool(log_lines(caplog, "Inverter outage")),
        )

    assert code == 0
    # pymodbus would add a line of its own for every attempt.
    assert [record.name for record in caplog.records if record.levelno >= logging.WARNING] == [
        "pv_insight.outage"
    ]


def test_write_that_hangs_is_given_up(
    database_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("pv_insight.buffer.WRITE_TIMEOUT_S", 1)
    with (
        SimulatedInverter() as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)
        with psycopg.connect(database_url) as blocker:
            blocker.execute("LOCK TABLE measurements IN EXCLUSIVE MODE")  # still allows SELECT
            cycles_before = count_cycles(inverter)
            wait_for(lambda: count_cycles(inverter) >= cycles_before + 3)
        wait_for(lambda: count_rows(database_url) >= cycles_before + 3)

    assert count_rows(database_url) == count_cycles(inverter)
    assert len(log_lines(caplog, "Database outage")) == 1


def test_read_only_database_counts_as_an_outage(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    name = database_url.rsplit("/", 1)[1]
    with (
        SimulatedInverter() as inverter,
        running_logger(inverter, database_url) as wait_for,
        psycopg.connect(database_url, autocommit=True) as admin,
    ):
        wait_for(lambda: count_rows(database_url) >= 1)
        admin.execute(f"ALTER DATABASE {name} SET default_transaction_read_only = on".encode())
        wait_for(lambda: bool(log_lines(caplog, "Database outage")))
        admin.execute(f"ALTER DATABASE {name} RESET default_transaction_read_only".encode())
        rows_before = count_rows(database_url)
        wait_for(lambda: count_rows(database_url) > rows_before)

    assert count_rows(database_url) == count_cycles(inverter)


def test_incomplete_answers_do_not_end_the_logger(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        SimulatedInverter(short_answers=True) as inverter,
        running_logger(inverter, database_url) as wait_for,
    ):
        wait_for(lambda: bool(log_lines(caplog, "Inverter outage")))
        inverter.short_answers = False
        wait_for(lambda: count_rows(database_url) >= 1)


def test_heartbeat_is_sent_while_rows_are_stored(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with (
        SimulatedInverter(EXAMPLE_WORDS) as inverter,
        HeartbeatReceiver() as receiver,
        running_logger(inverter, database_url, heartbeat_url=receiver.url) as wait_for,
    ):
        wait_for(lambda: len(receiver.received) >= 3)

    # Nothing but the URL itself: no query, no body
    assert set(receiver.received) == {ReceivedCall("GET", "/secret-word", 0)}
    assert "secret-word" not in caplog.text


def test_heartbeat_is_not_sent_in_every_cycle(database_url: str) -> None:
    with (
        SimulatedInverter() as inverter,
        HeartbeatReceiver() as receiver,
        running_logger(
            inverter, database_url, heartbeat_url=receiver.url, heartbeat_interval_s=60
        ) as wait_for,
    ):
        wait_for(lambda: count_rows(database_url) >= 5 and len(receiver.received) >= 1)

    assert len(receiver.received) == 1


def test_no_heartbeat_during_an_inverter_outage(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        SimulatedInverter() as inverter,
        HeartbeatReceiver() as receiver,
        running_logger(
            inverter, database_url, heartbeat_url=receiver.url, heartbeat_interval_s=0.1
        ) as wait_for,
    ):
        wait_for(lambda: len(receiver.received) >= 1)
        inverter.switch_off()
        wait_for(lambda: bool(log_lines(caplog, "Inverter outage")))
        time.sleep(0.5)  # a heartbeat for the last row can still be on its way
        heartbeats_before = len(receiver.received)
        time.sleep(1)
        assert len(receiver.received) == heartbeats_before


def test_no_heartbeat_while_nothing_is_stored(database_url: str) -> None:
    with (
        SimulatedInverter() as inverter,
        HeartbeatReceiver() as receiver,
        running_logger(
            inverter, database_url, heartbeat_url=receiver.url, heartbeat_interval_s=0.1
        ) as wait_for,
    ):
        wait_for(lambda: len(receiver.received) >= 1)
        with database_outage(database_url):
            cycles_before = count_cycles(inverter)
            # A heartbeat for the last row before the outage can still be on its way.
            wait_for(lambda: count_cycles(inverter) >= cycles_before + 2)
            heartbeats_before = len(receiver.received)
            wait_for(lambda: count_cycles(inverter) >= cycles_before + 7)
            assert len(receiver.received) == heartbeats_before
        wait_for(lambda: len(receiver.received) > heartbeats_before)


def test_unreachable_heartbeat_receiver_changes_nothing_else(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with HeartbeatReceiver() as receiver:
        pass  # its port is closed from now on
    with (
        SimulatedInverter() as inverter,
        running_logger(inverter, database_url, heartbeat_url=receiver.url) as wait_for,
    ):
        wait_for(lambda: bool(log_lines(caplog, "Heartbeat outage")))
        rows_before = count_rows(database_url)
        wait_for(lambda: count_rows(database_url) >= rows_before + 5)

    assert count_rows(database_url) == count_cycles(inverter)
    assert len(log_lines(caplog, "Heartbeat outage")) == 1
    assert "secret-word" not in caplog.text


def test_slow_heartbeat_receiver_does_not_delay_the_measurements(database_url: str) -> None:
    with (
        SimulatedInverter() as inverter,
        HeartbeatReceiver(answer_delay_s=60) as receiver,
        running_logger(
            inverter, database_url, heartbeat_url=receiver.url, heartbeat_interval_s=0.1
        ) as wait_for,
    ):
        wait_for(lambda: len(receiver.received) >= 1)
        rows_before = count_rows(database_url)
        wait_for(lambda: count_rows(database_url) >= rows_before + 5)
        assert len(receiver.received) == 1  # no second call while the first one is waiting


def test_failed_heartbeat_is_repeated_with_the_next_row(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="pv_insight")
    with (
        SimulatedInverter() as inverter,
        HeartbeatReceiver(status=500) as receiver,
        running_logger(
            inverter, database_url, heartbeat_url=receiver.url, heartbeat_interval_s=60
        ) as wait_for,
    ):
        wait_for(lambda: len(receiver.received) >= 2)
        receiver.status = 200
        wait_for(lambda: bool(log_lines(caplog, "Heartbeat is back")))

    (failure,) = log_lines(caplog, "Heartbeat outage")
    assert "HTTP status 500" in failure
