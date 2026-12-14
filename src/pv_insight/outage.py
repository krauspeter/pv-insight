"""Log lines for outages: one at the start and one at the end, nothing in between."""

from __future__ import annotations

import logging
import time
from datetime import timedelta

log = logging.getLogger(__name__)


class Outage:
    """Whether something the logger depends on is gone at the moment."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._start: float | None = None

    def failed(self, reason: str) -> None:
        """Report a failure; only the first one of an outage is logged."""
        if self._start is None:
            self._start = time.monotonic()
            log.warning("%s outage, trying again every cycle: %s", self._name, reason)

    def worked(self, details: str = "") -> None:
        """Report a success; it is logged if it ends an outage."""
        if self._start is not None:
            duration = timedelta(seconds=round(time.monotonic() - self._start))
            log.info("%s is back after %s%s", self._name, duration, details and f", {details}")
            self._start = None
