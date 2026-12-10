"""Tests for the companion-owned analysis persistence layer."""

import sqlite3
import tomllib
from datetime import datetime
from importlib.metadata import PackageNotFoundError
from pathlib import Path

from sqlalchemy import MetaData, UniqueConstraint, create_engine, event, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError
import pytest

from analyzer.frequency import calculate_word_frequencies
from storage.database import (
    AnalysisDatabaseConfigurationError,
    get_analysis_repository,
)
from storage.models import (
    AnalysisResult,
    AnalysisRun,
    AnalysisRunAuthor,
    Author,
    Base,
    BookWord,
    BookWordForm,
    DistinctiveBaseline,
    DistinctiveBaselineWord,
    Word,
    WordForm,
)
from storage.distinctive import (
    BaselineContribution,
    apply_distinctive_contribution,
    distinctiveness_stats,
    rebuild_distinctive_baselines,
)
from storage.repository import AnalysisRepository


def make_repository(tmp_path, *, connection_factory=None):
    connect_args = {"factory": connection_factory} if connection_factory else {}
    engine = create_engine(f"sqlite:///{tmp_path / 'analysis-test.db'}", connect_args=connect_args)

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    return AnalysisRepository(sessions), sessions


def test_storage_test_database_enforces_foreign_keys(tmp_path):
    _repository, sessions = make_repository(tmp_path)

    with sessions() as session:
        assert session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1


def sample_analysis():
    text = "Talossa talosta taloon talo ja"
    book_data = {
        "clean_text": text,
        "language": "fi",
        "chapters": [{"text": text}],
    }
    frequency = calculate_word_frequencies(
        book_data,
        filter_stopwords=True,
        min_length=2,
        limit=1,
    )
    payload = {
        "statistics": {"total_words": 5, "total_chapters": 1},
        "frequencies": frequency["frequencies"],
        "lemma_frequencies": frequency["lemma_frequencies"],
        "lemmatizer": frequency["lemmatizer"],
    }
    book = {
        "id": 17,
        "title": "Fixture Book",
        "author": "Ada Example",
        "authors": ["Ada Example"],
        "author_records": [{"id": "author-7", "name": "Ada Example"}],
        "language": "fi",
        "series": "Fixture Series",
        "primary_file": {"name": "fixture.epub", "extension": "epub"},
    }
    return book, payload, frequency["lexical_index"]


def persist_comparison_book(
    repository,
    book_id,
    counts,
    *,
    language="en",
    lemmatizer_name="wordnet",
    lemmatizer_version="3.0",
    total_words=1000,
):
    counts = dict(counts)
    remainder = total_words - sum(counts.values())
    if remainder < 0:
        raise ValueError("Fixture counts exceed total words")
    if remainder:
        counts[f"filler-{book_id}"] = remainder
    lexical_index = [
        {
            "lemma": lemma,
            "pos": "NOUN",
            "count": count,
            "document_frequency": 1,
            "forms": [{"form": lemma, "count": count}],
        }
        for lemma, count in counts.items()
    ]
    payload = {
        "statistics": {"total_words": total_words},
        "lemma_frequencies": [
            {
                "lemma": lemma,
                "word": lemma,
                "count": count,
                "forms": [{"word": lemma, "count": count}],
            }
            for lemma, count in counts.items()
            if not lemma.startswith("filler-")
        ],
        "lemmatizer": {"name": lemmatizer_name, "version": lemmatizer_version},
    }
    book = {
        "id": book_id,
        "title": f"Fixture {book_id}",
        "author": "Fixture Author",
        "language": language,
    }
    return repository.persist_analysis(
        book=book,
        source_sha256=f"{int(book_id):064x}",
        analysis_payload=payload,
        lexical_index=lexical_index,
    )


def save_zipf_book(repository, book_id, counts, *, language="en", total_words=None):
    """Persist a run with exact lemma counts and optional POS splits."""
    entries = []
    for key, count in counts.items():
        lemma, pos = key if isinstance(key, tuple) else (key, "NOUN")
        entries.append({
            "lemma": lemma,
            "pos": pos,
            "count": count,
            "document_frequency": 1,
            "forms": [{"form": lemma, "count": count}],
        })
    if total_words is None:
        total_words = sum(item["count"] for item in entries)
    if sum(item["count"] for item in entries) != total_words:
        raise ValueError("Fixture counts must match total words")
    return repository.persist_analysis(
        book={
            "id": book_id,
            "title": f"Fixture {book_id}",
            "author": "Fixture Author",
            "language": language,
        },
        source_sha256=f"{int(book_id):064x}",
        analysis_payload={
            "statistics": {"total_words": total_words},
            "lemmatizer": {"name": "wordnet", "version": "3.0"},
        },
        lexical_index=entries,
    )


