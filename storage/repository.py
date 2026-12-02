"""Persistence operations for completed book analyses."""

import hashlib
import json
import unicodedata
from collections.abc import Callable, Iterable
from importlib.metadata import PackageNotFoundError, version
from threading import Lock
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from analyzer.nltk_helper import normalize_language_code
from storage.models import (
    AnalysisResult,
    AnalysisRun,
    AnalysisRunAuthor,
    Author,
    BookWord,
    BookWordForm,
    Word,
    WordForm,
)


def analyzer_version() -> str:
    try:
        return version("gutenberg")
    except PackageNotFoundError:
        return "0.2.0"


def _term_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_term(value: object) -> str:
    return unicodedata.normalize("NFC", str(value)).lower()


def _json_safe(value: object) -> object:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str, allow_nan=False))


def _chunks(items: list, size: int = 300) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


class AnalysisRepository:
    def __init__(self, sessions: sessionmaker[Session]):
        self._sessions = sessions
        self._write_lock = Lock()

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
    ) -> str:
        """Save one completed run and its complete vocabulary atomically."""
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

        with self._write_lock, self._sessions.begin() as session:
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
