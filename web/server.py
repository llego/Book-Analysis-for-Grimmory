"""
FastAPI web server for the Gutenberg Ebook Analysis Platform.
All CPU-heavy endpoints run in asyncio.to_thread() to avoid blocking the event loop.
Error handling distinguishes user input errors (400) from bugs (500).
"""
import asyncio
import hashlib
import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from typing import Literal, Optional
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Query, UploadFile, File, Form, HTTPException, Response, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.exc import DataError, IntegrityError

from analyzer.basic_stats import calculate_basic_statistics
from analyzer.engine import EbookAnalysisEngine
from analyzer.frequency import calculate_word_frequencies
from analyzer.nltk_helper import normalize_language_code
from integrations.grimmory import GrimmoryClient, GrimmoryError, get_public_grimmory_url
from web.analysis_progress import AnalysisProgressStore
from web.library_analysis import LibraryAnalysisWorker
from storage.database import (
    AnalysisDatabaseConfigurationError,
    get_analysis_repository,
    get_database_overview_repository,
    get_library_job_repository,
)
from storage.database_overview import UnknownCompanionTable
from storage.library_jobs import ActiveLibraryAnalysisError
from web.distinctive_rebuild import DistinctiveRebuildStore

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")

analysis_execution_lock = asyncio.Lock()
maintenance_start_lock = asyncio.Lock()
distinctive_rebuild_store = DistinctiveRebuildStore()
distinctive_rebuild_task: asyncio.Task | None = None
library_worker: LibraryAnalysisWorker | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global analysis_execution_lock, maintenance_start_lock, distinctive_rebuild_store
    global distinctive_rebuild_task, library_worker
    # One Uvicorn process owns the worker and serializes all book analysis.
    analysis_execution_lock = asyncio.Lock()
    maintenance_start_lock = asyncio.Lock()
    distinctive_rebuild_store = DistinctiveRebuildStore()
    distinctive_rebuild_task = None
    library_worker = LibraryAnalysisWorker(
        repository=get_library_job_repository,
        client_factory=GrimmoryClient.from_env,
        analyze=_perform_grimmory_book_analysis,
        execution_lock=analysis_execution_lock,
    )
    task = asyncio.create_task(library_worker.run())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        library_worker = None


app = FastAPI(
    title="Grimmory Book Analysis",
    description="Read-only book analysis companion for Grimmory",
    version="0.1.0",
    lifespan=lifespan,
)

engine = EbookAnalysisEngine(cache_dir="data/books")
_grimmory_client: GrimmoryClient | None = None
analysis_progress_store = AnalysisProgressStore()

os.makedirs("web/static", exist_ok=True)
app.mount("/static", StaticFiles(directory="web/static"), name="static")


def get_grimmory_client() -> GrimmoryClient:
    """Create the server-side Grimmory client on first use."""
    global _grimmory_client
    if _grimmory_client is None:
        _grimmory_client = GrimmoryClient.from_env()
    return _grimmory_client


