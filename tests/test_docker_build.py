"""Check that private files cannot enter the Docker build context or Git."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_docker_context_allows_runtime_files_but_excludes_private_data(tmp_path):
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Docker is not available")
    info = subprocess.run(
        [docker, "info"], capture_output=True, text=True, check=False, timeout=30
    )
    if info.returncode:
        pytest.skip("Docker daemon is not available")

    context = tmp_path / "context"
    context.mkdir()
    shutil.copyfile(ROOT / ".dockerignore", context / ".dockerignore")
    runtime_files = {
        path.relative_to(ROOT)
        for directory in ("analyzer", "integrations", "storage", "web", "migrations")
        for path in (ROOT / directory).rglob("*.py")
    }
    runtime_files.update(map(Path, [
        "Dockerfile", "pyproject.toml", "uv.lock", "alembic.ini", "docker-entrypoint.sh",
        "migrations/script.py.mako", "web/static/index.html",
        "web/static/data-model.svg", "web/static/favicon.svg",
    ]))
    private_files = set(map(Path, [
        ".env", ".env.production", "credentials.ini", "private.pdf",
        "data/mariadb/mysql/ibdata1", "data/grimmory/config.json",
        "data/bookdrop/private.epub", "analyzer/.env", "analyzer/private.json",
        "storage/private.db", "web/.env", "web/static/private.svg",
        "migrations/versions/private.json", "tests/private.py",
    ]))
    for path in runtime_files | private_files:
        target = context / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("fixture", encoding="utf-8")

    output = tmp_path / "export"
    subprocess.run(
        [docker, "build", "--no-cache", "--file", "-", "--output",
         f"type=local,dest={output}", str(context)],
        input="FROM scratch\nCOPY . /context/\n",
        env={**os.environ, "DOCKER_BUILDKIT": "1"},
        capture_output=True, text=True, check=True, timeout=120,
    )
    for path in runtime_files:
        assert (output / "context" / path).is_file(), f"Missing runtime file: {path}"
    for path in private_files:
        assert not (output / "context" / path).exists(), f"Private file included: {path}"


def test_git_ignores_local_data_and_secrets_but_keeps_examples(tmp_path):
    git = shutil.which("git")
    if not git:
        pytest.skip("Git is not available")
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True)
    shutil.copyfile(ROOT / ".gitignore", tmp_path / ".gitignore")

    def ignored(path):
        result = subprocess.run(
            [git, "-C", str(tmp_path), "check-ignore", "--no-index", "-q", "--", path],
            check=False,
        )
        assert result.returncode in (0, 1)
        return result.returncode == 0

    for path in ("data/mariadb/mysql/ibdata1", "data/grimmory/config.json",
                 "data/bookdrop/private.pdf", ".env", ".env.dev", ".env.production"):
        assert ignored(path), f"Not ignored: {path}"
    for path in (".env.example", ".env.dev.example", "analyzer/basic_stats.py",
                 "web/static/index.html", "pyproject.toml"):
        assert not ignored(path), f"Unexpectedly ignored: {path}"
