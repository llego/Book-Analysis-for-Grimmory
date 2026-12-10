"""Read-only lemma search and per-word statistics for saved analyses."""

from collections import Counter, defaultdict
from collections.abc import Callable
from math import log10
from statistics import median

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from analyzer.language import normalize_language_code, stopwords_for_language
from storage.distinctive import (
    MIN_DISTINCTIVE_LIFT,
    MIN_DISTINCTIVE_OCCURRENCES,
    MIN_DISTINCTIVE_PEER_BOOKS,
    baseline_group_hash,
    distinctiveness_stats,
    normalize_term,
    term_hash,
)
from storage.models import (
    AnalysisRun,
    BookWord,
    BookWordForm,
    DistinctiveBaseline,
    DistinctiveBaselineWord,
    Word,
    WordForm,
)
from storage.dictionary import get_definitions, search_dictionary_entries


def _latest_runs_subquery():
    """Select the newest saved run for each Grimmory book."""
    return select(
        AnalysisRun.id.label("id"),
        func.row_number().over(
            partition_by=AnalysisRun.grimmory_book_id,
            order_by=(AnalysisRun.created_at.desc(), AnalysisRun.id.desc()),
        ).label("position"),
    ).subquery("word_index_latest_runs")


def _library_zipf_score(frequency_per_million: float) -> float | None:
    """Convert a per-million library rate to the per-billion Zipf scale."""
    if frequency_per_million <= 0:
        return None
    return round(log10(frequency_per_million) + 3, 2)


def _candidate_rank(lemma: str, query: str) -> int:
    if lemma == query:
        return 0
    if lemma.startswith(query):
        return 1
    return 4


def _form_rank(form: str, query: str) -> int:
    if form == query:
        return 2
    if form.startswith(query):
        return 3
    return 5


def _form_match_label(rank: int) -> str:
    return "lemma" if rank in {0, 1, 4} else "form"


