"""Background rebuild controls for shared distinctive-word data."""

import asyncio
import json

import pytest
from fastapi import HTTPException

from web import server
from web.distinctive_rebuild import DistinctiveRebuildStore


class FakeJobs:
    def __init__(self, active=None):
        self.active = active

    def active_work(self):
        return self.active


class FakeRepository:
    def __init__(self, *, failure=None):
        self.failure = failure
        self.calls = 0

    def rebuild_distinctive_stats(self, progress):
        self.calls += 1
        progress(1, 2)
        progress(2, 2)
        if self.failure is not None:
            raise self.failure
        return {"books": 2, "baselines": 1, "lemmas": 10}


def configure(monkeypatch, *, jobs=None, repository=None):
    store = DistinctiveRebuildStore()
    monkeypatch.setattr(server, "distinctive_rebuild_store", store)
    monkeypatch.setattr(server, "maintenance_start_lock", asyncio.Lock())
    monkeypatch.setattr(server, "analysis_execution_lock", asyncio.Lock())
    monkeypatch.setattr(server, "distinctive_rebuild_task", None)
    monkeypatch.setattr(server, "get_library_job_repository", lambda: jobs or FakeJobs())
    monkeypatch.setattr(server, "get_analysis_repository", lambda: repository or FakeRepository())
    return store


def test_rebuild_runs_in_background_and_reports_progress(monkeypatch):
    repository = FakeRepository()
    store = configure(monkeypatch, repository=repository)

    async def scenario():
        result = await server.start_distinctive_rebuild("XMLHttpRequest")
        assert result["status"] == "running"
        task = server.distinctive_rebuild_task
        assert task is not None
        await task
        return json.loads((await server.get_distinctive_rebuild()).body)

    status = asyncio.run(scenario())

    assert repository.calls == 1
    assert status["status"] == "completed"
    assert status["processed"] == 2
    assert status["total"] == 2
    assert status["result"] == {"books": 2, "baselines": 1, "lemmas": 10}
    assert store.is_running() is False


def test_rebuild_failure_is_safe_and_does_not_leave_running_state(monkeypatch):
    configure(monkeypatch, repository=FakeRepository(failure=RuntimeError("private db detail")))

    async def scenario():
        await server.start_distinctive_rebuild("XMLHttpRequest")
        await server.distinctive_rebuild_task
        return json.loads((await server.get_distinctive_rebuild()).body)

    status = asyncio.run(scenario())

    assert status["status"] == "failed"
    assert status["error"] == "Distinctive word data could not be rebuilt."
    assert "private" not in status["error"]


def test_rebuild_requires_marker_and_idle_library(monkeypatch):
    configure(monkeypatch, jobs=FakeJobs(active={"id": "batch", "status": "running"}))

    with pytest.raises(HTTPException) as marker_error:
        asyncio.run(server.start_distinctive_rebuild(None))
    assert marker_error.value.status_code == 403

    with pytest.raises(HTTPException) as active_error:
        asyncio.run(server.start_distinctive_rebuild("XMLHttpRequest"))
    assert active_error.value.status_code == 409
    assert "Library analysis is running" in active_error.value.detail


def test_rebuild_blocks_new_library_batches_and_individual_analysis(monkeypatch):
    store = configure(monkeypatch)
    assert store.start() is True

    with pytest.raises(HTTPException) as library_error:
        asyncio.run(server.start_library_analysis(
            server.LibraryAnalysisRequest(mode="new"), "XMLHttpRequest"
        ))
    assert library_error.value.status_code == 409
    assert "Distinctive word data is being rebuilt" in library_error.value.detail

    with pytest.raises(HTTPException) as analysis_error:
        asyncio.run(server.analyze_grimmory_book(17, None))
    assert analysis_error.value.status_code == 409
    assert "Distinctive word data is being rebuilt" in analysis_error.value.detail


def test_rebuild_cannot_start_twice(monkeypatch):
    store = configure(monkeypatch)
    assert store.start() is True

    with pytest.raises(HTTPException) as error:
        asyncio.run(server.start_distinctive_rebuild("XMLHttpRequest"))
    assert error.value.status_code == 409
    assert "already being rebuilt" in error.value.detail


def test_rebuild_is_rejected_while_an_analysis_holds_the_execution_lock(monkeypatch):
    configure(monkeypatch)

    async def scenario():
        await server.analysis_execution_lock.acquire()
        try:
            await server.start_distinctive_rebuild("XMLHttpRequest")
        finally:
            server.analysis_execution_lock.release()

    with pytest.raises(HTTPException) as error:
        asyncio.run(scenario())
    assert error.value.status_code == 409
    assert "A book analysis is running" in error.value.detail
