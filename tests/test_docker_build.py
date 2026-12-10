"""Check that private files cannot enter the Docker build context or Git."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIRS = ("analyzer", "integrations", "storage", "web", "migrations")
TOP_LEVEL_FILES = (
    "Dockerfile", "pyproject.toml", "uv.lock", "alembic.ini", "docker-entrypoint.sh",
)
BUILD_FILES = (
    "scripts/build_dictionaries.py",
    "docs/dictionaries.md",
    "docs/word-rarity.md",
)
# Files inside the copied directories that the image does not need. Everything
# else must be shipped: an asset added without an allowlist entry fails the test.
NOT_SHIPPED = {
    Path("migrations/README"),  # Alembic template notes, not read at runtime
}


def _runtime_files() -> set[Path]:
    return {
        path.relative_to(ROOT)
        for directory in RUNTIME_DIRS
        for path in (ROOT / directory).rglob("*")
        if path.is_file() and "__pycache__" not in path.relative_to(ROOT).parts
    }


def _docker_or_skip() -> str:
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Docker is not available")
    info = subprocess.run(
        [docker, "info"], capture_output=True, text=True, check=False, timeout=30
    )
    if info.returncode:
        pytest.skip("Docker daemon is not available")
    buildx = subprocess.run(
        [docker, "buildx", "version"], capture_output=True, text=True, check=False
    )
    if buildx.returncode:
        pytest.skip("Docker BuildKit is required for the context test")
    return docker


def test_docker_context_ships_every_runtime_file_and_no_private_data(tmp_path):
    docker = _docker_or_skip()

    on_disk = _runtime_files()
    assert NOT_SHIPPED <= on_disk, "NOT_SHIPPED lists files that no longer exist"
    expected = (
        (on_disk - NOT_SHIPPED)
        | set(map(Path, TOP_LEVEL_FILES))
        | set(map(Path, BUILD_FILES))
    )
    private_files = set(map(Path, [
        ".env", ".env.production", "credentials.ini", "private.pdf",
        "data/mariadb/mysql/ibdata1", "data/grimmory/config.json",
        "data/bookdrop/private.epub", "analyzer/.env", "web/.env",
        "web/static/private.svg", "migrations/versions/private.json",
        "tests/private.py", "scripts/private.py",
    ]))

    context = tmp_path / "context"
    context.mkdir()
    shutil.copyfile(ROOT / ".dockerignore", context / ".dockerignore")
    for path in on_disk | expected | private_files:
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
    shipped = output / "context"
    for path in expected:
        assert (shipped / path).is_file(), f"Runtime file not shipped: {path}"
    for path in NOT_SHIPPED | private_files:
        assert not (shipped / path).exists(), f"Unexpectedly shipped: {path}"


def test_dockerfile_pins_open_english_wordnet_archive():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "english_wordnet.zip" in dockerfile
    assert "d5441a8972de29d18559068eb2c1004af864b1921adb5cb0958f7b9e4dacc802" in dockerfile
    assert "averaged_perceptron_tagger_eng punkt_tab" in dockerfile
    assert "averaged_perceptron_tagger_eng wordnet punkt_tab" not in dockerfile


def test_dockerfile_prunes_unused_wordfreq_reference_data():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "large_en.msgpack.gz" in dockerfile
    assert "large_sv.msgpack.gz" in dockerfile
    assert "large_fi.msgpack.gz" in dockerfile
    assert "docs/word-rarity.md" in dockerfile


def test_git_ignores_local_data_and_secrets_but_keeps_examples(tmp_path):
    git = shutil.which("git")
    if not git:
        pytest.skip("Git is not available")
    # Ignore the developer's global/system configuration, whose excludesFile may
    # match files this test expects to stay tracked.
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True, env=env)
    shutil.copyfile(ROOT / ".gitignore", tmp_path / ".gitignore")

    def ignored(path):
        result = subprocess.run(
            [git, "-C", str(tmp_path), "check-ignore", "--no-index", "-q", "--", path],
            check=False,
            env=env,
        )
        assert result.returncode in (0, 1)
        return result.returncode == 0

    for path in ("data/mariadb/mysql/ibdata1", "data/grimmory/config.json",
                 "data/bookdrop/private.pdf", ".env", ".env.dev", ".env.production"):
        assert ignored(path), f"Not ignored: {path}"
    for path in (".env.example", ".env.dev.example", "analyzer/basic_stats.py",
                 "web/static/index.html", "pyproject.toml"):
        assert not ignored(path), f"Unexpectedly ignored: {path}"