@app.exception_handler(GrimmoryError)
async def handle_grimmory_error(_request: Request, exc: GrimmoryError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


# ── Error helpers ──────────────────────────────────────────────────────────────

def _user_error(e: Exception) -> HTTPException:
    """Map ValueError/FileNotFoundError to 400; everything else to 500."""
    if isinstance(e, (ValueError, KeyError, FileNotFoundError)):
        raise HTTPException(status_code=400, detail=str(e))
    logger.exception("Unexpected server error")
    raise HTTPException(status_code=500, detail=f"Internal error: {type(e).__name__}: {e}")


# ── Static / index ─────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
@app.get("/books", response_class=HTMLResponse, include_in_schema=False)
@app.get("/books/{book_id:int}", response_class=HTMLResponse, include_in_schema=False)
@app.get("/rankings", response_class=HTMLResponse, include_in_schema=False)
@app.get("/words", response_class=HTMLResponse, include_in_schema=False)
@app.get("/library-analysis", response_class=HTMLResponse, include_in_schema=False)
@app.get("/database", response_class=HTMLResponse, include_in_schema=False)
async def serve_index():
    with open("web/static/index.html", "r", encoding="utf-8") as f:
        return f.read()


# ── Grimmory read-only integration ────────────────────────────────────────────

@app.get("/api/books")
async def list_grimmory_books(client: GrimmoryClient = Depends(get_grimmory_client)):
    books = await asyncio.to_thread(client.list_books)
    public_url = get_public_grimmory_url()
    author_ids = {}
    missing_author_names = {
        author["name"]
        for book in books
        for author in book.get("author_records", [])
        if author.get("id") is None
    }
    if public_url and missing_author_names:
        try:
            targets = await asyncio.to_thread(client.list_author_link_targets)
            author_ids = {name: author_id for name, author_id in targets.items() if name in missing_author_names}
        except GrimmoryError:
            logger.warning("Could not retrieve Grimmory authors for links; displaying plain names.")
    return {"books": books, "grimmory_public_url": public_url, "grimmory_author_ids": author_ids}


@app.get("/api/books/{book_id}")
async def get_grimmory_book(
    book_id: int,
    client: GrimmoryClient = Depends(get_grimmory_client),
):
    book = await asyncio.to_thread(client.get_book, book_id)
    return {"book": book}


@app.get("/api/books/{book_id}/cover")
async def get_grimmory_book_cover(
    book_id: int,
    client: GrimmoryClient = Depends(get_grimmory_client),
):
    content, media_type = await asyncio.to_thread(client.get_book_cover, book_id)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/analysis/progress/{request_id}")
async def get_analysis_progress(request_id: UUID):
    progress = analysis_progress_store.get(str(request_id))
    if progress is None:
        raise HTTPException(status_code=404, detail="Analysis progress was not found.")
    return progress


@app.post("/api/books/{book_id}/analyze")
async def analyze_grimmory_book(
    book_id: int,
    client: GrimmoryClient = Depends(get_grimmory_client),
    analysis_request_id: UUID | None = Header(default=None, alias="X-Analysis-Request-ID"),
):
    async with maintenance_start_lock:
        if distinctive_rebuild_store.is_running():
            raise HTTPException(
                status_code=409,
                detail="Distinctive word data is being rebuilt. Try again when it finishes.",
            )
        # Reserve the analysis slot before allowing a rebuild to start.
        await analysis_execution_lock.acquire()
    try:
        return await _analyze_grimmory_book_request(
            book_id, client, analysis_request_id, execution_lock_held=True
        )
    finally:
        analysis_execution_lock.release()


async def _analyze_grimmory_book_request(
    book_id: int,
    client: GrimmoryClient,
    analysis_request_id: UUID | None,
    *,
    execution_lock_held: bool = False,
):
    # Direct unit callers see FastAPI's Header marker as the Python default;
    # HTTP requests receive a parsed UUID here.
    if not isinstance(analysis_request_id, UUID):
        return await _analyze_grimmory_book(
            book_id, client, execution_lock_held=execution_lock_held
        )

    request_id = str(analysis_request_id)
    analysis_progress_store.start(request_id)
    succeeded = False
    try:
        result = await _analyze_grimmory_book(
            book_id,
            client,
            progress_callback=lambda completed, total: analysis_progress_store.report_saving(
                request_id, completed, total
            ),
            execution_lock_held=execution_lock_held,
        )
        succeeded = True
        return result
    finally:
        analysis_progress_store.finish(request_id, succeeded=succeeded)


async def _analyze_grimmory_book(
    book_id: int,
    client: GrimmoryClient,
    progress_callback: Callable[[int, int], None] | None = None,
    *,
    execution_lock_held: bool = False,
):
    if execution_lock_held:
        return await _perform_grimmory_book_analysis(book_id, client, progress_callback)
    async with analysis_execution_lock:
        return await _perform_grimmory_book_analysis(book_id, client, progress_callback)


async def _perform_grimmory_book_analysis(
    book_id: int,
    client: GrimmoryClient,
    progress_callback: Callable[[int, int], None] | None = None,
    *,
    library_item_id: int | None = None,
):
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
            engine.parser.parse_unencrypted_epub_bytes, content, str(book_id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not parse Grimmory book %s as EPUB", book_id)
        raise HTTPException(status_code=422, detail="The downloaded EPUB could not be parsed.") from exc

    # Grimmory metadata is authoritative for display; the EPUB metadata is used
    # only as a fallback when a Grimmory field is missing.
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
            "Could not persist completed analysis for book %s (%s)",
            book_id,
            type(exc).__name__,
        )
        if library_item_id is not None and isinstance(exc, (ValueError, TypeError, DataError, IntegrityError)):
            # A bad result or book-specific database constraint will not be
            # fixed by repeatedly waiting for storage. Fail this item and
            # allow the rest of the library to continue.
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


class LibraryAnalysisRequest(BaseModel):
    mode: Literal["new", "all"]


def _library_storage_error(exc: Exception) -> HTTPException:
    logger.warning("Library analysis storage unavailable (%s)", type(exc).__name__)
    return HTTPException(status_code=503, detail="Library analysis storage is unavailable or not initialized.")


def _require_library_request_marker(marker: str | None) -> None:
    # Cross-origin browser forms cannot set this header; cross-origin fetches
    # require a preflight that this same-origin app does not permit.
    if marker != "XMLHttpRequest":
        raise HTTPException(status_code=403, detail="A same-origin request is required.")


@app.get("/api/library-analysis")
async def get_library_analysis():
    try:
        batch = await asyncio.to_thread(get_library_job_repository().latest)
        return {"batch": batch}
    except Exception as exc:
        raise _library_storage_error(exc) from exc


async def _run_distinctive_rebuild() -> None:
    global distinctive_rebuild_task
    try:
        repository = get_analysis_repository()
        summary = await asyncio.to_thread(
            repository.rebuild_distinctive_stats,
            distinctive_rebuild_store.update,
        )
    except AnalysisDatabaseConfigurationError:
        logger.warning("Distinctive word rebuild has no configured analysis database")
        distinctive_rebuild_store.finish(
            succeeded=False,
            error="Analysis storage is not configured for the separate companion database.",
        )
    except Exception:
        logger.exception("Distinctive word rebuild failed")
        distinctive_rebuild_store.finish(
            succeeded=False,
            error="Distinctive word data could not be rebuilt.",
        )
    else:
        distinctive_rebuild_store.finish(succeeded=True, result=summary)
    finally:
        distinctive_rebuild_task = None


@app.get("/api/distinctive/rebuild")
async def get_distinctive_rebuild():
    return JSONResponse(
        distinctive_rebuild_store.get(),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/distinctive/rebuild", status_code=202)
async def start_distinctive_rebuild(
    marker: str | None = Header(default=None, alias="X-Requested-With"),
):
    global distinctive_rebuild_task
    _require_library_request_marker(marker)
    async with maintenance_start_lock:
        if distinctive_rebuild_store.is_running():
            raise HTTPException(status_code=409, detail="Distinctive word data is already being rebuilt.")
        try:
            active = await asyncio.to_thread(get_library_job_repository().active_work)
        except Exception as exc:
            raise _library_storage_error(exc) from exc
        if active is not None:
            raise HTTPException(
                status_code=409,
                detail="Library analysis is running. Try again when it finishes.",
            )
        if analysis_execution_lock.locked():
            raise HTTPException(
                status_code=409,
                detail="A book analysis is running. Try again when it finishes.",
            )
        if not distinctive_rebuild_store.start():
            raise HTTPException(status_code=409, detail="Distinctive word data is already being rebuilt.")
        distinctive_rebuild_task = asyncio.create_task(_run_distinctive_rebuild())
    return distinctive_rebuild_store.get()


@app.get("/api/database/overview")
async def get_database_overview():
    try:
        result = await asyncio.to_thread(get_database_overview_repository().overview)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except Exception as exc:
        logger.warning("Database overview unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Database overview is unavailable.") from exc


@app.get("/api/database/tables/{table_name}/sample")
async def get_database_table_sample(table_name: str):
    try:
        result = await asyncio.to_thread(get_database_overview_repository().sample, table_name)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except UnknownCompanionTable as exc:
        raise HTTPException(status_code=404, detail="Database table was not found.") from exc
    except Exception as exc:
        logger.warning("Database sample unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Database table preview is unavailable.") from exc


@app.post("/api/library-analysis", status_code=202)
async def start_library_analysis(
    request: LibraryAnalysisRequest,
    marker: str | None = Header(default=None, alias="X-Requested-With"),
):
    _require_library_request_marker(marker)
    async with maintenance_start_lock:
        if distinctive_rebuild_store.is_running():
            raise HTTPException(
                status_code=409,
                detail="Distinctive word data is being rebuilt. Try again when it finishes.",
            )
        try:
            repository = get_library_job_repository()
            batch_id = await asyncio.to_thread(repository.start, request.mode)
            batch = await asyncio.to_thread(repository.get, batch_id)
        except ActiveLibraryAnalysisError as exc:
            raise HTTPException(status_code=409, detail="Library analysis is already running.") from exc
        except Exception as exc:
            raise _library_storage_error(exc) from exc
    if library_worker is not None:
        library_worker.wake()
    return {"batch": batch}


@app.post("/api/library-analysis/{batch_id}/cancel")
async def cancel_library_analysis(
    batch_id: UUID,
    marker: str | None = Header(default=None, alias="X-Requested-With"),
):
    _require_library_request_marker(marker)
    try:
        repository = get_library_job_repository()
        found = await asyncio.to_thread(repository.cancel, str(batch_id))
        batch = await asyncio.to_thread(repository.get, str(batch_id)) if found else None
    except Exception as exc:
        raise _library_storage_error(exc) from exc
    if not found:
        raise HTTPException(status_code=404, detail="Library analysis was not found.")
    if library_worker is not None:
        library_worker.wake()
    return {"batch": batch}


@app.get("/api/library-analysis/{batch_id}/failures")
async def get_library_analysis_failures(
    batch_id: UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
):
    try:
        failures = await asyncio.to_thread(
            get_library_job_repository().failures, str(batch_id), offset, limit
        )
    except Exception as exc:
        raise _library_storage_error(exc) from exc
    if failures is None:
        raise HTTPException(status_code=404, detail="Library analysis was not found.")
    return {"failures": failures}


@app.get("/api/books/{book_id}/analysis/latest")
async def get_latest_saved_analysis(book_id: int):
    try:
        repository = get_analysis_repository()
        result = await asyncio.to_thread(repository.get_latest_analysis, book_id)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read saved analysis for book %s", book_id)
        raise HTTPException(
            status_code=503,
            detail="Saved analysis storage is unavailable or not initialized.",
        ) from exc
    return result or {"persisted": False}


@app.get("/api/analysis/books")
async def list_comparison_books():
    try:
        repository = get_analysis_repository()
        books = await asyncio.to_thread(repository.list_comparison_books)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read saved analyses for book comparison")
        raise HTTPException(
            status_code=503,
            detail="Saved analysis storage is unavailable or not initialized.",
        ) from exc
    return {"books": books}


@app.get("/api/books/{book_id}/zipf")
async def get_book_zipf(book_id: int):
    try:
        repository = get_analysis_repository()
        result = await asyncio.to_thread(repository.get_book_zipf, book_id)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read Zipf data for book %s", book_id)
        raise HTTPException(
            status_code=503,
            detail="Zipf distribution data is unavailable.",
        ) from exc
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No saved analysis is available for this book.",
        )
    return result


@app.get("/api/library/zipf")
async def get_library_zipf(
    language: Optional[str] = Query(None, min_length=1, max_length=32),
):
    try:
        repository = get_analysis_repository()
        if language is None:
            languages = await asyncio.to_thread(repository.list_zipf_languages)
            return {"languages": languages}
        return await asyncio.to_thread(
            repository.get_library_zipf,
            normalize_language_code(language),
        )
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read library Zipf data")
        raise HTTPException(
            status_code=503,
            detail="Library Zipf distribution data is unavailable.",
        ) from exc


@app.get("/api/words/search")
async def search_saved_words(
    q: str = Query(..., min_length=2, max_length=100),
    language: Optional[str] = Query(None, min_length=1, max_length=32),
    limit: int = Query(20, ge=1, le=50),
):
    try:
        repository = get_analysis_repository()
        results = await asyncio.to_thread(
            repository.search_words,
            q,
            language=normalize_language_code(language) if language else None,
            limit=limit,
        )
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not search saved words")
        raise HTTPException(
            status_code=503,
            detail="Saved word index data is unavailable.",
        ) from exc
    return {"results": results}


@app.get("/api/words/profile")
async def get_saved_word_profile(
    language: str = Query(..., min_length=1, max_length=32),
    lemma: str = Query(..., min_length=1, max_length=128),
):
    try:
        repository = get_analysis_repository()
        result = await asyncio.to_thread(
            repository.get_word_profile,
            normalize_language_code(language),
            lemma,
        )
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read saved word profile")
        raise HTTPException(
            status_code=503,
            detail="Saved word index data is unavailable.",
        ) from exc
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No saved analyses contain this lemma.",
        )
    return result


