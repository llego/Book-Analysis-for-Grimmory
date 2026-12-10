"""Run one Grimmory analysis and commit its result in the worker process."""

import asyncio
import hashlib
import logging
from collections.abc import Callable

from fastapi import HTTPException
from sqlalchemy.exc import DataError, IntegrityError

from analyzer.basic_stats import calculate_basic_statistics
from analyzer.book_parser import BookParser
from analyzer.frequency import calculate_word_frequencies
from storage.database import AnalysisDatabaseConfigurationError, get_analysis_repository


logger = logging.getLogger(__name__)
parser = BookParser()


async def perform_grimmory_book_analysis(
    book_id: int,
    client,
    progress_callback: Callable[[int, int], None] | None = None,
    *,
    library_item_id: int | None = None,
):
    """Download, analyze and atomically save one book without retaining its text."""
    book = await asyncio.to_thread(client.get_book, book_id)
    if not book["supported"]:
        raise HTTPException(status_code=422, detail="Only EPUB books can be analyzed.")

    try:
        repository = get_analysis_repository()
        await asyncio.to_thread(repository.check_connection)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Analysis database is unavailable or not migrated")
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is unavailable or not initialized.",
        ) from exc

    content = await asyncio.to_thread(client.download_book, book_id)
    try:
        parsed_book = await asyncio.to_thread(
            parser.parse_unencrypted_epub_bytes, content, str(book_id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not parse Grimmory book %s as EPUB", book_id)
        raise HTTPException(status_code=422, detail="The downloaded EPUB could not be parsed.") from exc

    parsed_book["title"] = book["title"] or parsed_book.get("title")
    parsed_book["author"] = book["author"] or parsed_book.get("author")
    parsed_book["language"] = book.get("language")

    try:
        stats, frequency = await asyncio.gather(
            asyncio.to_thread(calculate_basic_statistics, parsed_book),
            asyncio.to_thread(
                calculate_word_frequencies,
                parsed_book,
                filter_stopwords=True,
                min_length=2,
                limit=100,
            ),
        )
    except Exception as exc:
        logger.exception("Analysis failed for Grimmory book %s", book_id)
        raise HTTPException(status_code=500, detail="Book analysis failed.") from exc

    if "vocabulary_diversity" in frequency:
        stats["vocabulary_diversity"] = frequency["vocabulary_diversity"]
    if "word_rarity" in frequency:
        stats["word_rarity"] = frequency["word_rarity"]

    analysis_payload = {
        "statistics": stats,
        "frequencies": frequency.get("frequencies", []),
        "lemma_frequencies": frequency.get("lemma_frequencies", []),
        "lemmatizer": frequency.get("lemmatizer"),
    }
    source_sha256 = hashlib.sha256(content).hexdigest()
    try:
        persist_kwargs = {
            "book": book,
            "source_sha256": source_sha256,
            "analysis_payload": analysis_payload,
            "lexical_index": frequency.get("lexical_index", []),
        }
        if progress_callback is not None:
            persist_kwargs["progress_callback"] = progress_callback
        if library_item_id is not None:
            persist_kwargs["library_item_id"] = library_item_id
        analysis_run_id = await asyncio.to_thread(repository.persist_analysis, **persist_kwargs)
    except Exception as exc:
        logger.error(
            "Could not persist completed analysis for book %s (%s)", book_id, type(exc).__name__
        )
        if library_item_id is not None and isinstance(exc, (ValueError, TypeError, DataError, IntegrityError)):
            raise HTTPException(status_code=500, detail="Book analysis could not be saved.") from exc
        raise HTTPException(
            status_code=503,
            detail="Analysis completed but could not be saved to companion storage.",
        ) from exc

    return {
        "book": book,
        "analysis": analysis_payload,
        "analysis_run_id": analysis_run_id,
        "source_sha256": source_sha256,
        "persisted": True,
    }
