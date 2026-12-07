"""Exercise the worker protocol and cache behavior across real processes."""

import asyncio
import os
import subprocess
import sys
import time

import pytest
from fastapi import HTTPException

from integrations.grimmory import GrimmoryError
from storage.repository import AnalysisRepository
from tests.test_library_analysis import FixtureGrimmory, books, save_fixture
from tests.test_storage import make_repository
from storage.library_jobs import LibraryJobRepository
from web import server
from web.analysis_process import AnalysisProcess
from web.library_analysis import LibraryAnalysisWorker


# A real child process exercises IPC without a network or a shared database.
_FIXTURE_WORKER = r'''
import asyncio
import os
import sys
from fastapi import HTTPException
from integrations.grimmory import GrimmoryError
from web.analysis_subprocess import serve

async def analyze(book_id, client, progress, *, library_item_id):
    if book_id == 2:
        raise GrimmoryError("Could not reach the Grimmory API.", 502)
    if book_id == 3:
        raise HTTPException(status_code=422, detail="Only EPUB books can be analyzed.")
    if book_id == 4:
        os._exit(17)
    if book_id == 5:
        await asyncio.sleep(60)
    if book_id == 7:
        print("[]", flush=True)
        await asyncio.sleep(.1)
    if progress is not None:
        progress(1, 2)
        progress(2, 2)
    return {"pid": os.getpid(), "book_id": book_id, "item_id": library_item_id}

serve(sys.stdin, sys.stdout, analyze=analyze, client_factory=object)
'''


def fixture_process():
    return AnalysisProcess([sys.executable, "-u", "-c", _FIXTURE_WORKER])


def test_normal_web_import_does_not_load_analysis_dependencies():
    code = (
        "import sys; import web.server; "
        "assert all(name not in sys.modules for name in "
        "('nltk', 'analyzer.book_parser', 'analyzer.frequency', 'web.analysis_execution'))"
    )
    subprocess.run([sys.executable, "-B", "-c", code], check=True, timeout=30)


def test_child_is_reused_and_reports_progress_and_safe_errors():
    async def scenario():
        process = fixture_process()
        progress = []
        try:
            first = await process.analyze(1, lambda done, total: progress.append((done, total)))
            second = await process.analyze(1, library_item_id=17)
            assert first["pid"] == second["pid"] != os.getpid()
            assert second["item_id"] == 17
            assert progress == [(1, 2), (2, 2)]
            with pytest.raises(GrimmoryError, match="Could not reach"):
                await process.analyze(2)
            with pytest.raises(HTTPException) as error:
                await process.analyze(3)
            assert error.value.status_code == 422
            assert (await process.analyze(1))["pid"] == first["pid"]
        finally:
            await process.stop()
        with pytest.raises(ProcessLookupError):
            os.kill(first["pid"], 0)

    asyncio.run(scenario())


def test_child_crash_is_reported_and_next_analysis_can_restart():
    async def scenario():
        process = fixture_process()
        try:
            first = await process.analyze(1)
            with pytest.raises(HTTPException) as error:
                await process.analyze(4)
            assert error.value.status_code == 503
            second = await process.analyze(1)
            assert second["pid"] != first["pid"]
        finally:
            await process.stop()

    asyncio.run(scenario())


def test_progress_callback_failure_cannot_mix_results_between_books():
    async def scenario():
        process = fixture_process()

        def fail_progress(_completed, _total):
            raise RuntimeError("Progress notification failed")

        try:
            with pytest.raises(RuntimeError, match="Progress notification failed"):
                await process.analyze(1, fail_progress)
            result = await process.analyze(6)
            assert result["book_id"] == 6
        finally:
            await process.stop()

    asyncio.run(scenario())


def test_invalid_worker_message_cannot_mix_results_between_books():
    async def scenario():
        process = fixture_process()
        try:
            with pytest.raises(HTTPException) as error:
                await process.analyze(7)
            assert error.value.status_code == 503
            assert (await process.analyze(6))["book_id"] == 6
        finally:
            await process.stop()

    asyncio.run(scenario())


