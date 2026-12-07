"""Line-oriented private protocol for the on-demand analysis process."""

import asyncio
import ctypes
import json
import logging
import os
import signal
import sys
from threading import Lock

from fastapi import HTTPException

from integrations.grimmory import GrimmoryClient, GrimmoryError


logger = logging.getLogger(__name__)


def _exit_with_parent(parent_pid: int) -> None:
    """Do not let a child keep processing after its web process dies on Linux."""
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
            raise OSError(ctypes.get_errno(), "Could not supervise analysis worker")
        # The parent can exit between launching the child and setting prctl.
        if os.getppid() != parent_pid:
            raise SystemExit(1)


def serve(input_stream, output_stream, *, analyze, client_factory) -> None:
    """Process requests sequentially, reusing models for a library batch."""
    output_lock = Lock()
    client = None

    def send(message: dict) -> None:
        with output_lock:
            output_stream.write(json.dumps(message, ensure_ascii=False) + "\n")
            output_stream.flush()

    for line in input_stream:
        try:
            request = json.loads(line)
            book_id = request["book_id"]
            item_id = request.get("library_item_id")
            if isinstance(book_id, bool) or not isinstance(book_id, int) or book_id < 1:
                raise ValueError("Invalid book ID")
            if item_id is not None and (
                isinstance(item_id, bool) or not isinstance(item_id, int) or item_id < 1
            ):
                raise ValueError("Invalid library item ID")
            if client is None:
                client = client_factory()
            progress = None
            if request.get("report_progress") is True:
                progress = lambda completed, total: send({
                    "event": "progress", "completed": completed, "total": total,
                })
            result = asyncio.run(analyze(
                book_id,
                client,
                progress,
                library_item_id=item_id,
            ))
        except GrimmoryError as exc:
            send({"event": "error", "kind": "grimmory", "status_code": exc.status_code, "detail": exc.detail})
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else "Book analysis failed."
            send({"event": "error", "kind": "http", "status_code": exc.status_code, "detail": detail})
        except Exception as exc:
            # Never include credentials, book content, or arbitrary exception details.
            logger.warning("Analysis worker failed (%s)", type(exc).__name__)
            send({"event": "error", "kind": "http", "status_code": 500, "detail": "Book analysis failed."})
        else:
            send({"event": "result", "result": result})


def main() -> None:
    _exit_with_parent(int(sys.argv[1]))
    # Keep arbitrary library output away from the private protocol stream.
    output = sys.stdout
    sys.stdout = sys.stderr
    from web.analysis_execution import perform_grimmory_book_analysis

    serve(
        sys.stdin,
        output,
        analyze=perform_grimmory_book_analysis,
        client_factory=GrimmoryClient.from_env,
    )


if __name__ == "__main__":
    main()