def test_persists_full_word_index_forms_results_and_author_link(tmp_path):
    repository, sessions = make_repository(tmp_path)
    book, payload, lexical_index = sample_analysis()
    progress_updates = []
    run_id = repository.persist_analysis(
        book=book,
        source_sha256="a" * 64,
        analysis_payload=payload,
        lexical_index=lexical_index,
        progress_callback=lambda completed, total: progress_updates.append((completed, total)),
    )

    assert progress_updates[0][0] == 0
    assert progress_updates[-1][0] == progress_updates[-1][1]
    assert all(
        completed <= next_completed
        for (completed, _total), (next_completed, _next_total)
        in zip(progress_updates, progress_updates[1:])
    )
    assert len({total for _completed, total in progress_updates}) == 1

    with sessions() as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        assert run.grimmory_book_id == "17"
        assert run.source_sha256 == "a" * 64
        assert run.language_code == "fi"
        assert run.lemmatizer_name == "simplemma"
        assert run.lemmatizer_version == "2.0.0"
        assert "clean_text" not in run.metadata_snapshot
        assert session.get(AnalysisResult, (run_id, "analysis")).payload == payload
        assert session.scalar(
            select(func.count()).select_from(AnalysisRunAuthor).where(
                AnalysisRunAuthor.analysis_run_id == run_id
            )
        ) == 1

        book_words = session.scalars(
            select(BookWord).where(BookWord.analysis_run_id == run_id)
        ).all()
        assert sum(item.occurrences for item in book_words) == 5

        talo_word = session.scalar(select(Word).where(Word.lemma == "talo"))
        assert talo_word is not None
        assert talo_word.language_code == "fi"
        assert talo_word.pos == "UNKNOWN"
        talo_count = session.scalar(
            select(BookWord.occurrences).where(
                BookWord.analysis_run_id == run_id,
                BookWord.word_id == talo_word.id,
            )
        )
        assert talo_count == 4

        forms = session.execute(
            select(WordForm.normalized_form, BookWordForm.occurrences)
            .join(BookWordForm, BookWordForm.word_form_id == WordForm.id)
            .where(
                BookWordForm.analysis_run_id == run_id,
                WordForm.word_id == talo_word.id,
            )
        ).all()
        assert dict(forms) == {
            "talossa": 1,
            "talosta": 1,
            "taloon": 1,
            "talo": 1,
        }

        stopword_word = session.scalar(select(Word).where(Word.lemma == "ja"))
        assert stopword_word is not None
        assert session.scalar(
            select(BookWord.occurrences).where(
                BookWord.analysis_run_id == run_id,
                BookWord.word_id == stopword_word.id,
            )
        ) == 1

        author = session.scalar(select(Author).where(Author.grimmory_author_id == "author-7"))
        assert author is not None
        assert author.display_name == "Ada Example"

    latest = repository.get_latest_analysis(17)
    assert latest is not None
    assert latest["analysis_run_id"] == run_id
    assert latest["persisted"] is True
    assert latest["analysis"] == payload


def test_reanalysis_replaces_old_result_and_reuses_canonical_words(tmp_path):
    repository, sessions = make_repository(tmp_path)
    book, payload, lexical_index = sample_analysis()
    first_run = repository.persist_analysis(
        book=book,
        source_sha256="a" * 64,
        analysis_payload=payload,
        lexical_index=lexical_index,
    )
    second_run = repository.persist_analysis(
        book=book,
        source_sha256="b" * 64,
        analysis_payload=payload,
        lexical_index=lexical_index,
    )

    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 1
        assert session.scalar(
            select(func.count()).select_from(Word).where(Word.lemma == "talo")
        ) == 1
        assert session.scalar(select(func.count()).select_from(BookWord)) == len(lexical_index)
        assert session.get(AnalysisRun, first_run) is None
        assert session.get(AnalysisResult, (first_run, "analysis")) is None
        assert session.get(AnalysisRun, second_run) is not None


def test_reanalysis_removes_only_unreferenced_word_index_and_authors(tmp_path):
    repository, sessions = make_repository(tmp_path)
    book, payload, lexical_index = sample_analysis()
    original = repository.persist_analysis(
        book=book, source_sha256="a" * 64, analysis_payload=payload, lexical_index=lexical_index,
    )
    other_book = {**book, "id": 18}
    repository.persist_analysis(
        book=other_book, source_sha256="b" * 64, analysis_payload=payload, lexical_index=lexical_index,
    )
    replacement = {
        "id": 17, "title": "Replacement", "language": "fi",
        "author_records": [{"id": "author-8", "name": "New Author"}],
    }
    new_word_index = [{"lemma": "uusisana", "pos": "UNKNOWN", "count": 1,
                    "forms": [{"form": "uusisana", "count": 1}]}]
    repository.persist_analysis(
        book=replacement, source_sha256="c" * 64,
        analysis_payload={"statistics": {"total_words": 1}}, lexical_index=new_word_index,
    )
    with sessions() as session:
        assert session.get(AnalysisRun, original) is None
        assert session.scalar(select(Word.id).where(Word.lemma == "talo")) is not None
        assert session.scalar(select(Author.id).where(Author.grimmory_author_id == "author-7")) is not None

    # Once the other book is replaced, its old vocabulary and author are unused.
    repository.persist_analysis(
        book={**replacement, "id": 18}, source_sha256="d" * 64,
        analysis_payload={"statistics": {"total_words": 1}}, lexical_index=new_word_index,
    )
    with sessions() as session:
        assert session.scalar(select(Word.id).where(Word.lemma == "talo")) is None
        assert session.scalar(select(WordForm.id).where(WordForm.normalized_form == "talossa")) is None
        assert session.scalar(select(Author.id).where(Author.grimmory_author_id == "author-7")) is None
        assert session.scalar(select(Word.id).where(Word.lemma == "uusisana")) is not None


