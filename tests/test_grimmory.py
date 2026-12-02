"""Mocked tests for the read-only Grimmory adapter and API vertical slice."""

import io
import asyncio
import zipfile

import pytest
from fastapi import HTTPException

from analyzer.book_parser import BookParser
from integrations.grimmory import GrimmoryClient, GrimmoryError, normalize_book


class FakeResponse:
    def __init__(self, status_code=200, payload=None, *, content=b"", headers=None):
        self.status_code = status_code
        self.payload = payload
        self.content = content
        self.headers = headers or {}
        self.closed = False

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.content), chunk_size):
            yield self.content[offset : offset + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self.responses:
            raise AssertionError(f"Unexpected request: {method} {url}")
        return self.responses.pop(0)


def make_epub(*, encrypted=False):
    """Produce a small valid EPUB fixture without checking in book content."""
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
            'version="3.0" unique-identifier="bookid"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier '
            'id="bookid">fixture-1</dc:identifier><dc:title>Fixture title</dc:title>'
            '<dc:creator>Fixture author</dc:creator></metadata><manifest>'
            '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="chapter"/></spine></package>',
        )
        archive.writestr(
            "OEBPS/chapter.xhtml",
            "<html xmlns='http://www.w3.org/1999/xhtml'><body><p>"
            "A small fixture chapter with enough words to exercise the parser. "
            "This sentence makes the example content longer than eighty characters."
            "</p></body></html>",
        )
        if encrypted:
            archive.writestr(
                "META-INF/encryption.xml",
                "<encryption xmlns='urn:oasis:names:tc:opendocument:xmlns:container'/>",
            )
    return result.getvalue()


def book_payload(book_id=17, extension="epub"):
    return {
        "id": book_id,
        "metadata": {
            "title": "The Test Book",
            "subtitle": "A fixture",
            "authors": ["Ada Example", {"name": "Bea Example"}],
            "seriesName": "Test Series",
            "seriesNumber": 2,
            "publisher": "Example Press",
            "publishedDate": "2024",
            "language": "en",
            "description": "A test description.",
            "isbn13": "9780000000000",
        },
        "primaryFile": {"id": 88, "fileName": f"test-book.{extension}"},
        "libraryName": "Main",
    }


def make_client(responses, *, max_download_bytes=2_000_000):
    session = FakeSession(responses)
    client = GrimmoryClient(
        "http://grimmory.test",
        "reader",
        "secret",
        session=session,
        max_download_bytes=max_download_bytes,
    )
    return client, session


def test_normalize_book_maps_metadata_and_epub_support():
    book = normalize_book(book_payload())
    assert book["id"] == 17
    assert book["title"] == "The Test Book"
    assert book["author"] == "Ada Example, Bea Example"
    assert book["series_number"] == 2
    assert book["primary_file"]["extension"] == "epub"
    assert book["supported"] is True

    unsupported = normalize_book(book_payload(extension="pdf"))
    assert unsupported["supported"] is False


def test_normalize_book_maps_reading_status_and_epub_progress_without_locator():
    payload = book_payload()
    payload.update({
        "readStatus": "IN_PROGRESS",
        "epubProgress": {
            "percentage": 42.5,
            "href": "private-chapter.xhtml",
            "cfi": "private-reader-location",
        },
    })

    book = normalize_book(payload)

    assert book["read_status"] == "In progress"
    assert book["reading_progress"] == {
        "format": "EPUB",
        "percentage": 42.5,
        "page": None,
    }
    assert "private-reader-location" not in repr(book)
    assert "private-chapter.xhtml" not in repr(book)


def test_normalize_book_maps_pdf_page_and_humanizes_unknown_status():
    payload = book_payload(extension="pdf")
    payload.update({
        "readStatus": "CUSTOM_STATE",
        "pdfProgress": {"percentage": 12, "page": 7},
    })

    book = normalize_book(payload)

    assert book["read_status"] == "Custom state"
    assert book["reading_progress"] == {"format": "PDF", "percentage": 12, "page": 7}


def test_normalize_book_ignores_invalid_progress_values():
    payload = book_payload()
    payload.update({
        "readStatus": " ",
        "epubProgress": {"percentage": 101, "href": "ignored"},
        "pdfProgress": {"percentage": float("nan"), "page": True},
    })

    book = normalize_book(payload)

    assert book["read_status"] is None
    assert book["reading_progress"] is None


def test_list_books_logs_in_then_requests_full_metadata():
    client, session = make_client([
        FakeResponse(payload={"accessToken": "access", "refreshToken": "refresh"}),
        FakeResponse(payload=[book_payload()]),
    ])

    books = client.list_books()

    assert books[0]["title"] == "The Test Book"
    assert session.calls[0][0:2] == ("POST", "http://grimmory.test/api/v1/auth/login")
    assert session.calls[0][2]["json"] == {"username": "reader", "password": "secret"}
    assert session.calls[1][2]["params"] == {"withDescription": "true", "stripForListView": "false"}
    assert session.calls[1][2]["headers"]["Authorization"] == "Bearer access"


