"""Inventory: the containers on the host.

In memory: the live state of each container that exists now and is not excluded.
In the DB: one `container` row per name, kept when the container goes, so that the
admin values stay after a recreate.
"""

import asyncio
import logging
from dataclasses import dataclass, replace

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from wt import clock
from wt.db import LOCAL_HOST_ID, find_container, local_containers
from wt.db.models import Container, Event, EventKind
from wt.docker.parse import (
    SOURCE_LABEL,
    InvalidImageRefError,
    compose_project,
    group_label,
    is_excluded,
    parse_image,
)
from wt.docker.types import (
    ContainerInfo,
    ContainerNotFoundError,
    ContainerUnreadableError,
    DockerApi,
    DockerEvent,
    DockerUnavailableError,
)
from wt.versions.source import dockerhub_source, release_source

log = logging.getLogger(__name__)

# The max time (seconds) to read one container. Docker can hang for a stuck container.
INSPECT_SECONDS = 10.0


@dataclass(frozen=True)
class LiveContainer:
    docker_id: str
    name: str
    state: str
    health: str


# The DB row and the live state of a container.
LiveRow = tuple[Container, LiveContainer]


@dataclass(frozen=True)
class LiveGroup:
    """A Compose group of live containers. Project None: the containers with no project."""

    project: str | None
    # Sorted by name.
    members: list[LiveRow]

    @property
    def label(self) -> str:
        return group_label(self.project)

    @property
    def app_count(self) -> int:
        """A Compose project is 1 app. Each container with no project is an app."""
        return 1 if self.project is not None else len(self.members)


async def read_container(docker: DockerApi, container_id: str) -> ContainerInfo:
    """Inspect a container. If this fails, ask Docker for its version, to know if the
    fault is only in this container (ContainerUnreadableError) or in Docker.
    """
    try:
        async with asyncio.timeout(INSPECT_SECONDS):
            return await docker.inspect(container_id)
    except (DockerUnavailableError, TimeoutError) as error:
        await docker.ping()
        reason = str(error) or f"no answer in {INSPECT_SECONDS:.0f} s"
        log.warning("Docker cannot read the container %s: %s", container_id, reason)
        raise ContainerUnreadableError(reason) from None


