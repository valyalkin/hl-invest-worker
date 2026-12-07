"""Shared setup. Unit tests need nothing installed; integration tests need only Docker.

Everything under `tests/integration/` is marked `integration` automatically, so
`uv run pytest -m "not integration"` is the no-Docker run.
"""

import os
from pathlib import Path

import pytest

INTEGRATION_DIR = Path(__file__).parent / "integration"

# testcontainers' reaper bind-mounts the Docker socket. On Docker Desktop for macOS the client's
# socket path does not exist inside the Docker VM; /var/run/docker.sock does, there and on CI.
# Must be set before testcontainers is imported.
os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if INTEGRATION_DIR in item.path.parents:
            item.add_marker(pytest.mark.integration)