def test_list_books_rejects_malformed_entries_instead_of_dropping_them():
    client, _ = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(payload=[book_payload(), {"title": "missing id"}]),
    ])

    with pytest.raises(GrimmoryError, match="required ID"):
        client.list_books()


def test_expired_access_token_refreshes_and_retries_once():
    client, session = make_client([
        FakeResponse(payload={"accessToken": "old", "refreshToken": "refresh-old"}),
        FakeResponse(status_code=401),
        FakeResponse(payload={"accessToken": "new", "refreshToken": "refresh-new"}),
        FakeResponse(payload=[book_payload()]),
    ])

    assert len(client.list_books()) == 1
    assert [call[1].rsplit("/", 1)[-1] for call in session.calls] == [
        "login", "books", "refresh", "books"
    ]
    assert session.calls[-1][2]["headers"]["Authorization"] == "Bearer new"


def test_download_enforces_size_limit_and_closes_response():
    client, _ = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(content=b"12345", headers={"Content-Length": "5"}),
    ], max_download_bytes=4)

    with pytest.raises(GrimmoryError, match="size limit") as exc_info:
        client.download_book(17)
    assert exc_info.value.status_code == 413


def test_parser_accepts_unencrypted_epub_and_rejects_encrypted(tmp_path):
    parser = BookParser(str(tmp_path / "cache"))
    parsed = parser.parse_unencrypted_epub_bytes(make_epub(), book_id="17")
    assert parsed["id"] == "17"
    assert parsed["title"] == "Fixture title"
    assert parsed["author"] == "Fixture author"
    assert "fixture chapter" in parsed["clean_text"]

    with pytest.raises(ValueError, match="Encrypted EPUBs are not supported"):
        parser.parse_unencrypted_epub_bytes(make_epub(encrypted=True), book_id="17")


def test_parser_rejects_non_epub_bytes(tmp_path):
    parser = BookParser(str(tmp_path / "cache"))
    with pytest.raises(ValueError, match="valid EPUB"):
        parser.parse_unencrypted_epub_bytes(b"not a zip")


def test_analysis_route_returns_metadata_and_transient_results(monkeypatch, tmp_path):
    from web import server

    class FakeGrimmory:
        def get_book(self, book_id):
            book = normalize_book(book_payload(book_id))
            book["language"] = "sv"
            return book

        def download_book(self, book_id):
            return make_epub()

    fake = FakeGrimmory()
    frequency_options = {}
    analysis_languages = {"statistics": None, "frequency": None}

    def fake_statistics(book):
        analysis_languages["statistics"] = book.get("language")
        return {
            "title": book["title"], "author": book["author"], "total_words": 22,
            "unique_words": 18, "total_chapters": 1,
        }

    def fake_frequencies(book, **kwargs):
        analysis_languages["frequency"] = book.get("language")
        frequency_options.update(kwargs)
        return {
            "frequencies": [
                {"rank": 1, "word": "fixture", "lemma": "fixture", "count": 2}
            ],
            "lemma_frequencies": [
                {"rank": 1, "word": "fixture", "lemma": "fixture", "count": 2}
            ],
            "lemmatizer": {"language": "sv", "name": "simplemma", "version": "2.0.0"},
        }

    monkeypatch.setattr(server, "calculate_basic_statistics", fake_statistics)
    monkeypatch.setattr(server, "calculate_word_frequencies", fake_frequencies)
    monkeypatch.setattr(server.engine.parser, "cache_dir", tmp_path)
    result = asyncio.run(server.analyze_grimmory_book(17, client=fake))

    assert result["book"]["title"] == "The Test Book"
    assert result["analysis"]["statistics"]["author"] == "Ada Example, Bea Example"
    assert result["analysis"]["frequencies"][0]["word"] == "fixture"
    assert result["analysis"]["lemma_frequencies"][0]["lemma"] == "fixture"
    assert result["analysis"]["lemmatizer"]["name"] == "simplemma"
    assert analysis_languages == {"statistics": "sv", "frequency": "sv"}
    assert frequency_options["limit"] == 100
    assert result["persisted"] is False
    assert len(result["source_sha256"]) == 64


def test_book_listing_and_detail_routes_delegate_to_grimmory():
    from web import server

    class FakeGrimmory:
        def list_books(self):
            return [normalize_book(book_payload())]

        def get_book(self, book_id):
            return normalize_book(book_payload(book_id))

    fake = FakeGrimmory()
    listing = asyncio.run(server.list_grimmory_books(client=fake))
    detail = asyncio.run(server.get_grimmory_book(23, client=fake))

    assert listing["books"][0]["id"] == 17
    assert detail["book"]["id"] == 23


def test_analysis_route_rejects_non_epub_without_downloading():
    from web import server

    class UnsupportedBook:
        downloaded = False

        def get_book(self, book_id):
            book = normalize_book(book_payload(book_id, extension="pdf"))
            return book

        def download_book(self, book_id):
            self.downloaded = True
            raise AssertionError("unsupported file should not be downloaded")

    fake = UnsupportedBook()
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(server.analyze_grimmory_book(17, client=fake))

    assert exc_info.value.status_code == 422
    assert "Only EPUB" in exc_info.value.detail
    assert fake.downloaded is False