@app.get("/api/books/{book_id}/distinctive-lemmas")
async def get_distinctive_lemmas(book_id: int):
    try:
        repository = get_analysis_repository()
        return await asyncio.to_thread(repository.get_distinctive_lemma_stats, book_id)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not compare lemmas for book %s", book_id)
        raise HTTPException(
            status_code=503,
            detail="Distinctive word comparison is unavailable.",
        ) from exc


# ── Catalog & book loading ─────────────────────────────────────────────────────

@app.get("/api/catalog")
async def get_catalog():
    return {"catalog": await asyncio.to_thread(engine.get_catalog)}


@app.post("/api/load-book")
async def load_book(
    book_id: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
):
    try:
        if file and file.filename:
            file_path = os.path.join("data/books", file.filename)
            content = await file.read()
            with open(file_path, "wb") as f:
                f.write(content)
            book = await asyncio.to_thread(engine.parser.fetch_or_load_book, file_path)
            engine._book_cache[book["id"]] = book
            return {"status": "success", "book": {"id": book["id"], "title": book["title"], "author": book["author"]}}
        elif book_id:
            book = await asyncio.to_thread(engine.get_book, book_id)
            return {"status": "success", "book": {"id": book["id"], "title": book["title"], "author": book["author"]}}
        else:
            raise ValueError("Provide a Gutenberg Book ID or upload an EPUB/TXT file.")
    except HTTPException:
        raise
    except Exception as e:
        _user_error(e)


