"""The shared objects of the app. The lifespan (wt.main) makes them."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine

from wt.alerts.monitor import AlertMonitor
from wt.auth.limit import LoginLimit, WindowLimit
from wt.auth.passkeys import PasskeyChallenges
from wt.auth.setup_token import SetupToken
from wt.bus import Bus
from wt.config import Env
from wt.docker.connection import DockerState
from wt.docker.inventory import Inventory
from wt.docker.types import DockerApi
from wt.health.monitor import HealthMonitor
from wt.logs.reader import LogReader
from wt.metrics.sampler import Sampler
from wt.notify.queue import PushQueue
from wt.versions.check import CheckRunner


@dataclass(frozen=True)
class AppContext:
    """Workers get it as an argument. Routes get it with the dependency in wt.api.deps."""

    env: Env
    engine: Engine
    bus: Bus
    setup_token: SetupToken
    inventory: Inventory
    health: HealthMonitor
    alerts: AlertMonitor
    # Reads the logs each minute and keeps the counts.
    logs: LogReader
    checker: CheckRunner
    # Sends the push notifications and tries again after a fault.
    push_queue: PushQueue
    # Makes a new Docker client (FakeDocker in tests).
    docker_factory: Callable[[], DockerApi]
    # The current metric values (the metrics worker polls with it).
    sampler: Sampler
    docker_state: DockerState = field(default_factory=DockerState)
    login_limit: LoginLimit = field(default_factory=LoginLimit)
    push_limit: LoginLimit = field(default_factory=LoginLimit)
    mcp_limit: LoginLimit = field(default_factory=LoginLimit)
    mcp_call_limit: WindowLimit = field(
        default_factory=lambda: WindowLimit(max_calls=120, window=timedelta(minutes=1))
    )
    passkey_begin_limit: WindowLimit = field(default_factory=WindowLimit)
    passkey_challenges: PasskeyChallenges = field(default_factory=PasskeyChallenges)
    active_log_streams: set[object] = field(default_factory=set[object])
    active_mcp_log_reads: set[object] = field(default_factory=set[object])


# A worker runs until WT stops it (task cancel).
Worker = Callable[[AppContext], Coroutine[Any, Any, None]]
