"""Persistence operations for completed book analyses."""

import json
import logging
import math
import tomllib
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlalchemy import and_, delete, func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from analyzer.language import normalize_language_code, stopwords_for_language
from storage.distinctive import (
    MIN_DISTINCTIVE_LIFT,
    MIN_DISTINCTIVE_OCCURRENCES,
    MIN_DISTINCTIVE_PEER_BOOKS,
    apply_distinctive_contribution,
    baseline_word_statistics,
    cleanup_distinctive_baselines,
    contribution_from_terms,
    distinctiveness_stats,
    get_distinctive_baseline,
    load_run_contribution,
    normalize_term as _normalize_term,
    rebuild_distinctive_baselines,
    term_hash as _term_hash,
)
from storage.dictionary import (
    get_dictionary_lemma_coverage,
    list_dictionary_languages,
)
from storage.word_index import (
    get_word_profile,
    library_word_index,
    search_words,
)
from storage.models import (
    AnalysisResult,
    AnalysisRun,
    AnalysisRunAuthor,
    Author,
    BookWord,
    BookWordForm,
    LibraryAnalysisItem,
    Word,
    WordForm,
)
from storage.retention import collect_run_references, delete_unreferenced_candidates


def analyzer_version() -> str:
    try:
        return version("grimmory-book-analysis")
    except PackageNotFoundError:
        # The runtime image does not install the project as a package. Read the
        # release version from the copied project metadata instead.
        pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
        try:
            with pyproject.open("rb") as file:
                return str(tomllib.load(file)["project"]["version"])
        except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError):
            return "unknown"


def _json_safe(value: object) -> object:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str, allow_nan=False))


def _saved_vocabulary_diversity(statistics: dict) -> dict | None:
    """Return the saved MATTR result without unrelated statistics fields."""
    value = statistics.get("vocabulary_diversity")
    if not isinstance(value, dict):
        return None
    available = value.get("available") is True
    return {
        "metric": value.get("metric"),
        "version": value.get("version"),
        "available": available,
        "mattr": value.get("mattr") if available else None,
        "window": value.get("window"),
        "tokens": value.get("tokens"),
        "windows": value.get("windows"),
        "reason": None if available else value.get("reason"),
    }


def _saved_word_rarity(statistics: dict) -> dict | None:
    """Return the saved word-rarity result without unrelated fields."""
    value = statistics.get("word_rarity")
    if not isinstance(value, dict):
        return None
    available = value.get("available") is True
    return {
        "metric": value.get("metric"),
        "version": value.get("version"),
        "reference": value.get("reference"),
        "reference_version": value.get("reference_version"),
        "wordlist": value.get("wordlist"),
        "threshold": value.get("threshold"),
        "available": available,
        "rare_share": value.get("rare_share") if available else None,
        "unknown_share": value.get("unknown_share") if available else None,
        "mean_zipf": value.get("mean_zipf") if available else None,
        "tokens": value.get("tokens"),
        "known_tokens": value.get("known_tokens") if available else None,
        "unknown_tokens": value.get("unknown_tokens") if available else None,
        "reason": None if available else value.get("reason"),
    }


def _chunks(items: list, size: int = 300) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


ZIPF_BINS_PER_DECADE = 10
WRITE_LOCK_NAME = "grimmory_book_analysis.distinctive_write"
WRITE_LOCK_TIMEOUT_SECONDS = 3600


logger = logging.getLogger(__name__)


def _acquire_write_lock(connection: Connection) -> bool:
    acquired = connection.execute(
        text("SELECT GET_LOCK(:name, :timeout)"),
        {"name": WRITE_LOCK_NAME, "timeout": WRITE_LOCK_TIMEOUT_SECONDS},
    ).scalar()
    connection.commit()
    if acquired != 1:
        raise RuntimeError("Could not acquire the analysis write lock.")
    return True


def _release_write_lock(connection: Connection) -> None:
    released = connection.execute(
        text("SELECT RELEASE_LOCK(:name)"), {"name": WRITE_LOCK_NAME}
    ).scalar()
    connection.commit()
    if released != 1:
        logger.warning("Analysis write lock was not released by this connection.")


