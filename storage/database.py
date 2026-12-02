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


@lru_cache(maxsize=4)
def _repository_for_url(database_url: str) -> AnalysisRepository:
    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=1800,
    )
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    return AnalysisRepository(sessions)


def get_analysis_repository() -> AnalysisRepository:
    """Return the repository configured for the dedicated analysis schema."""
    database_url = os.environ.get("ANALYSIS_DATABASE_URL", "").strip()
    if not database_url:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL is not configured."
        )

    validate_analysis_database_url(database_url)
    return _repository_for_url(database_url)
