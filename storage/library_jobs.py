"""Durable, companion-owned library analysis batches."""

from uuid import uuid4

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from storage.models import (
    AnalysisResult,
    AnalysisRun,
    LibraryAnalysisBatch,
    LibraryAnalysisItem,
    _utc_now_naive,
)


class ActiveLibraryAnalysisError(Exception):
    """Only one library batch may be active at a time."""


class LibraryJobRepository:
    def __init__(self, sessions: sessionmaker[Session]):
        self._sessions = sessions

    def start(self, mode: str) -> str:
        if mode not in {"new", "all"}:
            raise ValueError("Invalid library analysis mode.")
        batch_id = str(uuid4())
        try:
            with self._sessions.begin() as session:
                session.add(LibraryAnalysisBatch(
                    id=batch_id, active_key="active", mode=mode, status="queued",
                    scan_completed=False, total=0, unsupported=0, already_analyzed=0,
                ))
                session.flush()
        except IntegrityError as exc:
            with self._sessions() as session:
                active = session.scalar(select(LibraryAnalysisBatch.id).where(
                    LibraryAnalysisBatch.active_key == "active"
                ))
            if active is not None:
                raise ActiveLibraryAnalysisError from exc
            raise
        return batch_id

    def active_work(self) -> dict | None:
        with self._sessions() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.active_key == "active"
            ))
            if batch is None:
                return None
            return {"id": batch.id, "status": batch.status, "mode": batch.mode}

    def latest(self) -> dict | None:
        with self._sessions() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.active_key == "active"
            ))
            if batch is None:
                batch = session.scalar(
                    select(LibraryAnalysisBatch)
                    .order_by(LibraryAnalysisBatch.created_at.desc(), LibraryAnalysisBatch.id.desc())
                    .limit(1)
                )
            return self._describe(session, batch) if batch is not None else None

    def get(self, batch_id: str) -> dict | None:
        with self._sessions() as session:
            batch = session.get(LibraryAnalysisBatch, batch_id)
            return self._describe(session, batch) if batch is not None else None

    @staticmethod
    def _describe(session: Session, batch: LibraryAnalysisBatch) -> dict:
        counts = dict(session.execute(
            select(LibraryAnalysisItem.status, func.count())
            .where(LibraryAnalysisItem.batch_id == batch.id)
            .group_by(LibraryAnalysisItem.status)
        ).all())
        current = session.scalar(
            select(LibraryAnalysisItem)
            .where(LibraryAnalysisItem.batch_id == batch.id, LibraryAnalysisItem.status == "running")
            .order_by(LibraryAnalysisItem.id)
            .limit(1)
        )
        succeeded = counts.get("succeeded", 0)
        failed = counts.get("failed", 0)
        skipped = counts.get("skipped", 0)
        return {
            "id": batch.id,
            "mode": batch.mode,
            "status": batch.status,
            "scan_completed": batch.scan_completed,
            "total": batch.total,
            "processed": succeeded + failed + skipped,
            "succeeded": succeeded,
            "failed": failed,
            "skipped": skipped,
            "cancelled": counts.get("cancelled", 0),
            "unsupported": batch.unsupported,
            "already_analyzed": batch.already_analyzed,
            "current": {"book_id": current.grimmory_book_id, "title": current.title} if current else None,
            "message": batch.message,
            "created_at": f"{batch.created_at.isoformat()}Z",
            "finished_at": f"{batch.finished_at.isoformat()}Z" if batch.finished_at else None,
        }

    def failures(self, batch_id: str, offset: int = 0, limit: int = 100) -> list[dict] | None:
        with self._sessions() as session:
            if session.get(LibraryAnalysisBatch, batch_id) is None:
                return None
            items = session.scalars(
                select(LibraryAnalysisItem)
                .where(LibraryAnalysisItem.batch_id == batch_id, LibraryAnalysisItem.status == "failed")
                .order_by(LibraryAnalysisItem.id)
                .offset(offset).limit(limit)
            ).all()
            return [{"book_id": item.grimmory_book_id, "title": item.title, "error": item.error}
                    for item in items]

    def recover_interrupted(self) -> None:
        """Retry a book interrupted by shutdown; successful commits are never reset."""
        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.active_key == "active"
            ).with_for_update())
            if batch is None:
                return
            session.execute(
                update(LibraryAnalysisItem)
                .where(LibraryAnalysisItem.batch_id == batch.id, LibraryAnalysisItem.status == "running")
                .values(status="queued")
            )
            if batch.status != "cancelling":
                batch.status = "running" if batch.scan_completed else "queued"
                batch.message = None

    def begin_scan(self, batch_id: str) -> bool:
        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id
            ).with_for_update())
            if batch is None or batch.status != "queued":
                return False
            batch.status = "scanning"
            batch.message = None
            return True

    def save_snapshot(self, batch_id: str, books: list[dict]) -> None:
        # Validate before saving anything; do not silently omit malformed IDs.
        unique = {}
        for book in books:
            value = book.get("id")
            if isinstance(value, bool) or not str(value).isdigit() or int(value) < 1:
                raise ValueError("Grimmory returned an invalid book ID.")
            book_id = str(int(value))
            if len(book_id) > 64:
                raise ValueError("Grimmory returned an invalid book ID.")
            unique.setdefault(book_id, book)

        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id
            ).with_for_update())
            if batch is None or batch.status != "scanning":
                return  # Cancellation won while the library was being fetched.
            supported = [(book_id, book) for book_id, book in unique.items() if book.get("supported")]
            batch.unsupported = len(unique) - len(supported)
            analyzed = set()
            if batch.mode == "new":
                ids = [book_id for book_id, _book in supported]
                for start in range(0, len(ids), 300):
                    analyzed.update(session.scalars(
                        select(AnalysisRun.grimmory_book_id)
                        .join(AnalysisResult, AnalysisResult.analysis_run_id == AnalysisRun.id)
                        .where(AnalysisRun.grimmory_book_id.in_(ids[start:start + 300]),
                               AnalysisResult.name == "analysis")
                    ).all())
            batch.already_analyzed = len(analyzed)
            pending = [(book_id, book) for book_id, book in supported if book_id not in analyzed]
            session.add_all([
                LibraryAnalysisItem(
                    batch_id=batch_id, grimmory_book_id=book_id,
                    title=str(book.get("title") or "Untitled")[:1024], status="queued",
                )
                for book_id, book in pending
            ])
            batch.total = len(pending)
            batch.scan_completed = True
            if pending:
                batch.status = "running"
            else:
                self._finish(batch, "completed")

    def claim_next(self, batch_id: str) -> dict | None:
        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id
            ).with_for_update())
            if batch is None or batch.status != "running":
                return None
            item = session.scalar(
                select(LibraryAnalysisItem)
                .where(LibraryAnalysisItem.batch_id == batch_id, LibraryAnalysisItem.status == "queued")
                .order_by(LibraryAnalysisItem.id).limit(1).with_for_update()
            )
            if item is None:
                running = session.scalar(select(LibraryAnalysisItem.id).where(
                    LibraryAnalysisItem.batch_id == batch_id, LibraryAnalysisItem.status == "running"
                ).limit(1))
                if running is None:
                    self._finish(batch, "completed")
                return None
            item.status = "running"
            item.error = None
            return {"id": item.id, "book_id": int(item.grimmory_book_id), "mode": batch.mode}

    def has_saved_analysis(self, book_id: int) -> bool:
        with self._sessions() as session:
            return session.scalar(
                select(AnalysisRun.id)
                .join(AnalysisResult, AnalysisResult.analysis_run_id == AnalysisRun.id)
                .where(AnalysisRun.grimmory_book_id == str(book_id), AnalysisResult.name == "analysis")
                .limit(1)
            ) is not None

    def finish_item(self, item_id: int, status: str, error: str | None = None) -> None:
        if status not in {"failed", "skipped"}:
            raise ValueError("Invalid item status.")
        with self._sessions.begin() as session:
            item = session.get(LibraryAnalysisItem, item_id)
            if item is not None and item.status == "running":
                item.status = status
                item.error = error[:512] if error else None

    def wait_for_dependency(self, batch_id: str, item_id: int | None, message: str) -> None:
        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id
            ).with_for_update())
            if batch is None or batch.active_key is None:
                return
            if item_id is not None:
                item = session.get(LibraryAnalysisItem, item_id)
                if item is not None and item.status == "running":
                    item.status = "queued"
            if batch.status != "cancelling":
                batch.status = "waiting"
                batch.message = message[:512]

    def resume_waiting(self, batch_id: str) -> None:
        with self._sessions.begin() as session:
            # Test the state in the UPDATE itself so a concurrent cancellation
            # cannot be overwritten after an earlier read of the batch.
            session.execute(update(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id,
                LibraryAnalysisBatch.status == "waiting",
            ).values(
                status=case((LibraryAnalysisBatch.scan_completed.is_(True), "running"), else_="queued"),
                message=None,
            ))

    def fail_batch(self, batch_id: str, message: str) -> None:
        with self._sessions.begin() as session:
            session.execute(update(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id,
                LibraryAnalysisBatch.active_key.is_not(None),
                LibraryAnalysisBatch.status != "cancelling",
            ).values(
                status="failed", active_key=None, finished_at=_utc_now_naive(), message=message[:512],
            ))

    def cancel(self, batch_id: str) -> bool:
        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id
            ).with_for_update())
            if batch is None:
                return False
            if batch.active_key is not None:
                batch.status = "cancelling"
                batch.message = None
            return True

    def finish_cancellation(self, batch_id: str) -> None:
        with self._sessions.begin() as session:
            batch = session.scalar(select(LibraryAnalysisBatch).where(
                LibraryAnalysisBatch.id == batch_id
            ).with_for_update())
            if batch is None or batch.status != "cancelling":
                return
            running = session.scalar(select(LibraryAnalysisItem.id).where(
                LibraryAnalysisItem.batch_id == batch_id, LibraryAnalysisItem.status == "running"
            ).limit(1))
            if running is not None:
                return
            session.execute(update(LibraryAnalysisItem).where(
                LibraryAnalysisItem.batch_id == batch_id, LibraryAnalysisItem.status == "queued"
            ).values(status="cancelled"))
            self._finish(batch, "cancelled")

    @staticmethod
    def _finish(batch: LibraryAnalysisBatch, status: str) -> None:
        batch.status = status
        batch.active_key = None
        batch.finished_at = _utc_now_naive()