class AnalysisRepository:
    def __init__(self, sessions: sessionmaker[Session]):
        self._sessions = sessions
        self._write_lock = Lock()
        self._zipf_cache_lock = Lock()
        self._zipf_cache: dict[tuple[str, int], dict] = {}
        self._word_library_cache: dict[str, dict] = {}
        self._zipf_cache_version = 0

    @contextmanager
    def _exclusive_write(self):
        """Serialize analyses and rebuilds across processes on MariaDB."""
        with self._write_lock:
            bind = self._sessions.kw.get("bind")
            lock_connection = None
            acquired = False
            try:
                if (
                    bind is not None
                    and hasattr(bind, "connect")
                    and bind.dialect.name in {"mysql", "mariadb"}
                ):
                    lock_connection = bind.connect()
                    acquired = _acquire_write_lock(lock_connection)
                with self._sessions.begin() as session:
                    yield session
            finally:
                if lock_connection is not None:
                    try:
                        if acquired:
                            _release_write_lock(lock_connection)
                    finally:
                        lock_connection.close()

    def check_connection(self) -> None:
        with self._sessions() as session:
            session.execute(text("SELECT 1 FROM analysis_run LIMIT 0"))

    def persist_analysis(
        self,
        *,
        book: dict,
        source_sha256: str,
        analysis_payload: dict,
        lexical_index: list[dict],
        progress_callback: Callable[[int, int], None] | None = None,
        library_item_id: int | None = None,
    ) -> str:
        """Atomically replace a book's saved run and complete vocabulary."""
        run_id = str(uuid4())
        language = normalize_language_code(book.get("language"))
        lemmatizer = analysis_payload.get("lemmatizer") or {}
        metadata = _json_safe({
            "book_id": str(book.get("id", "")),
            "title": book.get("title"),
            "author": book.get("author"),
            "authors": book.get("authors", []),
            "series": book.get("series"),
            "series_number": book.get("series_number"),
            "publisher": book.get("publisher"),
            "published_date": book.get("published_date"),
            "language": book.get("language"),
            "isbn13": book.get("isbn13"),
            "isbn10": book.get("isbn10"),
            "primary_file": book.get("primary_file"),
        })
        saved_payload = _json_safe(analysis_payload)
        total_words = int(analysis_payload.get("statistics", {}).get("total_words", 0))
        total_chapters = int(analysis_payload.get("statistics", {}).get("total_chapters", 0))
        normalized_terms = self._normalize_lexical_index(lexical_index)
        if sum(item["count"] for item in normalized_terms) != total_words:
            raise ValueError("Full lexical counts do not match the book's total word count.")

        word_keys = {(item["lemma"], item["pos"]) for item in normalized_terms}
        form_keys = {
            (item["lemma"], item["pos"], form)
            for item in normalized_terms
            for form in item["forms"]
        }
        book_word_form_count = sum(len(item["forms"]) for item in normalized_terms)
        progress_total = (
            len(word_keys)
            + len(form_keys)
            + len(normalized_terms)
            + book_word_form_count
        )
        progress_completed = 0

        def report_processed(count: int) -> None:
            nonlocal progress_completed
            progress_completed += count
            if progress_callback is not None:
                progress_callback(progress_completed, progress_total)

        if progress_callback is not None:
            progress_callback(0, progress_total)

        with self._exclusive_write() as session:
            previous_runs = session.scalars(
                select(AnalysisRun)
                .where(AnalysisRun.grimmory_book_id == str(book["id"]))
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
            ).all()
            previous_run_ids = [previous_run.id for previous_run in previous_runs]
            # Match the rebuild semantics: only the newest run contributes to
            # the baseline. Older duplicates, if present, are still deleted.
            previous_contributions = (
                [load_run_contribution(session, previous_runs[0])]
                if previous_runs
                else []
            )
            previous_references = collect_run_references(session, previous_run_ids)
            if previous_run_ids:
                # The unique book key requires deleting first. Both the delete
                # and the replacement are in the same transaction, so a failed
                # save restores the old result and job references on rollback.
                session.execute(delete(AnalysisRun).where(AnalysisRun.id.in_(previous_run_ids)))
                session.flush()
            run = AnalysisRun(
                id=run_id,
                grimmory_book_id=str(book["id"]),
                title=str(book.get("title") or "Untitled"),
                author_display=str(book.get("author") or "Unknown author"),
                metadata_snapshot=metadata,
                language_code=language,
                source_sha256=source_sha256,
                analyzer_version=analyzer_version(),
                lemmatizer_name=str(lemmatizer.get("name") or "unknown"),
                lemmatizer_version=(
                    str(lemmatizer["version"])
                    if lemmatizer.get("version") is not None
                    else None
                ),
                total_words=total_words,
                total_chapters=total_chapters,
            )
            session.add(run)
            # SQLAlchemy does not order these inserts by bare ForeignKey
            # declarations unless relationships are mapped. Persist the parent
            # before queuing rows that reference it.
            session.flush()
            session.add(AnalysisResult(
                analysis_run_id=run_id,
                name="analysis",
                payload=saved_payload,
            ))
            self._persist_authors(session, run_id, book)

            word_by_key = self._get_or_create_words(
                session, language, normalized_terms, report_processed
            )
            word_form_by_key = self._get_or_create_forms(
                session, normalized_terms, word_by_key, report_processed
            )

            book_words = []
            book_word_forms = []
            for item in normalized_terms:
                word_id = word_by_key[(item["lemma"], item["pos"])].id
                count = item["count"]
                book_words.append(BookWord(
                    analysis_run_id=run_id,
                    word_id=word_id,
                    occurrences=count,
                    relative_frequency=(count / total_words if total_words else 0.0),
                    document_frequency=item["document_frequency"],
                ))
                for form, form_count in item["forms"].items():
                    word_form = word_form_by_key[(word_id, form)]
                    book_word_forms.append(BookWordForm(
                        analysis_run_id=run_id,
                        word_form_id=word_form.id,
                        word_id=word_id,
                        occurrences=form_count,
                    ))

            for batch in _chunks(book_words):
                session.add_all(batch)
                session.flush()
                report_processed(len(batch))

            # book_word_form has a composite FK to book_word; make that parent
            # table durable in the current transaction before inserting forms.
            for batch in _chunks(book_word_forms):
                session.add_all(batch)
                session.flush()
                report_processed(len(batch))

            # Shared distinctive-word baselines change in the same transaction
            # as the run replacement, so a failed save cannot leave them stale.
            for contribution in previous_contributions:
                apply_distinctive_contribution(session, contribution, -1)
            apply_distinctive_contribution(
                session,
                contribution_from_terms(
                    language_code=language,
                    lemmatizer_name=run.lemmatizer_name,
                    lemmatizer_version=run.lemmatizer_version,
                    total_words=total_words,
                    terms=normalized_terms,
                ),
                1,
            )
            cleanup_distinctive_baselines(session)

            if library_item_id is not None:
                item = session.get(LibraryAnalysisItem, library_item_id)
                if item is None or item.status != "running" or item.grimmory_book_id != str(book["id"]):
                    raise ValueError("The library analysis item is no longer running for this book.")
                # The result and the job checkpoint must commit together. After a
                # crash, recovery can retry a running item without duplicating a
                # successful reanalysis whose result had already committed.
                item.status = "succeeded"
                item.analysis_run_id = run_id

            delete_unreferenced_candidates(session, previous_references)

        self._invalidate_zipf_cache()
        return run_id

    def get_latest_analysis(self, book_id: int | str) -> dict | None:
        with self._sessions() as session:
            run = session.scalar(
                select(AnalysisRun)
                .where(AnalysisRun.grimmory_book_id == str(book_id))
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                .limit(1)
            )
            if run is None:
                return None
            result = session.get(AnalysisResult, (run.id, "analysis"))
            if result is None:
                return None
            return {
                "analysis_run_id": run.id,
                "source_sha256": run.source_sha256,
                "created_at": f"{run.created_at.isoformat()}Z",
                "book": run.metadata_snapshot,
                "analysis": result.payload,
                "persisted": True,
            }

    def get_dictionary_coverage(self, book_id: int | str) -> dict:
        """Return bundled-dictionary coverage for the saved frequency labels."""
        unavailable = {
            "available": False,
            "reason": "No saved analysis is available for this book.",
            "language": None,
            "source": None,
            "checked": 0,
            "matched": 0,
            "lemmas": [],
        }
        with self._sessions() as session:
            run = session.execute(
                select(AnalysisRun.id, AnalysisRun.language_code)
                .where(AnalysisRun.grimmory_book_id == str(book_id))
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                .limit(1)
            ).one_or_none()
            if run is None:
                return unavailable
            result = session.get(AnalysisResult, (run.id, "analysis"))
            if result is None:
                return unavailable
            payload = result.payload if isinstance(result.payload, dict) else {}
            lemma_rows = payload.get("lemma_frequencies") or []
            word_rows = payload.get("frequencies") or []
            use_lemma_labels = bool(lemma_rows)
            rows = lemma_rows if use_lemma_labels else word_rows
            labels = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                label = (
                    (item.get("lemma") or item.get("word"))
                    if use_lemma_labels
                    else (item.get("word") or item.get("lemma"))
                )
                if label:
                    labels.append(str(label))
            return get_dictionary_lemma_coverage(
                session,
                run.language_code,
                labels,
            )

    def list_comparison_books(self) -> list[dict]:
        """Return compact statistics from the latest saved run of each book."""
        ranked_runs = select(
            AnalysisRun.id,
            func.row_number().over(
                partition_by=AnalysisRun.grimmory_book_id,
                order_by=(AnalysisRun.created_at.desc(), AnalysisRun.id.desc()),
            ).label("position"),
        ).subquery()
        with self._sessions() as session:
            rows = session.execute(
                select(
                    AnalysisRun.grimmory_book_id,
                    AnalysisRun.title,
                    AnalysisRun.author_display,
                    AnalysisRun.language_code,
                    AnalysisRun.created_at,
                    AnalysisRun.total_words,
                    AnalysisRun.total_chapters,
                    AnalysisResult.payload["statistics"].label("statistics"),
                )
                .select_from(AnalysisRun)
                .join(ranked_runs, ranked_runs.c.id == AnalysisRun.id)
                .join(
                    AnalysisResult,
                    and_(
                        AnalysisResult.analysis_run_id == AnalysisRun.id,
                        AnalysisResult.name == "analysis",
                    ),
                )
                .where(ranked_runs.c.position == 1)
                .order_by(AnalysisRun.title, AnalysisRun.grimmory_book_id)
            ).mappings()
            books = []
            for row in rows:
                statistics = row["statistics"]
                if not isinstance(statistics, dict):
                    statistics = {}
                books.append({
                    "book_id": row["grimmory_book_id"],
                    "title": row["title"],
                    "author": row["author_display"],
                    "language": row["language_code"],
                    "created_at": f"{row['created_at'].isoformat()}Z",
                    "statistics": {
                        "total_words": row["total_words"],
                        "total_chapters": row["total_chapters"],
                        "unique_words": statistics.get("unique_words"),
                        "total_sentences": statistics.get("total_sentences"),
                        "median_sentence_length": statistics.get("median_sentence_length"),
                        "estimated_reading_minutes": statistics.get("estimated_reading_minutes"),
                        "vocabulary_diversity": _saved_vocabulary_diversity(statistics),
                        "word_rarity": _saved_word_rarity(statistics),
                    },
                })
            return books

    @staticmethod
    def _latest_runs_subquery():
        """Select the newest saved run for each book, including legacy duplicates."""
        return select(
            AnalysisRun.id.label("id"),
            func.row_number().over(
                partition_by=AnalysisRun.grimmory_book_id,
                order_by=(AnalysisRun.created_at.desc(), AnalysisRun.id.desc()),
            ).label("position"),
        ).subquery("zipf_latest_runs")

    def get_book_zipf(
        self,
        book_id: int | str,
        *,
        bins_per_decade: int = ZIPF_BINS_PER_DECADE,
    ) -> dict | None:
        """Return a binned lemma rank-frequency series for one saved book."""
        with self._sessions() as session:
            run = session.execute(
                select(
                    AnalysisRun.id,
                    AnalysisRun.grimmory_book_id,
                    AnalysisRun.title,
                    AnalysisRun.language_code,
                )
                .where(AnalysisRun.grimmory_book_id == str(book_id))
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                .limit(1)
            ).one_or_none()
            if run is None:
                return None

            return {
                "book_id": str(run.grimmory_book_id),
                "title": run.title,
                "language": run.language_code,
                "bins_per_decade": bins_per_decade,
                "book": self._zipf_series(
                    session,
                    run_id=run.id,
                    language=run.language_code,
                    bins_per_decade=bins_per_decade,
                ),
            }

    def get_library_zipf(
        self,
        language: str,
        *,
        bins_per_decade: int = ZIPF_BINS_PER_DECADE,
    ) -> dict:
        """Return a binned lemma rank-frequency series for one analysis language."""
        with self._sessions() as session:
            return {
                "language": language,
                "books": self._zipf_book_count(session, language),
                "bins_per_decade": bins_per_decade,
                **self._cached_library_zipf(
                    session,
                    language,
                    bins_per_decade,
                ),
            }

    def list_zipf_languages(self) -> list[dict]:
        """Return analysis languages available for library-level Zipf charts."""
        latest_runs = self._latest_runs_subquery()
        with self._sessions() as session:
            rows = session.execute(
                select(
                    AnalysisRun.language_code,
                    func.count().label("books"),
                    func.sum(AnalysisRun.total_words).label("total_tokens"),
                )
                .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
                .where(
                    latest_runs.c.position == 1,
                    AnalysisRun.total_words > 0,
                )
                .group_by(AnalysisRun.language_code)
                .order_by(func.count().desc(), AnalysisRun.language_code)
            ).all()
            return [
                {
                    "language": row.language_code,
                    "books": int(row.books),
                    "total_tokens": int(row.total_tokens or 0),
                }
                for row in rows
            ]

    def _invalidate_zipf_cache(self) -> None:
        with self._zipf_cache_lock:
            self._zipf_cache_version += 1
            self._zipf_cache.clear()
            self._word_library_cache.clear()

    def invalidate_analysis_caches(self) -> None:
        """Discard read caches after a separate worker may have committed."""
        self._invalidate_zipf_cache()

    def _cached_word_library_index(self, session: Session, language: str) -> dict:
        """Cache exact lemma ranks until saved analyses change."""
        with self._zipf_cache_lock:
            cached = self._word_library_cache.get(language)
            version = self._zipf_cache_version
        if cached is not None:
            return cached
        result = library_word_index(session, language)
        with self._zipf_cache_lock:
            if self._zipf_cache_version == version:
                self._word_library_cache[language] = result
        return result

    def _cached_library_zipf(
        self,
        session: Session,
        language: str,
        bins_per_decade: int,
    ) -> dict:
        """Cache expensive full-library aggregations until an analysis changes."""
        key = (language, bins_per_decade)
        with self._zipf_cache_lock:
            cached = self._zipf_cache.get(key)
            version = self._zipf_cache_version
        if cached is not None:
            return cached
        result = self._zipf_series(
            session,
            language=language,
            bins_per_decade=bins_per_decade,
        )
        with self._zipf_cache_lock:
            if self._zipf_cache_version == version:
                self._zipf_cache[key] = result
        return result

    def _zipf_book_count(self, session: Session, language: str) -> int:
        latest_runs = self._latest_runs_subquery()
        return int(
            session.scalar(
                select(func.count())
                .select_from(AnalysisRun)
                .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
                .where(
                    latest_runs.c.position == 1,
                    AnalysisRun.language_code == language,
                    AnalysisRun.total_words > 0,
                )
            )
            or 0
        )

    def _zipf_series(
        self,
        session: Session,
        *,
        run_id: str | None = None,
        language: str | None = None,
        bins_per_decade: int = ZIPF_BINS_PER_DECADE,
    ) -> dict:
        """Aggregate lemma counts and rank-binned frequencies for one scope."""
        if bins_per_decade < 1:
            raise ValueError("Zipf bins per decade must be at least one.")

        latest_runs = self._latest_runs_subquery()
        # Group integer word IDs first; grouping the joined 64-character lemma
        # hashes directly is much slower on a large library.
        word_counts_query = (
            select(
                BookWord.word_id.label("word_id"),
                func.sum(BookWord.occurrences).label("occurrences"),
            )
            .select_from(BookWord)
            .join(AnalysisRun, AnalysisRun.id == BookWord.analysis_run_id)
            .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
            .where(latest_runs.c.position == 1)
            .group_by(BookWord.word_id)
        )
        if run_id is not None:
            word_counts_query = word_counts_query.where(AnalysisRun.id == run_id)
        if language is not None:
            word_counts_query = word_counts_query.where(
                AnalysisRun.language_code == language,
            )
        word_counts = word_counts_query.cte("zipf_word_counts")

        query = (
            select(
                Word.lemma.label("lemma"),
                Word.lemma_hash.label("lemma_hash"),
                func.sum(word_counts.c.occurrences).label("occurrences"),
            )
            .select_from(word_counts)
            .join(Word, Word.id == word_counts.c.word_id)
            .group_by(Word.lemma, Word.lemma_hash)
            .order_by(
                func.sum(word_counts.c.occurrences).desc(),
                Word.lemma_hash,
            )
        )
        if language is not None:
            query = query.where(Word.language_code == language)
        rows = session.execute(query).all()

        total_tokens = sum(int(row.occurrences) for row in rows)
        unique_lemmas = len(rows)
        bins: dict[int, dict] = {}
        for rank, row in enumerate(rows, 1):
            occurrences = int(row.occurrences)
            # The small epsilon keeps exact decade boundaries stable.
            bin_index = int(math.floor(math.log10(rank) * bins_per_decade + 1e-9))
            bucket = bins.setdefault(bin_index, {
                "rank_min": rank,
                "rank_max": rank,
                "lemma_count": 0,
                "occurrences": 0,
                "sample_lemma": row.lemma,
                "sample_rank": rank,
            })
            bucket["rank_max"] = rank
            bucket["lemma_count"] += 1
            bucket["occurrences"] += occurrences

        series = []
        for bin_index in sorted(bins):
            bucket = bins[bin_index]
            lemma_count = bucket["lemma_count"]
            occurrences = bucket["occurrences"]
            average_count = occurrences / lemma_count
            series.append({
                "rank_min": bucket["rank_min"],
                "rank_max": bucket["rank_max"],
                "rank": round(
                    math.sqrt(bucket["rank_min"] * bucket["rank_max"]), 2
                ),
                "lemma_count": lemma_count,
                "occurrences": occurrences,
                "sample_lemma": bucket["sample_lemma"],
                "sample_rank": bucket["sample_rank"],
                "average_count": round(average_count, 4),
                "frequency_per_million": (
                    round(average_count / total_tokens * 1_000_000, 4)
                    if total_tokens
                    else 0.0
                ),
            })

        top_lemmas = []
        for rank, row in enumerate(rows[:10], 1):
            occurrences = int(row.occurrences)
            top_lemmas.append({
                "lemma": row.lemma,
                "rank": rank,
                "occurrences": occurrences,
                "frequency_per_million": (
                    round(occurrences / total_tokens * 1_000_000, 4)
                    if total_tokens
                    else 0.0
                ),
            })

        return {
            "total_tokens": total_tokens,
            "unique_lemmas": unique_lemmas,
            "top_lemmas": top_lemmas,
            "series": series,
        }

    def search_words(
        self,
        query: str,
        *,
        language: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """Search saved lemmas, observed forms, and imported definitions."""
        with self._sessions() as session:
            return search_words(
                session,
                query,
                language=language,
                limit=limit,
            )

    def dictionary_languages(self) -> list[dict]:
        """Return the languages that have imported dictionary definitions."""
        with self._sessions() as session:
            return list_dictionary_languages(session)

    def get_word_profile(self, language: str, lemma: str) -> dict | None:
        """Return saved statistics for one lemma in one analysis language."""
        with self._sessions() as session:
            return get_word_profile(
                session,
                language,
                lemma,
                library_index_loader=lambda code: self._cached_word_library_index(
                    session, code
                ),
            )

    def get_distinctive_lemma_stats(self, book_id: int | str) -> dict:
        """Compare a book's lemmas with the shared language/lemmatizer baseline."""
        with self._sessions() as session:
            run = session.execute(
                select(
                    AnalysisRun.id,
                    AnalysisRun.language_code,
                    AnalysisRun.lemmatizer_name,
                    AnalysisRun.lemmatizer_version,
                    AnalysisRun.total_words,
                )
                .where(AnalysisRun.grimmory_book_id == str(book_id))
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                .limit(1)
            ).one_or_none()
            if run is None:
                return {
                    "available": False,
                    "reason": "No saved analysis is available for this book.",
                    "peer_books": 0,
                    "lemmas": {},
                    "distinctive_lemmas": [],
                }

            result = session.get(AnalysisResult, (run.id, "analysis"))
            payload = result.payload if result is not None else {}
            term_rows = payload.get("lemma_frequencies") or payload.get("frequencies") or []
            visible_lemmas = set()
            for item in term_rows:
                if not isinstance(item, dict):
                    continue
                raw_lemma = item.get("lemma") or item.get("word")
                if not raw_lemma:
                    continue
                visible_lemmas.add(_normalize_term(raw_lemma))

            if run.total_words <= 0:
                return {
                    "available": False,
                    "reason": "This analysis has no comparable lemma counts.",
                    "peer_books": 0,
                    "lemmas": {},
                    "distinctive_lemmas": [],
                }

            stopwords = stopwords_for_language(run.language_code)
            local_rows = session.execute(
                select(
                    Word.lemma,
                    WordForm.normalized_form,
                    BookWordForm.occurrences,
                )
                .join(
                    BookWord,
                    and_(
                        BookWord.analysis_run_id == BookWordForm.analysis_run_id,
                        BookWord.word_id == BookWordForm.word_id,
                    ),
                )
                .join(Word, Word.id == BookWord.word_id)
                .join(WordForm, WordForm.id == BookWordForm.word_form_id)
                .where(
                    BookWordForm.analysis_run_id == run.id,
                    Word.language_code == run.language_code,
                )
            ).all()
            local_forms: dict[str, dict[str, int]] = {}
            for raw_lemma, raw_form, count in local_rows:
                lemma = _normalize_term(raw_lemma)
                form = _normalize_term(raw_form)
                if len(form) < 2 or form in stopwords:
                    continue
                forms = local_forms.setdefault(lemma, {})
                forms[form] = forms.get(form, 0) + int(count)
            local_counts = {
                lemma: sum(forms.values())
                for lemma, forms in local_forms.items()
                if forms
            }
            if not local_counts:
                return {
                    "available": False,
                    "reason": "This analysis has no comparable lemma counts.",
                    "peer_books": 0,
                    "lemmas": {},
                    "distinctive_lemmas": [],
                }

            baseline = get_distinctive_baseline(
                session,
                run.language_code,
                run.lemmatizer_name,
                run.lemmatizer_version,
            )
            if baseline is None:
                return {
                    "available": False,
                    "reason": "Distinctive word data has not been prepared for this language and lemmatizer.",
                    "peer_books": 0,
                    "lemmas": {},
                    "distinctive_lemmas": [],
                }
            peer_books = max(0, int(baseline.book_count) - 1)
            if peer_books < MIN_DISTINCTIVE_PEER_BOOKS:
                return {
                    "available": False,
                    "reason": (
                        "Distinctive filtering needs at least "
                        f"{MIN_DISTINCTIVE_PEER_BOOKS} other analyzed books with "
                        "the same language and lemmatizer."
                    ),
                    "peer_books": peer_books,
                    "required_peer_books": MIN_DISTINCTIVE_PEER_BOOKS,
                    "lemmas": {},
                    "distinctive_lemmas": [],
                }

            full_rows = session.execute(
                select(
                    Word.lemma,
                    func.sum(BookWord.occurrences).label("occurrences"),
                )
                .join(BookWord, BookWord.word_id == Word.id)
                .where(
                    BookWord.analysis_run_id == run.id,
                    Word.language_code == run.language_code,
                )
                .group_by(Word.lemma_hash, Word.lemma)
                .order_by(
                    func.sum(BookWord.occurrences).desc(),
                    Word.lemma_hash,
                )
            ).all()
            zipf_stats_by_lemma = {
                _normalize_term(row.lemma): (rank, int(row.occurrences))
                for rank, row in enumerate(full_rows, 1)
            }

            # Unseen lemmas below the minimum cannot appear in either response
            # section. Keep visible rare lemmas for their comparison tooltips.
            candidates = {
                lemma: count
                for lemma, count in local_counts.items()
                if count >= MIN_DISTINCTIVE_OCCURRENCES or lemma in visible_lemmas
            }
            peer_stats = baseline_word_statistics(
                session, baseline.id, (_term_hash(lemma) for lemma in candidates)
            )
            lemma_stats = {}
            distinctive_rows = []
            for lemma, count in candidates.items():
                peer_containing_books, peer_rate_sum = peer_stats.get(
                    _term_hash(lemma), (0, 0.0)
                )
                stats = distinctiveness_stats(
                    count=count,
                    total_words=run.total_words,
                    peer_rate_sum=peer_rate_sum,
                    peer_book_count=baseline.book_count,
                    peer_containing_books=peer_containing_books,
                )
                if lemma in visible_lemmas:
                    lemma_stats[lemma] = stats
                if stats["distinctive"]:
                    forms = sorted(
                        local_forms[lemma].items(),
                        key=lambda item: (-item[1], item[0]),
                    )
                    zipf_rank, full_count = zipf_stats_by_lemma.get(
                        lemma, (None, None)
                    )
                    distinctive_rows.append({
                        "lemma": lemma,
                        "word": lemma,
                        "count": count,
                        "forms": [
                            {"word": form, "count": form_count}
                            for form, form_count in forms
                        ],
                        "relative_frequency": stats["book_rate_per_10000"],
                        "zipf_rank": zipf_rank,
                        "frequency_per_million": (
                            round(full_count / run.total_words * 1_000_000, 4)
                            if full_count is not None and run.total_words
                            else 0.0
                        ),
                        **stats,
                    })

            distinctive_rows.sort(key=lambda item: (-item["count"], item["lemma"]))
            visible_rows = distinctive_rows[:100]
            coverage = get_dictionary_lemma_coverage(
                session,
                run.language_code,
                [item["lemma"] for item in visible_rows],
            )
            dictionary_lemmas = (
                set(coverage["lemmas"]) if coverage["available"] else set()
            )
            for rank, item in enumerate(visible_rows, 1):
                item["rank"] = rank
                item["in_dictionary"] = item["lemma"] in dictionary_lemmas

            return {
                "available": True,
                "peer_books": peer_books,
                "minimum_occurrences": MIN_DISTINCTIVE_OCCURRENCES,
                "minimum_lift": MIN_DISTINCTIVE_LIFT,
                "lemmas": lemma_stats,
                "distinctive_lemmas": visible_rows,
            }

    def rebuild_distinctive_stats(
        self,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> dict:
        """Rebuild shared distinctive-word baselines from retained analyses."""
        with self._exclusive_write() as session:
            return rebuild_distinctive_baselines(session, progress_callback)

    @staticmethod
    def _normalize_lexical_index(lexical_index: list[dict]) -> list[dict]:
        normalized = []
        for item in lexical_index:
            lemma = _normalize_term(item.get("lemma", ""))
            if not lemma:
                continue
            count = int(item.get("count", 0))
            if count <= 0:
                continue
            forms: dict[str, int] = {}
            for form_item in item.get("forms", []):
                form = _normalize_term(form_item.get("form", ""))
                form_count = int(form_item.get("count", 0))
                if form and form_count > 0:
                    forms[form] = forms.get(form, 0) + form_count
            if sum(forms.values()) != count:
                raise ValueError("Lexical form counts do not match the lemma count.")
            normalized.append({
                "lemma": lemma,
                "pos": str(item.get("pos") or "UNKNOWN").upper(),
                "count": count,
                "document_frequency": max(0, int(item.get("document_frequency", 0))),
                "forms": forms,
            })
        return normalized

    @staticmethod
    def _persist_authors(session: Session, run_id: str, book: dict) -> None:
        records = book.get("author_records")
        if not isinstance(records, list) or not records:
            names = book.get("authors", [])
            if isinstance(names, str):
                names = [names]
            records = [
                {"id": None, "name": name}
                for name in names
                if isinstance(name, str) and name.strip()
            ]

        for index, record in enumerate(records):
            if not isinstance(record, dict):
                continue
            name = str(record.get("name") or "").strip()
            if not name:
                continue
            external_id = record.get("id")
            external_id = str(external_id).strip() if external_id is not None else ""
            identity_key = (
                f"grimmory:{external_id}"
                if external_id
                else f"book:{book.get('id')}:author:{index}"
            )
            author = session.scalar(
                select(Author).where(Author.identity_key == identity_key)
            )
            if author is None:
                author = Author(
                    identity_key=identity_key,
                    grimmory_author_id=external_id or None,
                    display_name=name,
                )
                session.add(author)
                session.flush()
            elif author.display_name != name:
                author.display_name = name
            session.add(AnalysisRunAuthor(analysis_run_id=run_id, author_id=author.id))

    @staticmethod
    def _get_or_create_words(
        session: Session,
        language: str,
        items: list[dict],
        report_processed: Callable[[int], None],
    ) -> dict[tuple[str, str], Word]:
        keys = sorted({(item["lemma"], item["pos"]) for item in items})
        words_by_key: dict[tuple[str, str], Word] = {}

        for key_batch in _chunks(keys):
            lemmas = sorted({lemma for lemma, _pos in key_batch})
            existing = session.scalars(
                select(Word).where(
                    Word.language_code == language,
                    Word.lemma.in_(lemmas),
                )
            ).all()
            batch_keys = set(key_batch)
            for word in existing:
                key = (word.lemma, word.pos)
                if key in batch_keys:
                    words_by_key[key] = word

            missing = [
                Word(
                    language_code=language,
                    lemma=lemma,
                    lemma_hash=_term_hash(lemma),
                    pos=pos,
                )
                for lemma, pos in key_batch
                if (lemma, pos) not in words_by_key
            ]
            session.add_all(missing)
            session.flush()
            report_processed(len(key_batch))
            for word in missing:
                words_by_key[(word.lemma, word.pos)] = word

        return words_by_key

    @staticmethod
    def _get_or_create_forms(
        session: Session,
        items: list[dict],
        word_by_key: dict[tuple[str, str], Word],
        report_processed: Callable[[int], None],
    ) -> dict[tuple[int, str], WordForm]:
        wanted_by_word: dict[int, set[str]] = {}
        for item in items:
            word_id = word_by_key[(item["lemma"], item["pos"])].id
            wanted_by_word.setdefault(word_id, set()).update(item["forms"])

        forms_by_key: dict[tuple[int, str], WordForm] = {}
        word_ids = sorted(wanted_by_word)
        for id_batch in _chunks(word_ids):
            existing = session.scalars(
                select(WordForm).where(WordForm.word_id.in_(id_batch))
            ).all()
            wanted = {
                (word_id, form)
                for word_id in id_batch
                for form in wanted_by_word[word_id]
            }
            for word_form in existing:
                key = (word_form.word_id, word_form.normalized_form)
                if key in wanted:
                    forms_by_key[key] = word_form

            missing = [
                WordForm(
                    word_id=word_id,
                    normalized_form=form,
                    form_hash=_term_hash(form),
                )
                for word_id, form in wanted
                if (word_id, form) not in forms_by_key
            ]
            session.add_all(missing)
            session.flush()
            report_processed(sum(len(wanted_by_word[word_id]) for word_id in id_batch))
            for word_form in missing:
                forms_by_key[(word_form.word_id, word_form.normalized_form)] = word_form

        return forms_by_key
