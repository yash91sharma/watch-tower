"""Check run and scheduler: fetch latest releases, save counts, and run on schedule.

Only one run at a time. WT checks the containers that exist now, are not excluded, and
have a version tag and a release source. Containers with the same cache row (see
cache_key) share one call.

A run does not wait for a rate limit. It finishes with the other repos, and WT checks the
containers of the limited repos again after the limit.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel, field_serializer
from sqlalchemy import Engine
from sqlmodel import Session

from wt import clock
from wt.bus import Bus, Topic
from wt.config import Env, Settings, load_settings, read_settings
from wt.db.models import Container, Setting
from wt.docker.inventory import Inventory
from wt.llm.client import llm_target
from wt.llm.summary import summarize
from wt.versions.cache import (
    cache_key,
    load_cache,
    refresh_one_cache,
    save_cache,
    status_caches,
    update_repo_cache,
    update_tags_cache,
)
from wt.versions.dockerhub import DockerHub
from wt.versions.fetch import RateLimitedError
from wt.versions.github import GitHub
from wt.versions.rules import container_status, is_version_tag
from wt.versions.source import Source, SourceKind, parse_source
from wt.versions.updates import plan_updates, save_update

log = logging.getLogger(__name__)

# The setting row with the last run time and the status counts.
CHECK_STATUS_KEY = "check_status"
MAX_STEP_SECONDS = 300
BUSY_RETRY_SECONDS = 5
# The most repos that WT checks at the same time, for each service.
MAX_REPOS = 4
# WT waits for a rate limit this many times, then saves the error.
MAX_RATE_LIMIT_WAITS = 3


class Runner(Protocol):
    async def run(self) -> bool: ...


class CheckStatus(BaseModel, frozen=True):
    """The last check run. Also the JSON shape of the stored row."""

    # None after partial runs only (no full run yet).
    last_run: datetime | None = None
    # Status value -> number of containers.
    counts: dict[str, int] = {}

    @field_serializer("last_run")
    def _iso(self, value: datetime | None) -> str | None:
        return value.isoformat() if value else None


def read_check_status(session: Session) -> CheckStatus:
    """Read the last check status in `session`."""
    row = session.get(Setting, CHECK_STATUS_KEY)
    return CheckStatus() if row is None else CheckStatus.model_validate(row.value)


def load_check_status(engine: Engine) -> CheckStatus:
    with Session(engine) as session:
        return read_check_status(session)


@dataclass(frozen=True)
class _Limited:
    """The containers that a run did not check, because of a rate limit."""

    names: set[str]
    # When the last limit ends. None: no limit.
    reset_at: datetime | None


class CheckRunner:
    def __init__(
        self,
        engine: Engine,
        env: Env,
        inventory: Inventory,
        bus: Bus,
        after_run: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._engine = engine
        self._env = env
        self._inventory = inventory
        self._bus = bus
        # Called after each run (for example update notifications).
        self._after_run = after_run
        self._lock = asyncio.Lock()
        # The background runs (start). Keep a reference, so that they are not garbage
        # collected.
        self._tasks: set[asyncio.Task[bool]] = set()
        # The task that waits for a rate limit, and the containers that it checks then.
        self._retry: asyncio.Task[bool] | None = None
        self._retry_names: set[str] = set()

    @property
    def running(self) -> bool:
        return self._lock.locked()

    async def run(self, names: Collection[str] | None = None) -> bool:
        """Run a check. False if a run is active (then nothing starts).

        With `names`, check only these containers (one app). This partial run keeps the
        time of the last full run.
        """
        return await self._run_locked(names, waits=0)

    async def _run_locked(self, names: Collection[str] | None, waits: int) -> bool:
        """One run. `waits`: how many times WT waited for a rate limit before it."""
        if self._lock.locked():
            return False
        async with self._lock:
            self._bus.publish(Topic.CHECK, {"running": True})
            try:
                limited = await self._run(names, waits)
            finally:
                self._bus.publish(Topic.CHECK, {"running": False})
            self._plan_retry(limited, full=names is None, waits=waits)
        return True

    def _plan_retry(self, limited: _Limited, *, full: bool, waits: int) -> None:
        """Check the limited containers again after the rate limit. Only 1 task waits: a
        new one also gets the containers of the old one. A full run replaces the old one.
        """
        if full:
            self._drop_retry()
        if limited.reset_at is None:
            return
        names = limited.names | self._retry_names
        self._drop_retry()
        seconds = max((limited.reset_at - clock.now()).total_seconds(), 0) + 1
        log.warning(
            "Rate limit. WT checks %d container(s) again in %d s.", len(names), seconds
        )
        self._retry_names = names
        self._retry = self._add_task(self._run_after(seconds, waits + 1))

    def _drop_retry(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
        self._retry, self._retry_names = None, set()

    async def _run_after(self, seconds: float, waits: int) -> bool:
        await clock.sleep(seconds)
        while self.running:
            await clock.sleep(BUSY_RETRY_SECONDS)
        # This task does not wait now, so a new run must not cancel it.
        names, self._retry, self._retry_names = self._retry_names, None, set()
        return await self._run_locked(names, waits)

    def start(self, names: Collection[str] | None = None) -> None:
        """Start a run in the background ("Check now"). The lifespan stops it (stop)."""
        self._add_task(self.run(names))

    def _add_task(self, run: Coroutine[Any, Any, bool]) -> asyncio.Task[bool]:
        task = asyncio.create_task(run)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[bool]) -> None:
        """Forget a finished background run. Log its error, if it has one."""
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            log.error("The version check stopped with an error", exc_info=error)

    async def stop(self) -> None:
        """Cancel the background runs. Call it at shutdown, before the DB closes."""
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _run(self, names: Collection[str] | None, waits: int) -> _Limited:
        live = await asyncio.to_thread(_live_rows, self._engine, self._inventory)
        rows = live if names is None else [row for row in live if row.name in names]
        # Cache key -> (parsed release source, running version tag).
        targets: dict[str, tuple[Source, str]] = {}
        for row in rows:
            if row.release_source and is_version_tag(row.tag):
                source = parse_source(row.release_source)
                key = cache_key(row.release_source, row.tag)
                targets[key] = (source, row.tag)
        # Cache key -> the end of its rate limit.
        limited: dict[str, datetime] = {}
        if targets:
            # One limit for each service: a slow GitHub does not hold back Docker Hub.
            limits = {kind: asyncio.Semaphore(MAX_REPOS) for kind in SourceKind}
            async with (
                GitHub(self._env.github_api_url, self._env.github_token) as github,
                DockerHub(self._env.dockerhub_api_url) as hub,
            ):

                async def _refresh_key(key: str) -> None:
                    source, tag = targets[key]
                    async with limits[source.kind]:
                        cache = await asyncio.to_thread(load_cache, self._engine, key)
                        try:
                            if source.kind is SourceKind.GITHUB:
                                await refresh_one_cache(
                                    cache, lambda c: update_repo_cache(c, github, key)
                                )
                            else:
                                await refresh_one_cache(
                                    cache,
                                    lambda c: update_tags_cache(
                                        c, hub, source.name, tag
                                    ),
                                )
                        except RateLimitedError as error:
                            if waits < MAX_RATE_LIMIT_WAITS:
                                limited[key] = error.reset_at
                                return
                            cache.fetched_at = clock.now()
                            cache.error = (
                                f"{error.service} rate limit: "
                                f"WT stopped after {waits} waits"
                            )
                        # Save it now, so that it does not wait for the other repos.
                        await asyncio.to_thread(save_cache, self._engine, cache)

                await asyncio.gather(*(_refresh_key(key) for key in sorted(targets)))
        await self._update_rows(rows)
        await asyncio.to_thread(_save_status, self._engine, live, names is None)
        if self._after_run is not None:
            await self._after_run()
        return _Limited(
            names={
                row.name
                for row in rows
                if cache_key(row.release_source, row.tag) in limited
            },
            reset_at=max(limited.values(), default=None),
        )

    async def _update_rows(self, rows: list[Container]) -> None:
        """Add or change the update row of each container with an update.

        WT saves each row at once, so that a stop loses no summary. When the LLM gives no
        answer, WT does not ask it for the other updates of this run: each try can take 2
        minutes. The shortest notes go first, so that a slow answer for long notes does
        not stop the others.
        """
        settings = await asyncio.to_thread(load_settings, self._engine)
        llm_enabled = llm_target(settings) is not None
        plans = await asyncio.to_thread(
            plan_updates, self._engine, rows, llm_enabled=llm_enabled
        )
        ask_llm = True
        for plan in sorted(plans, key=lambda plan: len(plan.notes)):
            summary = await summarize(
                plan.notes,
                settings,
                self._env.llm_api_key,
                self._env.docker_host,
                app=plan.container_name,
                from_version=plan.from_version,
                to_version=plan.to_version,
                ask_llm=ask_llm,
            )
            if summary.no_answer:
                log.warning(
                    "The LLM gives no answer. WT asks it again in the next check."
                )
                ask_llm = False
            await asyncio.to_thread(save_update, self._engine, plan, summary)


def _schedule_state(engine: Engine) -> tuple[Settings, CheckStatus]:
    with Session(engine) as session:
        return read_settings(session), read_check_status(session)


async def run_scheduler(runner: Runner, engine: Engine) -> None:
    """Run a check when the last run + the interval is past (sleeps at most 5 minutes)."""
    while True:
        settings, status = await asyncio.to_thread(_schedule_state, engine)
        now = clock.now()
        due = (
            now
            if status.last_run is None
            else (status.last_run + timedelta(hours=settings.check_interval_hours))
        )
        wait = (due - now).total_seconds()
        if wait <= 0:
            if not await runner.run():
                await clock.sleep(BUSY_RETRY_SECONDS)
        else:
            await clock.sleep(min(wait, MAX_STEP_SECONDS))


def _live_rows(engine: Engine, inventory: Inventory) -> list[Container]:
    with Session(engine) as session:
        return [row for row, _ in inventory.live_rows(session)]


def _save_status(engine: Engine, rows: list[Container], full: bool) -> None:
    """Save the status counts of all live containers. Only a full run sets the run time."""
    with Session(engine) as session:
        last_run = clock.now() if full else read_check_status(session).last_run
        caches = status_caches(session)
        counts = Counter(
            container_status(
                row.tag,
                row.release_source,
                caches.get(cache_key(row.release_source, row.tag)),
            ).value
            for row in rows
        )
        value = CheckStatus(last_run=last_run, counts=dict(counts)).model_dump()
        session.merge(Setting(key=CHECK_STATUS_KEY, value=value))
        session.commit()
