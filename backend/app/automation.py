from datetime import datetime, timezone
from threading import Lock
from time import monotonic

CHECK_INTERVAL_SECONDS = 20
STALE_AFTER_SECONDS = 90


class AutomationHealth:
    def __init__(self, enabled: bool):
        self.enabled = enabled
        self._lock = Lock()
        self._last_success_at: datetime | None = None
        self._last_success_tick: float | None = None
        self._consecutive_failures = 0

    def record_success(self):
        with self._lock:
            self._last_success_at = datetime.now(timezone.utc)
            self._last_success_tick = monotonic()
            self._consecutive_failures = 0

    def record_failure(self):
        with self._lock:
            self._consecutive_failures += 1

    def snapshot(self):
        with self._lock:
            if not self.enabled:
                status = "disabled"
            elif self._consecutive_failures:
                status = "failed"
            elif self._last_success_tick is None:
                status = "starting"
            elif monotonic() - self._last_success_tick >= STALE_AFTER_SECONDS:
                status = "stale"
            else:
                status = "ok"
            return {
                "status": status,
                "last_success_at": self._last_success_at,
                "consecutive_failures": self._consecutive_failures,
                "check_interval_seconds": CHECK_INTERVAL_SECONDS,
                "stale_after_seconds": STALE_AFTER_SECONDS,
            }