def search_words(
    session: Session,
    query: str,
    *,
    language: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Search saved lemmas/forms and imported dictionary lemmas."""
    normalized = normalize_term(query).strip()
    if len(normalized) < 2:
        return []
    if not 1 <= limit <= 50:
        raise ValueError("Search limit must be between 1 and 50.")
    if language is not None:
        language = normalize_language_code(language)

    lemma_query = (
        select(
            Word.id,
            Word.language_code,
            Word.lemma,
            Word.lemma_hash,
            Word.pos,
        )
        .where(Word.lemma.contains(normalized, autoescape=True))
    )
    if language is not None:
        lemma_query = lemma_query.where(Word.language_code == language)
    lemma_rows = session.execute(
        lemma_query
        .order_by(
            case(
                (Word.lemma == normalized, 0),
                (Word.lemma.startswith(normalized, autoescape=True), 1),
                else_=2,
            ),
            Word.lemma,
            Word.pos,
        )
        .limit(limit * 25)
    ).all()

    form_query = (
        select(
            Word.id,
            Word.language_code,
            Word.lemma,
            Word.lemma_hash,
            Word.pos,
            WordForm.normalized_form.label("matched_form"),
        )
        .select_from(Word)
        .join(WordForm, WordForm.word_id == Word.id)
        .where(WordForm.normalized_form.contains(normalized, autoescape=True))
    )
    if language is not None:
        form_query = form_query.where(Word.language_code == language)
    form_rows = session.execute(
        form_query
        .order_by(
            case(
                (WordForm.normalized_form == normalized, 0),
                (WordForm.normalized_form.startswith(normalized, autoescape=True), 1),
                else_=2,
            ),
            Word.lemma,
            WordForm.normalized_form,
        )
        .limit(limit * 40)
    ).all()

    best_matches: dict[int, dict] = {}
    for row in lemma_rows:
        rank = _candidate_rank(row.lemma, normalized)
        best_matches[row.id] = {
            "language": row.language_code,
            "lemma": row.lemma,
            "lemma_hash": row.lemma_hash,
            "pos": row.pos,
            "match_rank": rank,
            "matched_form": None,
        }
    for row in form_rows:
        rank = _form_rank(row.matched_form, normalized)
        existing = best_matches.get(row.id)
        if existing is not None and existing["match_rank"] <= rank:
            continue
        best_matches[row.id] = {
            "language": row.language_code,
            "lemma": row.lemma,
            "lemma_hash": row.lemma_hash,
            "pos": row.pos,
            "match_rank": rank,
            "matched_form": row.matched_form,
        }

    if not best_matches:
        return _merge_dictionary_results(session, [], normalized, language, limit)

    groups: dict[tuple[str, str], dict] = {}
    grouped_word_ids: set[int] = set()
    for word_id, match in best_matches.items():
        key = (match["language"], match["lemma_hash"])
        group = groups.setdefault(key, {
            "language": match["language"],
            "lemma": match["lemma"],
            "lemma_hash": match["lemma_hash"],
            "match_rank": match["match_rank"],
            "matched_form": match["matched_form"],
            "parts_of_speech": set(),
            "word_ids": [],
        })
        group["word_ids"].append(word_id)
        grouped_word_ids.add(word_id)
        if match["match_rank"] < group["match_rank"]:
            group["match_rank"] = match["match_rank"]
            group["matched_form"] = match["matched_form"]

    # Counts cover every part of speech for a matched lemma, not just the
    # candidates that happened to match the substring. Only forms that occur
    # in a latest run contribute parts of speech, so removed analyses cannot
    # leave misleading POS labels behind.
    group_filters = [
        and_(
            Word.language_code == group["language"],
            Word.lemma_hash == group["lemma_hash"],
        )
        for group in groups.values()
    ]
    latest_runs = _latest_runs_subquery()
    for row in session.execute(
        select(
            Word.id,
            Word.language_code,
            Word.lemma_hash,
            Word.pos,
        )
        .select_from(Word)
        .join(BookWord, BookWord.word_id == Word.id)
        .join(AnalysisRun, AnalysisRun.id == BookWord.analysis_run_id)
        .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
        .where(
            latest_runs.c.position == 1,
            or_(*group_filters),
        )
        .distinct()
    ).all():
        group = groups[(row.language_code, row.lemma_hash)]
        group["parts_of_speech"].add(row.pos)
        if row.id not in grouped_word_ids:
            group["word_ids"].append(row.id)
            grouped_word_ids.add(row.id)

    aggregate_query = (
        select(
            Word.language_code,
            Word.lemma_hash,
            func.sum(BookWord.occurrences).label("occurrences"),
            func.count(func.distinct(BookWord.analysis_run_id)).label("book_count"),
        )
        .select_from(Word)
        .join(BookWord, BookWord.word_id == Word.id)
        .join(AnalysisRun, AnalysisRun.id == BookWord.analysis_run_id)
        .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
        .where(latest_runs.c.position == 1)
        .where(Word.id.in_(grouped_word_ids))
    )
    if language is not None:
        aggregate_query = aggregate_query.where(Word.language_code == language)
    aggregates = {
        (row.language_code, row.lemma_hash): row
        for row in session.execute(
            aggregate_query.group_by(
                Word.language_code,
                Word.lemma_hash,
            )
        ).all()
    }

    results = []
    for key, group in groups.items():
        row = aggregates.get(key)
        if row is None:
            continue
        results.append({
            "lemma": group["lemma"],
            "language": group["language"],
            "lemma_hash": group["lemma_hash"],
            "parts_of_speech": sorted(group["parts_of_speech"]),
            "occurrences": int(row.occurrences),
            "book_count": int(row.book_count),
            "match": _form_match_label(group["match_rank"]),
            "matched_form": group["matched_form"],
            "in_library": True,
            "definition_only": False,
            "_match_rank": group["match_rank"],
        })

    return _merge_dictionary_results(session, results, normalized, language, limit)


def _merge_dictionary_results(
    session: Session,
    results: list[dict],
    normalized: str,
    language: str | None,
    limit: int,
) -> list[dict]:
    """Merge saved and dictionary matches into one sorted, capped result list."""
    saved_keys = {
        (item["language"], item["lemma_hash"])
        for item in results
    }
    for item in search_dictionary_entries(
        session,
        normalized,
        language=language,
        limit=limit,
    ):
        key = (item["language"], item["lemma_hash"])
        if key in saved_keys:
            continue
        results.append(item)
    # Saved rows win ties at the same match rank, so a dictionary row cannot
    # push an analyzed word out of a capped result list at equal rank. Exact
    # dictionary entries can still compete at rank 0; prefix-only entries use
    # rank 6, after every saved match rank.
    results.sort(key=lambda item: (
        item["_match_rank"],
        not item["in_library"],
        -item["occurrences"],
        item["lemma"],
        item["language"],
    ))
    for item in results:
        del item["_match_rank"]
    return results[:limit]


def _latest_run_rows(session: Session, language: str):
    latest_runs = _latest_runs_subquery()
    return session.execute(
        select(
            AnalysisRun.id,
            AnalysisRun.grimmory_book_id,
            AnalysisRun.title,
            AnalysisRun.author_display,
            AnalysisRun.language_code,
            AnalysisRun.lemmatizer_name,
            AnalysisRun.lemmatizer_version,
            AnalysisRun.total_words,
            AnalysisRun.created_at,
        )
        .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
        .where(
            latest_runs.c.position == 1,
            AnalysisRun.language_code == language,
            AnalysisRun.total_words > 0,
        )
        .order_by(AnalysisRun.title, AnalysisRun.grimmory_book_id)
    ).all()


def _cohort_label(name: str, version: str | None) -> str:
    return f"{name} {version}".strip() if version else str(name)


def _form_list(
    forms: dict[str, int],
    *,
    stopwords: set[str],
    book_counts: dict[str, int] | None = None,
    limit: int | None = None,
) -> tuple[list[dict], bool]:
    ordered = sorted(forms.items(), key=lambda item: (-item[1], item[0]))
    truncated = limit is not None and len(ordered) > limit
    if limit is not None:
        ordered = ordered[:limit]
    forms = []
    for form, count in ordered:
        entry = {
            "form": form,
            "count": int(count),
            "eligible": len(form) >= 2 and form not in stopwords,
        }
        if book_counts is not None:
            entry["book_count"] = int(book_counts.get(form, 0))
        forms.append(entry)
    return forms, truncated


def _distinctiveness_summary(books: list[dict], cohorts: list[str]) -> dict:
    statuses = Counter(book["comparison_status"] for book in books)
    comparable = [book for book in books if book["comparison_status"] == "available"]
    distinctive = [book for book in comparable if book["distinctive"]]
    max_lift_book = max(
        distinctive,
        key=lambda book: book["lift"] or 0,
        default=None,
    )

    if comparable:
        status = "available"
        reason = None
    elif statuses.get("insufficient_peers"):
        status = "insufficient_peers"
        reason = (
            "Distinctive filtering needs at least "
            f"{MIN_DISTINCTIVE_PEER_BOOKS} other analyzed books with the same "
            "language and lemmatizer."
        )
    elif statuses.get("filtered"):
        status = "filtered"
        reason = (
            "This lemma's forms are filtered as stopwords or are too short, "
            "so distinctiveness is not evaluated."
        )
    elif statuses.get("no_baseline") or statuses.get("no_baseline_data"):
        status = "no_baseline"
        reason = (
            "Distinctive word data has not been prepared for this language "
            "and lemmatizer. Rebuild distinctive word data to compare it."
        )
    else:
        status = "unavailable"
        reason = "Distinctiveness is unavailable for the containing books."

    return {
        "status": status,
        "reason": reason,
        "comparable_books": len(comparable),
        "distinctive_books": len(distinctive),
        "filtered_books": statuses.get("filtered", 0),
        "insufficient_peer_books": statuses.get("insufficient_peers", 0),
        "unprepared_books": (
            statuses.get("no_baseline", 0) + statuses.get("no_baseline_data", 0)
        ),
        "minimum_occurrences": MIN_DISTINCTIVE_OCCURRENCES,
        "minimum_lift": MIN_DISTINCTIVE_LIFT,
        "minimum_peer_books": MIN_DISTINCTIVE_PEER_BOOKS,
        "cohorts": cohorts,
        "max_lift": max_lift_book["lift"] if max_lift_book else None,
        "max_lift_book": max_lift_book["title"] if max_lift_book else None,
    }


def library_word_index(session: Session, language: str) -> dict:
    """Rank every saved lemma in one language by its latest token count.

    Aggregating by ``word_id`` first avoids a per-token join to ``word``; the
    much smaller word metadata table maps the results to lemma hashes.
    """
    language = normalize_language_code(language)
    latest_runs = _latest_runs_subquery()
    totals = {
        int(row.word_id): int(row.occurrences)
        for row in session.execute(
            select(
                BookWord.word_id,
                func.sum(BookWord.occurrences).label("occurrences"),
            )
            .join(AnalysisRun, AnalysisRun.id == BookWord.analysis_run_id)
            .join(latest_runs, latest_runs.c.id == AnalysisRun.id)
            .where(
                latest_runs.c.position == 1,
                AnalysisRun.language_code == language,
            )
            .group_by(BookWord.word_id)
        ).all()
    }
    hashes = {
        row.id: row.lemma_hash
        for row in session.execute(
            select(Word.id, Word.lemma_hash).where(
                Word.language_code == language
            )
        ).all()
    }
    by_lemma: defaultdict[str, int] = defaultdict(int)
    for word_id, occurrences in totals.items():
        lemma_hash = hashes.get(word_id)
        if lemma_hash is not None:
            by_lemma[lemma_hash] += occurrences
    ordered = sorted(
        by_lemma.items(),
        key=lambda item: (-item[1], item[0]),
    )
    return {
        "ranks": {
            lemma_hash: rank
            for rank, (lemma_hash, _occurrences) in enumerate(ordered, 1)
        },
        "total_tokens": sum(occurrences for _hash, occurrences in ordered),
        "unique_lemmas": len(ordered),
    }


def get_word_profile(
    session: Session,
    language: str,
    lemma: str,
    *,
    library_index_loader: Callable[[str], dict] | None = None,
) -> dict | None:
    """Return analyzed statistics or a definition-only profile for a lemma."""
    profile = _analyzed_word_profile(
        session,
        language,
        lemma,
        library_index_loader=library_index_loader,
    )
    if profile is not None:
        return profile
    return _definition_only_profile(session, language, lemma)


def _definition_only_profile(
    session: Session,
    language: str,
    lemma: str,
) -> dict | None:
    """Return a dictionary entry when no saved analysis contains the lemma."""
    normalized_language = normalize_language_code(language)
    normalized_lemma = normalize_term(lemma).strip()
    if not normalized_lemma:
        return None
    definitions = get_definitions(
        session,
        normalized_language,
        term_hash(normalized_lemma),
    )
    if not definitions.get("available") or not definitions.get("senses"):
        return None
    return {
        "lemma": normalized_lemma,
        "language": normalized_language,
        "in_library": False,
        "definition_only": True,
        "definitions": definitions,
    }


def _analyzed_word_profile(
    session: Session,
    language: str,
    lemma: str,
    *,
    library_index_loader: Callable[[str], dict] | None = None,
) -> dict | None:
    """Return saved statistics for one canonical lemma in one language."""
    language = normalize_language_code(language)
    normalized = normalize_term(lemma).strip()
    if not normalized:
        return None
    lemma_hash = term_hash(normalized)

    word_rows = session.execute(
        select(Word.id, Word.lemma, Word.pos)
        .where(
            Word.language_code == language,
            Word.lemma_hash == lemma_hash,
        )
        .order_by(Word.pos)
    ).all()
    if not word_rows:
        return None
    display_lemma = word_rows[0].lemma
    word_ids = [row.id for row in word_rows]

    runs = _latest_run_rows(session, language)
    if not runs:
        return None
    run_ids = [run.id for run in runs]
    run_by_id = {run.id: run for run in runs}
    library_books = len(runs)
    stopwords = stopwords_for_language(language)

    raw_by_run: dict[str, int] = defaultdict(int)
    pos_totals: dict[str, int] = defaultdict(int)
    for row in session.execute(
        select(
            BookWord.analysis_run_id,
            Word.pos,
            func.sum(BookWord.occurrences).label("occurrences"),
        )
        .select_from(BookWord)
        .join(Word, Word.id == BookWord.word_id)
        .where(
            BookWord.word_id.in_(word_ids),
            BookWord.analysis_run_id.in_(run_ids),
        )
        .group_by(BookWord.analysis_run_id, Word.pos)
    ).all():
        occurrences = int(row.occurrences)
        raw_by_run[row.analysis_run_id] += occurrences
        pos_totals[row.pos] += occurrences

    word_form_names = {
        row.id: row.normalized_form
        for row in session.execute(
            select(WordForm.id, WordForm.normalized_form).where(
                WordForm.word_id.in_(word_ids)
            )
        ).all()
    }
    forms_by_run: dict[str, dict[str, int]] = defaultdict(dict)
    form_books: dict[str, set[str]] = defaultdict(set)
    all_forms: dict[str, int] = defaultdict(int)
    eligible_by_run: dict[str, int] = defaultdict(int)
    if word_form_names:
        for row in session.execute(
            select(
                BookWordForm.analysis_run_id,
                BookWordForm.word_form_id,
                func.sum(BookWordForm.occurrences).label("occurrences"),
            )
            .where(
                BookWordForm.word_form_id.in_(word_form_names),
                BookWordForm.analysis_run_id.in_(run_ids),
            )
            .group_by(
                BookWordForm.analysis_run_id,
                BookWordForm.word_form_id,
            )
        ).all():
            occurrences = int(row.occurrences)
            form = word_form_names[row.word_form_id]
            forms_by_run[row.analysis_run_id][form] = (
                forms_by_run[row.analysis_run_id].get(form, 0) + occurrences
            )
            form_books[form].add(row.analysis_run_id)
            all_forms[form] += occurrences
            if len(form) >= 2 and form not in stopwords:
                eligible_by_run[row.analysis_run_id] += occurrences

    library_index = (
        library_index_loader(language)
        if library_index_loader is not None
        else library_word_index(session, language)
    )
    total_tokens = int(library_index["total_tokens"])
    unique_lemmas = int(library_index["unique_lemmas"])
    library_rank = library_index["ranks"].get(lemma_hash)
    if library_rank is None:
        return None
    selected_occurrences = sum(raw_by_run.values())

    group_hashes = {
        baseline_group_hash(
            run.language_code,
            run.lemmatizer_name,
            run.lemmatizer_version,
        )
        for run in runs
    }
    baselines = {
        row.group_hash: row
        for row in session.execute(
            select(
                DistinctiveBaseline.group_hash,
                DistinctiveBaseline.id,
                DistinctiveBaseline.book_count,
            ).where(DistinctiveBaseline.group_hash.in_(group_hashes))
        ).all()
    }
    baseline_ids = [row.id for row in baselines.values()]
    baseline_words = {}
    if baseline_ids:
        baseline_words = {
            (row.baseline_id, row.lemma_hash): row
            for row in session.execute(
                select(
                    DistinctiveBaselineWord.baseline_id,
                    DistinctiveBaselineWord.lemma_hash,
                    DistinctiveBaselineWord.containing_books,
                    DistinctiveBaselineWord.rate_sum,
                ).where(
                    DistinctiveBaselineWord.baseline_id.in_(baseline_ids),
                    DistinctiveBaselineWord.lemma_hash == lemma_hash,
                )
            ).all()
        }

    books = []
    cohorts = set()
    for run_id, raw_count in raw_by_run.items():
        run = run_by_id.get(run_id)
        if run is None or raw_count <= 0:
            continue
        total_words = int(run.total_words)
        content_count = eligible_by_run.get(run_id, 0)
        cohort = _cohort_label(run.lemmatizer_name, run.lemmatizer_version)
        cohorts.add(cohort)
        group_hash = baseline_group_hash(
            run.language_code,
            run.lemmatizer_name,
            run.lemmatizer_version,
        )
        baseline = baselines.get(group_hash)
        peer_books = max(0, baseline.book_count - 1) if baseline else 0
        peer_stats = baseline_words.get((baseline.id, lemma_hash)) if baseline else None

        comparison_status = "available"
        stats = None
        if baseline is None:
            comparison_status = "no_baseline"
        elif peer_books < MIN_DISTINCTIVE_PEER_BOOKS:
            comparison_status = "insufficient_peers"
        elif content_count <= 0:
            comparison_status = "filtered"
        elif peer_stats is None:
            comparison_status = "no_baseline_data"
        else:
            stats = distinctiveness_stats(
                count=content_count,
                total_words=total_words,
                peer_rate_sum=float(peer_stats.rate_sum),
                peer_book_count=baseline.book_count,
                peer_containing_books=peer_stats.containing_books,
            )

        forms, forms_truncated = _form_list(
            forms_by_run.get(run_id, {}),
            stopwords=stopwords,
            limit=5,
        )
        books.append({
            "book_id": run.grimmory_book_id,
            "title": run.title,
            "author": run.author_display,
            "language": run.language_code,
            "created_at": f"{run.created_at.isoformat()}Z",
            "total_words": total_words,
            "occurrences": int(raw_count),
            "frequency_per_million": (
                round(raw_count / total_words * 1_000_000, 4)
                if total_words
                else 0.0
            ),
            "share_percentage": (
                round(raw_count / total_words * 100, 2)
                if total_words
                else 0.0
            ),
            "content_occurrences": int(content_count),
            "content_frequency_per_million": (
                round(content_count / total_words * 1_000_000, 4)
                if total_words
                else 0.0
            ),
            "forms": forms,
            "forms_truncated": forms_truncated,
            "cohort": cohort,
            "comparison_status": comparison_status,
            "peer_books": peer_books,
            "distinctive": bool(stats and stats["distinctive"]),
            "lift": stats["lift"] if stats else None,
            "peer_frequency_per_million": (
                round(stats["peer_rate_per_10000"] * 100, 4) if stats else None
            ),
            "peer_books_containing": (
                stats["peer_books_containing"] if stats else None
            ),
        })
    books.sort(key=lambda item: (
        -item["occurrences"],
        item["title"].casefold(),
        str(item["book_id"]),
    ))

    total_occurrences = sum(book["occurrences"] for book in books)
    content_occurrences = sum(book["content_occurrences"] for book in books)
    book_rates = [book["frequency_per_million"] for book in books]
    top_three = sum(
        book["occurrences"]
        for book in sorted(books, key=lambda item: -item["occurrences"])[:3]
    )
    forms, forms_truncated = _form_list(
        all_forms,
        stopwords=stopwords,
        book_counts={form: len(ids) for form, ids in form_books.items()},
        limit=100,
    )
    parts_of_speech = [
        {"pos": pos, "occurrences": int(count)}
        for pos, count in sorted(
            pos_totals.items(),
            key=lambda item: (-item[1], item[0]),
        )
    ]
    preferred_pos = [item["pos"] for item in parts_of_speech]
    frequency_per_million = (
        round(selected_occurrences / total_tokens * 1_000_000, 4)
        if total_tokens
        else 0.0
    )
    profile = {
        "lemma": display_lemma,
        "language": language,
        "in_library": True,
        "definition_only": False,
        "parts_of_speech": parts_of_speech,
        "forms": forms,
        "forms_truncated": forms_truncated,
        "books": books,
        "summary": {
            "book_count": len(books),
            "language_books": library_books,
            "coverage_percentage": (
                round(len(books) / library_books * 100, 2)
                if library_books
                else 0.0
            ),
            "total_occurrences": int(total_occurrences),
            "content_occurrences": int(content_occurrences),
            "content_frequency_per_million": (
                round(content_occurrences / total_tokens * 1_000_000, 4)
                if total_tokens
                else 0.0
            ),
            "median_book_frequency_per_million": (
                round(float(median(book_rates)), 4) if book_rates else 0.0
            ),
            "top_three_share_percentage": (
                round(top_three / total_occurrences * 100, 2)
                if total_occurrences
                else 0.0
            ),
            "library_rank": library_rank,
            "library_percentile": (
                round((unique_lemmas - library_rank) / unique_lemmas * 100, 2)
                if unique_lemmas
                else 0.0
            ),
            "frequency_per_million": frequency_per_million,
            "library_zipf_score": _library_zipf_score(frequency_per_million),
            "library_total_tokens": int(total_tokens),
            "unique_lemmas": unique_lemmas,
        },
        "distinctiveness": _distinctiveness_summary(
            books,
            sorted(cohorts),
        ),
    }
    profile["definitions"] = get_definitions(
        session,
        language,
        lemma_hash,
        preferred_pos=preferred_pos,
    )
    return profile
