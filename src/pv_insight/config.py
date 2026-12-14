"""Settings of the logger, read from environment variables."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict

MIN_POLL_INTERVAL_S = 30  # ADR 0001: poll sparingly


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
        # The value is not repeated here, because it contains a password.
        problems.append(
            "DATABASE_URL must look like postgresql://user:password@host:5432/name,"
            " with special characters in the password percent-encoded"
        )

    settings = Settings(
        inverter_host=required("INVERTER_HOST"),
        database_url=database_url,
        modbus_port=whole_number("MODBUS_PORT", Settings.modbus_port, 1, 65535),
        modbus_device_id=whole_number("MODBUS_DEVICE_ID", Settings.modbus_device_id, 1, 247),
        poll_interval_s=whole_number(
            "POLL_INTERVAL_SECONDS", MIN_POLL_INTERVAL_S, MIN_POLL_INTERVAL_S
        ),
    )
    if problems:
        raise ConfigError("\n".join(problems))
    return settings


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
