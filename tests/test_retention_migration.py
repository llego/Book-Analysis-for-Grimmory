"""Upgrade cleanup preserves the newest usable results and shared records."""

import importlib
from datetime import datetime
from pathlib import Path
import re

from sqlalchemy import MetaData, UniqueConstraint, create_engine, event, select
from sqlalchemy.orm import sessionmaker

from storage.models import (
    AnalysisResult, AnalysisRun, AnalysisRunAuthor, Author, Base, BookWord,
    BookWordForm, LibraryAnalysisBatch, LibraryAnalysisItem, Word, WordForm,
)
from scripts.render_data_model import render


def test_upgrade_prunes_old_runs_and_keeps_shared_and_batch_records(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old-schema.db'}")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    legacy = MetaData()
    for table in Base.metadata.sorted_tables:
        table.to_metadata(legacy)
    runs = legacy.tables["analysis_run"]
    runs.constraints.remove(next(
        constraint for constraint in runs.constraints
        if isinstance(constraint, UniqueConstraint) and constraint.name == "uq_analysis_run_book"
    ))
    legacy.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def run(run_id, book, created):
        return AnalysisRun(
            id=run_id, grimmory_book_id=book, title="Fixture", author_display="Author",
            metadata_snapshot={}, language_code="en", source_sha256="a" * 64,
            analyzer_version="1", lemmatizer_name="fixture", total_words=1,
            total_chapters=1, created_at=created,
        )

    stamp = datetime(2026, 1, 1)
    with sessions.begin() as session:
        session.add_all([
            run("a-old", "1", datetime(2025, 1, 1)), run("b-tie", "1", stamp),
            run("c-tie", "1", stamp), run("d-incomplete", "1", datetime(2027, 1, 1)),
            run("other-book", "2", stamp),
        ])
        session.flush()
        session.add_all([
            AnalysisResult(analysis_run_id=run_id, name="analysis", payload={})
            for run_id in ("a-old", "b-tie", "c-tie", "other-book")
        ])
        session.add_all([
            Word(id=1, language_code="en", lemma="shared", lemma_hash="1", pos="UNKNOWN"),
            Word(id=2, language_code="en", lemma="obsolete", lemma_hash="2", pos="UNKNOWN"),
            Author(id=1, identity_key="shared", display_name="Shared"),
            Author(id=2, identity_key="obsolete", display_name="Obsolete"),
            LibraryAnalysisBatch(id="batch", mode="all", status="completed", scan_completed=True,
                                 total=1, unsupported=0, already_analyzed=0),
        ])
        session.flush()
        session.add_all([
            WordForm(id=1, word_id=1, normalized_form="shared", form_hash="1"),
            WordForm(id=2, word_id=2, normalized_form="obsolete", form_hash="2"),
            BookWord(analysis_run_id="c-tie", word_id=1, occurrences=1, relative_frequency=1, document_frequency=1),
            BookWord(analysis_run_id="a-old", word_id=2, occurrences=1, relative_frequency=1, document_frequency=1),
            AnalysisRunAuthor(analysis_run_id="c-tie", author_id=1),
            AnalysisRunAuthor(analysis_run_id="a-old", author_id=2),
            LibraryAnalysisItem(id=1, batch_id="batch", grimmory_book_id="1", title="Fixture",
                                status="succeeded", analysis_run_id="a-old"),
        ])
        session.flush()
        session.add_all([
            BookWordForm(analysis_run_id="c-tie", word_form_id=1, word_id=1, occurrences=1),
            BookWordForm(analysis_run_id="a-old", word_form_id=2, word_id=2, occurrences=1),
        ])

    migration = importlib.import_module("migrations.versions.0003_latest_analysis")
    with engine.begin() as connection:
        migration._prune_old_analyses(connection)
        migration._prune_old_analyses(connection)  # Safe to retry after an interrupted upgrade.
    with sessions() as session:
        assert set(session.scalars(select(AnalysisRun.id))) == {"c-tie", "other-book"}
        assert session.get(AnalysisResult, ("c-tie", "analysis")) is not None
        assert session.get(Word, 1) is not None and session.get(Word, 2) is None
        assert session.get(WordForm, 1) is not None and session.get(WordForm, 2) is None
        assert session.get(Author, 1) is not None and session.get(Author, 2) is None
        assert session.get(LibraryAnalysisItem, 1).analysis_run_id is None
        assert session.get(LibraryAnalysisItem, 1).status == "succeeded"
        assert session.get(LibraryAnalysisBatch, "batch") is not None


def test_documented_data_model_and_local_diagram_match_the_schema():
    root = Path(__file__).parents[1]
    source = (root / "DATA_MODEL.md").read_text(encoding="utf-8").split("```mermaid\n", 1)[1].split("```", 1)[0]
    documented = {}
    for name, body in re.findall(r"^\s*([A-Z_]+)\s*\{\s*\n(.*?)^\s*\}", source, re.M | re.S):
        documented[name.lower()] = {
            line.strip().split()[1]: set(re.findall(r"\b(?:PK|FK)\b", line))
            for line in body.splitlines() if line.strip()
        }
    assert set(documented) == set(Base.metadata.tables)
    for name, table in Base.metadata.tables.items():
        assert set(documented[name]) == set(table.columns.keys())
        for column in table.columns:
            assert ("PK" in documented[name][column.name]) == column.primary_key
            assert ("FK" in documented[name][column.name]) == bool(column.foreign_keys)
    relationships = {
        (foreign_key.column.table.name.upper(), table.name.upper())
        for table in Base.metadata.tables.values() for foreign_key in table.foreign_keys
    }
    documented_relations = set(re.findall(r"^\s*([A-Z_]+)\s+[|o{}-]+\s+([A-Z_]+)\s*:", source, re.M))
    assert documented_relations == relationships
    assert (root / "web/static/data-model.svg").read_text(encoding="utf-8") == render()