def test_cancelling_a_running_request_stops_the_child():
    async def scenario():
        process = fixture_process()
        first = await process.analyze(1)
        task = asyncio.create_task(process.analyze(5))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(ProcessLookupError):
            os.kill(first["pid"], 0)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform != "linux", reason="Linux parent-death signal")
def test_child_exits_when_web_parent_dies():
    child_script = (
        "import sys, time; from web.analysis_subprocess import _exit_with_parent; "
        "_exit_with_parent(int(sys.argv[1])); print('ready', flush=True); time.sleep(60)"
    )
    parent_script = (
        "import os, subprocess, sys; "
        f"child=subprocess.Popen([sys.executable, '-c', {child_script!r}, str(os.getpid())], "
        "stdout=subprocess.PIPE, text=True); "
        "assert child.stdout.readline().strip() == 'ready'; print(child.pid, flush=True)"
    )
    parent = subprocess.run(
        [sys.executable, "-c", parent_script], capture_output=True, text=True, check=True, timeout=15
    )
    child_pid = int(parent.stdout.strip())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{child_pid}/stat") as stat:
                # An orphaned zombie has exited and is waiting for its init reaper.
                if stat.read().split(") ", 1)[1].startswith("Z "):
                    return
        except (FileNotFoundError, ProcessLookupError):
            return
        time.sleep(.02)
    pytest.fail("Analysis child survived its web parent")


@pytest.mark.parametrize("lost_response", [False, True])
def test_parent_invalidates_cached_results_even_if_commit_response_is_lost(
    tmp_path, monkeypatch, lost_response
):
    repository, sessions = make_repository(tmp_path)
    child_repository = AnalysisRepository(sessions)
    save_fixture(repository, 1)
    assert repository.get_library_zipf("en")["total_tokens"] == 1

    class CommittingChild:
        async def analyze(self, book_id, _progress, *, library_item_id):
            save_fixture(child_repository, book_id)
            if lost_response:
                raise HTTPException(status_code=503, detail="Worker response was lost.")
            return {"persisted": True}

        async def stop(self):
            pass

    monkeypatch.setattr(server, "analysis_process", CommittingChild())
    monkeypatch.setattr(server, "get_analysis_repository", lambda: repository)
    if lost_response:
        with pytest.raises(HTTPException):
            asyncio.run(server._perform_grimmory_book_analysis(2, None))
    else:
        assert asyncio.run(server._perform_grimmory_book_analysis(2, None))["persisted"]
    assert repository.get_library_zipf("en")["total_tokens"] == 2


def test_batch_reuses_child_and_stops_it_when_idle(tmp_path):
    repository, sessions = make_repository(tmp_path)
    jobs = LibraryJobRepository(sessions)
    process = fixture_process()
    child_pids = []

    class TwoBooks(FixtureGrimmory):
        def list_books(self):
            return [books()[0], books()[0] | {"id": 6}]

    async def analyze(book_id, _client, *, library_item_id):
        result = await process.analyze(book_id, library_item_id=library_item_id)
        child_pids.append(result["pid"])
        await asyncio.to_thread(save_fixture, repository, book_id, library_item_id=library_item_id)

    async def scenario():
        stopped = asyncio.Event()

        async def stop_analysis():
            await process.stop()
            if child_pids:
                stopped.set()

        worker = LibraryAnalysisWorker(
            lambda: jobs, TwoBooks, analyze, asyncio.Lock(), stop_analysis=stop_analysis
        )
        batch_id = jobs.start("all")
        task = asyncio.create_task(worker.run())
        try:
            async def wait_until_idle():
                while jobs.get(batch_id)["status"] != "completed" or not stopped.is_set():
                    await asyncio.sleep(.01)

            await asyncio.wait_for(wait_until_idle(), timeout=10)
            assert jobs.get(batch_id)["succeeded"] == 2
            assert len(child_pids) == 2 and child_pids[0] == child_pids[1]
            with pytest.raises(ProcessLookupError):
                os.kill(child_pids[0], 0)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())
