"""HTTP server on localhost that stands in for healthchecks.io, for tests only."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Self


@dataclass(frozen=True)
class ReceivedCall:
    method: str
    path: str
    body_length: int


class HeartbeatReceiver:
    """Records all calls. `status` and `answer_delay_s` can be changed at any time."""

    def __init__(self, status: int = 200, answer_delay_s: float = 0) -> None:
        self.status = status
        self.answer_delay_s = answer_delay_s
        self.received: list[ReceivedCall] = []
        self._closing = threading.Event()  # ends all delays, so that no call outlives the test
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                receiver.received.append(ReceivedCall(self.command, self.path, length))
                receiver._closing.wait(receiver.answer_delay_s)
                try:
                    self.send_response(receiver.status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except OSError:
                    pass  # the logger has given up or ended

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}/secret-word"

    def __enter__(self) -> Self:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._closing.set()
        self._server.shutdown()
        self._server.server_close()
