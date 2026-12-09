"""SQLAlchemy models for the companion's separate analysis database."""

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.dialects.mysql import DATETIME


def _utc_now_naive() -> datetime:
    """Return UTC for MariaDB's timezone-naive DATETIME columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class AnalysisRun(Base):
    __tablename__ = "analysis_run"
    __table_args__ = (
        UniqueConstraint("grimmory_book_id", name="uq_analysis_run_book"),
        Index("ix_analysis_run_book_created", "grimmory_book_id", "created_at"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    grimmory_book_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    author_display: Mapped[str] = mapped_column(String(1024), nullable=False)
    metadata_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    language_code: Mapped[str] = mapped_column(String(16), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(64), nullable=False)
    lemmatizer_name: Mapped[str] = mapped_column(String(64), nullable=False)
    lemmatizer_version: Mapped[str | None] = mapped_column(String(64))
    total_words: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_chapters: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, default=_utc_now_naive
    )


class AnalysisResult(Base):
    __tablename__ = "analysis_result"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_run.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)


class LibraryAnalysisBatch(Base):
    __tablename__ = "library_analysis_batch"
    __table_args__ = (
        UniqueConstraint("active_key", name="uq_library_analysis_active"),
        Index("ix_library_analysis_created", "created_at"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # A nullable unique key permits any number of finished batches, but only
    # one active batch, including when two requests arrive simultaneously.
    active_key: Mapped[str | None] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    scan_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unsupported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    already_analyzed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False, default=_utc_now_naive)
    finished_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class LibraryAnalysisItem(Base):
    __tablename__ = "library_analysis_item"
    __table_args__ = (
        UniqueConstraint("batch_id", "grimmory_book_id", name="uq_library_item_book"),
        Index("ix_library_item_batch_status", "batch_id", "status", "id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("library_analysis_batch.id", ondelete="CASCADE"), nullable=False
    )
    grimmory_book_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(String(512))
    analysis_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_run.id", ondelete="SET NULL")
    )


class Author(Base):
    __tablename__ = "author"
    __table_args__ = (
        UniqueConstraint("identity_key", name="uq_author_identity_key"),
        UniqueConstraint("grimmory_author_id", name="uq_author_grimmory_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    identity_key: Mapped[str] = mapped_column(String(191), nullable=False)
    grimmory_author_id: Mapped[str | None] = mapped_column(String(128))
    display_name: Mapped[str] = mapped_column(String(512), nullable=False)


class AnalysisRunAuthor(Base):
    __tablename__ = "analysis_run_author"
    __table_args__ = (
        Index("ix_analysis_run_author_author_run", "author_id", "analysis_run_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_run.id", ondelete="CASCADE"), primary_key=True
    )
    author_id: Mapped[int] = mapped_column(
        ForeignKey("author.id", ondelete="RESTRICT"), primary_key=True
    )


class Word(Base):
    __tablename__ = "word"
    __table_args__ = (
        UniqueConstraint(
            "language_code", "lemma_hash", "pos", name="uq_word_language_lemma_pos"
        ),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    language_code: Mapped[str] = mapped_column(String(16), nullable=False)
    lemma: Mapped[str] = mapped_column(Text, nullable=False)
    lemma_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pos: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")


class WordForm(Base):
    __tablename__ = "word_form"
    __table_args__ = (
        UniqueConstraint("word_id", "form_hash", name="uq_word_form_word_hash"),
        UniqueConstraint("id", "word_id", name="uq_word_form_id_word"),
        Index("ix_word_form_hash", "form_hash"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    word_id: Mapped[int] = mapped_column(
        ForeignKey("word.id", ondelete="CASCADE"), nullable=False
    )
    normalized_form: Mapped[str] = mapped_column(Text, nullable=False)
    form_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class BookWord(Base):
    __tablename__ = "book_word"
    __table_args__ = (
        Index("ix_book_word_word_run", "word_id", "analysis_run_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    analysis_run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_run.id", ondelete="CASCADE"), primary_key=True
    )
    word_id: Mapped[int] = mapped_column(
        ForeignKey("word.id", ondelete="RESTRICT"), primary_key=True
    )
    occurrences: Mapped[int] = mapped_column(BigInteger, nullable=False)
    relative_frequency: Mapped[float] = mapped_column(Float, nullable=False)
    document_frequency: Mapped[int] = mapped_column(Integer, nullable=False)


class BookWordForm(Base):
    __tablename__ = "book_word_form"

    analysis_run_id: Mapped[str] = mapped_column(
        String(36), primary_key=True
    )
    word_form_id: Mapped[int] = mapped_column(
        Integer, primary_key=True
    )
    word_id: Mapped[int] = mapped_column(Integer, nullable=False)
    occurrences: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["analysis_run_id", "word_id"],
            ["book_word.analysis_run_id", "book_word.word_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["word_form_id", "word_id"],
            ["word_form.id", "word_form.word_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_book_word_form_form_run", "word_form_id", "analysis_run_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )


class DistinctiveBaseline(Base):
    __tablename__ = "distinctive_baseline"
    __table_args__ = (
        UniqueConstraint("group_hash", name="uq_distinctive_baseline_group"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    language_code: Mapped[str] = mapped_column(String(16), nullable=False)
    lemmatizer_name: Mapped[str] = mapped_column(String(64), nullable=False)
    lemmatizer_version: Mapped[str | None] = mapped_column(String(64))
    rules_version: Mapped[int] = mapped_column(Integer, nullable=False)
    book_count: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, default=_utc_now_naive
    )


class DistinctiveBaselineWord(Base):
    __tablename__ = "distinctive_baseline_word"

    baseline_id: Mapped[int] = mapped_column(
        ForeignKey("distinctive_baseline.id", ondelete="CASCADE"), primary_key=True
    )
    lemma_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    lemma: Mapped[str] = mapped_column(Text, nullable=False)
    containing_books: Mapped[int] = mapped_column(Integer, nullable=False)
    rate_sum: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )


class DictionarySource(Base):
    """One imported dictionary source for one analysis language."""

    __tablename__ = "dictionary_source"
    __table_args__ = (
        UniqueConstraint("language_code", name="uq_dictionary_source_language"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    language_code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(128), nullable=False)
    license: Mapped[str] = mapped_column(String(256), nullable=False)
    license_url: Mapped[str | None] = mapped_column(String(1024))
    source_url: Mapped[str | None] = mapped_column(String(1024))
    entry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    imported_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, default=_utc_now_naive
    )


class DictionaryEntry(Base):
    """A dictionary definition for one lemma, part of speech, and sense order."""

    __tablename__ = "dictionary_entry"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "language_code",
            "lemma_hash",
            "pos",
            "sense_rank",
            name="uq_dictionary_entry_sense",
        ),
        Index(
            "ix_dictionary_entry_lookup",
            "language_code",
            "lemma_hash",
            "sense_rank",
        ),
        Index(
            "ix_dictionary_entry_lemma",
            "language_code",
            "lemma",
            mysql_length={"lemma": 191},
        ),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("dictionary_source.id", ondelete="CASCADE"), nullable=False
    )
    language_code: Mapped[str] = mapped_column(String(16), nullable=False)
    lemma: Mapped[str] = mapped_column(Text, nullable=False)
    lemma_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pos: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")
    sense_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    examples: Mapped[list | None] = mapped_column(JSON)
    synonyms: Mapped[list | None] = mapped_column(JSON)
    source_url: Mapped[str | None] = mapped_column(String(1024))