def test_failed_reanalysis_restores_previous_result_and_word_index(tmp_path):
    repository, sessions = make_repository(tmp_path)
    book, payload, lexical_index = sample_analysis()
    previous = repository.persist_analysis(
        book=book, source_sha256="a" * 64, analysis_payload=payload, lexical_index=lexical_index,
    )
    with pytest.raises(ValueError, match="no longer running"):
        repository.persist_analysis(
            book=book, source_sha256="b" * 64, analysis_payload=payload,
            lexical_index=lexical_index, library_item_id=999,
        )
    assert repository.get_latest_analysis(17)["analysis_run_id"] == previous
    with sessions() as session:
        assert session.get(AnalysisResult, (previous, "analysis")).payload == payload
        assert session.scalar(select(func.count()).select_from(BookWord)) == len(lexical_index)
        assert session.scalar(select(DistinctiveBaseline)).book_count == 1
        stat = session.scalar(select(DistinctiveBaselineWord))
        assert stat.containing_books == 1
        assert stat.rate_sum == pytest.approx(8000.0)


def test_database_rejects_two_runs_for_the_same_book(tmp_path):
    repository, sessions = make_repository(tmp_path)
    saved = persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    with pytest.raises(IntegrityError):
        with sessions.begin() as session:
            old = session.get(AnalysisRun, saved)
            session.add(AnalysisRun(
                id="duplicate", grimmory_book_id=old.grimmory_book_id, title=old.title,
                author_display=old.author_display, metadata_snapshot=old.metadata_snapshot,
                language_code=old.language_code, source_sha256=old.source_sha256,
                analyzer_version=old.analyzer_version, lemmatizer_name=old.lemmatizer_name,
                total_words=old.total_words, total_chapters=old.total_chapters,
            ))
            session.flush()


def test_comparison_lists_latest_run_per_book_with_compact_statistics(tmp_path):
    repository, sessions = make_repository(tmp_path)
    assert repository.list_comparison_books() == []

    persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    latest = persist_comparison_book(repository, 1, {"word": 3}, total_words=150)
    other = persist_comparison_book(repository, 2, {"word": 4}, language="fi", total_words=200)
    with sessions.begin() as session:
        latest_run = session.get(AnalysisRun, latest)
        latest_run.created_at = datetime(2021, 1, 1)
        latest_run.total_chapters = 3
        result = session.get(AnalysisResult, (latest, "analysis"))
        result.payload = {
            "statistics": {
                "total_words": 150,
                "unique_words": 45,
                "total_sentences": 23,
                "median_sentence_length": 12.5,
                "estimated_reading_minutes": 1,
            },
            "frequencies": [{"word": "private", "count": 100}],
        }
        session.get(AnalysisRun, other).created_at = datetime(2022, 1, 1)

    books = repository.list_comparison_books()
    assert [book["book_id"] for book in books] == ["1", "2"]
    assert books[0] == {
        "book_id": "1",
        "title": "Fixture 1",
        "author": "Fixture Author",
        "language": "en",
        "created_at": "2021-01-01T00:00:00Z",
        "statistics": {
            "total_words": 150,
            "total_chapters": 3,
            "unique_words": 45,
            "total_sentences": 23,
            "median_sentence_length": 12.5,
            "estimated_reading_minutes": 1,
            "vocabulary_diversity": None,
            "word_rarity": None,
        },
    }
    assert books[1]["language"] == "fi"
    assert books[1]["statistics"]["total_words"] == 200


def test_comparison_does_not_transfer_full_payload_or_metadata(tmp_path):
    transferred = []
    tracking = {"enabled": False}

    def record(rows):
        if tracking["enabled"]:
            transferred.extend(value for row in rows for value in row if isinstance(value, str))

    class TrackingCursor(sqlite3.Cursor):
        def fetchone(self):
            row = super().fetchone()
            if row is not None:
                record([row])
            return row

        def fetchmany(self, size=None):
            rows = super().fetchmany() if size is None else super().fetchmany(size)
            record(rows)
            return rows

        def fetchall(self):
            rows = super().fetchall()
            record(rows)
            return rows

    class TrackingConnection(sqlite3.Connection):
        def cursor(self, *args, **kwargs):
            kwargs.setdefault("factory", TrackingCursor)
            return super().cursor(*args, **kwargs)

    repository, sessions = make_repository(tmp_path, connection_factory=TrackingConnection)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    with sessions.begin() as session:
        session.get(AnalysisRun, run_id).metadata_snapshot = {
            "marker": "unused-metadata-" + "m" * 16384,
        }
        session.get(AnalysisResult, (run_id, "analysis")).payload = {
            "statistics": {"unique_words": 4, "marker": "selected-statistics"},
            "frequencies": [{"word": "unused-frequencies-" + "f" * 16384}],
        }

    tracking["enabled"] = True
    books = repository.list_comparison_books()
    tracking["enabled"] = False

    assert books[0]["statistics"]["unique_words"] == 4
    assert any("selected-statistics" in value for value in transferred)
    assert all("unused-metadata-" not in value for value in transferred)
    assert all("unused-frequencies-" not in value for value in transferred)


@pytest.mark.parametrize("payload", [
    None,
    {},
    {"statistics": None},
    {"statistics": []},
    {"statistics": "legacy value"},
    ["legacy payload"],
])
def test_comparison_handles_missing_or_invalid_saved_statistics(tmp_path, payload):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    with sessions.begin() as session:
        session.get(AnalysisResult, (run_id, "analysis")).payload = payload

    statistics = repository.list_comparison_books()[0]["statistics"]
    assert statistics == {
        "total_words": 100,
        "total_chapters": 0,
        "unique_words": None,
        "total_sentences": None,
        "median_sentence_length": None,
        "estimated_reading_minutes": None,
        "vocabulary_diversity": None,
        "word_rarity": None,
    }


