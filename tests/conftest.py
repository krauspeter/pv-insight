"""A real TimescaleDB in Docker for the end-to-end tests."""

from __future__ import annotations

import os
import subprocess
import time
import uuid
from collections.abc import Iterator

import psycopg
import pytest

IMAGE = "timescale/timescaledb:2.32.3-pg17"


def docker(*arguments: str) -> str:
    result = subprocess.run(["docker", *arguments], capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture(scope="session")
def database_server() -> Iterator[str]:
    """Address of the server as a URL without a database name."""
    try:
        docker("info")
    except (OSError, subprocess.CalledProcessError):
        message = "Docker is not available, the database tests need it"
        if os.environ.get("CI"):
            pytest.fail(message)  # in CI these tests must never be skipped
        pytest.skip(message)

    container = docker(
        "run", "--detach", "--rm", "--env", "POSTGRES_PASSWORD=test",
        "--publish", "127.0.0.1::5432", IMAGE,
    )  # fmt: skip
    try:
        address = docker("port", container, "5432/tcp").splitlines()[0]
        url = f"postgresql://postgres:test@{address}"
        wait_until_ready(url)
        yield url
    finally:
        docker("rm", "--force", container)


def wait_until_ready(url: str) -> None:
    deadline = time.monotonic() + 60
    while True:
        try:
            psycopg.connect(f"{url}/postgres", connect_timeout=2).close()
            return
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


@pytest.fixture
def database_url(database_server: str) -> str:
    """URL of a new, empty database."""
    name = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(f"{database_server}/postgres", autocommit=True) as connection:
        connection.execute(f"CREATE DATABASE {name}".encode())
    return f"{database_server}/{name}"
