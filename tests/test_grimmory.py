"""Mocked tests for the read-only Grimmory adapter and API vertical slice."""

import io
import asyncio
import zipfile
from uuid import uuid4

import pytest
from fastapi import HTTPException

from analyzer.book_parser import BookParser
from integrations.grimmory import (
    GrimmoryClient,
    GrimmoryError,
    get_public_grimmory_url,
    normalize_book,
)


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


FONT_OBFUSCATION_ALGORITHMS = {
    "adobe": "http://ns.adobe.com/pdf/enc#RC",
    "idpf": "http://www.idpf.org/2008/embedding",
}
CONTENT_ENCRYPTION_ALGORITHM = "http://www.w3.org/2001/04/xmlenc#aes256-cbc"


def _encryption_manifest(algorithm, target):
    return (
        "<?xml version='1.0'?>"
        "<encryption xmlns='urn:oasis:names:tc:opendocument:xmlns:container' "
        "xmlns:enc='http://www.w3.org/2001/04/xmlenc#'>"
        f"<enc:EncryptedData><enc:EncryptionMethod Algorithm='{algorithm}'/>"
        f"<enc:CipherData><enc:CipherReference URI='{target}'/></enc:CipherData>"
        "</enc:EncryptedData></encryption>"
    )


def make_epub(
    *,
    encrypted=False,
    font_obfuscation=None,
    obfuscated_target="fonts/00001.ttf",
    opf_font_href="../fonts/00001.ttf",
    font_media_type="font/ttf",
    raw_encryption_xml=None,
):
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
        manifest_items = [
            '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
        ]
        if font_obfuscation and opf_font_href:
            manifest_items.append(
                f'<item id="font" href="{opf_font_href}" media-type="{font_media_type}"/>'
            )
        archive.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
            'version="3.0" unique-identifier="bookid"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier '
            'id="bookid">fixture-1</dc:identifier><dc:title>Fixture title</dc:title>'
            '<dc:creator>Fixture author</dc:creator></metadata><manifest>'
            + "".join(manifest_items)
            + '</manifest><spine><itemref idref="chapter"/></spine></package>',
        )
        archive.writestr(
            "OEBPS/chapter.xhtml",
            "<html xmlns='http://www.w3.org/1999/xhtml'><body><p>"
            "A small fixture chapter with enough words to exercise the parser. "
            "This sentence makes the example content longer than eighty characters."
            "</p></body></html>",
        )
        if raw_encryption_xml is not None:
            archive.writestr("META-INF/encryption.xml", raw_encryption_xml)
        elif encrypted:
            archive.writestr(
                "META-INF/encryption.xml",
                _encryption_manifest(CONTENT_ENCRYPTION_ALGORITHM, "OEBPS/chapter.xhtml"),
            )
        elif font_obfuscation:
            if opf_font_href:
                archive.writestr(obfuscated_target, b"obfuscated font fixture")
            archive.writestr(
                "META-INF/encryption.xml",
                _encryption_manifest(
                    FONT_OBFUSCATION_ALGORITHMS[font_obfuscation], obfuscated_target
                ),
            )
    return result.getvalue()


def book_payload(book_id=17, extension="epub"):
    return {
        "id": book_id,
        "metadata": {
            "title": "The Test Book",
            "subtitle": "A fixture",
            "authors": ["Ada Example", {"id": 52, "name": "Bea Example"}],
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


def make_client(responses, *, max_download_bytes=2_000_000, max_cover_bytes=20 * 1024 * 1024):
    session = FakeSession(responses)
    client = GrimmoryClient(
        "http://grimmory.test",
        "reader",
        "secret",
        session=session,
        max_download_bytes=max_download_bytes,
        max_cover_bytes=max_cover_bytes,
    )
    return client, session


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        (None, None),
        ("", None),
        ("  https://grimmory.example/  ", "https://grimmory.example"),
        ("http://localhost:6060/grimmory///", "http://localhost:6060/grimmory"),
        ("https://[::1]:8443", "https://[::1]:8443"),
        ("grimmory.example", None),
        ("//grimmory.example", None),
        ("javascript:alert(1)", None),
        ("ftp://grimmory.example", None),
        ("https://user:password@grimmory.example", None),
        ("https://@grimmory.example", None),
        ("https://grimmory.example/?token=secret", None),
        ("https://grimmory.example/#fragment", None),
        ("https://grimmory.example:invalid", None),
        ("https://grimmory.example:65536", None),
        ("https://[broken", None),
        ("https://grimmory.example\\@evil.example", None),
        ("https://grimmory.example/embedded\nnewline", None),
        ("https://grimmory.example/bad path", None),
    ],
)
def test_public_grimmory_url_validation(monkeypatch, configured, expected):
    # Never substitute the internal URL when a public URL was not configured.
    monkeypatch.setenv("GRIMMORY_BASE_URL", "http://grimmory:6060")
    if configured is None:
        monkeypatch.delenv("GRIMMORY_PUBLIC_URL", raising=False)
    else:
        monkeypatch.setenv("GRIMMORY_PUBLIC_URL", configured)

    assert get_public_grimmory_url() == expected