def test_comparison_passes_saved_vocabulary_diversity_through(tmp_path):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=500)
    with sessions.begin() as session:
        result = session.get(AnalysisResult, (run_id, "analysis"))
        result.payload = {
            "statistics": {
                "unique_words": 4,
                "vocabulary_diversity": {
                    "metric": "lemma_mattr",
                    "version": 1,
                    "available": True,
                    "mattr": 47.83,
                    "window": 500,
                    "tokens": 61807,
                    "windows": 61308,
                    "private": "not exposed",
                },
            },
        }

    statistics = repository.list_comparison_books()[0]["statistics"]
    assert statistics["vocabulary_diversity"] == {
        "metric": "lemma_mattr",
        "version": 1,
        "available": True,
        "mattr": 47.83,
        "window": 500,
        "tokens": 61807,
        "windows": 61308,
        "reason": None,
    }


def test_comparison_preserves_unavailable_vocabulary_diversity(tmp_path):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=312)
    with sessions.begin() as session:
        result = session.get(AnalysisResult, (run_id, "analysis"))
        result.payload = {
            "statistics": {
                "vocabulary_diversity": {
                    "metric": "lemma_mattr",
                    "version": 1,
                    "available": False,
                    "reason": "book_shorter_than_window",
                    "window": 500,
                    "tokens": 312,
                },
            },
        }

    diversity = repository.list_comparison_books()[0]["statistics"]["vocabulary_diversity"]
    assert diversity == {
        "metric": "lemma_mattr",
        "version": 1,
        "available": False,
        "mattr": None,
        "window": 500,
        "tokens": 312,
        "windows": None,
        "reason": "book_shorter_than_window",
    }


def test_comparison_passes_saved_word_rarity_through(tmp_path):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=500)
    with sessions.begin() as session:
        result = session.get(AnalysisResult, (run_id, "analysis"))
        result.payload = {
            "statistics": {
                "word_rarity": {
                    "metric": "wordfreq_rare_share",
                    "version": 1,
                    "reference": "wordfreq",
                    "reference_version": "3.1.1",
                    "wordlist": "large",
                    "threshold": 4.0,
                    "language": "en",
                    "available": True,
                    "tokens": 300,
                    "known_tokens": 280,
                    "unknown_tokens": 20,
                    "rare_tokens": 60,
                    "rare_share": 20.0,
                    "unknown_share": 6.67,
                    "mean_zipf": 4.82,
                    "private": "not exposed",
                },
            },
        }

    rarity = repository.list_comparison_books()[0]["statistics"]["word_rarity"]
    assert rarity == {
        "metric": "wordfreq_rare_share",
        "version": 1,
        "reference": "wordfreq",
        "reference_version": "3.1.1",
        "wordlist": "large",
        "threshold": 4.0,
        "available": True,
        "rare_share": 20.0,
        "unknown_share": 6.67,
        "mean_zipf": 4.82,
        "tokens": 300,
        "known_tokens": 280,
        "unknown_tokens": 20,
        "reason": None,
    }


def test_comparison_preserves_unavailable_word_rarity(tmp_path):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    with sessions.begin() as session:
        result = session.get(AnalysisResult, (run_id, "analysis"))
        result.payload = {
            "statistics": {
                "word_rarity": {
                    "metric": "wordfreq_rare_share",
                    "version": 1,
                    "reference": "wordfreq",
                    "reference_version": "3.1.1",
                    "wordlist": "large",
                    "threshold": 4.0,
                    "language": "de",
                    "available": False,
                    "reason": "unsupported_language",
                    "tokens": 100,
                },
            },
        }

    rarity = repository.list_comparison_books()[0]["statistics"]["word_rarity"]
    assert rarity == {
        "metric": "wordfreq_rare_share",
        "version": 1,
        "reference": "wordfreq",
        "reference_version": "3.1.1",
        "wordlist": "large",
        "threshold": 4.0,
        "available": False,
        "rare_share": None,
        "unknown_share": None,
        "mean_zipf": None,
        "tokens": 100,
        "known_tokens": None,
        "unknown_tokens": None,
        "reason": "unsupported_language",
    }


def test_comparison_preserves_zero_statistics(tmp_path):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"word": 2}, total_words=100)
    with sessions.begin() as session:
        session.get(AnalysisResult, (run_id, "analysis")).payload = {
            "statistics": {
                "unique_words": 0,
                "total_sentences": 0,
                "median_sentence_length": 0.0,
                "estimated_reading_minutes": 0,
            },
        }

    statistics = repository.list_comparison_books()[0]["statistics"]
    assert statistics["unique_words"] == 0
    assert statistics["total_sentences"] == 0
    assert statistics["median_sentence_length"] == 0.0
    assert statistics["estimated_reading_minutes"] == 0


def test_comparison_uses_replacement_even_with_the_same_timestamp(tmp_path, monkeypatch):
    ids = iter(["z-old", "a-new"])
    monkeypatch.setattr("storage.repository.uuid4", lambda: next(ids))
    repository, sessions = make_repository(tmp_path)
    first = persist_comparison_book(repository, 1, {"word": 1}, total_words=10)
    with sessions.begin() as session:
        session.get(AnalysisRun, first).created_at = datetime(2022, 1, 1)
    second = persist_comparison_book(repository, 1, {"word": 1}, total_words=20)
    with sessions.begin() as session:
        assert session.get(AnalysisRun, first) is None
        session.get(AnalysisRun, second).created_at = datetime(2022, 1, 1)
    assert repository.list_comparison_books()[0]["statistics"]["total_words"] == 20


