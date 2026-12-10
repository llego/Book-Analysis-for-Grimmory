"""Read-only dictionary definitions imported into the companion schema."""

from __future__ import annotations

import logging

from sqlalchemy import case, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from storage.models import DictionaryEntry, DictionarySource
from storage.normalization import normalize_term, term_hash


logger = logging.getLogger("storage.dictionary")

MAX_SENSES = 12
SOURCE_LABELS = {
    "oewn": "Open English WordNet",
    "wordnet": "WordNet",
    "sv.wiktionary": "Swedish Wiktionary",
    "fi.wiktionary": "Finnish Wiktionary",
}


def _unavailable(reason: str) -> dict:
    return {
        "available": False,
        "reason": reason,
        "source": None,
        "senses": [],
        "truncated": False,
    }


def get_definitions(
    session: Session,
    language: str,
    lemma_hash: str,
    *,
    preferred_pos: list[str] | tuple[str, ...] = (),
    limit: int = MAX_SENSES,
) -> dict:
    """Return ordered senses for one normalized lemma from the bundled dictionary."""
    if not lemma_hash:
        return _unavailable("No lemma hash was supplied.")
    try:
        source = session.execute(
            select(DictionarySource).where(
                DictionarySource.language_code == language
            )
        ).scalar_one_or_none()
        if source is None:
            return _unavailable("No definition data is imported for this language.")
        rows = session.execute(
            select(
                DictionaryEntry.pos,
                DictionaryEntry.sense_rank,
                DictionaryEntry.definition,
                DictionaryEntry.examples,
                DictionaryEntry.synonyms,
                DictionaryEntry.source_url,
            )
            .where(
                DictionaryEntry.language_code == language,
                DictionaryEntry.lemma_hash == lemma_hash,
            )
            .order_by(DictionaryEntry.pos, DictionaryEntry.sense_rank, DictionaryEntry.id)
            .limit(max(limit * 8, 64))
        ).all()
    except SQLAlchemyError:
        logger.warning(
            "Dictionary tables are unavailable; returning no definitions."
        )
        return _unavailable("Definition data is unavailable.")

    if not rows:
        return {
            "available": True,
            "reason": "No definition was found for this word in the bundled dictionary.",
            "source": _source_payload(source),
            "senses": [],
            "truncated": False,
        }

    preferred = {pos: index for index, pos in enumerate(preferred_pos)}
    ordered = sorted(
        rows,
        key=lambda row: (
            preferred.get(row.pos, len(preferred)),
            row.pos,
            row.sense_rank,
        ),
    )
    senses = [
        {
            "pos": row.pos,
            "definition": row.definition,
            "examples": row.examples or [],
            "synonyms": row.synonyms or [],
            "source_url": row.source_url,
        }
        for row in ordered[:limit]
    ]
    return {
        "available": True,
        "reason": None,
        "source": _source_payload(source),
        "senses": senses,
        "truncated": len(ordered) > limit,
    }


def list_dictionary_languages(session: Session) -> list[dict]:
    """Return imported dictionary languages for the Words tab."""
    try:
        rows = session.execute(
            select(
                DictionarySource.language_code,
                DictionarySource.name,
                DictionarySource.entry_count,
            ).order_by(DictionarySource.language_code)
        ).all()
    except SQLAlchemyError:
        logger.warning("Dictionary sources are unavailable; returning no languages.")
        return []
    return [
        {
            "language": row.language_code,
            "name": row.name,
            "entry_count": int(row.entry_count),
        }
        for row in rows
    ]


