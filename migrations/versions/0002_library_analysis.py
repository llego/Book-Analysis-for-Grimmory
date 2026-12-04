"""Persist library analysis batches and their book-level work.

Revision ID: 0002_library_analysis
Revises: 0001_analysis_schema
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME


revision = "0002_library_analysis"
down_revision = "0001_analysis_schema"
branch_labels = None
depends_on = None

TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "library_analysis_batch",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("active_key", sa.String(16), nullable=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("scan_completed", sa.Boolean(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("unsupported", sa.Integer(), nullable=False),
        sa.Column("already_analyzed", sa.Integer(), nullable=False),
        sa.Column("message", sa.String(512), nullable=True),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("finished_at", DATETIME(fsp=6), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("active_key", name="uq_library_analysis_active"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_library_analysis_created", "library_analysis_batch", ["created_at"])
    op.create_table(
        "library_analysis_item",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("grimmory_book_id", sa.String(64), nullable=False),
        sa.Column("title", sa.String(1024), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.String(512), nullable=True),
        sa.Column("analysis_run_id", sa.String(36), nullable=True),
        sa.ForeignKeyConstraint(["batch_id"], ["library_analysis_batch.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_run.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("batch_id", "grimmory_book_id", name="uq_library_item_book"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_library_item_batch_status", "library_analysis_item", ["batch_id", "status", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_library_item_batch_status", table_name="library_analysis_item")
    op.drop_table("library_analysis_item")
    op.drop_index("ix_library_analysis_created", table_name="library_analysis_batch")
    op.drop_table("library_analysis_batch")
