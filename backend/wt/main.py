"""The app and the workers.

One process runs the API and the workers (Uvicorn with 1 worker), because the workers
keep state in memory. The lifespan opens the DB, starts the workers at start and stops
them and the active check runs at shutdown.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from wt import api, clock
from wt.alerts.monitor import AlertMonitor, run_alerts
from wt.api import errors, static
from wt.api.headers import SecurityHeadersMiddleware
from wt.auth.setup_token import SetupToken
from wt.bus import Bus
from wt.config import Env, load_settings
from wt.context import AppContext, Worker
from wt.db import cleanup, open_db
from wt.docker.client import DockerClient
from wt.docker.connection import keep_connected
from wt.docker.inventory import Inventory
from wt.health.monitor import HealthMonitor, run_health
from wt.health.probe import make_probe
from wt.logs.reader import LogReader
from wt.mcp.router import router as mcp_router
from wt.metrics.sampler import Sampler
from wt.metrics.worker import run_metrics
from wt.notify.dispatch import (
    notify_health,
    notify_health_at_stop,
    notify_updates,
)
from wt.notify.queue import PushQueue
from wt.reseal import reseal_secrets
from wt.versions.check import CheckRunner, run_scheduler

log = logging.getLogger(__name__)

# The wait before WT starts a worker again after it stopped with an error.
WORKER_RESTART_SECONDS = 60
# Smaller answers (bytes) are not compressed.
GZIP_MIN_BYTES = 1000
# The fastest level: the other levels make the chart data only a little smaller.
GZIP_LEVEL = 1


async def cleanup_worker(ctx: AppContext) -> None:
    await cleanup.run(ctx.engine)


async def docker_worker(ctx: AppContext) -> None:
    await keep_connected(
        ctx.docker_factory,
        ctx.inventory,
        ctx.bus,
        ctx.docker_state,
        ctx.health,
    )


async def health_worker(ctx: AppContext) -> None:
    await run_health(ctx.health, ctx.engine, ctx.bus)


async def alerts_worker(ctx: AppContext) -> None:
    await run_alerts(ctx.alerts, ctx.engine, ctx.bus)


async def scheduler_worker(ctx: AppContext) -> None:
    # A check before the first Docker sync finds no containers and still counts as a run.
    await ctx.inventory.synced.wait()
    await run_scheduler(ctx.checker, ctx.engine)


async def metrics_worker(ctx: AppContext) -> None:
    # Before the first sync the inventory is empty, so the first polls have no containers.
    await ctx.inventory.synced.wait()
    await run_metrics(ctx.sampler.poll, ctx.docker_factory, ctx.engine, ctx.bus)


async def push_worker(ctx: AppContext) -> None:
    await ctx.push_queue.run()


# The workers that WT starts.
WORKERS: list[Worker] = [
    cleanup_worker,
    docker_worker,
    health_worker,
    alerts_worker,
    scheduler_worker,
    metrics_worker,
    push_worker,
]


def minute_check(
    reader: LogReader, alerts: AlertMonitor
) -> Callable[[int], Awaitable[None]]:
    """The check after each saved minute: read the logs, then check the alerts (the
    traffic alerts use the new counts). A log read error does not stop the alerts.
    """

    async def check(cores: int) -> None:
        try:
            await reader.collect()
        except Exception:
            log.exception("The log read stopped with an error")
        await alerts.evaluate(cores)

    return check


def create_app(
    env: Env,
    workers: Sequence[Worker] = WORKERS,
    static_dir: Path = static.STATIC_DIR,
) -> FastAPI:
    """Make the app. Tests give their own env, workers and static dir."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        engine = open_db(env.data_dir)
        # SQLite deletes its -wal file when the last connection closes, and makes it again
        # for the next one. This is slow, and it fails on a full disk (also for a read).
        # So 1 connection stays open, with no transaction. The read opens the files.
        open_connection = engine.connect()
        open_connection.exec_driver_sql("SELECT 1 FROM host").all()
        open_connection.rollback()
        reseal_secrets(engine, env.secret_key)
        inventory = Inventory(engine)
        bus = Bus()
        initial_settings = load_settings(engine)

        def docker_factory() -> DockerClient:
            return DockerClient(env.docker_host)

        push_queue = PushQueue(engine, env)
        reader = LogReader(engine, inventory, docker_factory)
        alerts = AlertMonitor(
            engine,
            env,
            push_queue,
            inventory,
            bus,
            docker_factory,
            initial_settings,
            failed_logins=reader.failed_logins,
        )
        ctx = AppContext(
            env=env,
            engine=engine,
            bus=bus,
            setup_token=SetupToken.at_start(engine),
            inventory=inventory,
            health=HealthMonitor(
                engine,
                initial_settings,
                on_change=lambda name, kind, detail: notify_health(
                    name, kind, push_queue, engine, env, bus, detail, docker_factory
                ),
                probe=make_probe(env.docker_host),
                on_stop=lambda changes: notify_health_at_stop(
                    changes, push_queue, engine
                ),
            ),
            alerts=alerts,
            push_queue=push_queue,
            logs=reader,
            docker_factory=docker_factory,
            sampler=Sampler(
                engine,
                inventory,
                bus,
                env.data_dir,
                on_minute_saved=minute_check(reader, alerts),
            ),
            checker=CheckRunner(
                engine,
                env,
                inventory,
                bus,
                after_run=lambda: notify_updates(push_queue, engine, bus),
            ),
        )
        app.state.ctx = ctx
        tasks = [asyncio.create_task(_run_worker(worker, ctx)) for worker in workers]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await ctx.checker.stop()
            await ctx.sampler.stop()
            open_connection.close()
            engine.dispose()

    # No docs and no schema URL: they have no auth, and Swagger UI loads scripts from a CDN.
    # `wt openapi` writes the schema.
    app = FastAPI(
        title="Watch Tower",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.include_router(api.router)
    app.include_router(mcp_router)
    errors.install(app)
    static.install(app, static_dir)
    # The chart data is large. Starlette does not compress the live streams (SSE).
    app.add_middleware(
        GZipMiddleware, minimum_size=GZIP_MIN_BYTES, compresslevel=GZIP_LEVEL
    )
    app.add_middleware(SecurityHeadersMiddleware)
    return app


async def _run_worker(worker: Worker, ctx: AppContext) -> None:
    """Run a worker until WT stops it (task cancel).

    If the worker stops with an error, log the error and start the worker again after
    WORKER_RESTART_SECONDS. The other workers continue.
    """
    while True:
        try:
            await worker(ctx)
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(
                "Worker %s stopped with an error. WT starts it again in %d s",
                worker.__name__,
                WORKER_RESTART_SECONDS,
            )
        await clock.sleep(WORKER_RESTART_SECONDS)
