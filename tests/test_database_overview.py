"""Read-only database statistics and bounded table previews."""

import json

import pytest
from sqlalchemy import select

from storage.database_overview import DatabaseOverviewRepository, MAX_VALUE_CHARS, UnknownCompanionTable
from storage.models import AnalysisRun, Word
from tests.test_storage import make_repository, persist_comparison_book
from tests.test_web_routes import get_response
from web import server


def test_overview_and_samples_are_scoped_bounded_and_deterministic(tmp_path):
    repository, sessions = make_repository(tmp_path)
    for book_id in (4, 3, 2, 1):
        persist_comparison_book(repository, book_id, {"word": 2}, total_words=100)
    with sessions.begin() as session:
        run = session.scalar(select(AnalysisRun).order_by(AnalysisRun.id))
        run.metadata_snapshot = {"text": "X" * (MAX_VALUE_CHARS + 100)}
        session.add(AnalysisRun(
            id="z-incomplete", grimmory_book_id="999", title="Incomplete", author_display="",
            metadata_snapshot={}, language_code="en", source_sha256="a" * 64,
            analyzer_version="1", lemmatizer_name="fixture", total_words=10000, total_chapters=0,
        ))

    overview = DatabaseOverviewRepository(sessions)
    data = overview.overview()
    assert data["summary"]["analyzed_books"] == 4
    assert data["summary"]["total_words"] == 400
    assert data["summary"]["lemmas"] == 5
    assert data["summary"]["word_forms"] == 5
    assert data["languages"] == [
        {"language": "en", "analyzed_books": 4, "lemmas": 5, "word_forms": 5, "total_words": 400}
    ]
    assert data["summary"]["last_analysis"] is not None
    assert data["summary"]["data_bytes"] is None  # SQLite has no MariaDB allocation statistics.
    assert "analysis_run" in {table["name"] for table in data["tables"]}
    sample = overview.sample("analysis_run")
    assert sample["order"] == ["id"]
    assert len(sample["rows"]) == 3
    id_position = sample["columns"].index("id")
    metadata_position = sample["columns"].index("metadata_snapshot")
    ids = [row[id_position]["value"] for row in sample["rows"]]
    assert ids == sorted(ids)
    assert sample["rows"][0][metadata_position]["truncated"] is True
    assert len(sample["rows"][0][metadata_position]["value"]) == MAX_VALUE_CHARS
    with pytest.raises(UnknownCompanionTable):
        overview.sample("analysis_run; DROP TABLE analysis_run")


def test_language_breakdown_counts_shared_vocabulary_once_and_tracks_reanalysis(tmp_path):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"shared": 2}, language="en", total_words=10)
    persist_comparison_book(repository, 2, {"shared": 5}, language="en", total_words=20)
    repository.persist_analysis(
        book={"id": 3, "title": "Finnish", "language": "fi"}, source_sha256="a" * 64,
        analysis_payload={"statistics": {"total_words": 30}},
        lexical_index=[
            {"lemma": "shared", "pos": "NOUN", "count": 3,
             "forms": [{"form": "shared", "count": 1}, {"form": "shared-fi", "count": 2}]},
            {"lemma": "filler-3", "pos": "NOUN", "count": 27,
             "forms": [{"form": "filler-3", "count": 27}]},
        ],
    )
    persist_comparison_book(repository, 4, {"shared": 40}, language="sv", total_words=40)
    with sessions.begin() as session:
        # A stored word can exist without a form or saved book. It still belongs
        # to its own language and must not disappear from the word-index counts.
        session.add(Word(language_code="de", lemma="orphan", lemma_hash="f" * 64, pos="UNKNOWN"))

    overview = DatabaseOverviewRepository(sessions)
    data = overview.overview()
    assert data["languages"] == [
        {"language": "de", "analyzed_books": 0, "lemmas": 1, "word_forms": 0, "total_words": 0},
        {"language": "en", "analyzed_books": 2, "lemmas": 3, "word_forms": 3, "total_words": 30},
        {"language": "fi", "analyzed_books": 1, "lemmas": 2, "word_forms": 3, "total_words": 30},
        {"language": "sv", "analyzed_books": 1, "lemmas": 1, "word_forms": 1, "total_words": 40},
    ]
    assert {key: data["summary"][key] for key in ("analyzed_books", "lemmas", "word_forms", "total_words")} == {
        "analyzed_books": 4, "lemmas": 7, "word_forms": 7, "total_words": 100,
    }

    # Moving one book to another analysis language must move its totals, while
    # preserving English words shared with the other saved book.
    persist_comparison_book(repository, 1, {"shared": 2}, language="fi", total_words=10)
    by_language = {entry["language"]: entry for entry in overview.overview()["languages"]}
    assert by_language["en"] == {
        "language": "en", "analyzed_books": 1, "lemmas": 2, "word_forms": 2, "total_words": 20,
    }
    assert by_language["fi"] == {
        "language": "fi", "analyzed_books": 2, "lemmas": 3, "word_forms": 4, "total_words": 40,
    }


def test_empty_database_has_zero_totals_and_no_language_groups(tmp_path):
    _repository, sessions = make_repository(tmp_path)
    data = DatabaseOverviewRepository(sessions).overview()
    assert data["languages"] == []
    assert [data["summary"][key] for key in ("analyzed_books", "lemmas", "word_forms", "total_words")] == [0, 0, 0, 0]


def test_database_routes_return_samples_and_hide_storage_errors(tmp_path, monkeypatch):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    monkeypatch.setattr(server, "get_database_overview_repository", lambda: DatabaseOverviewRepository(sessions))
    status, body = get_response("/api/database/overview")
    assert status == 200
    assert json.loads(body)["summary"]["analyzed_books"] == 1
    status, body = get_response("/api/database/tables/word/sample")
    assert status == 200
    assert json.loads(body)["table"] == "word"
    status, _body = get_response("/api/database/tables/not_a_table/sample")
    assert status == 404

    def broken_repository():
        raise RuntimeError("sensitive-database-secret")

    monkeypatch.setattr(server, "get_database_overview_repository", broken_repository)
    status, body = get_response("/api/database/overview")
    assert status == 503
    assert b"sensitive-database-secret" not in body
