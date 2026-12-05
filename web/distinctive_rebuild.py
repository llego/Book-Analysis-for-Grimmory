"""In-process status for rebuilding shared distinctive-word baselines.

Like the library worker, this assumes the single-Uvicorn-process deployment
constraint documented in DESIGN.md; status is not shared between workers.
"""

from datetime import datetime, timezone
from threading import Lock


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DistinctiveRebuildStore:
    def __init__(self):
        self._lock = Lock()
        self._state = self._idle()

    @staticmethod
    def _idle() -> dict:
        return {
            "status": "idle",
            "processed": 0,
            "total": None,
            "started_at": None,
            "finished_at": None,
            "error": None,
            "result": None,
        }

    def start(self) -> bool:
        with self._lock:
            if self._state["status"] == "running":
                return False
            self._state = {
                **self._idle(),
                "status": "running",
                "started_at": _now(),
            }
            return True

    def update(self, processed: int, total: int) -> None:
        with self._lock:
            if self._state["status"] != "running":
                return
            self._state["processed"] = int(processed)
            self._state["total"] = int(total)

    def finish(self, *, succeeded: bool, error: str | None = None, result: dict | None = None) -> None:
        with self._lock:
            if self._state["status"] != "running":
                return
            self._state.update({
                "status": "completed" if succeeded else "failed",
                "finished_at": _now(),
                "error": error,
                "result": result,
            })

    def is_running(self) -> bool:
        with self._lock:
            return self._state["status"] == "running"

    def get(self) -> dict:
        with self._lock:
            return {**self._state}