def test_distinctiveness_stats_require_three_peer_books():
    # Two peers at 10 per 10,000 words would otherwise produce a huge lift.
    too_few = distinctiveness_stats(
        count=10,
        total_words=100,
        peer_rate_sum=1020.0,
        peer_book_count=3,
        peer_containing_books=2,
    )
    assert too_few["distinctive"] is False
    assert too_few["lift"] == 91.0

    enough = distinctiveness_stats(
        count=10,
        total_words=100,
        peer_rate_sum=1030.0,
        peer_book_count=4,
        peer_containing_books=3,
    )
    assert enough["distinctive"] is True
    assert enough["lift"] == 91.0


def test_distinctive_lemma_stats_use_latest_compatible_peer_books(tmp_path):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 50, "common": 100, "rare": 4})

    old_book_two = persist_comparison_book(repository, 2, {"lemon": 900})
    with sessions.begin() as session:
        session.get(AnalysisRun, old_book_two).created_at = datetime(2020, 1, 1)
    persist_comparison_book(
        repository, 2, {"lemon": 900}, lemmatizer_version="new-incompatible"
    )

    old_book_three = persist_comparison_book(repository, 3, {"lemon": 900})
    with sessions.begin() as session:
        session.get(AnalysisRun, old_book_three).created_at = datetime(2020, 1, 1)
    persist_comparison_book(repository, 3, {"lemon": 5, "common": 100})
    persist_comparison_book(repository, 4, {"common": 100})
    persist_comparison_book(repository, 6, {"lemon": 5, "common": 100})
    persist_comparison_book(
        repository, 5, {"lemon": 900}, lemmatizer_version="different"
    )

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["available"] is True
    assert comparison["peer_books"] == 3
    assert comparison["lemmas"]["lemon"]["distinctive"] is True
    assert comparison["lemmas"]["lemon"]["peer_books_containing"] == 2
    assert comparison["lemmas"]["lemon"]["peer_rate_per_10000"] == 33.33
    assert comparison["lemmas"]["common"]["distinctive"] is False
    assert comparison["lemmas"]["rare"]["distinctive"] is False
    assert any(
        item["lemma"] == "filler-1"
        for item in comparison["distinctive_lemmas"]
    )


def test_distinctive_lemma_stats_require_three_compatible_peer_books(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 50})
    persist_comparison_book(repository, 2, {"lemon": 5})
    persist_comparison_book(repository, 3, {"lemon": 5})

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["available"] is False
    assert comparison["peer_books"] == 2
    assert comparison["required_peer_books"] == 3


def test_distinctive_comparison_skips_unseen_ineligible_lemmas(tmp_path):
    repository, sessions = make_repository(tmp_path)
    counts = {f"unused-{number:04}": 1 for number in range(405)}
    counts.update({"visible-rare": 4, "visible-eligible": 5, "hidden-eligible": 6})
    run_id = persist_comparison_book(repository, 1, counts)
    with sessions.begin() as session:
        result = session.get(AnalysisResult, (run_id, "analysis"))
        result.payload = {
            **result.payload,
            "lemma_frequencies": [
                {"lemma": "visible-rare"},
                {"lemma": "visible-eligible"},
            ],
        }
    persist_comparison_book(repository, 2, {"visible-rare": 8})
    persist_comparison_book(repository, 3, {"other": 10})
    persist_comparison_book(repository, 4, {"visible-rare": 2})

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["available"] is True
    assert comparison["lemmas"]["visible-rare"] == {
        "distinctive": False,
        "peer_books_containing": 2,
        "peer_rate_per_10000": 33.33,
        "book_rate_per_10000": 40.0,
        "lift": 1.19,
    }
    assert comparison["lemmas"]["visible-eligible"]["distinctive"] is True
    assert "hidden-eligible" in {
        item["lemma"] for item in comparison["distinctive_lemmas"]
    }


def test_distinctive_comparison_uses_filtered_forms_and_equal_weighted_peers(tmp_path):
    repository, _sessions = make_repository(tmp_path)

    def save_book(book_id, entries, total_words, visible=()):
        lexical_index = []
        for lemma, pos, forms in entries:
            lexical_index.append({
                "lemma": lemma,
                "pos": pos,
                "count": sum(forms.values()),
                "forms": [{"form": form, "count": count} for form, count in forms.items()],
            })
        remainder = total_words - sum(item["count"] for item in lexical_index)
        if remainder:
            filler = f"filler-{book_id}"
            lexical_index.append({
                "lemma": filler,
                "pos": "NOUN",
                "count": remainder,
                "forms": [{"form": filler, "count": remainder}],
            })
        repository.persist_analysis(
            book={"id": book_id, "title": "Fixture", "language": "en"},
            source_sha256=f"{book_id:064x}",
            analysis_payload={
                "statistics": {"total_words": total_words},
                "lemmatizer": {"name": "wordnet", "version": "3.0"},
                "lemma_frequencies": [{"lemma": lemma} for lemma in visible],
            },
            lexical_index=lexical_index,
        )

    save_book(1, [
        ("café", "NOUN", {"café": 3, "cafés": 3, "the": 2, "a": 2}),
        ("café", "VERB", {"café": 1}),
        ("cafe", "NOUN", {"cafe": 4}),
        ("storm", "NOUN", {"storm": 6}),
    ], 100, visible=("café", "cafe"))
    save_book(2, [("café", "NOUN", {"café": 20, "the": 5, "a": 5})], 1000)
    save_book(3, [("café", "VERB", {"cafés": 10})], 2000)
    save_book(4, [("other", "NOUN", {"other": 10})], 1000)

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["peer_books"] == 3
    assert comparison["lemmas"]["café"] == {
        "distinctive": True,
        "peer_books_containing": 2,
        "peer_rate_per_10000": 83.33,
        "book_rate_per_10000": 700.0,
        "lift": 8.31,
    }
    assert comparison["lemmas"]["cafe"]["distinctive"] is False
    cafe = next(item for item in comparison["distinctive_lemmas"] if item["lemma"] == "café")
    assert cafe["count"] == 7
    assert cafe["forms"] == [{"word": "café", "count": 4}, {"word": "cafés", "count": 3}]
    assert "storm" in {item["lemma"] for item in comparison["distinctive_lemmas"]}


