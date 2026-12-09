"""Tests for the container's idempotent database bootstrap."""

import logging
from unittest.mock import Mock
from urllib.parse import quote

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from storage import bootstrap
from storage.bootstrap import (
    _validate_admin_url,
    provision_analysis_database,
)
from storage.config import AnalysisDatabaseConfigurationError


APP_URL = (
    "mysql+pymysql://analysis_app:p%40ss%27word@mariadb:3306/"
    "grimmory_book_analysis?charset=utf8mb4"
)


def test_provisions_only_companion_schema_and_binds_account_secrets():
    connection = Mock()

    provision_analysis_database(connection, APP_URL)

    calls = connection.exec_driver_sql.call_args_list
    assert len(calls) == 4
    assert "CREATE DATABASE IF NOT EXISTS `grimmory_book_analysis`" in calls[0].args[0]
    assert "CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s" == calls[1].args[0]
    assert calls[1].args[1] == ("analysis_app", "%", "p@ss'word")
    assert calls[2].args[0] == "ALTER USER %s@%s IDENTIFIED BY %s"
    assert calls[2].args[1] == ("analysis_app", "%", "p@ss'word")
    assert calls[3].args[0] == (
        "GRANT ALL PRIVILEGES ON `grimmory_book_analysis`.* TO %s@%s"
    )
    assert calls[3].args[1] == ("analysis_app", "%")
    assert all("p@ss'word" not in call.args[0] for call in calls)


def test_rejects_admin_url_for_different_mariadb_server():
    app_url = make_url(APP_URL)

    with pytest.raises(AnalysisDatabaseConfigurationError, match="same server"):
        _validate_admin_url(
            "mysql+pymysql://root:secret@other-db:3306/mysql",
            app_url,
        )


def test_admin_url_requires_mariadb_driver():
    app_url = make_url(APP_URL)

    with pytest.raises(AnalysisDatabaseConfigurationError, match=r"mysql\+pymysql"):
        _validate_admin_url("postgresql://root:secret@mariadb:3306/mysql", app_url)


def test_app_account_must_differ_from_bootstrap_account():
    from storage.bootstrap import bootstrap_and_migrate

    with pytest.raises(AnalysisDatabaseConfigurationError, match="different"):
        bootstrap_and_migrate(
            app_database_url="mysql+pymysql://analysis_app:secret@mariadb:3306/grimmory_book_analysis",
            admin_database_url="mysql+pymysql://analysis_app:admin-secret@mariadb:3306/mysql",
        )


def test_bootstrap_error_is_actionable_without_logging_passwords(monkeypatch, caplog):
    password = "bootstrap@test-secret"
    encoded_password = quote(password, safe="")
    monkeypatch.setenv(
        "ANALYSIS_DATABASE_URL",
        "mysql+pymysql://analysis_app:"
        f"{encoded_password}@mariadb:3306/grimmory_book_analysis?charset=utf8mb4",
    )
    monkeypatch.setenv(
        "ANALYSIS_DB_ADMIN_URL",
        f"mysql+pymysql://root:{encoded_password}@mariadb:3306/mysql",
    )

    def fail_bootstrap(**kwargs):
        raise OperationalError(
            "SELECT 1",
            {},
            Exception(
                "Access denied for user 'root'@'mariadb' "
                f"(using password: {password}, encoded: {encoded_password})"
            ),
        )

    monkeypatch.setattr(bootstrap, "bootstrap_and_migrate", fail_bootstrap)

    with caplog.at_level(logging.ERROR, logger="storage.bootstrap"):
        with pytest.raises(SystemExit):
            bootstrap.main()

    assert "Access denied for user" in caplog.text
    assert "Check ANALYSIS_DATABASE_URL and ANALYSIS_DB_ADMIN_URL" in caplog.text
    assert password not in caplog.text
    assert encoded_password not in caplog.text


def test_adopts_legacy_dictionary_revision_names(tmp_path):
    legacy_revision, current_revision = next(
        iter(bootstrap.LEGACY_ALEMBIC_REVISIONS.items())
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'revisions.db'}")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE alembic_version "
            "(version_num VARCHAR(32) NOT NULL)"
        ))
        connection.execute(
            text(
                "INSERT INTO alembic_version (version_num) "
                "VALUES (:version)"
            ),
            {"version": legacy_revision},
        )

    bootstrap._adopt_legacy_revision_names(str(engine.url))

    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == current_revision
