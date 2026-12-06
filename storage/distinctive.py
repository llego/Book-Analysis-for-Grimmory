"""Shared lemma statistics used to rank distinctive words across books."""

import hashlib
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, delete, func, insert, select
from sqlalchemy.orm import Session

from analyzer.nltk_helper import stopwords_for_language
from storage.models import (
    AnalysisRun,
    BookWord,
    BookWordForm,
    DistinctiveBaseline,
    DistinctiveBaselineWord,
    Word,
    WordForm,
)

# Increment when the stopword or form-filtering rules change. A version change
# requires a rebuild; old baselines are never mixed with new results.
DISTINCTIVE_RULES_VERSION = 1
BASELINE_BATCH_SIZE = 500

MIN_DISTINCTIVE_PEER_BOOKS = 3
MIN_DISTINCTIVE_OCCURRENCES = 5
MIN_DISTINCTIVE_LIFT = 2.0
DISTINCTIVE_RATE_SMOOTHING = 1.0


def distinctiveness_stats(
    *,
    count: int,
    total_words: int,
    peer_rate_sum: float,
    peer_book_count: int,
    peer_containing_books: int,
) -> dict:
    """Compare one book's filtered lemma rate with its peer baseline.

    The book's own contribution is removed from the peer sum so the comparison
    matches the book-level distinctive view exactly.
    """
    peer_books = max(0, int(peer_book_count) - 1)
    book_rate = count / total_words * 10_000 if total_words > 0 else 0.0
    peer_rate = (
        (peer_rate_sum - book_rate) / peer_books
        if peer_books > 0
        else 0.0
    )
    peer_books_containing = max(0, int(peer_containing_books) - 1)
    lift = (
        (book_rate + DISTINCTIVE_RATE_SMOOTHING)
        / (peer_rate + DISTINCTIVE_RATE_SMOOTHING)
    )
    return {
        "distinctive": (
            peer_books >= MIN_DISTINCTIVE_PEER_BOOKS
            and count >= MIN_DISTINCTIVE_OCCURRENCES
            and lift >= MIN_DISTINCTIVE_LIFT
        ),
        "peer_books_containing": peer_books_containing,
        "peer_rate_per_10000": round(peer_rate, 2),
        "book_rate_per_10000": round(book_rate, 2),
        "lift": round(lift, 2),
    }


@dataclass(frozen=True)
class BaselineContribution:
    """One run's contribution to a language/lemmatizer baseline."""

    language_code: str
    lemmatizer_name: str
    lemmatizer_version: str | None
    total_words: int
    lemmas: dict[str, tuple[str, int]]


def normalize_term(value: object) -> str:
    return unicodedata.normalize("NFC", str(value)).lower()


def term_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def baseline_group_hash(
    language_code: str,
    lemmatizer_name: str,
    lemmatizer_version: str | None,
) -> str:
    # Keep None distinct from an empty version string; the comparison service
    # treats them as different lemmatizers.
    version = "\x00" if lemmatizer_version is None else str(lemmatizer_version)
    value = "\x1f".join((
        language_code,
        lemmatizer_name,
        version,
        str(DISTINCTIVE_RULES_VERSION),
    ))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _filtered_counts(
    rows: Iterable[tuple[object, object, object]],
    language: str,
) -> dict[str, tuple[str, int]]:
    stopwords = stopwords_for_language(language)
    counts: dict[str, list[object]] = {}
    for raw_lemma, raw_form, raw_count in rows:
        lemma = normalize_term(raw_lemma)
        form = normalize_term(raw_form)
        if len(form) < 2 or form in stopwords:
            continue
        key = term_hash(lemma)
        entry = counts.get(key)
        if entry is None:
            counts[key] = [lemma, int(raw_count)]
        else:
            entry[1] = int(entry[1]) + int(raw_count)
    return {
        key: (str(entry[0]), int(entry[1]))
        for key, entry in counts.items()
        if int(entry[1]) > 0
    }


