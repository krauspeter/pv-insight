"""Data logger: read the inverter at a fixed interval and store one row per cycle."""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
import threading
import time
from datetime import UTC, datetime

import psycopg
from pymodbus.client import ModbusTcpClient

from pv_insight.config import ConfigError, Settings, load_settings
from pv_insight.reader import read_values
from pv_insight.registers import MEASUREMENTS
from pv_insight.storage import migrate, store_row

log = logging.getLogger(__name__)

ANSWER_TIMEOUT_S = 5.0

# The other measurements get their columns in issue #9, once #7 has shown which ones answer.
LOGGED = tuple(
    spec
    for spec in MEASUREMENTS
    if spec.column
    in {
        "pv_power_w",
        "house_consumption_w",
        "grid_power_w",
        "battery_power_w",
        "battery_charge_level_pct",
    }
)


def run(args: argparse.Namespace) -> int:
    """Entry point of the subcommand: check the settings, then log until stopped."""
    try:
        settings = load_settings(os.environ)
    except ConfigError as exc:
        print(f"ERROR: The logger cannot start:\n{exc}", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run_logger(settings, threading.Event())
    except psycopg.OperationalError as exc:
        print(f"ERROR: Database problem: {exc}", file=sys.stderr)
        return 1
    return 0


def run_logger(settings: Settings, stop: threading.Event) -> None:
    """Store one row per cycle until `stop` is set."""
    with psycopg.connect(settings.database_url, autocommit=True) as connection:
        for name in migrate(connection):
            log.info("Applied database migration %s", name)

        log.info("Logger started, reading every %g s", settings.poll_interval_s)
        start = time.monotonic()
        while not stop.is_set():
            run_cycle(settings, connection)
            now = time.monotonic()
            if now - start > settings.poll_interval_s:
                log.warning("Cycle took %.1f s, longer than the interval", now - start)
            start = next_start(start, now, settings.poll_interval_s)
            stop.wait(start - now)


def run_cycle(settings: Settings, connection: psycopg.Connection) -> None:
    """Read all values once and store them, if there are any."""
    measured_at = datetime.now(UTC)
    # A new connection per cycle: an idle one could be closed by the inverter in the meantime,
    # and this way the installer's gateway does not have to share its connections all the time.
    client = ModbusTcpClient(
        settings.inverter_host, port=settings.modbus_port, timeout=ANSWER_TIMEOUT_S, retries=0
    )
    try:
        readings = read_values(client, LOGGED, settings.modbus_device_id, split_refused=False)
    finally:
        client.close()

    values = {reading.spec.column: reading.value for reading in readings if reading.spec.column}
    missing = [column for column, value in values.items() if value is None]
    if len(missing) == len(values):
        log.warning("No values from the inverter, no row stored (%s)", readings[0].error)
        return
    if missing:
        log.warning("No value for %s, stored as empty", ", ".join(missing))
    store_row(connection, measured_at, values)


def next_start(previous: float, now: float, interval: float) -> float:
    """The next point in the fixed schedule; skips the ones a slow cycle has missed."""
    planned = previous + interval
    missed = max(0, math.ceil((now - planned) / interval))
    return planned + missed * interval
