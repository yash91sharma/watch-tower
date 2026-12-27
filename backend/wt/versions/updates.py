"""Update rows: one row per container and new version, with the release notes.

WT keeps only the row of the latest version: a saved new version deletes the older rows.

The check run plans the rows that need new notes, gets the summary, and saves them. The
API and the update notifications read the current row of a container.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from wt.db.models import Container, RepoCache, SummaryStatus, Update
from wt.llm.summary import SummaryResult
from wt.versions.cache import cache_key, load_releases, status_caches
from wt.versions.rules import (
    Status,
    container_status,
    join_notes,
    release_range,
)
from wt.versions.source import SourceKind, parse_source


def current_updates(
    session: Session,
    containers: Iterable[Container],
    caches: Mapping[str, RepoCache],
) -> dict[str, Update]:
    """The current update of each container that has one, by container name. One query.

    The current update is the row for the latest tag, while the status is "update". Older
    rows are not current. `caches` has the repo caches by repo (see status_caches).
    """
    # Container id -> (name, latest tag).
    latest: dict[int, tuple[str, str]] = {}
    for container in containers:
        cache = caches.get(cache_key(container.release_source, container.tag))
        status = container_status(container.tag, container.release_source, cache)
        if cache is not None and container.id is not None and status is Status.UPDATE:
            latest[container.id] = (container.name, cache.latest_tag or "")
    if not latest:
        return {}
    rows = session.exec(select(Update).where(col(Update.container_id).in_(latest)))
    return {
        latest[row.container_id][0]: row
        for row in rows
        if row.to_version == latest[row.container_id][1]
    }


def current_update(
    session: Session, container: Container, cache: RepoCache | None
) -> Update | None:
    """The current update row for one container, or None if not in update status."""
    status = container_status(container.tag, container.release_source, cache)
    if cache is None or container.id is None or status is not Status.UPDATE:
        return None
    return session.exec(
        select(Update).where(
            Update.container_id == container.id,
            Update.to_version == (cache.latest_tag or ""),
        )
    ).first()


@dataclass(frozen=True)
class UpdatePlan:
    container_id: int
    container_name: str
    from_version: str
    to_version: str
    notes: str


@dataclass(frozen=True)
class _NewVersion:
    """A container with a newer version."""

    container_id: int
    name: str
    running: str
    latest: str
    # The GitHub repo. None for Docker Hub: it has no release notes.
    github_repo: str | None


def _new_version(row: Container, cache: RepoCache | None) -> _NewVersion | None:
    if (
        row.id is None
        or row.tag is None
        or row.release_source is None
        or cache is None
        or container_status(row.tag, row.release_source, cache) is not Status.UPDATE
    ):
        return None
    is_github = parse_source(row.release_source).kind is SourceKind.GITHUB
    return _NewVersion(
        container_id=row.id,
        name=row.name,
        running=row.tag,
        latest=cache.latest_tag or "",
        github_repo=cache.repo if is_github else None,
    )


def _saved_updates(
    session: Session, container_ids: Collection[int]
) -> dict[tuple[int, str], Update]:
    """The update rows of these containers, by container id and new version."""
    rows = session.exec(
        select(Update).where(col(Update.container_id).in_(container_ids))
    )
    return {(row.container_id, row.to_version): row for row in rows}


def _is_done(saved: Update | None, new: _NewVersion, llm_enabled: bool) -> bool:
    """True if the row has the notes since the running version, and a summary if WT can
    get one.
    """
    if saved is None or saved.from_version != new.running:
        return False
    has_summary = saved.summary_status is SummaryStatus.OK
    return has_summary or not llm_enabled or not saved.release_notes


def plan_updates(
    engine: Engine, rows: list[Container], *, llm_enabled: bool = False
) -> list[UpdatePlan]:
    """The updates that need notes or a retried LLM summary."""
    with Session(engine) as session:
        caches = status_caches(session)
        found = [
            new
            for row in rows
            if (
                new := _new_version(
                    row, caches.get(cache_key(row.release_source, row.tag))
                )
            )
        ]
        if not found:
            return []
        saved = _saved_updates(session, [new.container_id for new in found])
        needed = [
            new
            for new in found
            if not _is_done(saved.get((new.container_id, new.latest)), new, llm_enabled)
        ]
        releases = load_releases(
            session, {new.github_repo for new in needed if new.github_repo}
        )
    return [
        UpdatePlan(
            container_id=new.container_id,
            container_name=new.name,
            from_version=new.running,
            to_version=new.latest,
            notes=join_notes(
                release_range(releases[new.github_repo], new.running, new.latest)
            )
            if new.github_repo
            else "",
        )
        for new in needed
    ]


def save_updates(
    engine: Engine, items: Iterable[tuple[UpdatePlan, SummaryResult]]
) -> None:
    """Add or update rows in one transaction. Changed rows keep notified_at.

    The other rows of each saved container are for older versions: WT deletes them.
    """
    batch = list(items)
    with Session(engine) as session:
        saved = _saved_updates(session, [plan.container_id for plan, _ in batch])
        latest = {plan.container_id: plan.to_version for plan, _ in batch}
        for (container_id, to_version), old in saved.items():
            if latest[container_id] != to_version:
                session.delete(old)
        for plan, summary in batch:
            row = saved.get((plan.container_id, plan.to_version)) or Update(
                container_id=plan.container_id,
                from_version=plan.from_version,
                to_version=plan.to_version,
                severity=summary.severity,
                release_notes=plan.notes,
            )
            row.from_version = plan.from_version
            row.release_notes = plan.notes
            row.severity = summary.severity
            row.summary = summary.summary
            row.summary_status = summary.status
            row.severity_reason = summary.reason
            session.add(row)
        session.commit()
