"""Add an indexed lemma prefix for dictionary search.

Revision ID: 0006_dictionary_search_index
Revises: 0005_dictionary

The Words tab searches imported definitions as well as analyzed words. This
index supports language-filtered exact and prefix lemma lookups without a full
scan of the dictionary table.
"""

from alembic import op
from sqlalchemy import inspect


revision = "0006_dictionary_search_index"
down_revision = "0005_dictionary"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if "dictionary_entry" not in set(inspect(connection).get_table_names()):
        # A database upgraded from the legacy 0005 revision still has the old
        # table names; 0007 renames them and creates this index.
        return
    op.create_index(
        "ix_dictionary_entry_lemma",
        "dictionary_entry",
        ["language_code", "lemma"],
        unique=False,
        mysql_length={"lemma": 191},
    )


def downgrade() -> None:
    connection = op.get_bind()
    if "dictionary_entry" not in set(inspect(connection).get_table_names()):
        return
    op.drop_index("ix_dictionary_entry_lemma", table_name="dictionary_entry")
