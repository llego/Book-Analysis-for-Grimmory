"""Read-only inspection of the companion's own database."""

from datetime import date, datetime, time, timezone

from sqlalchemy import JSON, MetaData, String, Table, and_, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from storage.models import AnalysisResult, AnalysisRun, Word, WordForm


SAMPLE_ROWS = 3
MAX_VALUE_CHARS = 16_384


class UnknownCompanionTable(LookupError):
    """The requested table is not in the currently connected database."""


class DatabaseOverviewRepository:
    def __init__(self, sessions: sessionmaker[Session]):
        self._sessions = sessions

    def overview(self) -> dict:
        with self._sessions() as session:
            connection = session.connection()
            if connection.dialect.name in {"mysql", "mariadb"}:
                # DATABASE() is the validated companion schema, never an
                # arbitrary schema name provided by the browser.
                rows = connection.execute(text("""
                    SELECT TABLE_NAME AS name, TABLE_ROWS AS estimated_rows,
                           DATA_LENGTH AS data_bytes, INDEX_LENGTH AS index_bytes
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'
                """)).mappings().all()
                tables = [dict(row) for row in rows]
            else:
                # Useful for development/test databases without MariaDB's
                # storage statistics; never substitute expensive exact counts.
                tables = [
                    {"name": name, "estimated_rows": None, "data_bytes": None, "index_bytes": None}
                    for name in inspect(connection).get_table_names()
                ]

            for table in tables:
                data, indexes = table["data_bytes"], table["index_bytes"]
                table["total_bytes"] = data + indexes if data is not None and indexes is not None else None
            tables.sort(key=lambda table: (-(table["total_bytes"] or 0), table["name"]))
            analysis_groups = session.execute(
                select(
                    AnalysisRun.language_code,
                    func.count(AnalysisRun.id),
                    func.coalesce(func.sum(AnalysisRun.total_words), 0),
                    func.max(AnalysisRun.created_at),
                ).join(
                    AnalysisResult,
                    and_(AnalysisResult.analysis_run_id == AnalysisRun.id, AnalysisResult.name == "analysis"),
                ).group_by(AnalysisRun.language_code)
            ).all()
            # Aggregate the form index first so each canonical word is counted
            # once, including words with no forms. This avoids counting a word
            # once for every spelling and is faster than a distinct join.
            forms_per_word = (
                select(WordForm.word_id, func.count().label("form_count"))
                .group_by(WordForm.word_id)
                .subquery()
            )
            vocabulary_groups = session.execute(
                select(
                    Word.language_code,
                    func.count(Word.id),
                    func.coalesce(func.sum(forms_per_word.c.form_count), 0),
                )
                .outerjoin(forms_per_word, forms_per_word.c.word_id == Word.id)
                .group_by(Word.language_code)
            ).all()
            language_stats = {}

            def for_language(code):
                return language_stats.setdefault(code or "", {
                    "language": code or "", "analyzed_books": 0, "lemmas": 0,
                    "word_forms": 0, "total_words": 0,
                })

            timestamps = []
            for language, books, words, last in analysis_groups:
                entry = for_language(language)
                entry["analyzed_books"] = int(books)
                entry["total_words"] = int(words)
                if last is not None:
                    timestamps.append(last)
            for language, lemmas, forms in vocabulary_groups:
                entry = for_language(language)
                entry["lemmas"] = int(lemmas)
                entry["word_forms"] = int(forms)
            last = max(timestamps) if timestamps else None

            def total(key):
                values = [table[key] for table in tables]
                return sum(values) if all(value is not None for value in values) else None

            def language_total(key):
                return sum(entry[key] for entry in language_stats.values())

            return {
                "refreshed_at": datetime.now(timezone.utc).isoformat(),
                "summary": {
                    "data_bytes": total("data_bytes"),
                    "index_bytes": total("index_bytes"),
                    "total_bytes": total("total_bytes"),
                    "analyzed_books": language_total("analyzed_books"),
                    "lemmas": language_total("lemmas"),
                    "word_forms": language_total("word_forms"),
                    "total_words": language_total("total_words"),
                    "last_analysis": f"{last.isoformat()}Z" if last else None,
                },
                "languages": [language_stats[code] for code in sorted(language_stats)],
                "tables": tables,
            }

    def sample(self, table_name: str) -> dict:
        with self._sessions() as session:
            connection = session.connection()
            # Only names obtained from the current database's metadata may be
            # reflected. SQLAlchemy quotes identifiers; the client supplies no SQL.
            if table_name not in inspect(connection).get_table_names():
                raise UnknownCompanionTable(table_name)
            table = Table(table_name, MetaData(), autoload_with=connection, resolve_fks=False)
            primary_key = list(table.primary_key.columns)
            if not primary_key:
                return {"table": table_name, "columns": [], "rows": [], "order": [], "no_primary_key": True}

            expressions = []
            for column in table.columns:
                if isinstance(column.type, (String, JSON)):
                    # Bound even very large JSON/text fields at the database,
                    # before they cross the DB connection or reach the browser.
                    expressions.append(func.substr(column, 1, MAX_VALUE_CHARS + 1, type_=String()).label(column.name))
                else:
                    expressions.append(column)
            result = connection.execute(select(*expressions).order_by(*primary_key).limit(SAMPLE_ROWS))
            samples = []
            for row in result.mappings():
                cells = []
                for column in table.columns:
                    value = row[column.name]
                    truncated = isinstance(value, str) and len(value) > MAX_VALUE_CHARS
                    if truncated:
                        value = value[:MAX_VALUE_CHARS]
                    if isinstance(value, (datetime, date, time)):
                        value = value.isoformat()
                    elif isinstance(value, bytes):
                        value = value.hex()
                    cells.append({"value": value, "truncated": truncated})
                samples.append(cells)
            return {
                "table": table_name,
                "columns": [column.name for column in table.columns],
                "rows": samples,
                "order": [column.name for column in primary_key],
                "no_primary_key": False,
            }