def get_dictionary_lemma_coverage(
    session: Session,
    language: str,
    lemmas: list[str] | tuple[str, ...],
) -> dict:
    """Return which normalized lemmas have entries in the bundled dictionary."""
    seen = set()
    normalized = []
    for lemma in lemmas:
        value = normalize_term(lemma).strip()
        if value and value not in seen:
            seen.add(value)
            normalized.append(value)
    normalized.sort()
    unavailable = {
        "available": False,
        "reason": None,
        "language": language,
        "source": None,
        "checked": len(normalized),
        "matched": 0,
        "lemmas": [],
    }
    try:
        source = session.execute(
            select(DictionarySource).where(
                DictionarySource.language_code == language
            )
        ).scalar_one_or_none()
        if source is None:
            return {
                **unavailable,
                "reason": "No definition data is imported for this language.",
            }
        hash_by_lemma = {lemma: term_hash(lemma) for lemma in normalized}
        matched_hashes = set()
        if hash_by_lemma:
            matched_hashes = set(
                session.execute(
                    select(DictionaryEntry.lemma_hash)
                    .where(
                        DictionaryEntry.language_code == language,
                        DictionaryEntry.lemma_hash.in_(
                            list(hash_by_lemma.values())
                        ),
                    )
                    .distinct()
                ).scalars()
            )
    except SQLAlchemyError:
        logger.warning(
            "Dictionary tables are unavailable; returning no lemma coverage."
        )
        return {**unavailable, "reason": "Dictionary data is unavailable."}

    matched = [
        lemma for lemma in normalized
        if hash_by_lemma[lemma] in matched_hashes
    ]
    return {
        "available": True,
        "reason": None,
        "language": language,
        "source": _source_payload(source),
        "checked": len(normalized),
        "matched": len(matched),
        "lemmas": matched,
    }


def search_dictionary_entries(
    session: Session,
    query: str,
    *,
    language: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Find dictionary entries by exact or prefix lemma."""
    normalized = normalize_term(query).strip()
    if len(normalized) < 2:
        return []
    if not 1 <= limit <= 50:
        raise ValueError("Search limit must be between 1 and 50.")
    if language is not None:
        languages = [language]
    else:
        try:
            languages = list(
                session.execute(
                    select(DictionarySource.language_code)
                ).scalars()
            )
        except SQLAlchemyError:
            logger.warning("Dictionary sources are unavailable; skipping definition search.")
            return []
    if not languages:
        return []

    # Exact matching stays available for two-letter words, but broad prefix
    # matching starts at three characters so short queries do not sweep large
    # dictionary ranges on every keystroke.
    match_clauses = [DictionaryEntry.lemma == normalized]
    if len(normalized) >= 3:
        match_clauses.append(
            DictionaryEntry.lemma.startswith(normalized, autoescape=True)
        )

    groups: dict[tuple[str, str], dict] = {}
    try:
        for code in languages:
            rows = session.execute(
                select(
                    DictionaryEntry.lemma,
                    DictionaryEntry.lemma_hash,
                    DictionaryEntry.pos,
                    DictionaryEntry.definition,
                )
                .where(
                    DictionaryEntry.language_code == code,
                    DictionaryEntry.sense_rank == 0,
                    or_(*match_clauses),
                )
                .order_by(
                    case((DictionaryEntry.lemma == normalized, 0), else_=1),
                    DictionaryEntry.lemma,
                    DictionaryEntry.pos,
                )
                .limit(limit * 12)
            ).all()
            for row in rows:
                key = (code, row.lemma_hash)
                group = groups.setdefault(key, {
                    "language": code,
                    "lemma": row.lemma,
                    "lemma_hash": row.lemma_hash,
                    "parts_of_speech": set(),
                    "definition_preview": None,
                    "exact": False,
                })
                group["parts_of_speech"].add(row.pos)
                if group["definition_preview"] is None:
                    group["definition_preview"] = row.definition
                if row.lemma == normalized:
                    group["exact"] = True
    except SQLAlchemyError:
        logger.warning("Dictionary search is unavailable; returning no definitions.")
        return []

    results = []
    for group in groups.values():
        preview = str(group["definition_preview"] or "").strip()
        if len(preview) > 240:
            preview = preview[:240].rstrip() + "…"
        results.append({
            "lemma": group["lemma"],
            "language": group["language"],
            "lemma_hash": group["lemma_hash"],
            "parts_of_speech": sorted(group["parts_of_speech"]),
            "occurrences": 0,
            "book_count": 0,
            "match": "lemma",
            "matched_form": None,
            "in_library": False,
            "definition_only": True,
            "definition_preview": preview,
            # Exact dictionary entries can compete with saved matches, but
            # prefix-only dictionary entries sort after every saved match so
            # they do not push analyzed words out of a capped result list.
            "_match_rank": 0 if group["exact"] else 6,
        })
    results.sort(key=lambda item: (
        item["_match_rank"],
        item["lemma"],
        item["language"],
    ))
    return results[:limit]


def _source_payload(source: DictionarySource) -> dict:
    return {
        "name": source.name,
        "label": SOURCE_LABELS.get(source.name, source.name),
        "version": source.version,
        "license": source.license,
        "license_url": source.license_url,
        "url": source.source_url,
        "entry_count": source.entry_count,
    }
