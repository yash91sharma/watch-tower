"""Fixtures for the Docker tests (marker `docker`). See tests/docker/env.py."""

import fcntl
import tempfile
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.docker.env import start_test_env

LOCK_FILE = Path(tempfile.gettempdir()) / "wt_docker_tests.lock"


@contextmanager
def env_lock() -> Generator[None]:
    """Only one process at a time uses the test containers. The others wait."""
    with LOCK_FILE.open("w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


@pytest.fixture(scope="session")
def started_env() -> dict[str, str]:
    with env_lock():
        return start_test_env()


@pytest.fixture
def docker_env(started_env: dict[str, str]) -> Iterator[dict[str, str]]:
    """All test containers, healthy. Name -> container id.

    The tests run in parallel, but the tests with this fixture run one at a time: some
    of them restart the socket proxy or make a container unhealthy.
    """
    with env_lock():
        yield started_env
