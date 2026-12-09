"""Add an indexed lemma prefix for dictionary search.

Revision ID: 0006_lexicon_search_index
Revises: 0005_lexicon

The Words tab searches imported definitions as well as analyzed words. This
index supports language-filtered exact and prefix lemma lookups without a full
scan of the dictionary table.
"""

from alembic import op


revision = "0006_lexicon_search_index"
down_revision = "0005_lexicon"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_lexicon_entry_lemma",
        "lexicon_entry",
        ["language_code", "lemma"],
        unique=False,
        mysql_length={"lemma": 191},
    )


def downgrade() -> None:
    op.drop_index("ix_lexicon_entry_lemma", table_name="lexicon_entry")
