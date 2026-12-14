"""Keep measurements in memory until the database has stored them."""

from __future__ import annotations

import logging
from collections import deque

import psycopg

from pv_insight.outage import Outage
from pv_insight.storage import Row, connect, store_row

log = logging.getLogger(__name__)

WRITE_TIMEOUT_S = 20.0  # for all rows together; a full buffer takes about 2 s


class RowBuffer:
    """Rows on their way to the database. It does not survive the end of the program."""

    def __init__(self, database_url: str, max_rows: int) -> None:
        self._database_url = database_url
        self._max_rows = max_rows
        self._rows: deque[Row] = deque()
        self._dropped = 0
        self._outage = Outage("Database")

    def __len__(self) -> int:
        return len(self._rows)

    def add(self, row: Row) -> None:
        """Add a row; if the buffer is full, the oldest one is dropped."""
        if len(self._rows) >= self._max_rows:
            self._rows.popleft()
            if self._dropped == 0:
                log.warning("Buffer is full (%d rows), dropping the oldest rows", self._max_rows)
            self._dropped += 1
        self._rows.append(row)

    def write(self) -> bool:
        """Try once to store all rows, oldest first; after a failure they stay in the buffer.

        Returns whether rows were stored.

        Every database error counts as a failure, not only a lost connection: a database that is
        read-only or being restored recovers as well, and ending the logger would lose the buffer.
        """
        if not self._rows:
            return False
        try:
            # A new connection each time, so there is no old one that could be broken. All rows in
            # one transaction, because one commit per row is slow.
            with connect(self._database_url) as connection:
                connection.limit(WRITE_TIMEOUT_S)
                with connection.transaction():
                    for row in self._rows:
                        store_row(connection, row)
        except psycopg.Error as exc:
            self._outage.failed(" ".join(str(exc).split()))
            return False
        dropped = f", {self._dropped} dropped" if self._dropped else ""
        self._outage.worked(f"{len(self._rows)} buffered rows written{dropped}")
        self._rows.clear()
        self._dropped = 0
        return True