def test_normalize_book_maps_metadata_and_epub_support():
    book = normalize_book(book_payload())
    assert book["id"] == 17
    assert book["title"] == "The Test Book"
    assert book["author"] == "Ada Example, Bea Example"
    assert book["author_records"] == [
        {"id": None, "name": "Ada Example"},
        {"id": "52", "name": "Bea Example"},
    ]
    assert book["series_number"] == 2
    assert book["primary_file"]["extension"] == "epub"
    assert book["supported"] is True

    unsupported = normalize_book(book_payload(extension="pdf"))
    assert unsupported["supported"] is False


def test_get_book_cover_uses_authenticated_media_endpoint_and_bounds_response():
    response = FakeResponse(
        content=b"fake-image-data",
        headers={"Content-Type": "image/jpeg", "Content-Length": "15"},
    )
    client, session = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        response,
    ])

    content, media_type = client.get_book_cover(23)

    assert content == b"fake-image-data"
    assert media_type == "image/jpeg"
    assert session.calls[1][0:2] == ("GET", "http://grimmory.test/api/v1/media/book/23/cover")
    assert session.calls[1][2]["stream"] is True
    assert response.closed is True


def test_get_book_cover_reports_missing_cover_and_rejects_non_images():
    missing_client, _ = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(status_code=404),
    ])
    with pytest.raises(GrimmoryError, match="No cover image") as exc_info:
        missing_client.get_book_cover(23)
    assert exc_info.value.status_code == 404

    invalid_client, _ = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(content=b"not an image", headers={"Content-Type": "text/html"}),
    ])
    with pytest.raises(GrimmoryError, match="invalid book cover image"):
        invalid_client.get_book_cover(23)


def test_get_book_cover_enforces_maximum_size():
    response = FakeResponse(
        content=b"12345",
        headers={"Content-Type": "image/jpeg", "Content-Length": "5"},
    )
    client, _ = make_client(
        [FakeResponse(payload={"accessToken": "access"}), response],
        max_cover_bytes=4,
    )

    with pytest.raises(GrimmoryError, match="exceeds the configured image size limit"):
        client.get_book_cover(23)
    assert response.closed is True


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


def test_author_link_targets_require_unique_exact_names_and_valid_ids():
    response = FakeResponse(payload=[
        {"id": 17, "name": "Ada Example"},
        {"id": "18", "name": "Bea Example"},
        {"id": 19, "name": "Duplicate"},
        {"id": 20, "name": "Duplicate"},
        {"id": 21, "name": "Duplicate"},
        {"id": None, "name": "Ambiguous invalid"},
        {"id": 22, "name": "Ambiguous invalid"},
        {"id": "../other", "name": "Bad ID"},
        {"id": True, "name": "Boolean ID"},
        {"id": 0, "name": "Zero ID"},
        {"id": 23, "name": "  "},
        {"id": 24, "name": None},
        "not an author",
    ])
    client, session = make_client([FakeResponse(payload={"accessToken": "access"}), response])

    assert client.list_author_link_targets() == {"Ada Example": "17", "Bea Example": "18"}
    assert session.calls[1][0:2] == ("GET", "http://grimmory.test/api/v1/authors")
    assert response.closed is True


@pytest.mark.parametrize("payload", [{"authors": []}, ValueError("bad JSON")])
def test_author_link_targets_reject_invalid_directory_responses(payload):
    response = FakeResponse(payload=payload)
    client, _ = make_client([FakeResponse(payload={"accessToken": "access"}), response])

    with pytest.raises(GrimmoryError, match="author list"):
        client.list_author_link_targets()
    assert response.closed is True


