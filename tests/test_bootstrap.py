"""Tests for the container's idempotent database bootstrap."""

from unittest.mock import Mock

import pytest
from sqlalchemy.engine import make_url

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
