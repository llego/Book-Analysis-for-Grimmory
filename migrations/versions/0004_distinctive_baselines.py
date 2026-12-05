"""Add shared distinctive-word baselines and backfill them from saved runs.

Revision ID: 0004_distinctive_baselines
Revises: 0003_latest_analysis

The baseline tables are derived data. The backfill reads the retained word-form
counts already stored in the companion database; it never accesses EPUBs or
Grimmory's database. Re-running the upgrade after a partial DDL failure recreates
missing tables and recomputes the baseline rows.
"""

import logging

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Session

from storage.distinctive import rebuild_distinctive_baselines


revision = "0004_distinctive_baselines"
down_revision = "0003_latest_analysis"
branch_labels = None
depends_on = None

logger = logging.getLogger("storage.migrations.distinctive")


def _create_baseline_table() -> None:
    op.create_table(
        "distinctive_baseline",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("group_hash", sa.String(length=64), nullable=False),
        sa.Column("language_code", sa.String(length=16), nullable=False),
        sa.Column("lemmatizer_name", sa.String(length=64), nullable=False),
        sa.Column("lemmatizer_version", sa.String(length=64), nullable=True),
        sa.Column("rules_version", sa.Integer(), nullable=False),
        sa.Column("book_count", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_hash", name="uq_distinctive_baseline_group"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def _create_baseline_word_table() -> None:
    op.create_table(
        "distinctive_baseline_word",
        sa.Column("baseline_id", sa.Integer(), nullable=False),
        sa.Column("lemma_hash", sa.String(length=64), nullable=False),
        sa.Column("lemma", sa.Text(), nullable=False),
        sa.Column("containing_books", sa.Integer(), nullable=False),
        sa.Column("rate_sum", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["baseline_id"],
            ["distinctive_baseline.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("baseline_id", "lemma_hash"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def upgrade() -> None:
    connection = op.get_bind()
    existing = set(inspect(connection).get_table_names())
    if "distinctive_baseline" not in existing:
        _create_baseline_table()
    if "distinctive_baseline_word" not in existing:
        _create_baseline_word_table()

    def progress(processed: int, total: int) -> None:
        if processed == 0 or processed == total or processed % 25 == 0:
            logger.info("Distinctive baseline backfill: %s/%s books", processed, total)

    session = Session(bind=connection)
    try:
        result = rebuild_distinctive_baselines(session, progress)
        session.commit()
    finally:
        session.close()
    if isinstance(result, dict):
        logger.info(
            "Distinctive baselines ready: %s books, %s lemmas, %s groups",
            result.get("books"),
            result.get("lemmas"),
            result.get("baselines"),
        )


def downgrade() -> None:
    op.drop_table("distinctive_baseline_word")
    op.drop_table("distinctive_baseline")