def test_book_listing_resolves_navigation_targets_without_changing_author_records(monkeypatch):
    from web import server

    monkeypatch.setenv("GRIMMORY_PUBLIC_URL", "https://grimmory.example")
    client, session = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(payload=[book_payload()]),
        FakeResponse(payload=[
            {"id": 17, "name": "Ada Example"},
            {"id": 999, "name": "Bea Example"},
            {"id": 88, "name": "Unrelated author"},
        ]),
    ])

    result = asyncio.run(server.list_grimmory_books(client=client))

    assert result["grimmory_author_ids"] == {"Ada Example": "17"}
    assert result["books"][0]["author_records"] == [
        {"id": None, "name": "Ada Example"},
        {"id": "52", "name": "Bea Example"},
    ]
    assert [call[1].rsplit("/", 1)[-1] for call in session.calls] == ["login", "books", "authors"]


@pytest.mark.parametrize("public_url", ["", "https://grimmory.example"])
def test_book_listing_survives_author_directory_errors(monkeypatch, public_url):
    from web import server

    class FakeGrimmory:
        author_requests = 0

        def list_books(self):
            return [normalize_book(book_payload())]

        def list_author_link_targets(self):
            self.author_requests += 1
            raise GrimmoryError("directory unavailable")

    monkeypatch.setenv("GRIMMORY_PUBLIC_URL", public_url)
    fake = FakeGrimmory()
    result = asyncio.run(server.list_grimmory_books(client=fake))

    assert result["books"][0]["id"] == 17
    assert result["grimmory_author_ids"] == {}
    assert fake.author_requests == bool(public_url)


def test_list_books_rejects_malformed_entries_instead_of_dropping_them():
    client, _ = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(payload=[book_payload(), {"title": "missing id"}]),
    ])

    with pytest.raises(GrimmoryError, match="required ID"):
        client.list_books()


def test_list_books_rejects_incomplete_paginated_responses():
    client, _ = make_client([
        FakeResponse(payload={"accessToken": "access"}),
        FakeResponse(payload={"content": [book_payload()], "totalPages": 2, "last": False}),
    ])
    with pytest.raises(GrimmoryError, match="incomplete paginated book list"):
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


def test_parser_accepts_unencrypted_epub_and_rejects_encrypted():
    parser = BookParser()
    parsed = parser.parse_unencrypted_epub_bytes(make_epub(), book_id="17")
    assert parsed["id"] == "17"
    assert parsed["title"] == "Fixture title"
    assert parsed["author"] == "Fixture author"
    assert "fixture chapter" in parsed["clean_text"]

    with pytest.raises(ValueError, match="Encrypted EPUBs are not supported"):
        parser.parse_unencrypted_epub_bytes(make_epub(encrypted=True), book_id="17")


@pytest.mark.parametrize("font_obfuscation", ["adobe", "idpf"])
def test_parser_accepts_epub_with_font_obfuscation_only(font_obfuscation):
    parser = BookParser()

    parsed = parser.parse_unencrypted_epub_bytes(
        make_epub(font_obfuscation=font_obfuscation), book_id="163"
    )

    assert parsed["id"] == "163"
    assert "fixture chapter" in parsed["clean_text"]


def test_parser_accepts_extensionless_font_declared_in_opf():
    parser = BookParser()

    parsed = parser.parse_unencrypted_epub_bytes(
        make_epub(
            font_obfuscation="adobe",
            obfuscated_target="fonts/embedded-font",
            opf_font_href="../fonts/embedded-font",
        ),
        book_id="163",
    )

    assert parsed["id"] == "163"
    assert "fixture chapter" in parsed["clean_text"]


def test_parser_rejects_font_obfuscation_algorithm_on_non_font_resource():
    parser = BookParser()

    with pytest.raises(ValueError, match="Encrypted EPUBs are not supported"):
        parser.parse_unencrypted_epub_bytes(
            make_epub(
                font_obfuscation="adobe",
                obfuscated_target="OEBPS/chapter.xhtml",
                opf_font_href=None,
            ),
            book_id="163",
        )


def test_parser_rejects_empty_encryption_manifest():
    parser = BookParser()

    with pytest.raises(ValueError, match="Encrypted EPUBs are not supported"):
        parser.parse_unencrypted_epub_bytes(
            make_epub(
                raw_encryption_xml=(
                    "<encryption "
                    "xmlns='urn:oasis:names:tc:opendocument:xmlns:container'/>"
                )
            ),
            book_id="163",
        )


def test_parser_rejects_malformed_encryption_manifest():
    parser = BookParser()

    with pytest.raises(ValueError, match="Encrypted EPUBs are not supported"):
        parser.parse_unencrypted_epub_bytes(
            make_epub(raw_encryption_xml="<encryption"), book_id="163"
        )


