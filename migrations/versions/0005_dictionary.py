"""Add imported dictionary sources and their per-lemma definitions.

Revision ID: 0005_dictionary
Revises: 0004_distinctive_baselines

The tables hold read-only dictionary data imported from the bundled dictionary
seed. They are separate from the analysis `word` tables because dictionary
senses are independent of whether a book used the lemma. The startup importer
replaces rows by data version; this migration only creates the schema.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "0005_dictionary"
down_revision = "0004_distinctive_baselines"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dictionary_source",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("language_code", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=128), nullable=False),
        sa.Column("license", sa.String(length=256), nullable=False),
        sa.Column("license_url", sa.String(length=1024), nullable=True),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("entry_count", sa.Integer(), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("language_code", name="uq_dictionary_source_language"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_table(
        "dictionary_entry",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("language_code", sa.String(length=16), nullable=False),
        sa.Column("lemma", sa.Text(), nullable=False),
        sa.Column("lemma_hash", sa.String(length=64), nullable=False),
        sa.Column("pos", sa.String(length=16), nullable=False),
        sa.Column("sense_rank", sa.Integer(), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("examples", sa.JSON(), nullable=True),
        sa.Column("synonyms", sa.JSON(), nullable=True),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["dictionary_source.id"],
            name="fk_dictionary_entry_source",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_id",
            "language_code",
            "lemma_hash",
            "pos",
            "sense_rank",
            name="uq_dictionary_entry_sense",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "ix_dictionary_entry_lookup",
        "dictionary_entry",
        ["language_code", "lemma_hash", "sense_rank"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_dictionary_entry_lookup", table_name="dictionary_entry")
    op.drop_table("dictionary_entry")
    op.drop_table("dictionary_source")
