"""HTTP routing checks for reloadable UI paths."""

import asyncio
import json
from urllib.parse import urlencode

import pytest

from web import server


def get_response(path, *, method="GET", query_string=b"", headers=(), body=b""):
    async def request():
        messages = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query_string,
            "headers": list(headers),
            "server": ("test", 80),
            "client": ("test", 1234),
        }

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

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


def test_footer_shows_application_version():
    status, body = get_response("/")
    assert status == 200
    assert f"v{server.app.version}".encode() in body
    assert b"{{ version }}" not in body


def test_footer_shows_build_time_and_api_link_last(monkeypatch):
    monkeypatch.setattr(server, "app_build_timestamp", "2026-12-07 10:30 UTC")
    status, body = get_response("/")
    assert status == 200
    assert b"built 2026-12-07 10:30 UTC" in body
    assert body.index(b"built 2026-12-07 10:30 UTC") < body.index(b"API documentation")
    assert b"{{ build_timestamp }}" not in body


@pytest.mark.parametrize("path", ["/books/not-a-number", "/not-a-page", "/api/unknown"])
def test_unknown_paths_remain_404(path):
    status, _body = get_response(path)
    assert status == 404


def test_api_docs_are_not_shadowed_by_ui_routes():
    status, body = get_response("/openapi.json")
    assert status == 200
    assert b'"/api/books"' in body


def test_legacy_gutenberg_routes_are_not_in_api_docs():
    status, body = get_response("/openapi.json")
    paths = json.loads(body)["paths"]
    legacy_paths = {
        "/api/catalog", "/api/load-book", "/api/stats", "/api/frequency",
        "/api/wordcloud", "/api/ngrams", "/api/pos-patterns", "/api/pos-query",
        "/api/repeated-verses", "/api/repeated-phrases", "/api/ontology",
        "/api/word-info", "/api/collocation", "/api/concordance",
        "/api/pause-marks", "/api/similarity", "/api/sentiment",
        "/api/compare", "/api/search", "/api/export",
    }
    assert status == 200
    assert legacy_paths.isdisjoint(paths)


def test_legacy_upload_and_local_file_export_are_not_exposed(tmp_path):
    target = tmp_path / "private.txt"
    target.write_text("private test content", encoding="utf-8")
    upload = (
        f'--test-boundary\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{target}"\r\nContent-Type: text/plain\r\n\r\n'
        'replacement\r\n--test-boundary--\r\n'
    ).encode()
    status, _body = get_response(
        "/api/load-book", method="POST", body=upload,
        headers=[(b"content-type", b"multipart/form-data; boundary=test-boundary")],
    )
    assert status == 404
    assert target.read_text(encoding="utf-8") == "private test content"

    query = urlencode({"book_id": str(target)}).encode()
    status, body = get_response("/api/export", query_string=query)
    assert status == 404
    assert b"private test content" not in body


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
