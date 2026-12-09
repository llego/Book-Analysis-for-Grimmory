"""Rename legacy dictionary tables and indexes to their current names.

Revision ID: 0007_dictionary_tables
Revises: 0006_dictionary_search_index

The first release of this feature used "lexicon" names. This migration keeps
existing analysis databases working by renaming those tables, indexes, and the
foreign key in place. Fresh databases already use the new names. The downgrade
is intentionally a no-op: revisions 0005 and 0006 now define the dictionary
schema, so a downgrade to 0006 keeps the current names.
"""

from alembic import op
import logging
from sqlalchemy import inspect


logger = logging.getLogger("storage.migrations.dictionary")

revision = "0007_dictionary_tables"
down_revision = "0006_dictionary_search_index"
branch_labels = None
depends_on = None

LEGACY_SOURCE_TABLE = "lexicon_source"
LEGACY_ENTRY_TABLE = "lexicon_entry"
SOURCE_TABLE = "dictionary_source"
ENTRY_TABLE = "dictionary_entry"


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _rename_table(old: str, new: str) -> None:
    tables = _tables()
    if old in tables and new not in tables:
        op.rename_table(old, new)
        logger.info("Renamed table %s to %s.", old, new)


def _index_names(table: str) -> set[str]:
    inspector = inspect(op.get_bind())
    names = {
        row["name"] for row in inspector.get_indexes(table) if row.get("name")
    }
    names |= {
        row["name"]
        for row in inspector.get_unique_constraints(table)
        if row.get("name")
    }
    return names


def _rename_index(table: str, old: str, new: str) -> None:
    if table not in _tables():
        return
    names = _index_names(table)
    if old in names and new not in names:
        op.execute(
            f"ALTER TABLE `{table}` RENAME INDEX `{old}` TO `{new}`"
        )
        logger.info("Renamed index %s to %s.", old, new)


def _rename_entry_foreign_key() -> None:
    if ENTRY_TABLE not in _tables():
        return
    inspector = inspect(op.get_bind())
    names = {
        row["name"]
        for row in inspector.get_foreign_keys(ENTRY_TABLE)
        if row.get("name")
    }
    if "fk_lexicon_entry_source" not in names:
        return
    op.drop_constraint(
        "fk_lexicon_entry_source",
        ENTRY_TABLE,
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_dictionary_entry_source",
        ENTRY_TABLE,
        SOURCE_TABLE,
        ["source_id"],
        ["id"],
        ondelete="CASCADE",
    )
    logger.info("Renamed dictionary entry foreign key.")


def _ensure_prefix_index() -> None:
    if ENTRY_TABLE not in _tables():
        return
    if "ix_dictionary_entry_lemma" in _index_names(ENTRY_TABLE):
        return
    op.create_index(
        "ix_dictionary_entry_lemma",
        ENTRY_TABLE,
        ["language_code", "lemma"],
        unique=False,
        mysql_length={"lemma": 191},
    )
    logger.info("Created dictionary lemma prefix index.")


def upgrade() -> None:
    _rename_table(LEGACY_SOURCE_TABLE, SOURCE_TABLE)
    _rename_table(LEGACY_ENTRY_TABLE, ENTRY_TABLE)

    _rename_index(
        SOURCE_TABLE,
        "uq_lexicon_source_language",
        "uq_dictionary_source_language",
    )
    _rename_index(
        ENTRY_TABLE,
        "uq_lexicon_entry_sense",
        "uq_dictionary_entry_sense",
    )
    _rename_index(
        ENTRY_TABLE,
        "ix_lexicon_entry_lookup",
        "ix_dictionary_entry_lookup",
    )
    _rename_index(
        ENTRY_TABLE,
        "ix_lexicon_entry_lemma",
        "ix_dictionary_entry_lemma",
    )
    _rename_entry_foreign_key()
    _ensure_prefix_index()


def downgrade() -> None:
    # See the module docstring: the current 0005/0006 schema uses these names.
    pass