def contribution_from_terms(
    *,
    language_code: str,
    lemmatizer_name: str,
    lemmatizer_version: str | None,
    total_words: int,
    terms: list[dict],
) -> BaselineContribution:
    """Build a contribution from the normalized lexical index of a new run."""
    stopwords = stopwords_for_language(language_code)
    lemmas: dict[str, tuple[str, int]] = {}
    for item in terms:
        lemma = normalize_term(item.get("lemma", ""))
        if not lemma:
            continue
        count = 0
        for form, form_count in (item.get("forms") or {}).items():
            form = normalize_term(form)
            if len(form) >= 2 and form not in stopwords:
                count += int(form_count)
        if count > 0:
            key = term_hash(lemma)
            existing = lemmas.get(key)
            lemmas[key] = (lemma, count + (existing[1] if existing else 0))
    return BaselineContribution(
        language_code=language_code,
        lemmatizer_name=lemmatizer_name,
        lemmatizer_version=lemmatizer_version,
        total_words=int(total_words),
        lemmas=lemmas,
    )


def load_run_contribution(session: Session, run: AnalysisRun) -> BaselineContribution:
    """Read a retained run's filtered counts before it is replaced."""
    rows = session.execute(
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
    return BaselineContribution(
        language_code=run.language_code,
        lemmatizer_name=run.lemmatizer_name,
        lemmatizer_version=run.lemmatizer_version,
        total_words=int(run.total_words),
        lemmas=_filtered_counts(rows, run.language_code),
    )


def get_distinctive_baseline(
    session: Session,
    language_code: str,
    lemmatizer_name: str,
    lemmatizer_version: str | None,
) -> DistinctiveBaseline | None:
    return session.scalar(
        select(DistinctiveBaseline).where(
            DistinctiveBaseline.group_hash
            == baseline_group_hash(language_code, lemmatizer_name, lemmatizer_version)
        )
    )


def baseline_word_statistics(
    session: Session,
    baseline_id: int,
    lemma_hashes: Iterable[str],
) -> dict[str, tuple[int, float]]:
    values = list(dict.fromkeys(lemma_hashes))
    result: dict[str, tuple[int, float]] = {}
    for start in range(0, len(values), 400):
        rows = session.execute(
            select(
                DistinctiveBaselineWord.lemma_hash,
                DistinctiveBaselineWord.containing_books,
                DistinctiveBaselineWord.rate_sum,
            ).where(
                DistinctiveBaselineWord.baseline_id == baseline_id,
                DistinctiveBaselineWord.lemma_hash.in_(values[start:start + 400]),
            )
        ).all()
        for lemma_hash, containing_books, rate_sum in rows:
            result[str(lemma_hash)] = (int(containing_books), float(rate_sum))
    return result


def _upsert_word_rows(session: Session, rows: list[dict]) -> None:
    if not rows:
        return
    dialect = session.get_bind().dialect.name
    if dialect in {"mysql", "mariadb"}:
        from sqlalchemy.dialects.mysql import insert as mysql_insert

        statement = mysql_insert(DistinctiveBaselineWord).values(rows)
        statement = statement.on_duplicate_key_update(
            containing_books=(
                DistinctiveBaselineWord.containing_books
                + statement.inserted.containing_books
            ),
            rate_sum=DistinctiveBaselineWord.rate_sum + statement.inserted.rate_sum,
        )
        session.execute(statement)
        return
    if dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        statement = sqlite_insert(DistinctiveBaselineWord).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[
                DistinctiveBaselineWord.baseline_id,
                DistinctiveBaselineWord.lemma_hash,
            ],
            set_={
                "containing_books": (
                    DistinctiveBaselineWord.containing_books
                    + statement.excluded.containing_books
                ),
                "rate_sum": (
                    DistinctiveBaselineWord.rate_sum + statement.excluded.rate_sum
                ),
            },
        )
        session.execute(statement)
        return
    raise RuntimeError(f"Distinctive baselines are unsupported on {dialect}.")


