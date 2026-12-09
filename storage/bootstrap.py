"""Provision the analysis database and migrate it before starting the app."""

import logging
import os
from pathlib import Path
from urllib.parse import quote, quote_plus

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from storage.config import (
    AnalysisDatabaseConfigurationError,
    parse_analysis_database_url,
)

logger = logging.getLogger("storage.bootstrap")
DATABASE_NAME = "grimmory_book_analysis"
DEFAULT_USER_HOST = "%"
# Earlier releases used the former dictionary revision names. Existing
# databases are adopted to the current revision names before Alembic resolves
# the upgrade path; the 0007 migration then renames the tables and indexes in
# place.
LEGACY_ALEMBIC_REVISIONS = {
    "0005_lexicon": "0005_dictionary",
    "0006_lexicon_search_index": "0006_dictionary_search_index",
}


def _redact_database_passwords(message: str, *database_urls: str) -> str:
    """Remove account passwords from database error text before logging."""
    for database_url in database_urls:
        try:
            password = make_url(database_url).password
        except (ArgumentError, ValueError):
            continue
        if not password:
            continue
        for variant in {password, quote(password, safe=""), quote_plus(password)}:
            message = message.replace(variant, "***")
    return message


def _database_error_detail(exc: Exception, *database_urls: str) -> str:
    """Return the actionable first line of a database error, with secrets hidden."""
    message = str(exc).strip()
    first_line = message.splitlines()[0] if message else ""
    return _redact_database_passwords(first_line, *database_urls)


def _validate_admin_url(admin_database_url: str, app_url: URL) -> URL:
    try:
        admin_url = make_url(admin_database_url)
    except ArgumentError as exc:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DB_ADMIN_URL is not a valid database URL."
        ) from exc

    if admin_url.drivername != "mysql+pymysql":
        raise AnalysisDatabaseConfigurationError(
            "The MariaDB bootstrap URL must use mysql+pymysql."
        )
    if not admin_url.host or not admin_url.username or not admin_url.password:
        raise AnalysisDatabaseConfigurationError(
            "The MariaDB bootstrap URL must include a host, username, and password."
        )
    if (
        admin_url.host.casefold() != (app_url.host or "").casefold()
        or (admin_url.port or 3306) != (app_url.port or 3306)
    ):
        raise AnalysisDatabaseConfigurationError(
            "The MariaDB bootstrap URL and analysis URL must target the same server."
        )
    return admin_url


def provision_analysis_database(
    connection: Connection,
    app_database_url: str,
    user_host: str = DEFAULT_USER_HOST,
) -> None:
    """Create the companion schema and reconcile its app account and grants.

    Account values are bound as DB-API parameters rather than interpolated into
    SQL, including passwords containing punctuation or quotes.
    """
    app_url = parse_analysis_database_url(app_database_url)
    if not app_url.username or not app_url.password:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL must include the dedicated app username and password."
        )
    if not user_host.strip():
        raise AnalysisDatabaseConfigurationError("The app database user host cannot be empty.")

    account = (app_url.username, user_host)
    connection.exec_driver_sql(
        f"CREATE DATABASE IF NOT EXISTS `{DATABASE_NAME}` "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )
    connection.exec_driver_sql(
        "CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s",
        (*account, app_url.password),
    )
    # Treat ANALYSIS_DATABASE_URL as the source of truth if the account already
    # exists and its configured password has changed.
    connection.exec_driver_sql(
        "ALTER USER %s@%s IDENTIFIED BY %s",
        (*account, app_url.password),
    )
    connection.exec_driver_sql(
        f"GRANT ALL PRIVILEGES ON `{DATABASE_NAME}`.* TO %s@%s",
        account,
    )


def _adopt_legacy_revision_names(app_database_url: str) -> None:
    """Map historical revision names to the current dictionary names."""
    engine = create_engine(app_database_url, pool_pre_ping=True)
    try:
        if not inspect(engine).has_table("alembic_version"):
            return
        with engine.begin() as connection:
            versions = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalars().all()
            for version in versions:
                replacement = LEGACY_ALEMBIC_REVISIONS.get(str(version))
                if replacement is None:
                    continue
                connection.execute(
                    text(
                        "UPDATE alembic_version SET version_num = :replacement "
                        "WHERE version_num = :version"
                    ),
                    {"replacement": replacement, "version": version},
                )
                # The adopted version always leaves 0007 (or 0006 and 0007)
                # pending. Both migrations are idempotent and run on the next
                # startup, so a crash after this update is recovered rather
                # than skipping schema changes.
                logger.info(
                    "Adopted dictionary Alembic revision %s for %s.",
                    replacement,
                    version,
                )
    finally:
        engine.dispose()


def bootstrap_and_migrate(
    *,
    app_database_url: str,
    admin_database_url: str,
    user_host: str = DEFAULT_USER_HOST,
) -> None:
    app_url = parse_analysis_database_url(app_database_url)
    admin_url = _validate_admin_url(admin_database_url, app_url)
    if not app_url.username or not app_url.password:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL must include a dedicated username and non-empty password."
        )
    if app_url.username.casefold() in {"root", "mysql.sys", "mariadb.sys"}:
        raise AnalysisDatabaseConfigurationError(
            "ANALYSIS_DATABASE_URL must use a dedicated non-administrator account."
        )
    if app_url.username.casefold() == (admin_url.username or "").casefold():
        raise AnalysisDatabaseConfigurationError(
            "The app database account must be different from the bootstrap administrator."
        )
    admin_engine = create_engine(admin_url, pool_pre_ping=True, pool_recycle=1800)
    try:
        with admin_engine.begin() as connection:
            provision_analysis_database(connection, app_database_url, user_host)
    finally:
        admin_engine.dispose()

    _adopt_legacy_revision_names(app_database_url)

    project_root = Path(__file__).resolve().parents[1]
    alembic_config = Config(str(project_root / "alembic.ini"))
    # The migration env validates and reads the app URL from the environment.
    os.environ["ANALYSIS_DATABASE_URL"] = app_database_url
    command.upgrade(alembic_config, "head")
    logger.info("Analysis database is ready and migrations are current.")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )
    app_database_url = os.environ.get("ANALYSIS_DATABASE_URL", "").strip()
    if not app_database_url:
        raise SystemExit("ANALYSIS_DATABASE_URL is required for database bootstrap.")
    admin_database_url = os.environ.get("ANALYSIS_DB_ADMIN_URL", "").strip()
    if not admin_database_url:
        raise SystemExit("ANALYSIS_DB_ADMIN_URL is required for database bootstrap.")
    user_host = os.environ.get("ANALYSIS_DB_USER_HOST", DEFAULT_USER_HOST)

    try:
        bootstrap_and_migrate(
            app_database_url=app_database_url,
            admin_database_url=admin_database_url,
            user_host=user_host,
        )
    except (AnalysisDatabaseConfigurationError, SQLAlchemyError) as exc:
        detail = _database_error_detail(exc, app_database_url, admin_database_url)
        logger.error(
            "Analysis database bootstrap failed (%s)%s. Check ANALYSIS_DATABASE_URL "
            "and ANALYSIS_DB_ADMIN_URL credentials, host, port, and grants.",
            type(exc).__name__,
            f": {detail}" if detail else "",
        )
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
