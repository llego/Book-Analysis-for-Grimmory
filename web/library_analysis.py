"""One background worker for durable, read-only library analysis."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from integrations.grimmory import GrimmoryError
from storage.library_jobs import LibraryJobRepository


logger = logging.getLogger(__name__)


def _retryable_grimmory_error(exc: GrimmoryError) -> bool:
    detail = exc.detail
    return detail.startswith((
        "Could not reach ",
        "Grimmory integration is not configured",
        "GRIMMORY_BASE_URL",
        "Grimmory login failed",
        "Grimmory authentication failed",
        "Grimmory API request failed (HTTP 5",
        "Grimmory API request failed (HTTP 429",
        "The book download from Grimmory failed",
    ))


class LibraryAnalysisWorker:
    """Runs one batch at a time in the single application process."""

    def __init__(
        self,
        repository: Callable[[], LibraryJobRepository],
        client_factory: Callable[[], Any],
        analyze: Callable[..., Awaitable[dict]],
        execution_lock: asyncio.Lock,
        stop_analysis: Callable[[], Awaitable[None]] | None = None,
    ):
        self.repository = repository
        self.client_factory = client_factory
        self.analyze = analyze
        self.execution_lock = execution_lock
        self.stop_analysis = stop_analysis
        self._client = None
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    def _get_client(self):
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)
        except TimeoutError:
            pass
        self._wake.clear()

    async def run(self) -> None:
        recovered = False
        try:
            while True:
                try:
                    if not recovered:
                        await asyncio.to_thread(self.repository().recover_interrupted)
                        recovered = True
                    outcome, batch_id = await self.run_once()
                    if outcome in {"idle", "waiting"}:
                        # Do not stop a child currently used by a single-book request.
                        await self._stop_analysis()
                    if outcome == "idle":
                        await self._wait(2)
                    elif outcome == "waiting":
                        await self._wait(30)
                        await asyncio.to_thread(self.repository().resume_waiting, batch_id)
                    else:
                        await asyncio.sleep(0)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Library worker temporarily unavailable (%s)", type(exc).__name__)
                    recovered = False
                    await self._stop_analysis()
                    await self._wait(10)
        finally:
            await self._stop_analysis()

    async def _stop_analysis(self) -> None:
        if self.stop_analysis is not None:
            async with self.execution_lock:
                await self.stop_analysis()

    async def run_once(self) -> tuple[str, str | None]:
        repository = self.repository()
        batch = await asyncio.to_thread(repository.active_work)
        if batch is None:
            return "idle", None
        batch_id = batch["id"]
        if batch["status"] == "cancelling":
            await asyncio.to_thread(repository.finish_cancellation, batch_id)
            return "worked", batch_id
        if batch["status"] == "waiting":
            return "waiting", batch_id
        if batch["status"] == "queued":
            if not await asyncio.to_thread(repository.begin_scan, batch_id):
                return "worked", batch_id
            try:
                client = self._get_client()
                books = await asyncio.to_thread(client.list_books)
                await asyncio.to_thread(repository.save_snapshot, batch_id, books)
            except GrimmoryError as exc:
                # An incomplete scan is never mistaken for a complete library.
                if _retryable_grimmory_error(exc):
                    await asyncio.to_thread(
                        repository.wait_for_dependency, batch_id, None,
                        f"{exc.detail} The library scan will be retried.",
                    )
                else:
                    await asyncio.to_thread(repository.fail_batch, batch_id, exc.detail)
                logger.warning("Library scan failed (%s)", type(exc).__name__)
            except ValueError:
                await asyncio.to_thread(
                    repository.fail_batch, batch_id, "Grimmory returned an invalid book list."
                )
            return "worked", batch_id
        if batch["status"] != "running":
            # A scanning state is reset during recovery after a process restart.
            return "idle", batch_id

        # Individual-book requests use this same lock. Claim after acquiring it,
        # so cancellation can still prevent an unstarted book from running.
        async with self.execution_lock:
            item = await asyncio.to_thread(repository.claim_next, batch_id)
            if item is None:
                return "idle", batch_id
            try:
                if item["mode"] == "new" and await asyncio.to_thread(
                    repository.has_saved_analysis, item["book_id"]
                ):
                    await asyncio.to_thread(repository.finish_item, item["id"], "skipped")
                else:
                    await self.analyze(
                        item["book_id"], self._get_client(), library_item_id=item["id"]
                    )
            except GrimmoryError as exc:
                if _retryable_grimmory_error(exc):
                    await asyncio.to_thread(
                        repository.wait_for_dependency, batch_id, item["id"],
                        f"{exc.detail} Analysis will be retried.",
                    )
                else:
                    await asyncio.to_thread(repository.finish_item, item["id"], "failed", exc.detail)
            except HTTPException as exc:
                if exc.status_code == 503:
                    await asyncio.to_thread(
                        repository.wait_for_dependency, batch_id, item["id"],
                        "Waiting for analysis storage. Analysis will be retried.",
                    )
                else:
                    detail = exc.detail if isinstance(exc.detail, str) else "Book analysis failed."
                    status = "skipped" if detail == "Only EPUB books can be analyzed." else "failed"
                    await asyncio.to_thread(repository.finish_item, item["id"], status, detail)
            except SQLAlchemyError:
                # The outer loop recovers the in-flight item when storage returns.
                raise
            except Exception as exc:
                logger.warning("Book analysis failed (%s)", type(exc).__name__)
                await asyncio.to_thread(
                    repository.finish_item, item["id"], "failed", "Book analysis failed."
                )
        return "worked", batch_id
