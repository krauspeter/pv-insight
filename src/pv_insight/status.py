"""Show what the logger has stored recently: the latest row and gaps of the last 24 hours.

Reads only the database, never the inverter, so it can run as often as wanted.

Usage (in the Compose stack):
    docker compose exec logger pv-insight status --follow
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TextIO

import psycopg
from psycopg import Connection, sql
from psycopg.rows import dict_row

from pv_insight.config import ConfigError, load_database_url
from pv_insight.logger import stop_on_signal
from pv_insight.registers import MEASUREMENTS
from pv_insight.storage import connect

# The logger writes every 30 s, and buffered rows arrive with the next cycle.
STALE_AFTER = timedelta(minutes=2)
# Acceptance criterion of v0.1: no gap over 15 minutes
LONGEST_ALLOWED_GAP = timedelta(minutes=15)
FOLLOW_INTERVAL_S = 30.0
QUERY_TIMEOUT_S = 10.0

SHOWN_COLUMNS = (
    "pv_power_w",
    "house_consumption_w",
    "grid_power_w",
    "battery_power_w",
    "battery_charge_level_pct",
    "pv_yield_today_kwh",
    "feed_in_today_kwh",
    "grid_import_today_kwh",
)
SPECS = {spec.column: spec for spec in MEASUREMENTS if spec.column in SHOWN_COLUMNS}


@dataclass(frozen=True)
class Status:
    """What the database holds at the moment `now`."""

    latest_time: datetime | None
    latest_values: Mapping[str, Any]
    rows_24h: int
    longest_gap: timedelta | None  # between two rows of the last 24 hours

    def is_fresh(self, now: datetime) -> bool:
        return self.latest_time is not None and now - self.latest_time <= STALE_AFTER


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--follow",
        action="store_true",
        help=f"show the status again every {FOLLOW_INTERVAL_S:g} s until Ctrl+C",
    )


def run(args: argparse.Namespace) -> int:
    """Entry point: 0 if a recent row is there, 1 if not, 2 for wrong settings."""
    try:
        database_url = load_database_url(os.environ)
    except ConfigError as exc:
        print(f"ERROR: The status cannot be read:\n{exc}", file=sys.stderr)
        return 2

    if args.follow:
        with stop_on_signal() as stop:
            watch(database_url, stop, FOLLOW_INTERVAL_S, sys.stdout)
        return 0

    now = datetime.now(UTC)
    try:
        status = load_status(database_url, now)
    except psycopg.OperationalError as exc:
        print(f"ERROR: Database problem: {exc}", file=sys.stderr)
        return 1
    print(format_status(status, now))
    return 0 if status.is_fresh(now) else 1


def watch(database_url: str, stop: threading.Event, interval_s: float, out: TextIO) -> None:
    """Show the status every `interval_s` until `stop` is set; also during database outages."""
    while not stop.is_set():
        now = datetime.now(UTC)
        try:
            text = format_status(load_status(database_url, now), now)
        except psycopg.OperationalError as exc:
            text = f"ERROR: Database problem: {exc}"
        print(f"--- {_local(now)} ---\n{text}\n", file=out, flush=True)
        stop.wait(interval_s)


def load_status(database_url: str, now: datetime) -> Status:
    """A new connection each time, so that a restarted database does not matter."""
    with connect(database_url) as connection:
        connection.limit(QUERY_TIMEOUT_S)
        return read_status(connection, now)


def read_status(connection: Connection[Any], now: datetime) -> Status:
    with connection.cursor(row_factory=dict_row) as cursor:
        latest = cursor.execute(
            sql.SQL("SELECT {columns} FROM measurements ORDER BY time DESC LIMIT 1").format(
                columns=sql.SQL(", ").join(map(sql.Identifier, ("time", *SHOWN_COLUMNS)))
            )
        ).fetchone()
    # The gap before the first row of the 24 hours is not counted: the logger may be younger.
    counted = connection.execute(
        "SELECT count(*), max(gap) FROM ("
        " SELECT time - lag(time) OVER (ORDER BY time) AS gap FROM measurements"
        " WHERE time > %(now)s - INTERVAL '24 hours' AND time <= %(now)s"
        ") AS gaps",
        {"now": now},
    ).fetchone()
    assert counted is not None  # an aggregate always returns one row
    rows_24h, longest_gap = counted
    if latest is None:
        return Status(None, {}, rows_24h, longest_gap)
    latest_time = latest.pop("time")
    return Status(latest_time, latest, rows_24h, longest_gap)


def format_status(status: Status, now: datetime) -> str:
    if status.latest_time is None:
        return "No measurements yet. Is the logger running? docker compose logs logger"

    age = now - status.latest_time
    lines = [f"Latest row   {_local(status.latest_time)} ({_duration(age)} ago)"]
    for column in SHOWN_COLUMNS:
        spec = SPECS[column]
        value = status.latest_values.get(column)
        shown = "-" if value is None else f"{_value(value)} {spec.unit}"  # empty: not measured
        lines.append(f"  {spec.name:<24} {shown}".rstrip())
    lines.append("  Positive power supplies the house: grid import, battery discharge.")

    gap = "-" if status.longest_gap is None else _duration(status.longest_gap)
    lines.append(f"Last 24 h    {status.rows_24h} rows, longest gap {gap}")

    if age > STALE_AFTER:
        lines.append(f"WARNING: no new row for {_duration(age)}. Check: docker compose logs logger")
    if status.longest_gap is not None and status.longest_gap > LONGEST_ALLOWED_GAP:
        lines.append("WARNING: a gap of more than 15 minutes in the last 24 hours")
    return "\n".join(lines)


def _value(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _duration(duration: timedelta) -> str:
    seconds = round(duration.total_seconds())
    return f"{seconds} s" if abs(seconds) < 60 else str(timedelta(seconds=seconds))


def _local(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
