import socket

import pytest

from pv_insight.cli import main


def test_probe_reports_unreachable_inverter(capsys: pytest.CaptureFixture[str]) -> None:
    # Bound but not listening: the port stays reserved and every connection is refused.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        code = main(["probe", "--host", "127.0.0.1", "--port", str(port), "--timeout", "1"])

    assert code == 2
    assert "ERROR: No TCP connection." in capsys.readouterr().out