class Inventory:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._live: dict[str, LiveContainer] = {}
        # The full Docker info of each live container (the log reader needs the image,
        # the TTY flag and the addresses).
        self._infos: dict[str, ContainerInfo] = {}
        # Set after the first sync_all. Before it, the live state is empty.
        self.synced = asyncio.Event()
        # True if WT could not read or save a container after the start of the last sync_all.
        self.incomplete = False

    def get(self, name: str) -> LiveContainer | None:
        return self._live.get(name)

    def info(self, name: str) -> ContainerInfo | None:
        return self._infos.get(name)

    def infos(self) -> list[ContainerInfo]:
        """The Docker info of each live container (not excluded), sorted by name."""
        return [self._infos[name] for name in sorted(self._infos)]

    def running_names(self) -> list[str]:
        """The names of the live containers that run now, sorted."""
        return sorted(
            name for name, live in self._live.items() if live.state == "running"
        )

    def live_rows(self, session: Session) -> list[LiveRow]:
        """The DB row and the live state of each container that exists now and is not
        excluded. Sorted by name.
        """
        # One query for all rows: the UI calls this often (for example the overview).
        rows = {row.name: row for row in local_containers(session)}
        pairs: list[LiveRow] = []
        for name, live in sorted(self._live.items()):
            row = rows.get(name)
            if row is not None and row.enabled:
                pairs.append((row, live))
        return pairs

    def running_rows(self, session: Session) -> dict[int, Container]:
        """The DB rows of the running containers by id, sorted by name."""
        return {
            row.id: row
            for row, live in self.live_rows(session)
            if live.state == "running" and row.id is not None
        }

    def live_groups(self, session: Session) -> list[LiveGroup]:
        """The live rows in Compose groups: sorted by project, "Other" (no project) last.
        The UI shows the groups in this order.
        """
        groups: dict[str | None, list[LiveRow]] = {}
        for row, live in self.live_rows(session):
            groups.setdefault(row.compose_project, []).append((row, live))
        projects = sorted(project for project in groups if project is not None)
        ordered = [*projects, None] if None in groups else projects
        return [LiveGroup(project, groups[project]) for project in ordered]

    def group_names(self, session: Session, label: str) -> list[str]:
        """The live, not excluded container names in the group `label`."""
        return [
            row.name
            for row, _ in self.live_rows(session)
            if group_label(row.compose_project) == label
        ]

    async def sync_all(self, docker: DockerApi) -> list[ContainerInfo]:
        """List and inspect all containers. Save them in one transaction, then replace
        the live state at once, so that a reader never sees a part of it. Give the infos.

        A container that Docker cannot read keeps its last state. WT skips it if it has
        none. If Docker can read no container, the fault is in Docker.
        """
        ids = await docker.container_ids()
        limit = asyncio.Semaphore(10)
        known = {info.id: info for info in self._infos.values()}
        errors: list[str] = []

        async def _inspect_one(container_id: str) -> ContainerInfo | None:
            async with limit:
                try:
                    return await read_container(docker, container_id)
                except ContainerNotFoundError:
                    return None  # Removed after the list.
                except ContainerUnreadableError as error:
                    errors.append(str(error))
                    return known.get(container_id)

        results = await asyncio.gather(*(_inspect_one(cid) for cid in ids))
        if errors and len(errors) == len(ids):
            raise DockerUnavailableError(errors[0])
        infos = [info for info in results if info is not None]
        self.incomplete = bool(errors)
        await self._save(infos)
        live = [info for info in infos if not is_excluded(info.labels)]
        self._live = {info.name: _live(info) for info in live}
        self._infos = {info.name: info for info in live}
        self.synced.set()
        return infos

    async def update(self, info: ContainerInfo) -> LiveContainer | None:
        """Save the container and its live state. None for an excluded container."""
        await self._save([info])
        if is_excluded(info.labels):
            self._live.pop(info.name, None)
            self._infos.pop(info.name, None)
            return None
        self._infos[info.name] = info
        live = self._live[info.name] = _live(info)
        return live

    def apply_event(self, event: DockerEvent) -> bool:
        """Docker cannot read the container: change its last state with the event. Else
        the next sync_all would use an old state. False if WT does not know the container.
        """
        info = self._infos.get(event.name)
        if info is None:
            return False
        states = {"start": "running", "die": "exited"}
        info = self._infos[event.name] = replace(
            info,
            id=event.container_id,
            state=states.get(event.action, info.state),
            health=event.health or info.health,
        )
        self._live[event.name] = _live(info)
        return True

    async def _save(self, infos: list[ContainerInfo]) -> None:
        """Save the rows. If this fails (for example the disk is full), the live state and
        the health messages must still work.
        """
        try:
            await asyncio.to_thread(_save, self._engine, infos)
        except SQLAlchemyError as error:
            log.error("Cannot save the containers: %s", error)
            self.incomplete = True

    def remove(self, name: str, docker_id: str) -> bool:
        """Remove the live state, only if `docker_id` is the current one for the name.

        After a recreate, the destroy event of the old container comes after the
        start of the new one. Then the new container must stay.
        """
        live = self._live.get(name)
        if live is None or live.docker_id != docker_id:
            return False
        del self._live[name]
        self._infos.pop(name, None)
        return True


def _live(info: ContainerInfo) -> LiveContainer:
    return LiveContainer(info.id, info.name, info.state, info.health)


def _save(engine: Engine, infos: list[ContainerInfo]) -> None:
    """Add or change the rows of the containers, in one transaction."""
    with Session(engine) as session:
        if len(infos) == 1:
            info = infos[0]
            _upsert(session, info, find_container(session, info.name))
        else:
            known = {row.name: row for row in local_containers(session)}
            for info in infos:
                _upsert(session, info, known.get(info.name))
        session.commit()


def _upsert(session: Session, info: ContainerInfo, existing: Container | None) -> None:
    try:
        image = parse_image(info.image)
        repo, tag = image.repo or None, image.tag
    except InvalidImageRefError:
        log.warning(
            "Container %s has an image reference that WT cannot read", info.name
        )
        repo, tag = None, None
    if existing is not None and info.image_id:
        _version_event(session, existing, info.image_id, tag)
    row = existing or Container(host_id=LOCAL_HOST_ID, name=info.name)
    row.docker_id = info.id
    row.compose_project = compose_project(info.labels)
    row.image, row.tag = repo, tag
    row.enabled = not is_excluded(info.labels)
    row.image_id = info.image_id or row.image_id
    if not row.source_confirmed:
        # The label first. Else the Docker Hub repo of the image, if it is on Docker Hub.
        row.release_source = release_source(info.labels.get(SOURCE_LABEL)) or (
            dockerhub_source(repo) if repo else None
        )
    session.add(row)


def _version_event(
    session: Session, row: Container, image_id: str, tag: str | None
) -> None:
    """Save a version_changed event when the container runs a new image. Not for the
    first image id that WT sees (for example after a WT update).
    """
    if row.image_id is None or row.image_id == image_id or row.id is None:
        return
    detail = f"{row.tag} → {tag}" if row.tag != tag else f"{tag}: new image"
    session.add(
        Event(
            container_id=row.id,
            kind=EventKind.VERSION_CHANGED,
            time=clock.now(),
            detail=detail,
        )
    )
