"""Configuration validation for the separate analysis database."""

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


class AnalysisDatabaseConfigurationError(RuntimeError):
    """Raised when the companion's separate analysis database is not configured."""


def validate_analysis_database_url(database_url: str) -> None:
    """Refuse non-MariaDB URLs and any database other than our own schema."""
    try:
        parsed_url = make_url(database_url)
    except ArgumentError as exc:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL is invalid."
        ) from exc

    if parsed_url.drivername != "mysql+pymysql":
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL must use mysql+pymysql for MariaDB."
        )
    if parsed_url.database != "grimmory_book_analyzer":
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL must target the separate grimmory_book_analyzer database."
        )


def parse_analysis_database_url(database_url: str) -> URL:
    """Validate and return the parsed app URL for bootstrap operations."""
    validate_analysis_database_url(database_url)
    return make_url(database_url)