def test_distinctive_rows_include_full_book_zipf_rank(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    persist_comparison_book(
        repository, 1, {"the": 60, "lemon": 30, "common": 10}, total_words=100
    )
    for book_id in (2, 3, 4):
        persist_comparison_book(repository, book_id, {"lemon": 5})

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["available"] is True
    lemon = next(
        item for item in comparison["distinctive_lemmas"] if item["lemma"] == "lemon"
    )
    assert lemon["zipf_rank"] == 2
    assert lemon["frequency_per_million"] == 300000.0


def test_distinctive_comparison_matches_null_lemmatizer_versions(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 50}, lemmatizer_version=None)
    persist_comparison_book(repository, 2, {"lemon": 5}, lemmatizer_version=None)
    persist_comparison_book(repository, 3, {"lemon": 5}, lemmatizer_version=None)
    persist_comparison_book(repository, 4, {"other": 5}, lemmatizer_version=None)
    persist_comparison_book(repository, 5, {"lemon": 100}, lemmatizer_version="3.0")

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["available"] is True
    assert comparison["peer_books"] == 3
    assert comparison["lemmas"]["lemon"]["peer_rate_per_10000"] == 33.33


def test_distinctive_baseline_keeps_null_and_empty_versions_separate(tmp_path):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 5}, lemmatizer_version=None)
    persist_comparison_book(repository, 2, {"lemon": 5}, lemmatizer_version=None)
    persist_comparison_book(repository, 3, {"lemon": 5}, lemmatizer_version=None)
    persist_comparison_book(repository, 4, {"lemon": 5}, lemmatizer_version="")

    with sessions() as session:
        versions = {
            baseline.lemmatizer_version: baseline.book_count
            for baseline in session.scalars(select(DistinctiveBaseline))
        }
    assert versions == {None: 3, "": 1}
    comparison = repository.get_distinctive_lemma_stats(1)
    assert comparison["available"] is False
    assert comparison["peer_books"] == 2


def test_distinctive_comparison_with_no_eligible_or_visible_lemmas(tmp_path):
    repository, sessions = make_repository(tmp_path)
    run_id = persist_comparison_book(repository, 1, {"quiet": 4}, total_words=4)
    with sessions.begin() as session:
        result = session.get(AnalysisResult, (run_id, "analysis"))
        result.payload = {**result.payload, "lemma_frequencies": []}
    for book_id in (2, 3, 4):
        persist_comparison_book(repository, book_id, {"quiet": 4})

    comparison = repository.get_distinctive_lemma_stats(1)

    assert comparison["available"] is True
    assert comparison["peer_books"] == 3
    assert comparison["lemmas"] == {}
    assert comparison["distinctive_lemmas"] == []


def test_distinctive_baseline_tracks_new_and_replaced_analyses(tmp_path):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 50})
    for book_id in (2, 3, 4):
        persist_comparison_book(repository, book_id, {"lemon": 5})

    first = repository.get_distinctive_lemma_stats(1)
    assert first["lemmas"]["lemon"]["peer_rate_per_10000"] == 50.0
    first["lemmas"]["lemon"]["lift"] = -1
    assert repository.get_distinctive_lemma_stats(1)["lemmas"]["lemon"]["lift"] != -1
    with sessions() as session:
        baseline = session.scalar(select(DistinctiveBaseline))
        assert baseline.book_count == 4
        stat = session.scalar(select(DistinctiveBaselineWord))
        assert stat.containing_books == 4
        assert stat.rate_sum == pytest.approx(650.0)

    persist_comparison_book(repository, 5, {"lemon": 10})
    added = repository.get_distinctive_lemma_stats(1)
    assert added["peer_books"] == 4
    assert added["lemmas"]["lemon"]["peer_rate_per_10000"] == 62.5
    with sessions() as session:
        baseline = session.scalar(select(DistinctiveBaseline))
        assert baseline.book_count == 5
        assert session.scalar(select(DistinctiveBaselineWord)).rate_sum == pytest.approx(750.0)

    persist_comparison_book(repository, 2, {"lemon": 100})
    replaced = repository.get_distinctive_lemma_stats(1)
    assert replaced["lemmas"]["lemon"]["peer_rate_per_10000"] == 300.0
    with sessions() as session:
        assert session.scalar(select(DistinctiveBaselineWord)).rate_sum == pytest.approx(1700.0)

    persist_comparison_book(repository, 3, {"lemon": 5}, lemmatizer_version="incompatible")
    incompatible = repository.get_distinctive_lemma_stats(1)
    assert incompatible["peer_books"] == 3
    assert incompatible["lemmas"]["lemon"]["peer_rate_per_10000"] == 383.33

    persist_comparison_book(repository, 1, {"lemon": 25})
    selected = repository.get_distinctive_lemma_stats(1)
    assert selected["lemmas"]["lemon"]["book_rate_per_10000"] == 250.0