# ── Analysis endpoints ─────────────────────────────────────────────────────────

@app.get("/api/stats")
async def get_stats(book_id: str = Query("1998")):
    try:
        return await asyncio.to_thread(engine.get_basic_stats, book_id)
    except Exception as e:
        _user_error(e)


@app.get("/api/frequency")
async def get_frequency(
    book_id: str = Query("1998"),
    filter_stopwords: bool = Query(True),
    min_length: int = Query(2),
    pos_filter: Optional[str] = Query(None),
    search_query: Optional[str] = Query(None),
    limit: int = Query(500),
):
    try:
        return await asyncio.to_thread(
            engine.get_frequency, book_id, filter_stopwords, min_length, pos_filter, search_query, limit
        )
    except Exception as e:
        _user_error(e)


@app.get("/api/wordcloud")
async def get_wordcloud(book_id: str = Query("1998"), max_words: int = Query(120)):
    try:
        return await asyncio.to_thread(engine.get_wordcloud, book_id, max_words)
    except Exception as e:
        _user_error(e)


@app.get("/api/ngrams")
async def get_ngrams(
    book_id: str = Query("1998"),
    n: int = Query(2),
    filter_stopwords: bool = Query(False),
    min_count: int = Query(2),
    search_query: Optional[str] = Query(None),
    limit: int = Query(200),
):
    try:
        return await asyncio.to_thread(
            engine.get_ngrams, book_id, n, filter_stopwords, min_count, search_query, limit
        )
    except Exception as e:
        _user_error(e)


