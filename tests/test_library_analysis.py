"""Library batches use real persistence and the existing book-analysis flow."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from threading import Event, get_ident
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select

from integrations.grimmory import GrimmoryError, normalize_book
from storage.library_jobs import ActiveLibraryAnalysisError, LibraryJobRepository
from storage.models import AnalysisRun, LibraryAnalysisItem
from tests.test_grimmory import book_payload, make_epub
from tests.test_storage import make_repository
from web import analysis_execution, server
from web.library_analysis import LibraryAnalysisWorker


def save_fixture(repository, book_id, *, library_item_id=None):
    return repository.persist_analysis(
        book={"id": book_id, "title": f"Book {book_id}", "author": "Author", "language": "en"},
        source_sha256="a" * 64,
        analysis_payload={"statistics": {"total_words": 1}, "lemmatizer": {"name": "fixture"}},
        lexical_index=[{"lemma": "book", "pos": "UNKNOWN", "count": 1,
                        "document_frequency": 1, "forms": [{"form": "book", "count": 1}]}],
        library_item_id=library_item_id,
    )


def books():
    return [normalize_book(book_payload(1)), normalize_book(book_payload(2)),
            normalize_book(book_payload(3)), normalize_book(book_payload(4, extension="pdf"))]


class FixtureGrimmory:
    def __init__(self):
        self.downloaded = []

    def list_books(self):
        return books()

    def get_book(self, book_id):
        return normalize_book(book_payload(book_id))

    def download_book(self, book_id):
        self.downloaded.append(book_id)
        return make_epub(encrypted=book_id == 2)


async def finish_batch(worker, jobs):
    for _ in range(20):
        if jobs.active_work() is None:
            return
        outcome, _batch_id = await worker.run_once()
        assert outcome in {"worked", "idle"}
    pytest.fail("Library batch did not finish")


def test_new_then_reanalyze_all_use_real_saved_results_and_report_failures(tmp_path, monkeypatch):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    save_fixture(repository, 1)
    monkeypatch.setattr(analysis_execution, "get_analysis_repository", lambda: repository)
    client = FixtureGrimmory()

    async def scenario():
        worker = LibraryAnalysisWorker(lambda: jobs, lambda: client,
                                       analysis_execution.perform_grimmory_book_analysis, asyncio.Lock())
        new_id = jobs.start("new")
        await finish_batch(worker, jobs)
        new = jobs.get(new_id)
        assert (new["status"], new["total"], new["succeeded"], new["failed"]) == ("completed", 2, 1, 1)
        assert new["already_analyzed"] == 1
        assert new["unsupported"] == 1
        assert client.downloaded == [2, 3]
        assert jobs.failures(new_id) == [{"book_id": "2", "title": "The Test Book",
                                          "error": "Encrypted EPUBs are not supported."}]
        assert repository.get_latest_analysis(3)["persisted"] is True

        retry_id = jobs.start("new")
        await finish_batch(worker, jobs)
        retry = jobs.get(retry_id)
        assert (retry["total"], retry["succeeded"], retry["failed"]) == (1, 0, 1)
        assert retry["already_analyzed"] == 2
        assert client.downloaded == [2, 3, 2]

        all_id = jobs.start("all")
        await finish_batch(worker, jobs)
        rerun = jobs.get(all_id)
        assert (rerun["status"], rerun["total"], rerun["succeeded"], rerun["failed"]) == ("completed", 3, 2, 1)
        assert client.downloaded == [2, 3, 2, 1, 2, 3]
        with sessions() as session:
            assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 2
            assert session.scalar(select(func.count()).select_from(AnalysisRun).where(
                AnalysisRun.grimmory_book_id == "3"
            )) == 1

    asyncio.run(scenario())


def test_cancel_finishes_current_book_and_preserves_results(tmp_path):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("all")
    assert jobs.begin_scan(batch_id)
    jobs.save_snapshot(batch_id, books()[:2])
    item = jobs.claim_next(batch_id)
    assert jobs.cancel(batch_id)
    jobs.finish_cancellation(batch_id)
    assert jobs.get(batch_id)["status"] == "cancelling"

    run_id = save_fixture(repository, item["book_id"], library_item_id=item["id"])
    jobs.finish_cancellation(batch_id)
    result = jobs.get(batch_id)
    assert (result["status"], result["succeeded"], result["cancelled"]) == ("cancelled", 1, 1)
    assert repository.get_latest_analysis(item["book_id"])["analysis_run_id"] == run_id
    assert jobs.active_work() is None


def test_interrupted_reanalysis_retries_only_uncommitted_book(tmp_path):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("all")
    jobs.begin_scan(batch_id)
    jobs.save_snapshot(batch_id, books()[:2])
    first = jobs.claim_next(batch_id)
    save_fixture(repository, first["book_id"], library_item_id=first["id"])
    interrupted = jobs.claim_next(batch_id)

    jobs.recover_interrupted()
    retry = jobs.claim_next(batch_id)
    assert retry == interrupted
    save_fixture(repository, retry["book_id"], library_item_id=retry["id"])
    assert jobs.claim_next(batch_id) is None
    assert jobs.get(batch_id)["status"] == "completed"
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 2


def test_result_and_item_checkpoint_roll_back_together(tmp_path):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("all")
    jobs.begin_scan(batch_id)
    jobs.save_snapshot(batch_id, books()[:1])
    item = jobs.claim_next(batch_id)
    with pytest.raises(ValueError, match="no longer running"):
        save_fixture(repository, 999, library_item_id=item["id"])
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 0
        assert session.get(LibraryAnalysisItem, item["id"]).status == "running"


def test_reanalysis_keeps_job_history_and_rollback_restores_its_run_link(tmp_path):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("all")
    jobs.begin_scan(batch_id)
    jobs.save_snapshot(batch_id, books()[:1])
    item = jobs.claim_next(batch_id)
    first = save_fixture(repository, 1, library_item_id=item["id"])

    with pytest.raises(ValueError, match="no longer running"):
        save_fixture(repository, 1, library_item_id=999)
    with sessions() as session:
        assert session.get(LibraryAnalysisItem, item["id"]).analysis_run_id == first
        assert session.get(AnalysisRun, first) is not None

    second = save_fixture(repository, 1)
    with sessions() as session:
        historical_item = session.get(LibraryAnalysisItem, item["id"])
        assert historical_item.status == "succeeded"
        assert historical_item.analysis_run_id is None
        assert session.get(AnalysisRun, first) is None
        assert session.get(AnalysisRun, second) is not None


def test_new_batch_skips_book_saved_after_snapshot(tmp_path, monkeypatch):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    monkeypatch.setattr(analysis_execution, "get_analysis_repository", lambda: repository)
    client = FixtureGrimmory()

    async def scenario():
        worker = LibraryAnalysisWorker(lambda: jobs, lambda: client,
                                       analysis_execution.perform_grimmory_book_analysis, asyncio.Lock())
        batch_id = jobs.start("new")
        await worker.run_once()  # Snapshot the library.
        save_fixture(repository, 1)  # An individual analysis completed while waiting.
        await finish_batch(worker, jobs)
        result = jobs.get(batch_id)
        assert (result["succeeded"], result["failed"], result["skipped"]) == (1, 1, 1)
        assert client.downloaded == [2, 3]

    asyncio.run(scenario())


def test_book_specific_persistence_error_does_not_block_the_batch(tmp_path, monkeypatch):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)

    class OneBadResult:
        def check_connection(self):
            repository.check_connection()

        def persist_analysis(self, **kwargs):
            if kwargs["book"]["id"] == 1:
                raise ValueError("private result details")
            return repository.persist_analysis(**kwargs)

    monkeypatch.setattr(analysis_execution, "get_analysis_repository", OneBadResult)
    client = FixtureGrimmory()

    async def scenario():
        worker = LibraryAnalysisWorker(lambda: jobs, lambda: client,
                                       analysis_execution.perform_grimmory_book_analysis, asyncio.Lock())
        batch_id = jobs.start("all")
        await finish_batch(worker, jobs)
        result = jobs.get(batch_id)
        assert (result["status"], result["succeeded"], result["failed"]) == ("completed", 1, 2)
        failures = jobs.failures(batch_id)
        assert failures[0]["error"] == "Book analysis could not be saved."
        assert "private result details" not in repr(failures)
        assert repository.get_latest_analysis(3)["persisted"] is True

    asyncio.run(scenario())


def test_book_specific_permission_error_does_not_block_the_batch(tmp_path, monkeypatch):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    monkeypatch.setattr(analysis_execution, "get_analysis_repository", lambda: repository)

    class RestrictedBook(FixtureGrimmory):
        def get_book(self, book_id):
            if book_id == 1:
                raise GrimmoryError("Grimmory denied this request; check the user's library and download permissions.")
            return super().get_book(book_id)

    async def scenario():
        worker = LibraryAnalysisWorker(lambda: jobs, RestrictedBook,
                                       analysis_execution.perform_grimmory_book_analysis, asyncio.Lock())
        batch_id = jobs.start("all")
        await finish_batch(worker, jobs)
        result = jobs.get(batch_id)
        assert (result["status"], result["succeeded"], result["failed"]) == ("completed", 1, 2)
        assert "denied" in jobs.failures(batch_id)[0]["error"]
        assert repository.get_latest_analysis(3)["persisted"] is True

    asyncio.run(scenario())


def test_temporary_grimmory_failure_waits_and_can_be_retried(tmp_path):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)

    class Unavailable:
        calls = 0

        def list_books(self):
            self.calls += 1
            if self.calls == 1:
                raise GrimmoryError("Could not reach the Grimmory API.")
            return []

    client = Unavailable()

    async def scenario():
        worker = LibraryAnalysisWorker(lambda: jobs, lambda: client, None, asyncio.Lock())
        batch_id = jobs.start("new")
        await worker.run_once()
        assert jobs.get(batch_id)["status"] == "waiting"
        assert jobs.get(batch_id)["scan_completed"] is False
        jobs.resume_waiting(batch_id)
        await worker.run_once()
        assert jobs.get(batch_id)["status"] == "completed"
        assert client.calls == 2

    asyncio.run(scenario())


def test_incomplete_library_scan_fails_instead_of_reporting_success(tmp_path):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)

    class IncompleteLibrary:
        def list_books(self):
            raise GrimmoryError("Grimmory returned an incomplete paginated book list.")

    async def scenario():
        worker = LibraryAnalysisWorker(lambda: jobs, IncompleteLibrary, None, asyncio.Lock())
        batch_id = jobs.start("all")
        await worker.run_once()
        result = jobs.get(batch_id)
        assert result["status"] == "failed"
        assert "incomplete" in result["message"]
        assert result["scan_completed"] is False
        assert jobs.active_work() is None

    asyncio.run(scenario())


def test_active_batch_is_unique_and_can_be_cancelled_during_scan(tmp_path):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("new")
    with pytest.raises(ActiveLibraryAnalysisError):
        jobs.start("all")
    jobs.begin_scan(batch_id)
    jobs.cancel(batch_id)
    jobs.save_snapshot(batch_id, books())
    jobs.finish_cancellation(batch_id)
    assert jobs.get(batch_id)["status"] == "cancelled"
    assert jobs.get(batch_id)["total"] == 0
    assert jobs.start("all") != batch_id


@pytest.mark.parametrize("transition", ["resume_scan", "resume_analysis", "fail_scan"])
def test_cancellation_wins_when_worker_transition_is_delayed(tmp_path, transition):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("new")
    jobs.begin_scan(batch_id)
    if transition == "resume_analysis":
        jobs.save_snapshot(batch_id, books()[:1])
    if transition.startswith("resume"):
        jobs.wait_for_dependency(batch_id, None, "Waiting to retry.")

    update_ready = Event()
    continue_worker = Event()
    worker_thread = []
    engine = sessions.kw["bind"]

    # Let cancellation commit just before the worker writes. A stale
    # read-then-write would otherwise restore the old state afterward.
    def delay_worker_update(_connection, _cursor, statement, _parameters, _context, _executemany):
        if worker_thread and get_ident() == worker_thread[0] and statement.lower().startswith(
            "update library_analysis_batch"
        ):
            update_ready.set()
            if not continue_worker.wait(timeout=5):
                raise TimeoutError("Cancellation did not complete in time")

    def transition_batch():
        worker_thread.append(get_ident())
        if transition.startswith("resume"):
            jobs.resume_waiting(batch_id)
        else:
            jobs.fail_batch(batch_id, "The scan failed.")

    event.listen(engine, "before_cursor_execute", delay_worker_update)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(transition_batch)
            try:
                assert update_ready.wait(timeout=5)
                assert jobs.cancel(batch_id)
            finally:
                continue_worker.set()
            worker.result(timeout=5)
    finally:
        event.remove(engine, "before_cursor_execute", delay_worker_update)

    result = jobs.get(batch_id)
    assert result["status"] == "cancelling"
    assert result["message"] is None
    jobs.finish_cancellation(batch_id)
    assert jobs.get(batch_id)["status"] == "cancelled"


def test_library_routes_require_request_marker_and_hide_storage_errors(tmp_path, monkeypatch):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    monkeypatch.setattr(server, "get_library_job_repository", lambda: jobs)
    request = server.LibraryAnalysisRequest(mode="new")
    with pytest.raises(HTTPException) as denied:
        asyncio.run(server.start_library_analysis(request, marker=None))
    assert denied.value.status_code == 403
    assert jobs.latest() is None

    response = asyncio.run(server.start_library_analysis(request, marker="XMLHttpRequest"))
    batch_id = UUID(response["batch"]["id"])
    assert response["batch"]["status"] == "queued"
    with pytest.raises(HTTPException) as conflict:
        asyncio.run(server.start_library_analysis(request, marker="XMLHttpRequest"))
    assert conflict.value.status_code == 409
    with pytest.raises(HTTPException) as denied:
        asyncio.run(server.cancel_library_analysis(batch_id, marker=None))
    assert denied.value.status_code == 403
    assert asyncio.run(server.cancel_library_analysis(batch_id, marker="XMLHttpRequest"))["batch"]["status"] == "cancelling"

    def broken_repository():
        raise RuntimeError("sensitive-database-secret")

    monkeypatch.setattr(server, "get_library_job_repository", broken_repository)
    with pytest.raises(HTTPException) as failure:
        asyncio.run(server.get_library_analysis())
    assert failure.value.status_code == 503
    assert "sensitive-database-secret" not in failure.value.detail


def test_http_api_rejects_cross_origin_forms_and_invalid_modes(tmp_path, monkeypatch):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    monkeypatch.setattr(server, "get_library_job_repository", lambda: jobs)

    async def request(method, path, body=b"", headers=()):
        sent = []
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": method, "scheme": "http", "path": path,
            "raw_path": path.encode(), "query_string": b"", "headers": list(headers),
            "server": ("test", 80), "client": ("test", 1234),
        }

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        await server.app(scope, receive, send)
        status = next(message["status"] for message in sent if message["type"] == "http.response.start")
        content = b"".join(message.get("body", b"") for message in sent if message["type"] == "http.response.body")
        return status, json.loads(content)

    async def scenario():
        content_type = (b"content-type", b"application/json")
        marker = (b"x-requested-with", b"XMLHttpRequest")
        status, _body = await request("POST", "/api/library-analysis", b'{"mode":"new"}', [content_type])
        assert status == 403
        status, _body = await request("POST", "/api/library-analysis", b'{"mode":"unknown"}', [content_type, marker])
        assert status == 422
        status, body = await request("POST", "/api/library-analysis", b'{"mode":"new"}', [content_type, marker])
        assert status == 202
        batch_id = body["batch"]["id"]
        status, _body = await request("POST", f"/api/library-analysis/{batch_id}/cancel")
        assert status == 403
        status, body = await request("GET", "/api/library-analysis")
        assert status == 200 and body["batch"]["status"] == "queued"
        status, body = await request("POST", f"/api/library-analysis/{batch_id}/cancel", headers=[marker])
        assert status == 200 and body["batch"]["status"] == "cancelling"

    asyncio.run(scenario())


def test_cancel_while_single_book_holds_worker_lock_does_not_start_another(tmp_path, monkeypatch):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)

    async def scenario():
        lock = asyncio.Lock()
        monkeypatch.setattr(server, "analysis_execution_lock", lock)
        started = asyncio.Event()
        release = asyncio.Event()
        analyzed = []

        async def analyze(book_id, _client, progress_callback=None, **_kwargs):
            analyzed.append(book_id)
            started.set()
            await release.wait()
            return {}

        monkeypatch.setattr(server, "_perform_grimmory_book_analysis", analyze)
        worker = LibraryAnalysisWorker(lambda: jobs, FixtureGrimmory, analyze, lock)
        batch_id = jobs.start("all")
        await worker.run_once()  # Snapshot.
        single = asyncio.create_task(server._analyze_grimmory_book(99, None))
        await started.wait()
        queued = asyncio.create_task(worker.run_once())
        await asyncio.sleep(0)
        assert jobs.cancel(batch_id)
        release.set()
        await single
        await queued
        await worker.run_once()
        assert analyzed == [99]
        assert jobs.get(batch_id)["status"] == "cancelled"
        assert jobs.get(batch_id)["cancelled"] == 3

    asyncio.run(scenario())


def test_idle_coordinator_does_not_stop_an_active_single_book(tmp_path):
    _repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)

    async def scenario():
        lock = asyncio.Lock()
        await lock.acquire()
        lock_held = True
        loop = asyncio.get_running_loop()
        checked_for_work = asyncio.Event()
        stopped = asyncio.Event()

        class ObservedJobs:
            def recover_interrupted(self):
                jobs.recover_interrupted()

            def active_work(self):
                result = jobs.active_work()
                loop.call_soon_threadsafe(checked_for_work.set)
                return result

        async def stop_analysis():
            stopped.set()

        worker = LibraryAnalysisWorker(
            ObservedJobs, FixtureGrimmory, None, lock, stop_analysis=stop_analysis
        )
        task = asyncio.create_task(worker.run())
        try:
            await asyncio.wait_for(checked_for_work.wait(), timeout=5)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(stopped.wait(), timeout=.2)
            lock.release()
            lock_held = False
            await asyncio.wait_for(stopped.wait(), timeout=5)
        finally:
            if lock_held:
                lock.release()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(scenario())


def test_background_worker_recovers_and_finishes_after_restart(tmp_path):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    batch_id = jobs.start("all")
    jobs.begin_scan(batch_id)
    jobs.save_snapshot(batch_id, books()[:1])
    interrupted = jobs.claim_next(batch_id)
    assert interrupted is not None

    async def scenario():
        async def analyze(book_id, _client, *, library_item_id):
            await asyncio.to_thread(save_fixture, repository, book_id, library_item_id=library_item_id)
            return {}

        worker = LibraryAnalysisWorker(lambda: jobs, FixtureGrimmory, analyze, asyncio.Lock())
        task = asyncio.create_task(worker.run())
        try:
            async def wait_for_completion():
                while jobs.get(batch_id)["status"] != "completed":
                    await asyncio.sleep(.01)

            await asyncio.wait_for(wait_for_completion(), timeout=5)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        assert jobs.get(batch_id)["succeeded"] == 1
        assert repository.get_latest_analysis(1)["persisted"] is True

    asyncio.run(scenario())
