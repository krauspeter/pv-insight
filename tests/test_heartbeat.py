"""Cases that a real HTTP receiver cannot produce reliably; the others are in test_logger.py."""

import threading
import urllib.request

import pytest

from pv_insight.heartbeat import Heartbeat

URL = "http://127.0.0.1/secret-word"


def test_call_that_never_ends_is_logged_and_not_repeated(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = []
    release = threading.Event()

    def hanging_urlopen(url: str, timeout: float) -> None:
        calls.append(url)
        release.wait(30)

    monkeypatch.setattr(urllib.request, "urlopen", hanging_urlopen)
    monkeypatch.setattr("pv_insight.heartbeat.ANSWER_TIMEOUT_S", 0)
    heartbeat = Heartbeat(URL, interval_s=0)
    try:
        for _ in range(3):
            heartbeat.rows_stored()
        assert len(calls) == 1
        assert len(caplog.messages) == 1
        assert "Heartbeat outage" in caplog.text
        assert "secret-word" not in caplog.text
    finally:
        release.set()


def test_missing_resources_for_a_call_do_not_end_the_logger(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def failing_start(thread: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", failing_start)

    Heartbeat(URL, interval_s=0).rows_stored()

    assert "Heartbeat outage" in caplog.text
