"""Tests for the companion-owned analysis persistence layer."""

from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import sessionmaker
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
    Word,
    WordForm,
)
from storage.repository import AnalysisRepository


def make_repository(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'analysis-test.db'}")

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


def test_persists_full_lexicon_forms_results_and_author_link(tmp_path):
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


def test_reanalysis_keeps_history_and_reuses_canonical_words(tmp_path):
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
        assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 2
        assert session.scalar(
            select(func.count()).select_from(Word).where(Word.lemma == "talo")
        ) == 1
        assert session.scalar(select(func.count()).select_from(BookWord)) == len(lexical_index) * 2
        assert {first_run, second_run} == {
            row[0] for row in session.execute(select(AnalysisRun.id)).all()
        }


def test_database_url_rejects_grimmory_database(monkeypatch):
    monkeypatch.setenv(
        "ANALYSIS_DATABASE_URL",
        "mysql+pymysql://analysis_app:placeholder@mariadb:3306/booklore?charset=utf8mb4",
    )

    with pytest.raises(AnalysisDatabaseConfigurationError) as error:
        get_analysis_repository()
    assert "separate grimmory_book_analysis" in str(error.value)


def test_database_url_is_required(monkeypatch):
    monkeypatch.delenv("ANALYSIS_DATABASE_URL", raising=False)

    with pytest.raises(AnalysisDatabaseConfigurationError) as error:
        get_analysis_repository()
    assert "not configured" in str(error.value)
