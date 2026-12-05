"""Check that the development stack stays separate from the deployed app."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def dev_stack():
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Docker Compose is not available")
    version = subprocess.run(
        [docker, "compose", "version"], capture_output=True, text=True, check=False
    )
    if version.returncode:
        pytest.skip("Docker Compose is not available")

    # Do not let a developer's real credentials or Compose settings affect the
    # sample configuration being tested.
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("ANALYSIS_DEV_", "GRIMMORY_DEV_", "COMPOSE_"))
    }
    result = subprocess.run(
        [
            docker, "compose", "--env-file", ".env.dev.example",
            "-f", "compose.dev.yaml", "config", "--format", "json",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_dev_stack_uses_its_own_unpublished_database(dev_stack):
    services = dev_stack["services"]
    assert set(services) == {"analysis-dev", "mariadb-dev"}

    database = services["mariadb-dev"]
    assert not database.get("ports")
    assert any(
        mount["type"] == "volume" and mount["target"] == "/var/lib/mysql"
        for mount in database["volumes"]
    )

    app = services["analysis-dev"]
    for key in ("ANALYSIS_DATABASE_URL", "ANALYSIS_DB_ADMIN_URL"):
        assert urlsplit(app["environment"][key]).hostname == "mariadb-dev"
    assert urlsplit(app["environment"]["ANALYSIS_DATABASE_URL"]).path == (
        "/grimmory_book_analysis"
    )
    assert app["depends_on"]["mariadb-dev"]["condition"] == "service_healthy"


def test_dev_app_has_private_default_port_and_read_only_live_source(dev_stack):
    app = dev_stack["services"]["analysis-dev"]
    assert app["image"] == "grimmory-book-analysis:dev"
    assert app["user"] == "1000:1000"
    assert "--reload" in app["command"]
    assert len(app["ports"]) == 1
    port = app["ports"][0]
    assert port["host_ip"] == "127.0.0.1"
    assert str(port["published"]) == "8456"
    assert port["target"] == 8455

    mounts = {mount["target"]: mount for mount in app["volumes"]}
    assert set(mounts) == {
        "/app/analyzer", "/app/integrations", "/app/storage", "/app/web",
        "/app/migrations", "/app/alembic.ini",
    }
    assert all(mount["type"] == "bind" and mount["read_only"] for mount in mounts.values())
