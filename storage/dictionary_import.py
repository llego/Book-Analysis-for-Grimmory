"""Import the bundled dictionary seed into the companion's MariaDB schema.

The seed is a compressed JSONL artifact built with
``scripts/build_dictionaries.py``. Import is version-gated per language: a normal
restart compares the seed version with ``dictionary_source.version`` and skips
unchanged data. A changed version replaces one language's rows in a single
transaction, so a failed import keeps the previous dictionary.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import lzma
import os
from pathlib import Path
import sys

from sqlalchemy import create_engine, delete, insert, select
from sqlalchemy.orm import Session, sessionmaker

from storage.config import (
    AnalysisDatabaseConfigurationError,
    validate_analysis_database_url,
)
from storage.models import DictionaryEntry, DictionarySource
from storage.normalization import normalize_term, term_hash


logger = logging.getLogger("storage.dictionary_import")

DEFAULT_DATA_PATH = Path("/usr/local/share/dictionary/dictionary.jsonl.xz")
DEFAULT_META_PATH = Path("/usr/local/share/dictionary/dictionary-meta.json")
BATCH_SIZE = 2000
MAX_EXAMPLES = 5
MAX_SYNONYMS = 8


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _string_list(value: object, limit: int) -> list[str] | None:
    if not isinstance(value, list):
        return None
    values = [str(item).strip() for item in value if str(item).strip()]
    return values[:limit] or None


def _load_metadata(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"Dictionary metadata is missing: {path}")
    metadata = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError("Dictionary metadata must be a JSON object.")
    version = str(metadata.get("version") or "").strip()
    if not version:
        raise ValueError("Dictionary metadata has no version.")
    sources = metadata.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("Dictionary metadata has no sources.")
    return metadata


def _entry_row(
    record: dict,
    *,
    language: str,
    source_id: int,
) -> dict | None:
    definition = str(record.get("definition") or "").strip()
    raw_lemma = str(record.get("lemma") or "").strip()
    if not definition or not raw_lemma:
        return None
    normalized = normalize_term(raw_lemma)
    # Always derive the lookup key from the normalized lemma. The seed's hash
    # is informational only; trusting it could make a record unsearchable if a
    # producer used a different normalization step.
    lemma_hash = term_hash(normalized)
    try:
        rank = int(record.get("rank") or 0)
    except (TypeError, ValueError):
        rank = 0
    return {
        "source_id": source_id,
        "language_code": language,
        "lemma": normalized,
        "lemma_hash": lemma_hash,
        "pos": str(record.get("pos") or "UNKNOWN").strip()[:16] or "UNKNOWN",
        "sense_rank": max(0, rank),
        "definition": definition,
        "examples": _string_list(record.get("examples"), MAX_EXAMPLES),
        "synonyms": _string_list(record.get("synonyms"), MAX_SYNONYMS),
        "source_url": str(record.get("source_url") or "").strip()[:1024] or None,
    }


@contextmanager
def _import_session(sessions: sessionmaker[Session]) -> Iterator[Session]:
    """Yield a session that is explicitly rolled back if an import fails."""
    session = sessions()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def import_dictionaries(
    *,
    sessions: sessionmaker[Session],
    data_path: str | Path = DEFAULT_DATA_PATH,
    meta_path: str | Path = DEFAULT_META_PATH,
    force: bool = False,
    progress: Callable[[str, int], None] | None = None,
) -> dict:
    """Import changed language sources and return a compact summary."""
    data_path = Path(data_path)
    meta_path = Path(meta_path)
    metadata = _load_metadata(meta_path)
    if not data_path.is_file():
        raise FileNotFoundError(f"Dictionary data is missing: {data_path}")
    version = str(metadata["version"])
    imported: dict[str, int] = {}
    skipped: list[str] = []

    for specification in metadata["sources"]:
        if not isinstance(specification, dict):
            raise ValueError("Dictionary source entries must be objects.")
        language = str(specification.get("language") or "").strip()
        name = str(specification.get("name") or "").strip()
        if not language or not name:
            raise ValueError("Dictionary sources need a language and name.")
        with _import_session(sessions) as session:
            existing = session.execute(
                select(DictionarySource).where(
                    DictionarySource.language_code == language
                )
            ).scalar_one_or_none()
            if (
                existing is not None
                and existing.version == version
                and not force
            ):
                skipped.append(language)
                logger.info(
                    "Dictionary %s is already at version %s; skipping.",
                    language,
                    version,
                )
                continue

            session.execute(
                delete(DictionaryEntry).where(
                    DictionaryEntry.language_code == language
                )
            )
            session.execute(
                delete(DictionarySource).where(
                    DictionarySource.language_code == language
                )
            )
            source = DictionarySource(
                language_code=language,
                name=name,
                version=version,
                license=str(specification.get("license") or "Unknown"),
                license_url=(
                    str(specification.get("license_url") or "").strip() or None
                ),
                source_url=(
                    str(specification.get("source_url") or "").strip() or None
                ),
                entry_count=0,
                imported_at=_utc_now_naive(),
            )
            session.add(source)
            session.flush()

            inserted = 0
            batch: list[dict] = []
            try:
                with lzma.open(data_path, "rt", encoding="utf-8") as handle:
                    for line_number, line in enumerate(handle, 1):
                        try:
                            record = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise ValueError(
                                f"Invalid JSON in {data_path} at line {line_number}."
                            ) from exc
                        if not isinstance(record, dict):
                            raise ValueError(
                                f"Non-object record in {data_path} at line {line_number}."
                            )
                        if record.get("language") != language:
                            continue
                        row = _entry_row(
                            record,
                            language=language,
                            source_id=source.id,
                        )
                        if row is None:
                            continue
                        batch.append(row)
                        if len(batch) >= BATCH_SIZE:
                            session.execute(insert(DictionaryEntry), batch)
                            inserted += len(batch)
                            batch.clear()
                            if inserted % 100000 == 0:
                                logger.info(
                                    "Imported %s %s definitions so far.",
                                    inserted,
                                    language,
                                )
            except lzma.LZMAError as exc:
                raise ValueError(
                    f"Dictionary data is not a valid xz file: {data_path}"
                ) from exc
            if batch:
                session.execute(insert(DictionaryEntry), batch)
                inserted += len(batch)

            if inserted == 0:
                session.rollback()
                logger.warning(
                    "Dictionary %s has no definitions in the seed; keeping the previous data.",
                    language,
                )
                skipped.append(language)
                continue
            source.entry_count = inserted
            session.commit()
            imported[language] = inserted
            logger.info("Imported %s %s definitions.", inserted, language)
            if progress is not None:
                progress(language, inserted)

    return {
        "version": version,
        "imported": imported,
        "skipped": skipped,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--meta", type=Path)
    parser.add_argument("--database-url")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )
    data_path = args.data or Path(
        os.environ.get("DICTIONARY_DATA_PATH", DEFAULT_DATA_PATH)
    )
    meta_path = args.meta or Path(
        os.environ.get("DICTIONARY_META_PATH", DEFAULT_META_PATH)
    )
    if not data_path.is_file() or not meta_path.is_file():
        logger.warning(
            "Dictionary seed is unavailable (%s, %s); word definitions are disabled.",
            data_path,
            meta_path,
        )
        return 1 if args.strict else 0

    database_url = (args.database_url or os.environ.get("ANALYSIS_DATABASE_URL") or "").strip()
    if not database_url:
        logger.error("ANALYSIS_DATABASE_URL is required to import dictionaries.")
        return 1 if args.strict else 0
    try:
        validate_analysis_database_url(database_url)
    except AnalysisDatabaseConfigurationError as exc:
        logger.error("%s", exc)
        return 1 if args.strict else 0

    engine = create_engine(database_url, pool_pre_ping=True, pool_recycle=1800)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        result = import_dictionaries(
            sessions=sessions,
            data_path=data_path,
            meta_path=meta_path,
            force=args.force,
        )
        logger.info(
            "Dictionary import complete: %s imported, %s skipped, version %s.",
            result["imported"],
            result["skipped"],
            result["version"],
        )
    except Exception as exc:
        detail = (
            f": {exc}"
            if isinstance(exc, (ValueError, FileNotFoundError))
            else ""
        )
        logger.error(
            "Dictionary import failed (%s)%s; saved definitions were left unchanged.",
            type(exc).__name__,
            detail,
        )
        logger.debug("Dictionary import traceback", exc_info=True)
        if args.strict:
            return 1
        return 0
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
