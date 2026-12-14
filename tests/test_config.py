import pytest

from pv_insight.cli import main
from pv_insight.config import load_settings

VALID = {
    "INVERTER_HOST": "192.0.2.10",
    "DATABASE_URL": "postgresql://pv_insight:secret-word@db.example:5432/pv_insight",
}
OPTIONAL = ("MODBUS_PORT", "MODBUS_DEVICE_ID", "POLL_INTERVAL_SECONDS", "HEARTBEAT_URL")


def start_logger_with(monkeypatch: pytest.MonkeyPatch, environment: dict[str, str]) -> int:
    for name in (*VALID, *OPTIONAL):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    return main(["logger"])


def test_defaults_for_optional_settings() -> None:
    settings = load_settings(VALID)

    assert settings.inverter_host == "192.0.2.10"
    assert settings.modbus_port == 502
    assert settings.modbus_device_id == 1
    assert settings.poll_interval_s == 30
    assert settings.heartbeat_url == ""


def test_settings_do_not_reveal_secrets() -> None:
    settings = load_settings(VALID | {"HEARTBEAT_URL": "https://ping.example/secret-word"})

    assert settings.heartbeat_url == "https://ping.example/secret-word"
    assert "secret-word" not in repr(settings)


def test_all_missing_settings_are_reported_at_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = start_logger_with(monkeypatch, {"INVERTER_HOST": ""})

    output = capsys.readouterr().err
    assert code == 2
    assert "INVERTER_HOST is missing" in output
    assert "DATABASE_URL is missing" in output


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("POLL_INTERVAL_SECONDS", "29", "POLL_INTERVAL_SECONDS must be at least 30"),
        ("POLL_INTERVAL_SECONDS", "30s", "POLL_INTERVAL_SECONDS must be a whole number"),
        ("MODBUS_PORT", "0", "MODBUS_PORT must be at least 1"),
        ("MODBUS_PORT", "65536", "MODBUS_PORT must be at most 65535"),
        ("MODBUS_DEVICE_ID", "248", "MODBUS_DEVICE_ID must be at most 247"),
        ("DATABASE_URL", "secret-word", "DATABASE_URL must look like postgresql://"),
        # Special characters in the password that are not percent-encoded
        ("DATABASE_URL", "postgresql://u:secret-word%zz@db/x", "DATABASE_URL must look like"),
        ("DATABASE_URL", "postgresql://u:p@secret-word@db/x", "DATABASE_URL must look like"),
        ("DATABASE_URL", "postgresql://u:p/secret-word@db/x", "DATABASE_URL must look like"),
        ("DATABASE_URL", "postgresql://u:p#secret-word@db/x", "DATABASE_URL must look like"),
        ("DATABASE_URL", "postgresql://u:p@db/x?secret-word=1", "DATABASE_URL must look like"),
        ("HEARTBEAT_URL", "secret-word", "HEARTBEAT_URL must look like https://"),
        ("HEARTBEAT_URL", "ftp://ping.example/secret-word", "HEARTBEAT_URL must look like"),
        ("HEARTBEAT_URL", "https:///secret-word", "HEARTBEAT_URL must look like"),
        ("HEARTBEAT_URL", "https://ping.example:x/secret-word", "HEARTBEAT_URL must look like"),
        ("HEARTBEAT_URL", "https://ping.example/secret-word a", "HEARTBEAT_URL must look like"),
    ],
)
def test_invalid_setting_stops_the_start(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    value: str,
    message: str,
) -> None:
    code = start_logger_with(monkeypatch, VALID | {name: value})

    output = capsys.readouterr().err
    assert code == 2
    assert message in output
    assert "secret-word" not in output
