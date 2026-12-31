"""Docker test: the events stream through the socket proxy (task 6.5)."""

import asyncio
import subprocess

import pytest
from sqlalchemy import Engine

from tests.docker.env import APP_IMAGE, PROXY_TCP_URL, docker, wait_healthy
from wt.bus import Bus, Topic
from wt.docker.client import DockerClient
from wt.docker.events import follow_events
from wt.docker.inventory import Inventory
from wt.docker.types import DockerEvent, EventAction

pytestmark = [pytest.mark.docker, pytest.mark.anyio]
APP_IMAGE_TAG = f"{APP_IMAGE}:1.0.0"


async def test_restart_of_a_container_gives_events(
    docker_env: dict[str, str], db_engine: Engine
) -> None:
    client = DockerClient(PROXY_TCP_URL)
    inventory, bus = Inventory(db_engine), Bus()
    subscription = bus.subscribe([Topic.CONTAINER])
    task = asyncio.create_task(follow_events(client.events(), client, inventory, bus))
    try:
        await asyncio.sleep(0.5)  # noqa: TID251  (let the stream connect)
        await asyncio.to_thread(docker, "restart", "-t", "1", "wt_test_healthy")
        names: set[str] = set()
        async with asyncio.timeout(20):
            while "wt_test_healthy" not in names:
                names.add((await subscription.get()).data["name"])
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.close()
        await asyncio.to_thread(wait_healthy, ["wt_test_healthy"])

    live = inventory.get("wt_test_healthy")
    assert live is not None
    assert live.state == "running"


# Containers for the crash alert events. They are made one time and started again by
# each run. wt.enable=false: the other tests do not see them.
EVENT_CONTAINERS = {
    # Ignores SIGTERM, so `docker stop` kills it (exit 137).
    "wt_test_ev_stop": ["--entrypoint", "sleep", APP_IMAGE_TAG, "300"],
    "wt_test_ev_crash": ["--entrypoint", "sh", APP_IMAGE_TAG, "-c", "sleep 1; exit 3"],
    "wt_test_ev_oom": [
        "--memory",
        "16m",
        "--memory-swap",
        "16m",
        "--entrypoint",
        "sh",
        APP_IMAGE_TAG,
        "-c",
        "sleep 1; x=$(head -c 200000000 /dev/zero | tr '\\0' a)",
    ],
}


def start_event_container(name: str) -> None:
    """Start the container again, or make it the first time."""
    try:
        docker("start", name)
    except subprocess.CalledProcessError:
        docker(
            "run", "-d", "--name", name, "--label", "wt.enable=false",
            *EVENT_CONTAINERS[name],
        )  # fmt: skip


async def events_until(
    client: DockerClient, name: str, wanted: set[EventAction]
) -> list[DockerEvent]:
    """The events of `name`, until each of the `wanted` events came."""
    found: list[DockerEvent] = []
    async with asyncio.timeout(30):
        async for item in client.events():
            if item.name == name:
                found.append(item)
                if wanted <= {event.action for event in found}:
                    return found
    raise AssertionError(f"The stream stopped before {wanted}")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("wt_test_ev_crash", {("start", None), ("die", 3)}),
        # Docker sends the oom before the die, or some ms after it.
        ("wt_test_ev_oom", {("start", None), ("oom", None), ("die", 137)}),
    ],
)
async def test_a_crash_and_an_oom_kill_give_die_with_the_exit_code(
    docker_env: dict[str, str], name: str, expected: set[tuple[EventAction, int | None]]
) -> None:
    client = DockerClient(PROXY_TCP_URL)
    try:
        wanted: set[EventAction] = {action for action, _ in expected}
        task = asyncio.create_task(events_until(client, name, wanted))
        await asyncio.sleep(0.5)  # noqa: TID251  (let the stream connect)
        await asyncio.to_thread(start_event_container, name)
        found = await task
    finally:
        await client.close()

    assert {(item.action, item.exit_code) for item in found} == expected


async def test_docker_stop_gives_kill_before_die(
    docker_env: dict[str, str],
) -> None:
    name = "wt_test_ev_stop"
    client = DockerClient(PROXY_TCP_URL)
    try:
        await asyncio.to_thread(start_event_container, name)
        task = asyncio.create_task(events_until(client, name, {"die"}))
        await asyncio.sleep(0.5)  # noqa: TID251  (let the stream connect)
        await asyncio.to_thread(docker, "stop", "-t", "1", name)
        found = await task
    finally:
        await client.close()

    actions = [item.action for item in found]
    # SIGTERM, then SIGKILL after the timeout. A kill always comes before the die, so
    # the crash alert sees a manual stop. (Docker 29 also sends stop before die.)
    assert actions[:2] == ["kill", "kill"]
    assert (actions[-1], found[-1].exit_code) == ("die", 137)
