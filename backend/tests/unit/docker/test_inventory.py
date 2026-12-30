"""Tests for wt.docker.inventory with FakeDocker."""

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt import clock as wt_clock
from wt.clock import FakeClock
from wt.db.models import Container, Event, EventKind
from wt.docker.inventory import Inventory, LiveContainer
from wt.docker.types import (
    ContainerInfo,
    ContainerNotFoundError,
    DockerUnavailableError,
)

pytestmark = pytest.mark.anyio

SOURCE = "org.opencontainers.image.source"


def info(name: str, docker_id: str | None = None, **changes: object) -> ContainerInfo:
    base = make_info(
        name, "nginx:1.27", docker_id=docker_id, project="site", health="healthy"
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def rows(engine: Engine) -> dict[str, Container]:
    with Session(engine) as session:
        return {row.name: row for row in session.exec(select(Container))}


async def test_sync_all_saves_rows_and_live_state(db_engine: Engine) -> None:
    docker = FakeDocker()
    docker.add(
        info(
            "web",
            labels={
                "com.docker.compose.project": "site",
                SOURCE: "https://github.com/nginx/nginx",
            },
        )
    )
    docker.add(info("db", image="postgres", labels={}, health="none", state="exited"))
    inventory = Inventory(db_engine)

    await inventory.sync_all(docker)

    saved = rows(db_engine)
    web, db = saved["web"], saved["db"]
    assert (web.docker_id, web.compose_project, web.image, web.tag) == (
        "id-web",
        "site",
        "nginx",
        "1.27",
    )
    assert (web.enabled, web.release_source, web.source_confirmed) == (
        True,
        "nginx/nginx",
        False,
    )
    # No source label: the Docker Hub repo of the image (not confirmed).
    assert (db.compose_project, db.image, db.tag, db.release_source) == (
        None,
        "postgres",
        "latest",
        "dockerhub:library/postgres",
    )
    assert inventory.get("web") == LiveContainer("id-web", "web", "running", "healthy")
    assert inventory.get("db") == LiveContainer("id-db", "db", "exited", "none")


async def test_excluded_container_is_saved_disabled_with_no_live_state(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("secret", labels={"wt.enable": "False"}))
    inventory = Inventory(db_engine)

    await inventory.sync_all(docker)

    assert rows(db_engine)["secret"].enabled is False
    assert inventory.get("secret") is None
    assert inventory.running_names() == []


async def test_recreate_keeps_the_confirmed_source(db_engine: Engine) -> None:
    docker = FakeDocker()
    docker.add(info("web", labels={SOURCE: "https://github.com/a/b"}))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    with Session(db_engine) as session:
        row = session.exec(select(Container)).one()
        row.release_source, row.source_confirmed = "admin/choice", True
        session.add(row)
        session.commit()

    docker.remove("id-web")
    docker.add(
        info("web", docker_id="new-id", labels={SOURCE: "https://github.com/c/d"})
    )
    await inventory.sync_all(docker)

    web = rows(db_engine)["web"]
    assert (web.docker_id, web.release_source, web.source_confirmed) == (
        "new-id",
        "admin/choice",
        True,
    )
    assert len(rows(db_engine)) == 1


async def test_a_new_image_saves_a_version_event(
    db_engine: Engine, clock: FakeClock
) -> None:
    docker = FakeDocker()
    docker.add(info("web", image_id="sha256:old"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    # The same image again (a restart, a resync): no event.
    await inventory.sync_all(docker)

    docker.remove("id-web")
    docker.add(
        info("web", docker_id="new-id", image="nginx:1.28", image_id="sha256:new")
    )
    await inventory.sync_all(docker)

    web = rows(db_engine)["web"]
    with Session(db_engine) as session:
        events = list(session.exec(select(Event)))
    assert web.image_id == "sha256:new"
    assert [(event.kind, event.detail) for event in events] == [
        (EventKind.VERSION_CHANGED, "1.27 → 1.28")
    ]
    assert events[0].time == clock.now()


async def test_a_new_image_with_the_same_tag_says_new_image(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web", image="nginx:latest", image_id="sha256:old"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)

    await inventory.update(info("web", image="nginx:latest", image_id="sha256:new"))

    with Session(db_engine) as session:
        event = session.exec(select(Event)).one()
    assert event.detail == "latest: new image"


async def test_no_version_event_for_the_first_image_id(db_engine: Engine) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    # A WT update: the row has no image id yet.
    await inventory.update(info("web", image_id="sha256:first"))

    with Session(db_engine) as session:
        assert list(session.exec(select(Event))) == []
    assert rows(db_engine)["web"].image_id == "sha256:first"


async def test_label_change_updates_a_source_that_is_not_confirmed(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web", labels={SOURCE: "https://github.com/a/b"}))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)

    docker.add(info("web", labels={SOURCE: "https://github.com/c/d"}))
    await inventory.sync_all(docker)

    assert rows(db_engine)["web"].release_source == "c/d"


async def test_non_github_label_on_a_docker_hub_image_gives_the_docker_hub_source(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web", image="searxng/searxng:2026.11.20-a7959eeaf"))
    docker.add(info("api", labels={SOURCE: "https://gitlab.com/a/b"}))
    inventory = Inventory(db_engine)

    await inventory.sync_all(docker)

    saved = rows(db_engine)
    assert (saved["web"].release_source, saved["web"].source_confirmed) == (
        "dockerhub:searxng/searxng",
        False,
    )
    assert saved["api"].release_source == "dockerhub:library/nginx"


async def test_non_github_label_on_an_other_registry_gives_no_source(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(
        info("web", image="ghcr.io/a/b:1.0", labels={SOURCE: "https://gitlab.com/a/b"})
    )
    inventory = Inventory(db_engine)

    await inventory.sync_all(docker)

    assert rows(db_engine)["web"].release_source is None


async def test_digest_only_and_bad_image_give_no_tag(db_engine: Engine) -> None:
    docker = FakeDocker()
    docker.add(info("pinned", image="nginx@sha256:" + "a" * 64))
    docker.add(info("odd", image=""))
    inventory = Inventory(db_engine)

    await inventory.sync_all(docker)

    saved = rows(db_engine)
    assert (saved["pinned"].image, saved["pinned"].tag) == ("nginx", None)
    assert (saved["odd"].image, saved["odd"].tag) == (None, None)


async def test_a_container_that_is_gone_leaves_the_live_state_and_keeps_its_row(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)

    docker.remove("id-web")
    await inventory.sync_all(docker)

    assert inventory.get("web") is None
    assert "web" in rows(db_engine)


async def test_a_resync_keeps_the_old_live_state_until_it_ends(
    db_engine: Engine,
) -> None:
    # The API and the sampler read the inventory during a sync. They never see a
    # part of the containers.
    docker = FakeDocker()
    for name in ("a", "b", "c"):
        docker.add(info(name))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)

    sync = asyncio.create_task(inventory.sync_all(docker))
    seen: set[int] = set()
    while not sync.done():
        seen.add(len(inventory.running_names()))
        await wt_clock.sleep(0)
    await sync

    assert seen == {3}


async def test_update_and_remove_one_container(db_engine: Engine) -> None:
    inventory = Inventory(db_engine)

    await inventory.update(info("web", health="unhealthy"))
    assert inventory.get("web") == LiveContainer(
        "id-web", "web", "running", "unhealthy"
    )

    assert inventory.remove("web", "old-id") is False
    assert inventory.get("web") is not None
    assert inventory.remove("web", "id-web") is True
    assert inventory.get("web") is None


async def test_infos_gives_the_docker_info_of_the_live_containers(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web", image_id="sha256:1"))
    docker.add(info("db"))
    docker.add(make_info("secret", excluded=True))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)

    assert [item.name for item in inventory.infos()] == ["db", "web"]
    await inventory.update(info("web", image_id="sha256:2"))
    assert inventory.info("web") == info("web", image_id="sha256:2")
    await inventory.update(make_info("db", excluded=True))
    assert inventory.remove("id-web", "id-web") is False
    assert inventory.remove("web", "id-web") is True
    assert inventory.infos() == []
    assert inventory.info("web") is None


async def test_synced_is_set_after_the_first_sync(db_engine: Engine) -> None:
    inventory = Inventory(db_engine)
    assert not inventory.synced.is_set()

    await inventory.sync_all(FakeDocker())

    assert inventory.synced.is_set()


async def test_sync_all_skips_a_container_removed_after_the_list(
    db_engine: Engine,
) -> None:
    class RemovedAfterList(FakeDocker):
        async def inspect(self, container_id: str) -> ContainerInfo:
            if container_id == "id-gone":
                raise ContainerNotFoundError(container_id)
            return await super().inspect(container_id)

    docker = RemovedAfterList()
    docker.add(info("web"))
    docker.add(info("gone"))
    inventory = Inventory(db_engine)

    infos = await inventory.sync_all(docker)

    assert [item.name for item in infos] == ["web"]
    assert inventory.running_names() == ["web"]


async def test_running_names_gives_only_the_running_containers_by_name(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    docker.add(info("api"))
    docker.add(info("db", state="exited"))
    inventory = Inventory(db_engine)

    await inventory.sync_all(docker)

    assert inventory.running_names() == ["api", "web"]


async def test_live_rows_gives_live_enabled_containers_by_name(
    db_engine: Engine,
) -> None:
    inventory = Inventory(db_engine)
    for item in [
        info("web"),
        info("db"),
        info("secret", labels={"wt.enable": "false"}),
    ]:
        await inventory.update(item)
    await inventory.update(info("gone"))
    inventory.remove("gone", "id-gone")
    await inventory.update(info("no-row"))
    with Session(db_engine) as session:
        row = session.exec(select(Container).where(Container.name == "no-row")).one()
        session.delete(row)
        session.commit()

    with Session(db_engine) as session:
        live = inventory.live_rows(session)

    assert [(row.name, item.docker_id) for row, item in live] == [
        ("db", "id-db"),
        ("web", "id-web"),
    ]


async def test_live_groups_sorts_by_project_with_other_last(db_engine: Engine) -> None:
    inventory = Inventory(db_engine)
    for item in [
        make_info("solo"),
        make_info("web", project="site"),
        make_info("api", project="site"),
        make_info("db", project="data"),
        make_info("tool"),
        make_info("hidden", project="data", excluded=True),
    ]:
        await inventory.update(item)

    with Session(db_engine) as session:
        groups = inventory.live_groups(session)

    assert [
        (group.project, group.label, [row.name for row, _ in group.members])
        for group in groups
    ] == [
        ("data", "data", ["db"]),
        ("site", "site", ["api", "web"]),
        (None, "Other", ["solo", "tool"]),
    ]
    assert groups[1].members[0][1] == inventory.get("api")


async def test_live_groups_has_no_other_group_when_all_have_a_project(
    db_engine: Engine,
) -> None:
    inventory = Inventory(db_engine)
    await inventory.update(make_info("web", project="site"))

    with Session(db_engine) as session:
        groups = inventory.live_groups(session)

    assert [group.label for group in groups] == ["site"]


async def test_live_groups_is_empty_with_no_containers(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        assert Inventory(db_engine).live_groups(session) == []


async def test_a_container_that_docker_cannot_read_is_skipped(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    docker.add(info("bad"))
    docker.broken = {"id-bad"}
    inventory = Inventory(db_engine)

    infos = await inventory.sync_all(docker)

    assert [item.name for item in infos] == ["web"]
    assert inventory.running_names() == ["web"]
    assert inventory.synced.is_set()
    assert inventory.incomplete
    assert "Docker cannot read the container id-bad" in caplog.text

    docker.broken = set()
    await inventory.sync_all(docker)
    assert inventory.running_names() == ["bad", "web"]
    assert not inventory.incomplete


async def test_a_container_that_docker_cannot_read_now_keeps_its_last_state(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    docker.add(info("bad"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)

    docker.broken = {"id-bad"}
    infos = await inventory.sync_all(docker)

    assert {item.name for item in infos} == {"web", "bad"}
    assert inventory.running_names() == ["bad", "web"]


async def test_a_container_with_no_answer_is_skipped(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Slow(FakeDocker):
        async def inspect(self, container_id: str) -> ContainerInfo:
            if container_id == "id-bad":
                await asyncio.Event().wait()
            return await super().inspect(container_id)

    monkeypatch.setattr("wt.docker.inventory.INSPECT_SECONDS", 0.01)
    docker = Slow()
    docker.add(info("web"))
    docker.add(info("bad"))
    inventory = Inventory(db_engine)

    async with asyncio.timeout(5):
        await inventory.sync_all(docker)

    assert inventory.running_names() == ["web"]


async def test_docker_that_can_read_no_container_is_not_available(
    db_engine: Engine,
) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    docker.add(info("db"))
    docker.broken = {"id-web", "id-db"}
    inventory = Inventory(db_engine)

    with pytest.raises(DockerUnavailableError, match="bad layer"):
        await inventory.sync_all(docker)
    assert not inventory.synced.is_set()


async def test_docker_that_stops_during_the_sync_is_not_available(
    db_engine: Engine,
) -> None:
    """Then the containers are not bad. WT must not remove them."""

    class Stops(FakeDocker):
        async def inspect(self, container_id: str) -> ContainerInfo:
            result = await super().inspect(container_id)
            self.fail = True
            return result

    docker = Stops()
    docker.add(info("web"))
    docker.add(info("db"))

    with pytest.raises(DockerUnavailableError):
        await Inventory(db_engine).sync_all(docker)


async def test_the_live_state_works_when_wt_cannot_save_the_rows(
    full_disk: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    docker = FakeDocker()
    docker.add(info("web"))
    inventory = Inventory(full_disk)

    await inventory.sync_all(docker)
    await inventory.update(info("db"))

    assert inventory.running_names() == ["db", "web"]
    assert caplog.text.count("Cannot save the containers") == 2