def test_rebuild_distinctive_stats_recreates_baselines_from_saved_runs(tmp_path):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 50})
    for book_id in (2, 3, 4):
        persist_comparison_book(repository, book_id, {"lemon": 5})
    with sessions.begin() as session:
        session.query(DistinctiveBaselineWord).delete()
        session.query(DistinctiveBaseline).delete()

    progress = []
    result = repository.rebuild_distinctive_stats(
        lambda processed, total: progress.append((processed, total))
    )

    assert result["books"] == 4
    assert progress[0] == (0, 4)
    assert progress[-1] == (4, 4)
    comparison = repository.get_distinctive_lemma_stats(1)
    assert comparison["peer_books"] == 3
    assert comparison["lemmas"]["lemon"]["peer_rate_per_10000"] == 50.0


def test_removing_an_unrecorded_baseline_contribution_is_a_noop(tmp_path):
    _repository, sessions = make_repository(tmp_path)
    contribution = BaselineContribution(
        language_code="xx-test",
        lemmatizer_name="fixture",
        lemmatizer_version="1",
        total_words=100,
        lemmas={"a" * 64: ("fixture", 5)},
    )
    with sessions.begin() as session:
        apply_distinctive_contribution(session, contribution, -1)
    with sessions() as session:
        assert session.scalar(select(DistinctiveBaseline)) is None
        assert session.scalar(select(func.count()).select_from(DistinctiveBaselineWord)) == 0


