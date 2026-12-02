"""Short-lived in-memory progress for active analysis requests."""

from threading import Lock
from time import monotonic


class AnalysisProgressStore:
    """Keep request progress available to the UI while analysis is running."""

    def __init__(self, expiry_seconds: float = 300):
        self._expiry_seconds = expiry_seconds
        self._lock = Lock()
        self._entries: dict[str, dict[str, int | float | str | None]] = {}

    def _expire_old_entries(self, now: float) -> None:
        expired = [
            request_id
            for request_id, entry in self._entries.items()
            if now - float(entry["updated_at"]) > self._expiry_seconds
        ]
        for request_id in expired:
            del self._entries[request_id]

    def start(self, request_id: str) -> None:
        now = monotonic()
        with self._lock:
            self._expire_old_entries(now)
            self._entries[request_id] = {
                "stage": "analysis",
                "percentage": None,
                "updated_at": now,
            }

    def report_saving(self, request_id: str, completed: int, total: int) -> None:
        now = monotonic()
        with self._lock:
            self._expire_old_entries(now)
            entry = self._entries.get(request_id)
            if entry is None:
                return
            percentage = min(99, max(0, completed * 100 // total)) if total else 0
            previous = entry.get("percentage")
            if isinstance(previous, int):
                percentage = max(previous, percentage)
            entry.update(stage="saving", percentage=percentage, updated_at=now)

    def finish(self, request_id: str, *, succeeded: bool) -> None:
        now = monotonic()
        with self._lock:
            self._expire_old_entries(now)
            entry = self._entries.get(request_id)
            if entry is None:
                return
            entry.update(
                stage="complete" if succeeded else "failed",
                percentage=100 if succeeded else entry.get("percentage"),
                updated_at=now,
            )

    def get(self, request_id: str) -> dict[str, int | str | None] | None:
        now = monotonic()
        with self._lock:
            self._expire_old_entries(now)
            entry = self._entries.get(request_id)
            if entry is None:
                return None
            entry["updated_at"] = now
            return {
                "stage": str(entry["stage"]),
                "percentage": (
                    int(entry["percentage"])
                    if isinstance(entry.get("percentage"), int)
                    else None
                ),
            }
