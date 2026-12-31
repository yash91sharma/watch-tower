"""Docker test: the Docker and Traefik facts that the log monitoring needs.

If one of these tests fails, the log reader or the access log rules must change.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from tests.docker.env import NETWORK, PROXY_TCP_URL, PROXY_URL, TRAEFIK, WEB, WEB_ALIAS
from wt import clock
from wt.clock import Clock, FakeClock
from wt.db.models import Container, ErrorType, LogSample, MetricTier
from wt.docker.client import DockerClient
from wt.docker.inventory import Inventory
from wt.docker.logs import LogLine
from wt.logs.access import parse_access_line
from wt.logs.reader import LogReader

pytestmark = [pytest.mark.docker, pytest.mark.anyio]


@pytest.fixture
async def client(docker_env: dict[str, str]) -> AsyncIterator[DockerClient]:
    client = DockerClient(PROXY_TCP_URL)
    yield client
    await client.close()


async def read(
    client: DockerClient, name: str, tail: int | None, since: datetime | None
) -> list[LogLine]:
    return [
        line async for line in client.logs(name, tail=tail, since=since, follow=False)
    ]


def timed(lines: list[LogLine]) -> list[tuple[datetime, str]]:
    return [(line.time, line.text) for line in lines if line.time is not None]


async def test_since_gives_the_line_at_that_time(client: DockerClient) -> None:
    """`since` includes a line with the same time. So the reader adds 1 µs."""
    last = timed(await read(client, "wt_test_healthy", tail=3, since=None))
    time, text = last[-2]

    same = timed(await read(client, "wt_test_healthy", tail=None, since=time))
    after = timed(
        await read(
            client, "wt_test_healthy", tail=None, since=time + timedelta(microseconds=1)
        )
    )

    assert same[0] == (time, text)
    assert after[0] == last[-1]


async def test_tail_and_since_give_the_newest_lines(client: DockerClient) -> None:
    """With more lines after `since` than `tail`, Docker gives the newest lines."""
    since = clock.now() - timedelta(seconds=6)

    newest = timed(await read(client, "wt_test_healthy", tail=2, since=since))
    every = timed(await read(client, "wt_test_healthy", tail=None, since=since))

    assert len(every) > 3
    assert len(newest) == 2
    assert all(time >= since for time, _ in every)
    assert newest[0] in every[-3:]


def networks(name: str) -> dict[str, Any]:
    """Raw inspect through the read-only proxy, as WT reads it."""
    response = httpx.get(f"{PROXY_URL}/containers/{name}/json")
    response.raise_for_status()
    return response.json()["NetworkSettings"]["Networks"]


async def test_inspect_gives_dns_names_and_ips(docker_env: dict[str, str]) -> None:
    network = networks(WEB)[NETWORK]

    assert WEB in network["DNSNames"]
    assert WEB_ALIAS in network["DNSNames"]
    assert network["IPAddress"]


async def send(host: str, path: str) -> int:
    async with httpx.AsyncClient() as http:
        response = await http.get(f"http://{TRAEFIK}{path}", headers={"Host": host})
    return response.status_code


async def access_lines(
    client: DockerClient, since: datetime, count: int
) -> list[tuple[LogLine, dict[str, Any]]]:
    """The JSON access lines of Traefik after `since`. Wait until there are `count`."""
    found: list[tuple[LogLine, dict[str, Any]]] = []
    async with asyncio.timeout(10):
        while len(found) < count:
            await clock.sleep(0.2)
            found = []
            for line in await read(client, TRAEFIK, tail=None, since=since):
                if line.text.startswith("{"):
                    data = json.loads(line.text)
                    if "DownstreamStatus" in data:
                        found.append((line, data))
    return found


async def test_traefik_writes_json_access_lines(client: DockerClient) -> None:
    since = clock.now()
    assert await send("ok.test", "/") == 200
    assert await send("ok.test", "/cgi-bin/fail") == 500
    assert await send("down.test", "/") == 502

    found = await access_lines(client, since, count=3)

    by_path = {(data["RequestHost"], data["RequestPath"]): data for _, data in found}
    ok = by_path["ok.test", "/"]
    fail = by_path["ok.test", "/cgi-bin/fail"]
    down = by_path["down.test", "/"]
    assert all(line.stream == "stdout" for line, _ in found)
    # The app made the response: OriginStatus is the same as DownstreamStatus.
    assert (ok["DownstreamStatus"], ok["OriginStatus"]) == (200, 200)
    assert (fail["DownstreamStatus"], fail["OriginStatus"]) == (500, 500)
    # Traefik cannot reach the app: it also puts its own 502 in OriginStatus. So WT
    # cannot tell a 502 of Traefik from a 502 of the app.
    assert (down["DownstreamStatus"], down["OriginStatus"]) == (502, 502)
    # The host of the backend URL is a DNS name of the app container.
    assert httpx.URL(ok["ServiceURL"]).host in networks(WEB)[NETWORK]["DNSNames"]
    assert httpx.URL(down["ServiceURL"]).host in networks(WEB)[NETWORK]["DNSNames"]
    for data in (ok, fail, down):
        assert data["RequestMethod"] == "GET"
        assert isinstance(data["Duration"], int)
        assert data["Duration"] > 0
        assert data["ClientHost"]
        assert data["RouterName"]


async def test_traefik_writes_the_size_of_an_upload(client: DockerClient) -> None:
    since = clock.now()
    async with httpx.AsyncClient() as http:
        await http.post(
            f"http://{TRAEFIK}/cgi-bin/upload",
            headers={"Host": "ok.test"},
            content=b"x" * 2_000_000,
        )

    [(line, _)] = await access_lines(client, since, count=1)

    request = parse_access_line(line.text, line.time or since)
    assert request is not None
    assert request.upload_bytes == 2_000_000


async def test_until_gives_the_lines_up_to_that_time(client: DockerClient) -> None:
    """Docker has the time in ns, WT in µs. So `until` is the line time + 1 µs."""
    last = timed(await read(client, "wt_test_healthy", tail=3, since=None))
    time = last[-2][0]
    until = time + timedelta(microseconds=1)

    lines = [
        (line.time, line.text)
        async for line in client.logs(
            "wt_test_healthy", tail=None, since=time, follow=False, until=until
        )
    ]

    assert lines == [last[-2]]


async def test_logs_with_a_known_tty_need_no_inspect(
    client: DockerClient, docker_env: dict[str, str]
) -> None:
    """The reader knows the tty of each container: it does not inspect again."""
    docker_id = docker_env["wt_test_healthy"]

    lines = [
        line
        async for line in client.logs(
            docker_id, tail=2, since=None, follow=False, tty=False
        )
    ]

    assert len(lines) == 2
    assert all(line.stream == "stdout" for line in lines)


async def test_container_info_has_the_addresses_and_the_image_id(
    client: DockerClient,
) -> None:
    info = await client.inspect(WEB)

    assert {WEB, WEB_ALIAS} <= info.names
    assert info.ips
    assert info.image_id.startswith("sha256:")


async def test_the_reader_counts_the_traefik_requests_for_the_app(
    docker_env: dict[str, str], db_engine: Engine
) -> None:
    """The full read with the real Docker and Traefik: the requests go to the app."""
    inventory = Inventory(db_engine)
    docker = DockerClient(PROXY_TCP_URL)
    try:
        await inventory.sync_all(docker)
    finally:
        await docker.close()
    reader = LogReader(db_engine, inventory, lambda: DockerClient(PROXY_TCP_URL))
    since = clock.now()
    assert await send("ok.test", "/") == 200
    assert await send("ok.test", "/cgi-bin/fail") == 500
    assert await send("down.test", "/") == 502
    waiter = DockerClient(PROXY_TCP_URL)
    try:
        await access_lines(waiter, since, count=3)
    finally:
        await waiter.close()

    # Move the time 2 minutes on, so that the minutes of the requests are over.
    clock.use(FakeClock(clock.now() + timedelta(minutes=2)))
    try:
        await reader.collect()
    finally:
        clock.use(Clock())

    with Session(db_engine) as session:
        web = session.exec(select(Container).where(Container.name == WEB)).one()
        rows = session.exec(
            select(LogSample).where(
                LogSample.container_id == web.id,
                # At a 15-min boundary, WT also saves the sum of the minutes.
                LogSample.tier == MetricTier.MINUTE,
            )
        ).all()
        texts = {
            item.text
            for item in session.exec(
                select(ErrorType).where(ErrorType.container_id == web.id)
            )
        }
    # The requests can be in 2 minutes.
    assert sum(row.requests for row in rows) == 3
    assert sum(row.status_2xx for row in rows) == 1
    assert sum(row.status_5xx for row in rows) == 2
    assert sum(row.gateway_errors for row in rows) == 1
    assert texts >= {"GET /cgi-bin/fail → 500", "GET / → 502"}
    assert reader.last_access_line is not None