@app.get("/api/pos-patterns")
async def get_pos_patterns(
    book_id: str = Query("1998"), pattern_length: int = Query(2), limit: int = Query(50)
):
    try:
        return await asyncio.to_thread(engine.get_pos_patterns, book_id, pattern_length, limit)
    except Exception as e:
        _user_error(e)


@app.get("/api/pos-query")
async def query_pos(
    book_id: str = Query("1998"), query: str = Query("ADJ NOUN"), limit: int = Query(100)
):
    try:
        return await asyncio.to_thread(engine.query_pos, book_id, query, limit)
    except Exception as e:
        _user_error(e)


@app.get("/api/repeated-verses")
async def get_repeated_verses(
    book_id: str = Query("1998"),
    min_similarity: float = Query(0.8),
    min_words: int = Query(4),
    limit: int = Query(100),
):
    try:
        return await asyncio.to_thread(engine.get_repeated_verses, book_id, min_similarity, min_words, limit)
    except Exception as e:
        _user_error(e)


@app.get("/api/repeated-phrases")
async def get_repeated_phrases(
    book_id: str = Query("1998"),
    min_phrase_len: int = Query(3),
    max_phrase_len: int = Query(10),
    min_occurrences: int = Query(3),
    limit: int = Query(150),
):
    try:
        return await asyncio.to_thread(
            engine.get_repeated_phrases, book_id, min_phrase_len, max_phrase_len, min_occurrences, limit
        )
    except Exception as e:
        _user_error(e)


