"""Read statement instrumentation without issuing SQL on the measured session."""

from dataclasses import dataclass

import pymysql

# Ignore statements executed inside a routine. A top-level statement can still
# have a TRANSACTION parent, so NESTING_EVENT_ID IS NULL would miss those.
HISTORY = """
    FROM performance_schema.events_statements_history
    WHERE THREAD_ID = %s
      AND (NESTING_EVENT_TYPE IS NULL OR NESTING_EVENT_TYPE <> 'STATEMENT')
"""


@dataclass(frozen=True)
class StatementStats:
    rows_examined: int | None
    peak_memory: int | None

    def summary(self):
        rows = f"{self.rows_examined:,}" if self.rows_examined is not None else "unavailable"
        peak = f"{self.peak_memory / 1024:,.1f} KiB" if self.peak_memory is not None else "unavailable"
        return f"Rows examined: {rows}  │  Peak instrumented memory: {peak}"


class MysqlStats:
    label = "MySQL"

    def __init__(self, primary, settings):
        self.primary = primary
        self.settings = settings
        self.observer = None
        self.thread = None
        self.watermark = None
        self.result = None
        self.warning = None
        self.disabled = False

    def close(self):
        if self.observer is not None and self.observer.open:
            self.observer.close()

    def _disable(self, message):
        self.warning = message
        self.disabled = True
        self.close()

    def prepare(self, _statement=None):
        self.result = None
        if self.disabled:
            return
        self.warning = None
        self.watermark = None
        try:
            if self.observer is None:
                # This one lookup is done before the first user statement. All
                # subsequent instrumentation reads use the observer connection.
                with self.primary.cursor() as cursor:
                    cursor.execute("SELECT @@server_uuid, PS_CURRENT_THREAD_ID()")
                    server, self.thread = cursor.fetchone()
                if self.thread is None:
                    self._disable("Performance Schema is disabled for this session")
                    return
                observer_settings = dict(self.settings, connect_timeout=3, read_timeout=3, write_timeout=3)
                observer_settings.pop("database", None)
                self.observer = pymysql.connect(**observer_settings, autocommit=True)
                with self.observer.cursor() as cursor:
                    cursor.execute("SELECT @@server_uuid")
                    if cursor.fetchone()[0] != server:
                        self._disable("the observer connected to a different MySQL server")
                        return
                    # Check column availability and privileges up front.
                    cursor.execute("SELECT ROWS_EXAMINED, MAX_TOTAL_MEMORY " + HISTORY + " LIMIT 0", (self.thread,))
            with self.observer.cursor() as cursor:
                cursor.execute("SELECT COALESCE(MAX(EVENT_ID), 0) " + HISTORY, (self.thread,))
                self.watermark = cursor.fetchone()[0]
        except (pymysql.MySQLError, OSError):
            self._disable("requires MySQL statement memory instrumentation and SELECT access to Performance Schema")

    def finish(self):
        if self.watermark is None:
            return
        try:
            with self.observer.cursor() as cursor:
                cursor.execute(
                    "SELECT ROWS_EXAMINED, MAX_TOTAL_MEMORY " + HISTORY +
                    " AND EVENT_ID > %s ORDER BY EVENT_ID DESC LIMIT 1", (self.thread, self.watermark),
                )
                row = cursor.fetchone()
            if row is None:
                self.warning = "no new statement event; check the Performance Schema statement history consumer"
            else:
                self.result = StatementStats(*row)
        except (pymysql.MySQLError, OSError):
            self._disable("could not read the statement event from Performance Schema")
