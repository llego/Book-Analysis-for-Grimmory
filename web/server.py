"""FastAPI web server for the Grimmory book analysis companion."""
import asyncio
import logging
import os
import threading
import tomllib
from html import escape as escape_html
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal, Optional
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Query, HTTPException, Response, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from analyzer.language import normalize_language_code
from integrations.grimmory import GrimmoryClient, GrimmoryError, get_public_grimmory_url
from web.analysis_process import AnalysisProcess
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
analysis_process = AnalysisProcess()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global analysis_execution_lock, maintenance_start_lock, distinctive_rebuild_store
    global distinctive_rebuild_task, library_worker, analysis_process
    # One Uvicorn process owns the worker and serializes all book analysis.
    analysis_execution_lock = asyncio.Lock()
    maintenance_start_lock = asyncio.Lock()
    distinctive_rebuild_store = DistinctiveRebuildStore()
    distinctive_rebuild_task = None
    analysis_process = AnalysisProcess()
    library_worker = LibraryAnalysisWorker(
        repository=get_library_job_repository,
        client_factory=GrimmoryClient.from_env,
        analyze=_perform_grimmory_book_analysis,
        execution_lock=analysis_execution_lock,
        stop_analysis=analysis_process.stop,
    )
    task = asyncio.create_task(library_worker.run())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await analysis_process.stop(force=True)
        library_worker = None


def _application_version() -> str:
    """Read the release version from the project metadata."""
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    try:
        with pyproject.open("rb") as file:
            return str(tomllib.load(file)["project"]["version"])
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError):
        logger.warning("Could not read the application version from %s", pyproject)
        return "unknown"


def _application_build_timestamp() -> str:
    """Read the timestamp written when the container image was built."""
    timestamp_file = Path(__file__).resolve().parent.parent / "build-timestamp"
    try:
        return timestamp_file.read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


app_build_timestamp = _application_build_timestamp()

app = FastAPI(
    title="Grimmory Book Analysis",
    description="Read-only book analysis companion for Grimmory",
    version=_application_version(),
    lifespan=lifespan,
)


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
        page = f.read()
    return page.replace("{{ version }}", escape_html(app.version)).replace(
        "{{ build_timestamp }}", escape_html(app_build_timestamp)
    )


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
    # The child creates its own Grimmory client and DB connections. The parent
    # never receives the book text or the full lexical index.
    try:
        return await analysis_process.analyze(
            book_id, progress_callback, library_item_id=library_item_id
        )
    finally:
        try:
            if library_item_id is None:
                await analysis_process.stop()
        finally:
            # A child can commit and then lose its response. Invalidate even on
            # error, after it has stopped or confirmed it finished the job.
            try:
                get_analysis_repository().invalidate_analysis_caches()
            except Exception as exc:
                logger.warning("Could not invalidate analysis caches (%s)", type(exc).__name__)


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
        logger.warning("Could not search saved words and definitions")
        raise HTTPException(
            status_code=503,
            detail="Word and definition search data is unavailable.",
        ) from exc
    return {"results": results}


@app.get("/api/dictionary/languages")
async def get_dictionary_languages():
    try:
        repository = get_analysis_repository()
        languages = await asyncio.to_thread(repository.dictionary_languages)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read dictionary languages")
        raise HTTPException(
            status_code=503,
            detail="Dictionary language data is unavailable.",
        ) from exc
    return {"languages": languages}


_wordfreq_profile_lock = threading.Lock()
_wordfreq_profile_language: str | None = None


def _wordfreq_zipf_for_profile(language: str, lemma: str) -> dict:
    """Attach a lazy local wordfreq score, retaining at most one language."""
    global _wordfreq_profile_language
    try:
        from analyzer.rarity import (
            WORD_RARITY_REFERENCE_VERSION,
            lemma_zipf_scores,
            release_reference_data,
        )
    except Exception:
        logger.warning("Could not load the wordfreq reference helpers")
        return {"wordfreq_zipf": None, "wordfreq_zipf_version": None}

    try:
        with _wordfreq_profile_lock:
            if _wordfreq_profile_language != language:
                release_reference_data()
                _wordfreq_profile_language = language
            scores = lemma_zipf_scores([lemma], language)
    except Exception:
        logger.warning("Could not look up a wordfreq Zipf score")
        scores = {}
    score = scores.get(lemma)
    return {
        "wordfreq_zipf": score,
        "wordfreq_zipf_version": (
            WORD_RARITY_REFERENCE_VERSION if score is not None else None
        ),
    }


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
            detail="Word statistics and definition data are unavailable.",
        ) from exc
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No saved analysis or dictionary definition was found for this lemma.",
        )
    result.update(await asyncio.to_thread(
        _wordfreq_zipf_for_profile,
        result.get("language") or normalize_language_code(language),
        result.get("lemma") or lemma,
    ))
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


@app.get("/api/books/{book_id}/dictionary-coverage")
async def get_book_dictionary_coverage(book_id: int):
    try:
        repository = get_analysis_repository()
        return await asyncio.to_thread(repository.get_dictionary_coverage, book_id)
    except AnalysisDatabaseConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Analysis storage is not configured for the separate companion database.",
        ) from exc
    except Exception as exc:
        logger.warning("Could not read dictionary coverage for book %s", book_id)
        raise HTTPException(
            status_code=503,
            detail="Dictionary coverage is unavailable.",
        ) from exc


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web.server:app", host="0.0.0.0", port=8455, reload=True)
