"""A real TimescaleDB in Docker for the end-to-end tests."""

from __future__ import annotations

import os
import re
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).parent.parent


def image_in_compose_file(name: str) -> str:
    """The exact image from compose.yaml, so that the tests use the same version."""
    match = re.search(rf"image: (\S*{name}:\S+)", (ROOT / "compose.yaml").read_text("utf-8"))
    assert match
    return match[1]


DATABASE_IMAGE = image_in_compose_file("timescaledb")


class DockerError(subprocess.CalledProcessError):
    """Shows what Docker printed, which `CalledProcessError` leaves out."""

    def __str__(self) -> str:
        return f"{super().__str__()}\n{self.stderr.strip()}"


def docker(*arguments: str) -> str:
    result = subprocess.run(["docker", *arguments], capture_output=True, encoding="utf-8")
    if result.returncode:
        raise DockerError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout.strip()


@dataclass(frozen=True)
class DatabaseServer:
    container: str
    url: str  # without a database name


@pytest.fixture(scope="session")
def docker_available() -> None:
    """Skip the test without Docker; in the CI it fails instead."""
    try:
        docker("info")
    except (OSError, subprocess.CalledProcessError):
        message = "Docker is not available, this test needs it"
        if os.environ.get("CI"):
            pytest.fail(message)  # in CI these tests must never be skipped
        pytest.skip(message)


@pytest.fixture(scope="session")
def database_server(docker_available: None) -> Iterator[DatabaseServer]:
    container = docker(
        "run", "--detach", "--rm", "--env", "POSTGRES_PASSWORD=test",
        "--publish", "127.0.0.1::5432", DATABASE_IMAGE,
    )  # fmt: skip
    try:
        address = docker("port", container, "5432/tcp").splitlines()[0]
        url = f"postgresql://postgres:test@{address}"
        wait_until_ready(url)
        yield DatabaseServer(container, url)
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
def database_url(database_server: DatabaseServer) -> str:
    """URL of a new, empty database."""
    name = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(f"{database_server.url}/postgres", autocommit=True) as connection:
        connection.execute(f"CREATE DATABASE {name}".encode())
    return f"{database_server.url}/{name}"


@contextmanager
def database_outage(database_url: str) -> Iterator[None]:
    """Close all connections to this one database and refuse new ones."""
    server, name = database_url.rsplit("/", 1)
    with psycopg.connect(f"{server}/postgres", autocommit=True) as connection:
        connection.execute(f"ALTER DATABASE {name} ALLOW_CONNECTIONS false".encode())
        connection.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", [name]
        )
        try:
            yield
        finally:
            connection.execute(f"ALTER DATABASE {name} ALLOW_CONNECTIONS true".encode())


@contextmanager
def frozen_database(server: DatabaseServer) -> Iterator[None]:
    """The server still accepts connections, but does not answer."""
    docker("pause", server.container)
    try:
        yield
    finally:
        docker("unpause", server.container)
