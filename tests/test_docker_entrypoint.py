"""Tests for the container startup sequence."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = PROJECT_ROOT / "docker-entrypoint.sh"


def _write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(0o755)


def test_entrypoint_bootstraps_then_unsets_admin_url_before_server(tmp_path):
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX shell is required to test the container entrypoint")

    log_path = tmp_path / "entrypoint.log"
    fake_python = tmp_path / "python"
    fake_server = tmp_path / "server"
    _write_executable(
        fake_python,
        '#!/bin/sh\nprintf "bootstrap:%s:%s\\n" "$*" "${ANALYSIS_DB_ADMIN_URL-unset}" >> "$ENTRYPOINT_LOG"\n',
    )
    _write_executable(
        fake_server,
        '#!/bin/sh\nprintf "server:%s:%s\\n" "${ANALYSIS_DB_ADMIN_URL-unset}" "$*" >> "$ENTRYPOINT_LOG"\n',
    )
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ.get('PATH', '')}",
        "ANALYSIS_DB_ADMIN_URL": "admin-secret-url",
        "ENTRYPOINT_LOG": str(log_path),
    }

    result = subprocess.run(
        [shell, str(ENTRYPOINT), str(fake_server), "--serve"],
        env=env,
        check=False,
    )

    assert result.returncode == 0
    assert log_path.read_text(encoding="utf-8").splitlines() == [
        "bootstrap:-m storage.bootstrap:admin-secret-url",
        "bootstrap:-m storage.dictionary_import:unset",
        "server:unset:--serve",
    ]


def test_entrypoint_does_not_start_server_when_bootstrap_fails(tmp_path):
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX shell is required to test the container entrypoint")

    log_path = tmp_path / "entrypoint.log"
    fake_python = tmp_path / "python"
    fake_server = tmp_path / "server"
    _write_executable(
        fake_python,
        '#!/bin/sh\nprintf "bootstrap\\n" >> "$ENTRYPOINT_LOG"\nexit 23\n',
    )
    _write_executable(
        fake_server,
        '#!/bin/sh\nprintf "server\\n" >> "$ENTRYPOINT_LOG"\n',
    )
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ.get('PATH', '')}",
        "ANALYSIS_DB_ADMIN_URL": "admin-secret-url",
        "ENTRYPOINT_LOG": str(log_path),
    }

    result = subprocess.run(
        [shell, str(ENTRYPOINT), str(fake_server)],
        env=env,
        check=False,
    )

    assert result.returncode == 23
    assert log_path.read_text(encoding="utf-8").splitlines() == ["bootstrap"]