@app.get("/api/ontology")
async def get_ontology(book_id: str = Query("1998")):
    try:
        return await asyncio.to_thread(engine.get_ontology, book_id)
    except Exception as e:
        _user_error(e)


@app.get("/api/word-info")
async def get_word_info(book_id: str = Query("1998"), word: str = Query("power")):
    try:
        return await asyncio.to_thread(engine.get_word_info, book_id, word)
    except Exception as e:
        _user_error(e)


@app.get("/api/collocation")
async def get_collocation(
    book_id: str = Query("1998"),
    window_size: int = Query(4),
    min_cooccurrences: int = Query(3),
    filter_stopwords: bool = Query(True),
    target_word: Optional[str] = Query(None),
    limit: int = Query(200),
):
    try:
        return await asyncio.to_thread(
            engine.get_collocations, book_id, window_size, min_cooccurrences,
            filter_stopwords, target_word, limit
        )
    except Exception as e:
        _user_error(e)


@app.get("/api/concordance")
async def get_concordance(
    book_id: str = Query("1998"),
    keyword: str = Query("zarathustra"),
    context_words: int = Query(7),
    chapter_filter: Optional[int] = Query(None),
    sort_by: str = Query("order"),
    limit: int = Query(300),
):
    try:
        return await asyncio.to_thread(
            engine.get_concordance, book_id, keyword, context_words, chapter_filter, sort_by, limit
        )
    except Exception as e:
        _user_error(e)


@app.get("/api/pause-marks")
async def get_pause_marks(book_id: str = Query("1998")):
    try:
        return await asyncio.to_thread(engine.get_pause_marks, book_id)
    except Exception as e:
        _user_error(e)


@app.get("/api/similarity")
async def get_similarity(
    book_id: str = Query("1998"),
    word1: str = Query("power"),
    word2: Optional[str] = Query(None),
    top_k: int = Query(15),
):
    try:
        return await asyncio.to_thread(engine.get_similarity, book_id, word1, word2, top_k)
    except Exception as e:
        _user_error(e)


@app.get("/api/sentiment")
async def get_sentiment(book_id: str = Query("1998")):
    try:
        return await asyncio.to_thread(engine.get_sentiment, book_id)
    except Exception as e:
        _user_error(e)


@app.get("/api/compare")
async def get_comparison(
    book_id_a: str = Query("1998"),
    book_id_b: str = Query("4363"),
):
    try:
        return await asyncio.to_thread(engine.get_comparison, book_id_a, book_id_b)
    except Exception as e:
        _user_error(e)


@app.get("/api/search")
async def full_text_search(
    book_id: str = Query("1998"),
    phrase: str = Query("will to power"),
    limit: int = Query(200),
):
    try:
        return await asyncio.to_thread(engine.full_text_search, book_id, phrase, limit)
    except Exception as e:
        _user_error(e)


@app.get("/api/export")
async def export_dataset(book_id: str = Query("1998"), format_type: str = Query("json")):
    try:
        data = await asyncio.to_thread(engine.export_dataset, book_id, format_type)
        if format_type == "csv":
            return Response(
                content=data,
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename=ebook_dataset_{book_id}.csv"},
            )
        return Response(
            content=data,
            media_type="application/json",
            headers={"Content-Disposition": f"attachment; filename=ebook_dataset_{book_id}.json"},
        )
    except Exception as e:
        _user_error(e)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web.server:app", host="0.0.0.0", port=8455, reload=True)