def test_parser_rejects_non_epub_bytes():
    parser = BookParser()
    with pytest.raises(ValueError, match="valid EPUB"):
        parser.parse_unencrypted_epub_bytes(b"not a zip")


def test_downloaded_epub_is_parsed_without_a_temporary_file(tmp_path, monkeypatch):
    import tempfile

    def reject_temporary_directory(*_args, **_kwargs):
        raise AssertionError("Downloaded EPUB must not be written to disk")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", reject_temporary_directory)
    parser = BookParser()
    parsed = parser.parse_unencrypted_epub_bytes(make_epub(), book_id="17")
    assert parsed["id"] == "17"
    assert "fixture chapter" in parsed["clean_text"]
    assert list(tmp_path.iterdir()) == []


def test_epub_analysis_persists_real_results(tmp_path, monkeypatch):
    from tests.test_storage import make_repository
    from web import analysis_execution

    repository, _sessions = make_repository(tmp_path)
    monkeypatch.setattr(analysis_execution, "get_analysis_repository", lambda: repository)

    class FakeGrimmory:
        def get_book(self, book_id):
            return normalize_book(book_payload(book_id))

        def download_book(self, _book_id):
            return make_epub()

    result = asyncio.run(analysis_execution.perform_grimmory_book_analysis(17, FakeGrimmory()))
    saved = repository.get_latest_analysis(17)

    assert result["persisted"] is True
    assert result["analysis"]["statistics"]["total_words"] > 0
    assert result["analysis"]["lemmatizer"] == {
        "language": "en",
        "name": "nltk-oewn",
        "version": "2025+",
    }
    assert saved["analysis_run_id"] == result["analysis_run_id"]
    assert saved["analysis"] == result["analysis"]
    matches = repository.search_words("fixture", language="en")
    assert any(item["lemma"] == "fixture" for item in matches)


def test_analysis_route_returns_metadata_and_persisted_results(monkeypatch):
    from web import analysis_execution, server

    class FakeGrimmory:
        def get_book(self, book_id):
            book = normalize_book(book_payload(book_id))
            book["language"] = "sv"
            return book

        def download_book(self, book_id):
            return make_epub()

    fake = FakeGrimmory()
    persisted = {}
    request_id = uuid4()
    progress_during_save = {}

    class FakeRepository:
        def check_connection(self):
            pass

        def persist_analysis(self, **kwargs):
            kwargs["progress_callback"](1, 1)
            progress_during_save.update(
                server.analysis_progress_store.get(str(request_id))
            )
            persisted.update(kwargs)
            return "00000000-0000-0000-0000-000000000017"

    monkeypatch.setattr(analysis_execution, "get_analysis_repository", lambda: FakeRepository())
    monkeypatch.setattr(server, "_perform_grimmory_book_analysis", analysis_execution.perform_grimmory_book_analysis)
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
            "lexical_index": [{
                "lemma": "fixture", "pos": "UNKNOWN", "count": 2,
                "document_frequency": 1,
                "forms": [{"form": "fixture", "count": 2}],
            }],
            "vocabulary_diversity": {
                "metric": "lemma_mattr", "version": 1, "available": False,
                "reason": "book_shorter_than_window", "window": 500, "tokens": 22,
            },
            "word_rarity": {
                "metric": "wordfreq_rare_share", "version": 1, "available": True,
                "reference": "wordfreq", "reference_version": "3.1.1",
                "wordlist": "large", "threshold": 4.0, "language": "sv",
                "tokens": 2, "known_tokens": 1, "unknown_tokens": 1,
                "rare_tokens": 1, "rare_share": 50.0, "unknown_share": 50.0,
                "mean_zipf": 5.0,
            },
        }

    monkeypatch.setattr(analysis_execution, "calculate_basic_statistics", fake_statistics)
    monkeypatch.setattr(analysis_execution, "calculate_word_frequencies", fake_frequencies)
    result = asyncio.run(
        server.analyze_grimmory_book(
            17,
            client=fake,
            analysis_request_id=request_id,
        )
    )

    assert result["book"]["title"] == "The Test Book"
    assert result["analysis"]["statistics"]["author"] == "Ada Example, Bea Example"
    assert result["analysis"]["frequencies"][0]["word"] == "fixture"
    assert result["analysis"]["lemma_frequencies"][0]["lemma"] == "fixture"
    assert result["analysis"]["lemmatizer"]["name"] == "simplemma"
    assert result["analysis"]["statistics"]["vocabulary_diversity"] == {
        "metric": "lemma_mattr", "version": 1, "available": False,
        "reason": "book_shorter_than_window", "window": 500, "tokens": 22,
    }
    assert result["analysis"]["statistics"]["word_rarity"]["rare_share"] == 50.0
    assert analysis_languages == {"statistics": "sv", "frequency": "sv"}
    assert frequency_options["limit"] == 100
    assert result["persisted"] is True
    assert result["analysis_run_id"] == "00000000-0000-0000-0000-000000000017"
    assert len(result["source_sha256"]) == 64
    assert persisted["lexical_index"][0]["lemma"] == "fixture"
    assert persisted["analysis_payload"]["statistics"]["vocabulary_diversity"]["tokens"] == 22
    assert persisted["source_sha256"] == result["source_sha256"]
    assert progress_during_save == {"stage": "saving", "percentage": 99}
    assert asyncio.run(server.get_analysis_progress(request_id)) == {
        "stage": "complete",
        "percentage": 100,
    }


