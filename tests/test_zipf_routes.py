"""Route checks for saved-analysis Zipf distributions."""

import asyncio

import pytest
from fastapi import HTTPException

from web import server


def test_book_zipf_route_returns_saved_series(monkeypatch):
    class FakeRepository:
        def get_book_zipf(self, book_id):
            assert book_id == 17
            return {
                "book_id": "17",
                "title": "Fixture",
                "language": "en",
                "bins_per_decade": 10,
                "book": {"total_tokens": 10, "unique_lemmas": 3, "series": []},
            }

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(server.get_book_zipf(17))

    assert result["book_id"] == "17"
    assert result["book"]["total_tokens"] == 10


def test_book_zipf_route_returns_404_without_saved_analysis(monkeypatch):
    class FakeRepository:
        def get_book_zipf(self, _book_id):
            return None

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(server.get_book_zipf(17))

    assert exc_info.value.status_code == 404
    assert "No saved analysis" in exc_info.value.detail


def test_library_zipf_route_lists_languages_or_returns_one_series(monkeypatch):
    class FakeRepository:
        def list_zipf_languages(self):
            return [{"language": "en", "books": 2, "total_tokens": 200}]

        def get_library_zipf(self, language):
            assert language == "en"
            return {
                "language": "en",
                "books": 2,
                "bins_per_decade": 10,
                "total_tokens": 200,
                "unique_lemmas": 3,
                "series": [],
            }

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())

    assert asyncio.run(server.get_library_zipf(None)) == {
        "languages": [{"language": "en", "books": 2, "total_tokens": 200}]
    }
    assert asyncio.run(server.get_library_zipf("English"))["language"] == "en"


@pytest.mark.parametrize("route", ["book", "library"])
def test_zipf_routes_hide_storage_errors(monkeypatch, route):
    class BrokenRepository:
        def get_book_zipf(self, _book_id):
            raise RuntimeError("sensitive database details")

        def list_zipf_languages(self):
            raise RuntimeError("sensitive database details")

        def get_library_zipf(self, _language):
            raise RuntimeError("sensitive database details")

    monkeypatch.setattr(server, "get_analysis_repository", lambda: BrokenRepository())
    with pytest.raises(HTTPException) as exc_info:
        if route == "book":
            asyncio.run(server.get_book_zipf(17))
        else:
            asyncio.run(server.get_library_zipf(None))

    assert exc_info.value.status_code == 503
    assert "sensitive" not in exc_info.value.detail
