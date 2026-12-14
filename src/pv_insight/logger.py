"""Data logger: read the inverter at a fixed interval and store one row per cycle."""

from __future__ import annotations

import argparse
import logging
import math
import os
import signal
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
from pymodbus.client import ModbusTcpClient

from pv_insight.buffer import RowBuffer
from pv_insight.config import ConfigError, Settings, load_settings
from pv_insight.heartbeat import Heartbeat
from pv_insight.outage import Outage
from pv_insight.reader import read_values
from pv_insight.registers import MEASUREMENTS
from pv_insight.storage import Row, connect, migrate

log = logging.getLogger(__name__)

ANSWER_TIMEOUT_S = 5.0


def run(args: argparse.Namespace) -> int:
    """Entry point of the subcommand: check the settings, then log until stopped."""
    try:
        settings = load_settings(os.environ)
    except ConfigError as exc:
        print(f"ERROR: The logger cannot start:\n{exc}", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # pymodbus logs every failed connection, also during a long outage; `Outage` covers that.
    logging.getLogger("pymodbus").setLevel(logging.CRITICAL)
    try:
        with stop_on_signal() as stop:
            run_logger(settings, stop)
    except psycopg.OperationalError as exc:
        print(f"ERROR: Database problem: {exc}", file=sys.stderr)
        return 1
    return 0


@contextmanager
def stop_on_signal() -> Iterator[threading.Event]:
    """An event that is set by Ctrl+C or by `docker stop`, instead of ending the program."""
    stop = threading.Event()
    signals = (signal.SIGINT, signal.SIGTERM)
    previous = [signal.signal(number, lambda *_: stop.set()) for number in signals]
    try:
        yield stop
    finally:
        for number, handler in zip(signals, previous, strict=True):
            signal.signal(number, handler)


def run_logger(settings: Settings, stop: threading.Event) -> None:
    """Store one row per cycle until `stop` is set, also after outages.

    Only at the start the database has to be there, for the migrations.
    """
    with connect(settings.database_url) as connection:
        for name in migrate(connection):
            log.info("Applied database migration %s", name)

    inverter = InverterReader(settings)
    max_rows = max(1, round(settings.buffer_s / settings.poll_interval_s))
    buffer = RowBuffer(settings.database_url, max_rows)
    heartbeat = None
    if settings.heartbeat_url:
        heartbeat = Heartbeat(settings.heartbeat_url, settings.heartbeat_interval_s)
    log.info("Logger started, reading every %g s", settings.poll_interval_s)
    start = time.monotonic()
    while not stop.is_set():
        row = inverter.read_row()
        if row:
            buffer.add(row)
        if buffer.write() and heartbeat:
            heartbeat.rows_stored()
        now = time.monotonic()
        if now - start > settings.poll_interval_s:
            log.warning("Cycle took %.1f s, longer than the interval", now - start)
        start = next_start(start, now, settings.poll_interval_s)
        wait_until(start, stop)

    buffer.write()
    if buffer:
        log.error("Rows could not be written, %d buffered rows are lost", len(buffer))
    log.info("Logger stopped")


class InverterReader:
    """Reads one row per cycle and logs when the inverter or single values come and go."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._outage = Outage("Inverter")
        self._missing: list[str] = []

    def read_row(self) -> Row | None:
        """Read all values once; `None` if there are none at all."""
        measured_at = datetime.now(UTC)
        # A new connection per cycle: an idle one could be closed by the inverter in the
        # meantime, and this way the installer's gateway does not have to share its connections
        # all the time.
        client = ModbusTcpClient(
            self._settings.inverter_host,
            port=self._settings.modbus_port,
            timeout=ANSWER_TIMEOUT_S,
            retries=0,
        )
        try:
            # Without this check, every block would try to connect again.
            if not client.connect():
                self._outage.failed("no connection")
                return None
            readings = read_values(
                client, MEASUREMENTS, self._settings.modbus_device_id, split_refused=False
            )
        finally:
            client.close()

        values = {reading.spec.column: reading.value for reading in readings if reading.spec.column}
        missing = [column for column, value in values.items() if value is None]
        if len(missing) == len(values):
            self._outage.failed(f"no values ({readings[0].error})")
            return None
        self._outage.worked()
        self._log_missing(missing)
        raw_words = {reading.spec.address: reading.words for reading in readings if reading.words}
        return Row(measured_at, values, raw_words)

    def _log_missing(self, missing: list[str]) -> None:
        """Log only changes, so that a value that is never there does not fill the log."""
        if missing and missing != self._missing:
            log.warning("No value for %s, stored as empty", ", ".join(missing))
        elif self._missing and not missing:
            log.info("All values are there again")
        self._missing = missing


def wait_until(deadline: float, stop: threading.Event) -> None:
    """Wait for a time of the monotonic clock or for `stop`."""
    while not stop.is_set() and (remaining := deadline - time.monotonic()) > 0:
        # In short steps, because on Windows Ctrl+C is only handled between two waits.
        stop.wait(min(remaining, 0.5))


def next_start(previous: float, now: float, interval: float) -> float:
    """The next point in the fixed schedule; skips the ones a slow cycle has missed."""
    planned = previous + interval
    missed = max(0, math.ceil((now - planned) / interval))
    return planned + missed * interval