def apply_distinctive_contribution(
    session: Session,
    contribution: BaselineContribution,
    direction: int,
) -> None:
    """Add or remove one run's contribution from its shared baseline."""
    if contribution.total_words <= 0 or direction not in {-1, 1}:
        return
    group_hash = baseline_group_hash(
        contribution.language_code,
        contribution.lemmatizer_name,
        contribution.lemmatizer_version,
    )
    baseline = session.scalar(
        select(DistinctiveBaseline).where(DistinctiveBaseline.group_hash == group_hash)
    )
    if baseline is None:
        if direction < 0:
            # Nothing was recorded for this group (for example after a rules
            # version change), so there is no contribution to remove.
            return
        baseline = DistinctiveBaseline(
            group_hash=group_hash,
            language_code=contribution.language_code,
            lemmatizer_name=contribution.lemmatizer_name,
            lemmatizer_version=contribution.lemmatizer_version,
            rules_version=DISTINCTIVE_RULES_VERSION,
            book_count=0,
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        session.add(baseline)
        session.flush()

    baseline.book_count += direction
    baseline.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = [
        {
            "baseline_id": baseline.id,
            "lemma_hash": lemma_hash,
            "lemma": lemma,
            "containing_books": direction,
            "rate_sum": direction * count / contribution.total_words * 10_000,
        }
        for lemma_hash, (lemma, count) in contribution.lemmas.items()
        if count > 0
    ]
    for start in range(0, len(rows), BASELINE_BATCH_SIZE):
        _upsert_word_rows(session, rows[start:start + BASELINE_BATCH_SIZE])


def cleanup_distinctive_baselines(session: Session) -> None:
    session.execute(
        delete(DistinctiveBaselineWord)
        .where(DistinctiveBaselineWord.containing_books <= 0)
        .execution_options(synchronize_session=False)
    )
    session.execute(
        delete(DistinctiveBaseline)
        .where(DistinctiveBaseline.book_count <= 0)
        .execution_options(synchronize_session=False)
    )


def rebuild_distinctive_baselines(
    session: Session,
    progress_callback: Callable[[int, int], None] | None = None,
) -> dict:
    """Recompute all shared baselines from retained saved analyses.

    Rebuilds accumulate each group in memory and insert final rows in bulk;
    unlike incremental saves, they do not need per-book upserts.
    """
    session.execute(
        delete(DistinctiveBaselineWord).execution_options(synchronize_session=False)
    )
    session.execute(
        delete(DistinctiveBaseline).execution_options(synchronize_session=False)
    )
    session.flush()

    runs = session.scalars(
        select(AnalysisRun)
        .order_by(
            AnalysisRun.grimmory_book_id,
            AnalysisRun.created_at.desc(),
            AnalysisRun.id.desc(),
        )
    ).all()
    latest_runs: dict[str, AnalysisRun] = {}
    for run in runs:
        latest_runs.setdefault(run.grimmory_book_id, run)
    # Select newest per book first; a newer unusable run must not fall back to
    # an older positive run.
    runs = [run for run in latest_runs.values() if run.total_words > 0]
    groups: dict[str, list[AnalysisRun]] = {}
    for run in runs:
        groups.setdefault(
            baseline_group_hash(
                run.language_code, run.lemmatizer_name, run.lemmatizer_version
            ),
            [],
        ).append(run)

    total = len(runs)
    processed = 0
    if progress_callback is not None:
        progress_callback(0, total)
    for group_runs in groups.values():
        first = group_runs[0]
        baseline = DistinctiveBaseline(
            group_hash=baseline_group_hash(
                first.language_code, first.lemmatizer_name, first.lemmatizer_version
            ),
            language_code=first.language_code,
            lemmatizer_name=first.lemmatizer_name,
            lemmatizer_version=first.lemmatizer_version,
            rules_version=DISTINCTIVE_RULES_VERSION,
            book_count=len(group_runs),
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        session.add(baseline)
        session.flush()

        lemmas: dict[str, list] = {}
        for run in group_runs:
            contribution = load_run_contribution(session, run)
            for lemma_hash, (lemma, count) in contribution.lemmas.items():
                entry = lemmas.get(lemma_hash)
                rate = count / contribution.total_words * 10_000
                if entry is None:
                    lemmas[lemma_hash] = [lemma, 1, rate]
                else:
                    entry[1] += 1
                    entry[2] += rate
            processed += 1
            if progress_callback is not None:
                progress_callback(processed, total)

        rows = [
            {
                "baseline_id": baseline.id,
                "lemma_hash": lemma_hash,
                "lemma": entry[0],
                "containing_books": entry[1],
                "rate_sum": entry[2],
            }
            for lemma_hash, entry in lemmas.items()
        ]
        for start in range(0, len(rows), 2000):
            session.execute(insert(DistinctiveBaselineWord), rows[start:start + 2000])
        session.flush()

    return {
        "books": total,
        "baselines": int(session.scalar(
            select(func.count()).select_from(DistinctiveBaseline)
        ) or 0),
        "lemmas": int(session.scalar(
            select(func.count()).select_from(DistinctiveBaselineWord)
        ) or 0),
    }