def test_book_listing_and_detail_routes_delegate_to_grimmory(monkeypatch):
    from web import server

    monkeypatch.delenv("GRIMMORY_PUBLIC_URL", raising=False)

    class FakeGrimmory:
        def list_books(self):
            return [normalize_book(book_payload())]

        def get_book(self, book_id):
            return normalize_book(book_payload(book_id))

        def get_book_cover(self, book_id):
            assert book_id == 23
            return b"fixture-cover", "image/jpeg"

    fake = FakeGrimmory()
    listing = asyncio.run(server.list_grimmory_books(client=fake))
    detail = asyncio.run(server.get_grimmory_book(23, client=fake))
    cover = asyncio.run(server.get_grimmory_book_cover(23, client=fake))

    assert listing["books"][0]["id"] == 17
    assert detail["book"]["id"] == 23
    assert cover.body == b"fixture-cover"
    assert cover.media_type == "image/jpeg"
    assert cover.headers["x-content-type-options"] == "nosniff"


def test_analysis_route_rejects_non_epub_without_downloading(monkeypatch):
    from web import analysis_execution, server

    monkeypatch.setattr(server, "_perform_grimmory_book_analysis", analysis_execution.perform_grimmory_book_analysis)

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


def test_latest_analysis_route_returns_saved_run(monkeypatch):
    from web import server

    class FakeRepository:
        def get_latest_analysis(self, book_id):
            assert book_id == 17
            return {"analysis_run_id": "saved-run", "persisted": True}

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(server.get_latest_saved_analysis(17))

    assert result == {"analysis_run_id": "saved-run", "persisted": True}


def test_dictionary_coverage_route_returns_saved_coverage(monkeypatch):
    from web import server

    class FakeRepository:
        def get_dictionary_coverage(self, book_id):
            assert book_id == 17
            return {"available": True, "lemmas": ["alpha", "beta"]}

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(server.get_book_dictionary_coverage(17))

    assert result == {"available": True, "lemmas": ["alpha", "beta"]}


def test_dictionary_coverage_route_maps_storage_errors(monkeypatch):
    from web import server

    class BrokenRepository:
        def get_dictionary_coverage(self, book_id):
            raise RuntimeError("storage unavailable")

    monkeypatch.setattr(server, "get_analysis_repository", lambda: BrokenRepository())
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(server.get_book_dictionary_coverage(17))

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Dictionary coverage is unavailable."


def test_book_comparison_route_returns_saved_summaries(monkeypatch):
    from web import server

    class FakeRepository:
        def list_comparison_books(self):
            return [{"book_id": "17", "title": "Fixture", "statistics": {"total_words": 22}}]

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    assert asyncio.run(server.list_comparison_books()) == {
        "books": [{"book_id": "17", "title": "Fixture", "statistics": {"total_words": 22}}]
    }


def test_book_comparison_route_hides_storage_errors(monkeypatch):
    from web import server

    def broken_repository():
        raise RuntimeError("sensitive database details")

    monkeypatch.setattr(server, "get_analysis_repository", broken_repository)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(server.list_comparison_books())
    assert exc_info.value.status_code == 503
    assert "sensitive" not in exc_info.value.detail


def test_distinctive_lemmas_route_returns_repository_comparison(monkeypatch):
    from web import server

    class FakeRepository:
        def get_distinctive_lemma_stats(self, book_id):
            assert book_id == 17
            return {"available": True, "peer_books": 3, "lemmas": {"example": {"distinctive": True}}}

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(server.get_distinctive_lemmas(17))

    assert result["available"] is True
    assert result["lemmas"]["example"]["distinctive"] is True
