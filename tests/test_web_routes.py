"""HTTP routing checks for reloadable UI paths."""

import asyncio
import json

import pytest

from web import server


def get_response(path):
    async def request():
        messages = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
            "server": ("test", 80),
            "client": ("test", 1234),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await server.app(scope, receive, send)
        return messages

    messages = asyncio.run(request())
    status = next(message["status"] for message in messages if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return status, body


@pytest.mark.parametrize(
    "path",
    ["/", "/books", "/books/17", "/rankings", "/words", "/library-analysis", "/database"],
)
def test_ui_paths_serve_the_same_page(path):
    status, body = get_response(path)
    assert status == 200
    assert b'id="panel-analysis"' in body
    assert b'id="panel-comparison"' in body
    assert b'id="panel-words"' in body
    assert b'id="panel-library-analysis"' in body
    assert b'id="panel-database"' in body


@pytest.mark.parametrize("path", ["/books/not-a-number", "/not-a-page", "/api/unknown"])
def test_unknown_paths_remain_404(path):
    status, _body = get_response(path)
    assert status == 404


def test_api_docs_are_not_shadowed_by_ui_routes():
    status, body = get_response("/openapi.json")
    assert status == 200
    assert b'"/api/books"' in body


@pytest.mark.parametrize(
    ("public_url", "expected"),
    [
        ("https://grimmory.example/", "https://grimmory.example"),
        ("https://user:secret@grimmory.example", None),
        ("", None),
    ],
)
def test_book_listing_exposes_only_safe_public_url(monkeypatch, public_url, expected):
    class FakeGrimmory:
        def list_books(self):
            return [{"id": 17, "title": "Fixture"}]

    monkeypatch.setenv("GRIMMORY_PUBLIC_URL", public_url)
    monkeypatch.setenv("GRIMMORY_BASE_URL", "http://grimmory:6060")
    monkeypatch.setitem(server.app.dependency_overrides, server.get_grimmory_client, FakeGrimmory)

    status, body = get_response("/api/books")

    assert status == 200
    assert json.loads(body) == {
        "books": [{"id": 17, "title": "Fixture"}],
        "grimmory_public_url": expected,
        "grimmory_author_ids": {},
    }
    assert b"secret" not in body
    assert b"grimmory:6060" not in body
