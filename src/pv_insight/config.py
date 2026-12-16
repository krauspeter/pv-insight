"""Settings of the logger, read from environment variables."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict

MIN_POLL_INTERVAL_S = 30  # ADR 0001: poll sparingly


# The value itself is never repeated in an error message, because it contains a password.
DATABASE_URL_FORMAT = (
    "DATABASE_URL must look like postgresql://user:password@host:5432/name,"
    " with special characters in the password percent-encoded"
)


class ConfigError(Exception):
    """At least one setting is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    """Checked settings. Create them with `load_settings`, except in tests."""

    inverter_host: str
    database_url: str = field(repr=False)  # contains a password
    modbus_port: int = 502
    modbus_device_id: int = 1
    poll_interval_s: float = MIN_POLL_INTERVAL_S
    # Fixed, not an environment variable: how long rows are kept without a database
    buffer_s: float = 24 * 60 * 60
    heartbeat_url: str = field(default="", repr=False)  # works like a password; empty: none
    heartbeat_interval_s: float = 5 * 60  # fixed as well


def load_settings(environment: Mapping[str, str]) -> Settings:
    """Read and check all settings; a `ConfigError` lists everything that is wrong."""
    problems: list[str] = []

    def required(name: str) -> str:
        value = environment.get(name, "").strip()
        if not value:
            problems.append(f"{name} is missing")
        return value

    def whole_number(name: str, default: int, minimum: int, maximum: int | None = None) -> int:
        text = environment.get(name, "").strip()
        if not text:
            return default
        try:
            value = int(text)
        except ValueError:
            problems.append(f"{name} must be a whole number, not {text!r}")
            return default
        if value < minimum:
            problems.append(f"{name} must be at least {minimum}, not {value}")
        elif maximum is not None and value > maximum:
            problems.append(f"{name} must be at most {maximum}, not {value}")
        return value

    database_url = required("DATABASE_URL")
    if database_url and not _is_database_url(database_url):
        problems.append(DATABASE_URL_FORMAT)

    heartbeat_url = environment.get("HEARTBEAT_URL", "").strip()
    if heartbeat_url and not _is_heartbeat_url(heartbeat_url):
        # The value is not repeated here either.
        problems.append("HEARTBEAT_URL must look like https://host/path")

    settings = Settings(
        inverter_host=required("INVERTER_HOST"),
        database_url=database_url,
        modbus_port=whole_number("MODBUS_PORT", Settings.modbus_port, 1, 65535),
        modbus_device_id=whole_number("MODBUS_DEVICE_ID", Settings.modbus_device_id, 1, 247),
        poll_interval_s=whole_number(
            "POLL_INTERVAL_SECONDS", MIN_POLL_INTERVAL_S, MIN_POLL_INTERVAL_S
        ),
        heartbeat_url=heartbeat_url,
    )
    if problems:
        raise ConfigError("\n".join(problems))
    return settings


def load_database_url(environment: Mapping[str, str]) -> str:
    """Only `DATABASE_URL`, for commands that do not talk to the inverter."""
    database_url = environment.get("DATABASE_URL", "").strip()
    if not database_url:
        raise ConfigError("DATABASE_URL is missing")
    if not _is_database_url(database_url):
        raise ConfigError(DATABASE_URL_FORMAT)
    return database_url


def _is_heartbeat_url(text: str) -> bool:
    if not (text.isascii() and text.isprintable()) or " " in text:
        return False
    try:
        url = urlsplit(text)
        _ = url.port  # raises an error if it is not a number
    except ValueError:
        return False
    return url.scheme in ("http", "https") and bool(url.hostname)


def _is_database_url(text: str) -> bool:
    """Check the URL before psycopg uses it: its own error messages can contain the password."""
    if not text.startswith(("postgresql://", "postgres://")):
        return False
    try:
        # A second "@", or one after the host part, comes from a password that is not encoded.
        if text.count("@") > 1 or text.count("@") != urlsplit(text).netloc.count("@"):
            return False
        conninfo_to_dict(text)
    except (ValueError, psycopg.ProgrammingError):
        return False
    return True
