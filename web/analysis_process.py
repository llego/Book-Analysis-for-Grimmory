"""Supervise the on-demand analysis subprocess from the web process."""

import asyncio
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress

from fastapi import HTTPException

from integrations.grimmory import GrimmoryError


logger = logging.getLogger(__name__)
_MAX_MESSAGE_BYTES = 32 * 1024 * 1024


class AnalysisProcess:
    """One reusable child; callers serialize access with the analysis lock."""

    def __init__(self, command: Sequence[str] | None = None):
        self._command = list(command) if command is not None else None
        self._process: asyncio.subprocess.Process | None = None

    async def _start(self) -> asyncio.subprocess.Process:
        if self._process is not None and self._process.returncode is None:
            return self._process
        command = self._command or [
            sys.executable, "-u", "-m", "web.analysis_subprocess", str(os.getpid())
        ]
        try:
            self._process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                # Inherit stderr so logs are visible without an undrained pipe.
                limit=_MAX_MESSAGE_BYTES,
            )
        except OSError as exc:
            logger.warning("Could not start analysis worker (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Analysis worker is unavailable.") from exc
        return self._process

    async def analyze(
        self,
        book_id: int,
        progress_callback: Callable[[int, int], None] | None = None,
        *,
        library_item_id: int | None = None,
    ) -> dict:
        process = await self._start()
        assert process.stdin is not None and process.stdout is not None
        request = {
            "book_id": book_id,
            "library_item_id": library_item_id,
            "report_progress": progress_callback is not None,
        }
        try:
            process.stdin.write((json.dumps(request) + "\n").encode())
            await process.stdin.drain()
            while True:
                line = await process.stdout.readline()
                if not line:
                    raise EOFError("Analysis worker closed its output")
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Invalid worker response")
                event = message.get("event")
                if event == "progress":
                    if progress_callback is not None:
                        try:
                            progress_callback(int(message["completed"]), int(message["total"]))
                        except Exception:
                            # The response is still in flight. Never reuse this
                            # protocol stream after its consumer has failed.
                            await self.stop(force=True)
                            raise
                elif event == "result" and isinstance(message.get("result"), dict):
                    return message["result"]
                elif event == "error":
                    detail = message.get("detail")
                    status = message.get("status_code")
                    if not isinstance(detail, str) or not isinstance(status, int):
                        raise ValueError("Invalid worker error")
                    if message.get("kind") == "grimmory":
                        raise GrimmoryError(detail, status)
                    raise HTTPException(status_code=status, detail=detail)
                else:
                    raise ValueError("Invalid worker response")
        except asyncio.CancelledError:
            # The child may be saving. Stop it and wait before invalidating caches
            # or allowing recovery to claim the item in the web process.
            await self.stop(force=True)
            raise
        except (BrokenPipeError, ConnectionError, EOFError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Analysis worker stopped unexpectedly (%s)", type(exc).__name__)
            await self.stop(force=True)
            raise HTTPException(status_code=503, detail="Analysis worker is unavailable.") from exc

    async def stop(self, *, force: bool = False) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.stdin is not None:
            process.stdin.close()
        if force and process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        except asyncio.CancelledError:
            # A shutdown during graceful EOF must not orphan a still-running child.
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            raise