def test_rebuild_uses_newest_run_even_when_it_has_no_words(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-runs.db'}")
    metadata = MetaData()
    for table in Base.metadata.sorted_tables:
        table.to_metadata(metadata)
    runs = metadata.tables["analysis_run"]
    runs.constraints.remove(next(
        constraint for constraint in runs.constraints
        if isinstance(constraint, UniqueConstraint) and constraint.name == "uq_analysis_run_book"
    ))
    metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def run(run_id, total_words, created_at):
        return AnalysisRun(
            id=run_id, grimmory_book_id="1", title="Fixture", author_display="Author",
            metadata_snapshot={}, language_code="en", source_sha256="a" * 64,
            analyzer_version="1", lemmatizer_name="fixture", total_words=total_words,
            total_chapters=1, created_at=created_at,
        )

    with sessions.begin() as session:
        session.add_all([
            run("old", 100, datetime(2020, 1, 1)),
            run("new-empty", 0, datetime(2021, 1, 1)),
        ])
    with sessions() as session:
        result = rebuild_distinctive_baselines(session)
        session.commit()

    assert result == {"books": 0, "baselines": 0, "lemmas": 0}


def test_distinctive_baseline_moves_when_analysis_language_changes(tmp_path):
    repository, sessions = make_repository(tmp_path)
    persist_comparison_book(repository, 1, {"lemon": 50})
    for book_id in (2, 3, 4):
        persist_comparison_book(repository, book_id, {"lemon": 5})

    persist_comparison_book(repository, 1, {"lemon": 50}, language="fi")

    with sessions() as session:
        baselines = {
            baseline.language_code: baseline.book_count
            for baseline in session.scalars(select(DistinctiveBaseline))
        }
    assert baselines == {"en": 3, "fi": 1}
    comparison = repository.get_distinctive_lemma_stats(1)
    assert comparison["available"] is False
    assert comparison["peer_books"] == 0


def test_book_zipf_bins_merge_pos_and_cover_the_full_distribution(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_zipf_book(repository, 1, {
        ("the", "DET"): 40,
        ("common", "NOUN"): 30,
        ("rare", "NOUN"): 20,
        ("rare", "VERB"): 10,
    })

    result = repository.get_book_zipf(1, bins_per_decade=100)

    assert result["book_id"] == "1"
    assert result["language"] == "en"
    assert result["book"]["total_tokens"] == 100
    assert result["book"]["unique_lemmas"] == 3
    assert [
        (item["rank"], item["rank_min"], item["rank_max"],
         item["lemma_count"], item["occurrences"])
        for item in result["book"]["series"]
    ] == [
        (1.0, 1, 1, 1, 40),
        (2.0, 2, 2, 1, 30),
        (3.0, 3, 3, 1, 30),
    ]
    assert result["book"]["series"][2]["frequency_per_million"] == 300000.0
    assert all(item["sample_lemma"] for item in result["book"]["series"])
    assert result["book"]["series"][0]["sample_lemma"] == "the"
    top_lemmas = result["book"]["top_lemmas"]
    assert [item["rank"] for item in top_lemmas] == [1, 2, 3]
    assert [item["occurrences"] for item in top_lemmas] == [40, 30, 30]
    assert top_lemmas[0]["lemma"] == "the"
    assert top_lemmas[0]["frequency_per_million"] == 400000.0


def test_zipf_decade_boundaries_and_library_aggregation_are_token_weighted(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_zipf_book(repository, 1, {"alpha": 60, "beta": 40})
    save_zipf_book(repository, 2, {"alpha": 10, "gamma": 90})
    save_zipf_book(repository, 3, {"delta": 5}, language="fi")

    english = repository.get_library_zipf("en", bins_per_decade=100)

    assert english["books"] == 2
    assert english["total_tokens"] == 200
    assert english["unique_lemmas"] == 3
    assert [
        (item["rank"], item["occurrences"], item["lemma_count"])
        for item in english["series"]
    ] == [(1.0, 90, 1), (2.0, 70, 1), (3.0, 40, 1)]
    assert english["series"][1]["frequency_per_million"] == 350000.0
    assert [item["sample_lemma"] for item in english["series"]] == [
        "gamma", "alpha", "beta"
    ]
    assert [
        (item["lemma"], item["rank"], item["occurrences"])
        for item in english["top_lemmas"]
    ] == [("gamma", 1, 90), ("alpha", 2, 70), ("beta", 3, 40)]

    finnish = repository.get_library_zipf("fi")
    assert finnish["books"] == 1
    assert finnish["total_tokens"] == 5
    assert repository.list_zipf_languages() == [
        {"language": "en", "books": 2, "total_tokens": 200},
        {"language": "fi", "books": 1, "total_tokens": 5},
    ]


def test_zipf_bins_keep_exact_decade_boundaries(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_zipf_book(
        repository,
        1,
        {f"word-{index:03d}": 101 - index for index in range(1, 101)},
    )

    result = repository.get_book_zipf(1, bins_per_decade=1)

    assert [
        (item["rank_min"], item["rank_max"], item["lemma_count"])
        for item in result["book"]["series"]
    ] == [(1, 9, 9), (10, 99, 90), (100, 100, 1)]
    assert sum(item["lemma_count"] for item in result["book"]["series"]) == 100
    assert sum(item["occurrences"] for item in result["book"]["series"]) == 5050


def test_zipf_library_uses_the_newest_run_across_languages(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-zipf-runs.db'}")
    metadata = MetaData()
    for table in Base.metadata.sorted_tables:
        table.to_metadata(metadata)
    runs = metadata.tables["analysis_run"]
    runs.constraints.remove(next(
        constraint for constraint in runs.constraints
        if isinstance(constraint, UniqueConstraint) and constraint.name == "uq_analysis_run_book"
    ))
    metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    with sessions.begin() as session:
        old_run = AnalysisRun(
            id="old", grimmory_book_id="1", title="Fixture", author_display="Author",
            metadata_snapshot={}, language_code="en", source_sha256="a" * 64,
            analyzer_version="1", lemmatizer_name="fixture", total_words=10,
            total_chapters=1, created_at=datetime(2020, 1, 1),
        )
        new_run = AnalysisRun(
            id="new", grimmory_book_id="1", title="Fixture", author_display="Author",
            metadata_snapshot={}, language_code="fi", source_sha256="b" * 64,
            analyzer_version="1", lemmatizer_name="fixture", total_words=20,
            total_chapters=1, created_at=datetime(2021, 1, 1),
        )
        old_word = Word(
            language_code="en", lemma="old", lemma_hash="old-hash", pos="NOUN"
        )
        new_word = Word(
            language_code="fi", lemma="new", lemma_hash="new-hash", pos="NOUN"
        )
        session.add_all([old_run, new_run, old_word, new_word])
        session.flush()
        session.add_all([
            BookWord(
                analysis_run_id=old_run.id, word_id=old_word.id, occurrences=10,
                relative_frequency=1.0, document_frequency=1,
            ),
            BookWord(
                analysis_run_id=new_run.id, word_id=new_word.id, occurrences=20,
                relative_frequency=1.0, document_frequency=1,
            ),
        ])

    repository = AnalysisRepository(sessions)
    english = repository.get_library_zipf("en")
    finnish = repository.get_library_zipf("fi")

    assert english["books"] == 0
    assert english["total_tokens"] == 0
    assert english["series"] == []
    assert finnish["books"] == 1
    assert finnish["total_tokens"] == 20
    assert finnish["series"][0]["occurrences"] == 20


def test_zipf_library_cache_invalidates_when_an_analysis_changes(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_zipf_book(repository, 1, {"alpha": 60, "beta": 40})

    first = repository.get_library_zipf("en")
    assert first["books"] == 1
    assert first["total_tokens"] == 100

    save_zipf_book(repository, 2, {"alpha": 10, "gamma": 90})
    second = repository.get_library_zipf("en")

    assert second["books"] == 2
    assert second["total_tokens"] == 200
    assert second["series"][0]["occurrences"] == 90


def test_zipf_queries_return_empty_or_missing_data(tmp_path):
    repository, _sessions = make_repository(tmp_path)

    assert repository.get_book_zipf(999) is None
    assert repository.get_library_zipf("en") == {
        "language": "en",
        "books": 0,
        "bins_per_decade": 10,
        "total_tokens": 0,
        "unique_lemmas": 0,
        "top_lemmas": [],
        "series": [],
    }
    assert repository.list_zipf_languages() == []


def test_database_url_rejects_grimmory_database(monkeypatch):
    monkeypatch.setenv(
        "ANALYSIS_DATABASE_URL",
        "mysql+pymysql://analysis_app:placeholder@mariadb:3306/booklore?charset=utf8mb4",
    )

    with pytest.raises(AnalysisDatabaseConfigurationError) as error:
        get_analysis_repository()
    assert "separate grimmory_book_analysis" in str(error.value)


def test_analyzer_version_falls_back_to_project_version(monkeypatch):
    import storage.repository as repository

    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]

    def package_not_installed(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(repository, "version", package_not_installed)

    assert repository.analyzer_version() == expected


def test_database_url_is_required(monkeypatch):
    monkeypatch.delenv("ANALYSIS_DATABASE_URL", raising=False)

    with pytest.raises(AnalysisDatabaseConfigurationError) as error:
        get_analysis_repository()
    assert "not configured" in str(error.value)
