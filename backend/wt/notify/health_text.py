"""The LLM text of a health message (unhealthy, restart loop, down, crashed and their
"OK again" messages).

WT gives the LLM the facts of the container: the event and its detail, the last log lines
(error lines first), the counts of the last 10 minutes, the memory use and its limit, a
version change in the last hour, and for an "OK again" message how long the problem
lasted.
"""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from wt import clock
from wt.alerts.triage import (
    HealthFacts,
    fetch_container_logs,
    health_summary,
    llm_target,
)
from wt.config import Env, load_settings, minutes_label
from wt.db import find_container
from wt.db.models import ContainerSample, Event, EventKind, LogSample, MetricTier
from wt.docker.types import DockerApi
from wt.logs.counts import Counts, sample_counts
from wt.notify.messages import health_message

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


def _db_facts(
    engine: Engine, name: str, kind: EventKind, now: datetime
) -> tuple[str | None, str | None, str | None, str | None]:
    """The counts, memory, version and duration texts. None: no data."""
    with Session(engine) as session:
        row = find_container(session, name)
        if row is None or row.id is None:
            return None, None, None, None
        rows = session.exec(
            select(LogSample).where(
                LogSample.container_id == row.id,
                LogSample.tier == MetricTier.MINUTE,
                col(LogSample.time) >= now - _COUNTS_AGE,
            )
        ).all()
        total = Counts.total(sample_counts(item) for item in rows)
        counts = (
            f"Last 10 min: {total.requests} requests, {total.status_5xx} server errors "
            f"(5xx), {total.errors} error lines."
            if rows
            else None
        )
        sample = session.exec(
            select(ContainerSample)
            .where(
                ContainerSample.container_id == row.id,
                ContainerSample.tier == MetricTier.MINUTE,
            )
            .order_by(col(ContainerSample.time).desc())
        ).first()
        memory = (
            f"Memory: {sample.mem_used / _GIB:.1f} GiB of {sample.mem_limit / _GIB:.1f} GiB."
            if sample is not None and sample.mem_limit > 0
            else None
        )
        version_event = _last_event(session, row.id, EventKind.VERSION_CHANGED)
        version = (
            f"New version {version_event.detail}, {_minutes(now - version_event.time)} ago."
            if version_event is not None and now - version_event.time <= _VERSION_AGE
            else None
        )
        problem = _PROBLEM_OF.get(kind)
        problem_event = _last_event(session, row.id, problem) if problem else None
        duration = (
            f"The problem lasted {_minutes(now - problem_event.time)}."
            if problem_event is not None
            else None
        )
    return counts, memory, version, duration


def _last_event(session: Session, container_id: int, kind: EventKind) -> Event | None:
    return session.exec(
        select(Event)
        .where(Event.container_id == container_id, Event.kind == kind)
        .order_by(col(Event.time).desc())
    ).first()


async def health_facts(
    engine: Engine,
    name: str,
    kind: EventKind,
    detail: str | None,
    docker_factory: Callable[[], DockerApi],
) -> HealthFacts:
    now = clock.now()
    counts, memory, version, duration = await asyncio.to_thread(
        _db_facts, engine, name, kind, now
    )
    return HealthFacts(
        title=health_message(name, kind).title,
        detail=detail,
        logs=await fetch_container_logs(docker_factory, name, now),
        counts=counts,
        memory=memory,
        version=version,
        duration=duration,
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
