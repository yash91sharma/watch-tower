"""The LLM text of a health message (unhealthy, restart loop, down, crashed, out of
memory, certificate, Docker connection, and the "OK again" messages).

WT gives the LLM the facts of the container: the event and its detail, the last log lines
(error lines first), the counts of the last 10 minutes, the memory use and its limit, a
version change in the last hour, and for an "OK again" message how long the problem
lasted.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from wt import clock
from wt.alerts.triage import (
    MAX_LOG_CONTAINERS,
    HealthFacts,
    fetch_container_logs,
    health_summary,
)
from wt.config import Env, load_settings, minutes_label
from wt.db import find_container
from wt.db.models import ContainerSample, Event, EventKind, LogSample, MetricTier
from wt.docker.types import DockerApi
from wt.llm.client import llm_target
from wt.logs.counts import Counts, sample_counts
from wt.notify.messages import DOCKER_CONNECTION, health_message, split_names

_COUNTS_AGE = timedelta(minutes=10)
_VERSION_AGE = timedelta(hours=1)
_GIB = 1024**3
# The problem event of each "OK again" event.
_PROBLEM_OF = {
    EventKind.RECOVERED_HEALTH: EventKind.BECAME_UNHEALTHY,
    EventKind.RECOVERED_LOOP: EventKind.RESTART_LOOP,
    EventKind.UP: EventKind.DOWN,
    EventKind.CRASH_RECOVERED: EventKind.CRASHED,
}


def _minutes(delta: timedelta) -> str:
    return minutes_label(max(int(delta.total_seconds() // 60), 1))


@dataclass(frozen=True)
class _DbFacts:
    """The facts from the database as texts. None: no data."""

    counts: str | None = None
    memory: str | None = None
    version: str | None = None
    duration: str | None = None


def _db_facts(engine: Engine, name: str, kind: EventKind, now: datetime) -> _DbFacts:
    with Session(engine) as session:
        row = find_container(session, name)
        if row is None or row.id is None:
            return _DbFacts()
        return _DbFacts(
            counts=_counts_text(session, row.id, now),
            memory=_memory_text(session, row.id),
            version=_version_text(session, row.id, now),
            duration=_duration_text(session, row.id, kind, now),
        )


def _counts_text(session: Session, container_id: int, now: datetime) -> str | None:
    rows = session.exec(
        select(LogSample).where(
            LogSample.container_id == container_id,
            LogSample.tier == MetricTier.MINUTE,
            col(LogSample.time) >= now - _COUNTS_AGE,
        )
    ).all()
    if not rows:
        return None
    total = Counts.total(sample_counts(row) for row in rows)
    return (
        f"Last 10 min: {total.requests} requests, {total.status_5xx} server errors "
        f"(5xx), {total.errors} error lines."
    )


def _memory_text(session: Session, container_id: int) -> str | None:
    sample = session.exec(
        select(ContainerSample)
        .where(
            ContainerSample.container_id == container_id,
            ContainerSample.tier == MetricTier.MINUTE,
        )
        .order_by(col(ContainerSample.time).desc())
    ).first()
    if sample is None or sample.mem_limit <= 0:
        return None
    used, limit = sample.mem_used / _GIB, sample.mem_limit / _GIB
    return f"Memory: {used:.1f} GiB of {limit:.1f} GiB."


def _version_text(session: Session, container_id: int, now: datetime) -> str | None:
    event = _last_event(session, container_id, EventKind.VERSION_CHANGED)
    if event is None or now - event.time > _VERSION_AGE:
        return None
    return f"New version {event.detail}, {_minutes(now - event.time)} ago."


def _duration_text(
    session: Session, container_id: int, kind: EventKind, now: datetime
) -> str | None:
    """For an "OK again" event: the time since its problem event."""
    problem = _PROBLEM_OF.get(kind)
    event = _last_event(session, container_id, problem) if problem else None
    return f"The problem lasted {_minutes(now - event.time)}." if event else None


def _last_event(session: Session, container_id: int, kind: EventKind) -> Event | None:
    return session.exec(
        select(Event)
        .where(Event.container_id == container_id, Event.kind == kind)
        .order_by(col(Event.time).desc())
    ).first()


async def _logs(
    docker_factory: Callable[[], DockerApi], name: str, now: datetime
) -> list[str]:
    """The last log lines. With more than one container, each line has its container."""
    if name == DOCKER_CONNECTION:
        return []
    names = split_names(name)
    if len(names) == 1:
        return await fetch_container_logs(docker_factory, name, now)
    return [
        f"{item}: {line}"
        for item in names[:MAX_LOG_CONTAINERS]
        for line in await fetch_container_logs(docker_factory, item, now)
    ]


async def health_facts(
    engine: Engine,
    name: str,
    kind: EventKind,
    detail: str | None,
    docker_factory: Callable[[], DockerApi],
) -> HealthFacts:
    now = clock.now()
    facts = await asyncio.to_thread(_db_facts, engine, name, kind, now)
    return HealthFacts(
        title=health_message(name, kind).title,
        detail=detail,
        logs=await _logs(docker_factory, name, now),
        counts=facts.counts,
        memory=facts.memory,
        version=facts.version,
        duration=facts.duration,
    )


async def health_text(
    name: str,
    kind: EventKind,
    detail: str | None,
    engine: Engine,
    env: Env,
    docker_factory: Callable[[], DockerApi],
) -> str | None:
    """The LLM text of a health message, or None (no LLM, or no answer in 15 s)."""
    settings = await asyncio.to_thread(load_settings, engine)
    if llm_target(settings) is None:
        return None
    facts = await health_facts(engine, name, kind, detail, docker_factory)
    return await health_summary(facts, settings, env.llm_api_key, env.docker_host)
