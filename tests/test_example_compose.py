"""Check that the new-user example stack stays valid and configurable."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _docker_compose() -> str:
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Docker Compose is not available")
    version = subprocess.run(
        [docker, "compose", "version"], capture_output=True, text=True, check=False
    )
    if version.returncode:
        pytest.skip("Docker Compose is not available")
    return docker


def _load_config(**overrides) -> dict:
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(
            ("ANALYSIS_", "GRIMMORY_", "MYSQL_", "MARIADB_", "COMPOSE_")
        )
        and key not in {"PUID", "PGID", "TZ"}
    }
    env.update(overrides)
    result = subprocess.run(
        [
            _docker_compose(), "compose", "--env-file", ".env.example",
            "-f", "compose.example.yaml", "config", "--format", "json",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def example_stack() -> dict:
    return _load_config()


def test_example_stack_contains_the_complete_reference_services(example_stack):
    services = example_stack["services"]
    assert set(services) == {"mariadb", "grimmory", "analysis"}

    analysis = services["analysis"]
    assert analysis["depends_on"]["mariadb"]["condition"] == "service_healthy"
    assert analysis["depends_on"]["grimmory"]["condition"] == "service_started"
    assert analysis["restart"] == "unless-stopped"
    assert analysis["healthcheck"]["test"][0] == "CMD"


def test_example_analysis_service_starts_with_safe_defaults(example_stack):
    analysis = example_stack["services"]["analysis"]
    env = analysis["environment"]

    assert analysis["image"].startswith(
        "ghcr.io/llego/book-analysis-for-grimmory:"
    )
    assert not analysis["image"].endswith(":latest")
    assert analysis["ports"] == [{
        "mode": "ingress",
        "host_ip": "127.0.0.1",
        "target": 8455,
        "published": "8455",
        "protocol": "tcp",
    }]
    assert env["ANALYSIS_DB_USER_HOST"] == "%"
    assert env["GRIMMORY_BASE_URL"] == "http://grimmory:6060"
    assert env["GRIMMORY_USERNAME"] == "analysis-reader"
    for name in (
        "ANALYSIS_DATABASE_URL",
        "ANALYSIS_DB_ADMIN_URL",
        "GRIMMORY_PASSWORD",
    ):
        assert env[name]


def test_example_stack_host_ports_can_be_changed():
    config = _load_config(ANALYSIS_PORT="18455", GRIMMORY_PORT="16060")

    assert config["services"]["analysis"]["ports"][0]["published"] == "18455"
    assert config["services"]["grimmory"]["ports"][0]["published"] == "16060"
