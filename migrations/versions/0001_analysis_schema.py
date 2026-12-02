"""Create the companion's analysis schema tables.

Revision ID: 0001_analysis_schema
Revises:
Create Date: 2026-12-02
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME


revision: str = "0001_analysis_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "analysis_run",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("grimmory_book_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("author_display", sa.String(length=1024), nullable=False),
        sa.Column("metadata_snapshot", sa.JSON(), nullable=False),
        sa.Column("language_code", sa.String(length=16), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("analyzer_version", sa.String(length=64), nullable=False),
        sa.Column("lemmatizer_name", sa.String(length=64), nullable=False),
        sa.Column("lemmatizer_version", sa.String(length=64), nullable=True),
        sa.Column("total_words", sa.BigInteger(), nullable=False),
        sa.Column("total_chapters", sa.Integer(), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_analysis_run_book_created",
        "analysis_run",
        ["grimmory_book_id", "created_at"],
    )

    op.create_table(
        "analysis_result",
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_run.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("analysis_run_id", "name"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "author",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("identity_key", sa.String(length=191), nullable=False),
        sa.Column("grimmory_author_id", sa.String(length=128), nullable=True),
        sa.Column("display_name", sa.String(length=512), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("identity_key", name="uq_author_identity_key"),
        sa.UniqueConstraint("grimmory_author_id", name="uq_author_grimmory_id"),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "analysis_run_author",
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_run.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["author_id"], ["author.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("analysis_run_id", "author_id"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_analysis_run_author_author_run",
        "analysis_run_author",
        ["author_id", "analysis_run_id"],
    )

    op.create_table(
        "word",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("language_code", sa.String(length=16), nullable=False),
        sa.Column("lemma", sa.Text(), nullable=False),
        sa.Column("lemma_hash", sa.String(length=64), nullable=False),
        sa.Column("pos", sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "language_code", "lemma_hash", "pos", name="uq_word_language_lemma_pos"
        ),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "word_form",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("word_id", sa.Integer(), nullable=False),
        sa.Column("normalized_form", sa.Text(), nullable=False),
        sa.Column("form_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["word_id"], ["word.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("word_id", "form_hash", name="uq_word_form_word_hash"),
        sa.UniqueConstraint("id", "word_id", name="uq_word_form_id_word"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_word_form_hash", "word_form", ["form_hash"])

    op.create_table(
        "book_word",
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("word_id", sa.Integer(), nullable=False),
        sa.Column("occurrences", sa.BigInteger(), nullable=False),
        sa.Column("relative_frequency", sa.Float(), nullable=False),
        sa.Column("document_frequency", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_run.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["word_id"], ["word.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("analysis_run_id", "word_id"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_book_word_word_run", "book_word", ["word_id", "analysis_run_id"]
    )

    op.create_table(
        "book_word_form",
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("word_form_id", sa.Integer(), nullable=False),
        sa.Column("word_id", sa.Integer(), nullable=False),
        sa.Column("occurrences", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "word_id"],
            ["book_word.analysis_run_id", "book_word.word_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["word_form_id", "word_id"],
            ["word_form.id", "word_form.word_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("analysis_run_id", "word_form_id"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_book_word_form_form_run",
        "book_word_form",
        ["word_form_id", "analysis_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_book_word_form_form_run", table_name="book_word_form")
    op.drop_table("book_word_form")
    op.drop_index("ix_book_word_word_run", table_name="book_word")
    op.drop_table("book_word")
    op.drop_index("ix_word_form_hash", table_name="word_form")
    op.drop_table("word_form")
    op.drop_table("word")
    op.drop_index("ix_analysis_run_author_author_run", table_name="analysis_run_author")
    op.drop_table("analysis_run_author")
    op.drop_table("author")
    op.drop_table("analysis_result")
    op.drop_index("ix_analysis_run_book_created", table_name="analysis_run")
    op.drop_table("analysis_run")
