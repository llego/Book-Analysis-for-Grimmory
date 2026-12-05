"""MariaDB engine configuration for the companion-owned database."""

import os
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from storage.config import (
    AnalysisDatabaseConfigurationError,
    validate_analysis_database_url,
)
from storage.repository import AnalysisRepository
from storage.library_jobs import LibraryJobRepository
from storage.database_overview import DatabaseOverviewRepository


@lru_cache(maxsize=4)
def _sessions_for_url(database_url: str):
    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=1800,
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


@lru_cache(maxsize=4)
def _repository_for_url(database_url: str) -> AnalysisRepository:
    return AnalysisRepository(_sessions_for_url(database_url))


@lru_cache(maxsize=4)
def _library_jobs_for_url(database_url: str) -> LibraryJobRepository:
    return LibraryJobRepository(_sessions_for_url(database_url))


@lru_cache(maxsize=4)
def _database_overview_for_url(database_url: str) -> DatabaseOverviewRepository:
    return DatabaseOverviewRepository(_sessions_for_url(database_url))


def get_analysis_repository() -> AnalysisRepository:
    """Return the repository configured for the dedicated analysis schema."""
    return _repository_for_url(_configured_url())


def get_library_job_repository() -> LibraryJobRepository:
    """Return the library queue in the same dedicated companion schema."""
    return _library_jobs_for_url(_configured_url())


def get_database_overview_repository() -> DatabaseOverviewRepository:
    """Inspect only the validated, companion-owned schema."""
    return _database_overview_for_url(_configured_url())


def _configured_url() -> str:
    database_url = os.environ.get("ANALYSIS_DATABASE_URL", "").strip()
    if not database_url:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL is not configured."
        )

    validate_analysis_database_url(database_url)
    return database_url
