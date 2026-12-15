"""Update rows: one row per container and new version, with the release notes.

WT keeps only the row of the latest version: a saved new version deletes the older rows.

The check run plans the rows that need new notes, gets the summary, and saves them. The
API and the update notifications read the current row of a container.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from wt.db.models import Container, RepoCache, SummaryStatus, Update
from wt.llm.summary import SummaryResult
from wt.versions.cache import cache_key, cached_releases, status_caches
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


def plan_updates(
    engine: Engine, rows: list[Container], *, llm_enabled: bool = False
) -> list[UpdatePlan]:
    """The updates that need notes or a retried LLM summary."""
    with Session(engine) as session:
        caches = status_caches(session)
        candidates = [
            (
                row.id,
                row.name,
                row.tag,
                key,
                cache.latest_tag or "",
                parse_source(row.release_source or "").kind,
            )
            for row in rows
            if (key := cache_key(row.release_source, row.tag))
            and (cache := caches.get(key)) is not None
            and row.id is not None
            and row.tag is not None
            and container_status(row.tag, row.release_source, cache) is Status.UPDATE
        ]
        if not candidates:
            return []

        existing_map = {
            (upd.container_id, upd.to_version): upd
            for upd in session.exec(
                select(Update).where(
                    col(Update.container_id).in_([cid for cid, *_ in candidates])
                )
            ).all()
        }
        needing = [
            item
            for item in candidates
            if (existing := existing_map.get((item[0], item[4]))) is None
            or existing.from_version != item[2]
            or (
                llm_enabled
                and existing.summary_status is not SummaryStatus.OK
                and bool(existing.release_notes)
            )
        ]
        github_keys = {item[3] for item in needing if item[5] is SourceKind.GITHUB}
        releases_by_repo = (
            {
                full.repo: cached_releases(full)
                for full in session.exec(
                    select(RepoCache)
                    .where(col(RepoCache.repo).in_(github_keys))
                    .execution_options(populate_existing=True)
                ).all()
            }
            if github_keys
            else {}
        )
        return [
            UpdatePlan(
                cid,
                name,
                tag,
                latest,
                join_notes(release_range(releases_by_repo[key], tag, latest))
                if kind is SourceKind.GITHUB
                else "",
            )
            for cid, name, tag, key, latest, kind in needing
        ]


def save_updates(
    engine: Engine, items: Iterable[tuple[UpdatePlan, SummaryResult]]
) -> None:
    """Add or update rows in one transaction. Changed rows keep notified_at.

    The other rows of each saved container are for older versions: WT deletes them.
    """
    batch = list(items)
    with Session(engine) as session:
        existing_map = {
            (upd.container_id, upd.to_version): upd
            for upd in session.exec(
                select(Update).where(
                    col(Update.container_id).in_(
                        [plan.container_id for plan, _ in batch]
                    )
                )
            ).all()
        }
        latest = {plan.container_id: plan.to_version for plan, _ in batch}
        for (container_id, to_version), old in existing_map.items():
            if latest[container_id] != to_version:
                session.delete(old)
        for plan, summary in batch:
            row = existing_map.get((plan.container_id, plan.to_version))
            if row is None:
                session.add(
                    Update(
                        container_id=plan.container_id,
                        from_version=plan.from_version,
                        to_version=plan.to_version,
                        severity=summary.severity,
                        summary=summary.summary,
                        summary_status=summary.status,
                        severity_reason=summary.reason,
                        release_notes=plan.notes,
                    )
                )
            else:
                row.from_version = plan.from_version
                row.release_notes = plan.notes
                row.severity = summary.severity
                row.summary = summary.summary
                row.summary_status = summary.status
                row.severity_reason = summary.reason
        session.commit()
