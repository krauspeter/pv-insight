"""Tell a monitoring service that rows are being stored; it raises the alert if this stops."""

from __future__ import annotations

import math
import threading
import time
import urllib.error
import urllib.request

from pv_insight.outage import Outage

ANSWER_TIMEOUT_S = 10.0


class Heartbeat:
    """Calls a URL every few minutes, as long as rows are being stored."""

    def __init__(self, url: str, interval_s: float) -> None:
        self._url = url
        self._interval_s = interval_s
        self._next_call = -math.inf
        self._thread: threading.Thread | None = None
        self._call_start = -math.inf
        self._outage = Outage("Heartbeat")

    def rows_stored(self) -> None:
        """Report new rows in the database; calls the URL if it is time to. Never blocks.

        A call always follows a new row directly. A fixed rhythm could still send one minutes after
        the last row, and the alert would come later.
        """
        now = time.monotonic()
        if self._thread and self._thread.is_alive():
            # `urlopen` can take longer than its timeout, which is only for a single step of the
            # call and not for looking up the host name.
            if now - self._call_start >= ANSWER_TIMEOUT_S:
                self._outage.failed("still waiting for an answer")
            return
        if now < self._next_call:
            return
        # In its own thread, so that a slow answer does not delay the measurements. As a daemon
        # it does not delay the end of the program either.
        self._thread = threading.Thread(target=self._send, name="heartbeat", daemon=True)
        self._call_start = now
        try:
            self._thread.start()
        except RuntimeError as exc:  # no resources left; storing rows is more important
            self._outage.failed(str(exc))

    def _send(self) -> None:
        try:
            urllib.request.urlopen(self._url, timeout=ANSWER_TIMEOUT_S).close()
        except Exception as exc:  # whatever it is, it must not go unnoticed in this thread
            self._outage.failed(_reason(exc))
            return  # the next stored row tries again
        self._next_call = self._call_start + self._interval_s
        self._outage.worked()


def _reason(exc: Exception) -> str:
    """Describe an error without the URL, which works like a password."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP status {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return str(exc.reason)
    if isinstance(exc, TimeoutError):
        return "no answer in time"
    return type(exc).__name__  # the text of other errors can contain the URL
