"""The image and compose.yaml as a user gets them, and the steps from docs/backup.md."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
import tomllib
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import DATABASE_IMAGE, ROOT, docker, image_in_compose_file


class Stack:
    """The running Compose stack, in a project of its own."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        # Settings of the shell would win over the .env file of the test, and the logger would then
        # read the real inverter.
        settings = re.findall(r"^(\w+)=", (ROOT / ".env.example").read_text("utf-8"), re.MULTILINE)
        clean = {name: value for name, value in os.environ.items() if name not in settings}
        # These variables make a plain `docker compose` from the docs use the test stack.
        self._environment = clean | {
            "COMPOSE_PROJECT_NAME": f"pv-insight-test-{uuid.uuid4().hex[:8]}",
            "COMPOSE_FILE": os.pathsep.join(
                str(ROOT / file) for file in ("compose.yaml", "tests/compose.test.yaml")
            ),
            "COMPOSE_ENV_FILES": str(folder / ".env"),
        }

    def run(self, command: str) -> str:
        result = subprocess.run(
            shlex.split(command),
            cwd=self._folder,
            env=self._environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, f"{command}\n{result.stdout}\n{result.stderr}"
        return result.stdout.strip()

    def query(self, sql: str, database: str = "pv_insight") -> str:
        return self.run(
            f'docker compose exec database psql -U pv_insight -d {database} -At -c "{sql}"'
        )

    def count_rows(self) -> int:
        return int(self.query("SELECT count(*) FROM measurements"))

    def container(self, service: str) -> str:
        return self.run(f"docker compose ps --all --quiet {service}")


def wait_for(condition: Callable[[], bool], seconds: float = 90) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(1)


@pytest.fixture(scope="module")
def stack(docker_available: None, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    docker("build", "--tag", "pv-insight:test", str(ROOT))
    folder = tmp_path_factory.mktemp("stack")
    (folder / ".env").write_text("INVERTER_HOST=inverter\nDATABASE_PASSWORD=test\n", "utf-8")
    stack = Stack(folder)
    try:
        stack.run("docker compose up --detach")
        wait_for(lambda: "Logger started" in stack.run("docker compose logs logger"))
        wait_for(lambda: stack.count_rows() >= 1)
        yield stack
    finally:
        stack.run("docker compose down --volumes --timeout 5")


def commands_in(document: str) -> list[str]:
    blocks = re.findall(r"```bash\n(.*?)```", (ROOT / document).read_text("utf-8"), re.DOTALL)
    return [line for block in blocks for line in block.splitlines()]


def test_compose_file_uses_the_version_of_the_package() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]

    assert f"ghcr.io/krauspeter/pv-insight:{version}" == image_in_compose_file("pv-insight")


@pytest.mark.compose
def test_logger_waits_for_the_database_and_is_not_root(stack: Stack) -> None:
    logger = stack.container("logger")

    assert docker("inspect", "--format", "{{.RestartCount}}", logger) == "0"
    assert stack.run("docker compose exec logger id -u") == "10001"
    assert stack.query("SELECT DISTINCT grid_power_w FROM measurements") == "200"


@pytest.mark.compose
def test_probe_runs_in_the_container(stack: Stack) -> None:
    output = stack.run("docker compose run --rm --no-deps logger probe --host inverter")

    assert "Grid power" in output


@pytest.mark.compose
def test_logger_restarts_after_a_crash(stack: Stack) -> None:
    logger = stack.container("logger")
    rows_before = stack.count_rows()
    # `docker kill` counts as a wanted stop, so end the process from outside the container.
    process = docker("inspect", "--format", "{{.State.Pid}}", logger)
    docker("run", "--rm", "--pid=host", "--entrypoint=kill", DATABASE_IMAGE, "-9", process)

    wait_for(lambda: docker("inspect", "--format", "{{.RestartCount}}", logger) == "1")
    wait_for(lambda: stack.count_rows() > rows_before)


@pytest.mark.compose
def test_logger_stops_cleanly(stack: Stack) -> None:
    stack.run("docker compose stop logger")

    assert docker("inspect", "--format", "{{.State.ExitCode}}", stack.container("logger")) == "0"
    assert "Logger stopped" in stack.run("docker compose logs logger")
    stack.run("docker compose start logger")


@pytest.mark.compose
def test_documented_dump_and_restore_keep_all_rows(stack: Stack) -> None:
    wait_for(lambda: stack.count_rows() >= 2)
    commands = commands_in("docs/backup.md")
    swap = commands.index("docker compose stop logger")

    for command in commands[:swap]:
        stack.run(command)
    # The logger has kept running, so only compare up to the last row of the dump.
    last = stack.query("SELECT max(time) FROM measurements", "pv_insight_restored")
    checksum = (
        "SELECT count(*), md5(string_agg(m::text, '' ORDER BY time)) FROM measurements m"
        f" WHERE time <= '{last}'"
    )
    assert stack.query(checksum) == stack.query(checksum, "pv_insight_restored")

    for command in commands[swap:]:
        stack.run(command)
    # The logger goes on in the restored database, and its rows really get into the hypertable.
    rows = stack.count_rows()
    wait_for(lambda: stack.count_rows() > rows)
    assert stack.query("SHOW timescaledb.restoring") == "off"
    assert stack.query("SELECT count(*) FROM ONLY measurements") == "0"
    assert stack.query("SELECT count(*) > 0 FROM show_chunks('measurements')") == "t"
