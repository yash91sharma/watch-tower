"""Tests for the restart window and the health state machine in wt.health.state (pure)."""

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from tests.factories import make_info
from wt.db.models import EventKind
from wt.docker.types import ContainerInfo, DockerEvent, EventAction
from wt.health.state import OOM_QUIET, Crash, HealthState, RestartWindow

T0 = datetime(2026, 1, 1, tzinfo=UTC)
N = 3
M = timedelta(minutes=10)


def event(
    action: EventAction,
    at: timedelta = timedelta(0),
    docker_id: str = "id-1",
    health: str | None = None,
) -> DockerEvent:
    return DockerEvent(action, docker_id, "web", T0 + at, health)


def handle(state: HealthState, item: DockerEvent) -> list[EventKind]:
    return state.handle(item, N, M)


def restart_loop(state: HealthState) -> list[EventKind]:
    changes: list[EventKind] = []
    for second in range(N):
        changes += handle(state, event("die", timedelta(seconds=second * 10)))
        changes += handle(state, event("start", timedelta(seconds=second * 10 + 1)))
    return changes


def test_unhealthy_gives_became_unhealthy_once() -> None:
    state = HealthState()

    first = handle(state, event("health_status", health="unhealthy"))
    again = handle(
        state, event("health_status", timedelta(seconds=30), health="unhealthy")
    )

    assert first == [EventKind.BECAME_UNHEALTHY]
    assert again == []


def test_healthy_after_unhealthy_gives_recovered_health() -> None:
    state = HealthState()
    handle(state, event("health_status", health="unhealthy"))

    assert handle(state, event("health_status", health="healthy")) == [
        EventKind.RECOVERED_HEALTH
    ]
    assert handle(state, event("health_status", health="healthy")) == []


def test_healthy_with_no_unhealthy_gives_no_change() -> None:
    assert handle(HealthState(), event("health_status", health="healthy")) == []


def test_n_restarts_give_restart_loop_once() -> None:
    state = HealthState()

    changes = restart_loop(state)
    more = handle(state, event("die", timedelta(minutes=1))) + handle(
        state, event("start", timedelta(minutes=1, seconds=1))
    )

    assert changes == [EventKind.RESTART_LOOP]
    assert more == []


def test_tick_gives_recovered_loop_after_m_quiet_minutes() -> None:
    state = HealthState()
    restart_loop(state)
    last_start = T0 + timedelta(seconds=(N - 1) * 10 + 1)

    assert state.tick(last_start + M - timedelta(seconds=1), M) == []
    assert state.tick(last_start + M, M) == [("web", EventKind.RECOVERED_LOOP)]
    assert state.tick(last_start + 2 * M, M) == []


def test_tick_with_no_loop_gives_nothing() -> None:
    state = HealthState()
    handle(state, event("start"))

    assert state.tick(T0 + timedelta(hours=1), M) == []


def test_destroy_with_an_old_docker_id_keeps_the_state() -> None:
    state = HealthState()
    handle(state, event("health_status", health="unhealthy"))
    handle(state, event("start", docker_id="id-new"))

    assert handle(state, event("destroy", docker_id="id-1")) == []
    assert handle(
        state, event("health_status", docker_id="id-new", health="healthy")
    ) == [EventKind.RECOVERED_HEALTH]


def test_destroy_removes_the_state_with_no_change() -> None:
    state = HealthState()
    handle(state, event("health_status", health="unhealthy"))

    assert handle(state, event("destroy")) == []
    assert handle(state, event("health_status", health="healthy")) == []


def test_destroy_of_an_unknown_container_gives_no_change() -> None:
    assert handle(HealthState(), event("destroy")) == []


def test_another_action_gives_no_change() -> None:
    # docker_event drops other actions. The state ignores them too.
    assert handle(HealthState(), event(cast(EventAction, "pause"))) == []


def info(health: str, docker_id: str = "id-1", name: str = "web") -> ContainerInfo:
    return make_info(name, docker_id=docker_id, health=health)


def test_baseline_unhealthy_gives_no_change_then_recovered_health() -> None:
    state = HealthState()

    state.baseline([info("unhealthy")])

    assert handle(state, event("health_status", health="unhealthy")) == []
    assert handle(state, event("health_status", health="healthy")) == [
        EventKind.RECOVERED_HEALTH
    ]


def test_baseline_clears_a_missed_recovery_with_no_change() -> None:
    state = HealthState()
    handle(state, event("health_status", health="unhealthy"))

    state.baseline([info("healthy")])

    assert handle(state, event("health_status", health="healthy")) == []


def test_baseline_removes_containers_that_are_gone() -> None:
    state = HealthState()
    handle(state, event("health_status", health="unhealthy"))

    state.baseline([])

    assert handle(state, event("health_status", health="healthy")) == []


def test_baseline_keeps_a_restart_loop() -> None:
    state = HealthState()
    restart_loop(state)

    state.baseline([info("healthy")])

    assert state.tick(T0 + timedelta(hours=1), M) == [("web", EventKind.RECOVERED_LOOP)]


# Restart window.


def restarts(window: RestartWindow, times: list[timedelta]) -> None:
    for offset in times:
        window.die()
        window.start(T0 + offset + timedelta(seconds=1))


def test_n_minus_1_starts_are_no_loop() -> None:
    window = RestartWindow()

    restarts(window, [timedelta(minutes=minute) for minute in range(N - 1)])

    assert window.in_loop(T0 + timedelta(minutes=3), N, M) is False


def test_n_starts_are_a_loop() -> None:
    window = RestartWindow()

    restarts(window, [timedelta(minutes=minute) for minute in range(N)])

    assert window.in_loop(T0 + timedelta(minutes=3), N, M) is True


def test_n_starts_over_more_than_m_are_no_loop() -> None:
    window = RestartWindow()

    restarts(
        window, [timedelta(minutes=0), timedelta(minutes=6), timedelta(minutes=12)]
    )

    assert window.in_loop(T0 + timedelta(minutes=12, seconds=1), N, M) is False


def test_starts_with_no_die_do_not_count() -> None:
    window = RestartWindow()

    for minute in range(N):
        window.start(T0 + timedelta(minutes=minute))

    assert window.in_loop(T0 + timedelta(minutes=3), N, M) is False


def test_two_starts_after_one_die_count_once() -> None:
    window = RestartWindow()
    window.die()

    for second in range(N):
        window.start(T0 + timedelta(seconds=second))

    assert window.in_loop(T0 + timedelta(seconds=5), N, M) is False


def test_loop_ends_after_m_quiet_minutes() -> None:
    window = RestartWindow()
    restarts(window, [timedelta(minutes=minute) for minute in range(N)])
    last_start = T0 + timedelta(minutes=N - 1, seconds=1)

    assert window.quiet(last_start + M - timedelta(seconds=1), M) is False
    assert window.quiet(last_start + M, M) is True


def test_no_restarts_is_quiet() -> None:
    assert RestartWindow().quiet(T0, M) is True


def test_old_restarts_are_dropped() -> None:
    window = RestartWindow()

    restarts(window, [timedelta(minutes=minute * 20) for minute in range(50)])
    window.in_loop(T0 + timedelta(minutes=49 * 20, seconds=2), N, M)

    assert len(window.restart_times) == 1


# Crash alert.

X = timedelta(minutes=5)


def die(at: timedelta = timedelta(0), code: int | None = 1) -> DockerEvent:
    return DockerEvent("die", "id-1", "web", T0 + at, None, exit_code=code)


def crashes(
    state: HealthState, at: timedelta, wait: timedelta | None = X
) -> list[Crash]:
    return state.crashes(T0 + at, {"web": wait})


def test_a_crash_with_no_start_in_x_minutes_gives_one_crash() -> None:
    state = HealthState()
    handle(state, event("start"))

    assert handle(state, die(code=3)) == []

    assert crashes(state, X - timedelta(seconds=1)) == []
    assert crashes(state, X) == [Crash("web", exit_code=3, oom=False, wait=X)]
    assert crashes(state, 2 * X) == []


def test_a_start_after_the_crash_alert_gives_crash_recovered_once() -> None:
    state = HealthState()
    handle(state, die())
    crashes(state, X)

    assert handle(state, event("start", X + timedelta(minutes=1))) == [
        EventKind.CRASH_RECOVERED
    ]
    assert handle(state, event("start", X + timedelta(minutes=2))) == []


def test_a_start_in_x_minutes_cancels_the_crash() -> None:
    state = HealthState()
    handle(state, die())

    assert handle(state, event("start", timedelta(seconds=10))) == [
        EventKind.CRASH_RESTARTED
    ]
    assert crashes(state, X) == []


def test_a_crash_in_a_restart_loop_gives_no_crash_restarted() -> None:
    state = HealthState()
    changes: list[EventKind] = []
    for second in range(N + 1):
        changes += handle(state, die(timedelta(seconds=second * 10)))
        changes += handle(state, event("start", timedelta(seconds=second * 10 + 1)))

    assert changes == [
        EventKind.CRASH_RESTARTED,
        EventKind.CRASH_RESTARTED,
        EventKind.RESTART_LOOP,
    ]


@pytest.mark.parametrize("code", [0, 137, 143])
def test_manual_restarts_are_no_loop_and_no_crash(code: int) -> None:
    state = HealthState()
    changes: list[EventKind] = []
    for second in range(0, N * 20, 20):
        changes += handle(state, event("kill", timedelta(seconds=second)))
        changes += handle(state, die(timedelta(seconds=second + 1), code=code))
        changes += handle(state, event("stop", timedelta(seconds=second + 1)))
        changes += handle(state, event("start", timedelta(seconds=second + 2)))

    assert changes == []


def test_a_stopped_container_gives_no_recovered_loop() -> None:
    # Docker stopped its tries, or the admin stopped the container.
    state = HealthState()
    restart_loop(state)
    handle(state, die(timedelta(minutes=1)))

    assert state.tick(T0 + timedelta(hours=1), M) == []

    # The loop is closed. A start later gives no late message.
    handle(state, event("start", timedelta(hours=2)))
    assert state.tick(T0 + timedelta(hours=3), M) == []


@pytest.mark.parametrize("code", [0, None])
def test_a_die_with_exit_code_0_or_no_code_is_no_crash(code: int | None) -> None:
    state = HealthState()
    handle(state, die(code=code))

    assert crashes(state, X) == []


@pytest.mark.parametrize("manual", ["kill", "stop"])
def test_a_die_after_kill_or_stop_is_a_manual_stop(manual: EventAction) -> None:
    state = HealthState()
    handle(state, event(manual))

    handle(state, die(timedelta(seconds=11), code=137))

    assert crashes(state, X + timedelta(seconds=11)) == []


def test_a_stop_after_the_die_cancels_the_crash() -> None:
    state = HealthState()
    handle(state, die(code=137))

    handle(state, event("stop", timedelta(seconds=1)))

    assert crashes(state, X) == []


def test_a_kill_more_than_60_s_before_the_die_is_no_manual_stop() -> None:
    # For example `docker kill -s HUP` to reload the config, and a crash later.
    state = HealthState()
    handle(state, event("kill"))

    handle(state, die(timedelta(seconds=61), code=2))

    assert crashes(state, X + timedelta(seconds=61)) == [
        Crash("web", exit_code=2, oom=False, wait=X)
    ]


def test_a_start_clears_the_manual_stop() -> None:
    state = HealthState()
    handle(state, event("kill"))
    handle(state, event("start", timedelta(seconds=5)))

    handle(state, die(timedelta(seconds=10), code=1))

    assert crashes(state, X + timedelta(seconds=10)) == [
        Crash("web", exit_code=1, oom=False, wait=X)
    ]


def test_an_oom_before_the_die_marks_the_crash() -> None:
    state = HealthState()
    handle(state, event("oom"))
    handle(state, die(code=137))

    assert crashes(state, X) == [Crash("web", exit_code=137, oom=True, wait=X)]


def test_an_oom_mark_is_for_the_next_die_only() -> None:
    state = HealthState()
    handle(state, event("oom"))
    handle(state, die(code=137))
    handle(state, event("start", timedelta(seconds=1)))

    handle(state, die(timedelta(seconds=2), code=1))

    assert crashes(state, X + timedelta(seconds=2)) == [
        Crash("web", exit_code=1, oom=False, wait=X)
    ]


def test_an_oom_after_the_die_marks_the_crash() -> None:
    # Docker does not always send the oom before the die.
    state = HealthState()
    handle(state, die(code=137))
    handle(state, event("oom", timedelta(milliseconds=2)))

    assert crashes(state, X) == [Crash("web", exit_code=137, oom=True, wait=X)]


def test_an_oom_after_the_die_is_not_for_the_next_crash() -> None:
    state = HealthState()
    handle(state, die(code=137))
    handle(state, event("oom", timedelta(milliseconds=2)))
    handle(state, event("start", timedelta(seconds=1)))

    handle(state, die(timedelta(seconds=2), code=1))

    assert crashes(state, X + timedelta(seconds=2)) == [
        Crash("web", exit_code=1, oom=False, wait=X)
    ]


def test_no_crash_when_the_crash_alert_is_off() -> None:
    state = HealthState()
    handle(state, die())

    assert crashes(state, X, wait=None) == []
    assert state.crashes(T0 + X, {}) == []


def test_each_container_uses_its_own_wait() -> None:
    state = HealthState()
    handle(state, die())

    assert crashes(state, timedelta(minutes=1), wait=timedelta(minutes=1)) == [
        Crash("web", exit_code=1, oom=False, wait=timedelta(minutes=1))
    ]


def test_a_crash_in_a_restart_loop_gives_both_changes_on_start() -> None:
    state = HealthState()
    handle(state, die())
    crashes(state, X)

    changes = restart_loop(state)

    assert set(changes) == {EventKind.CRASH_RECOVERED, EventKind.RESTART_LOOP}


def test_destroy_removes_a_crash() -> None:
    state = HealthState()
    handle(state, die())

    handle(state, event("destroy", timedelta(seconds=1)))

    assert crashes(state, X) == []


def test_baseline_of_a_running_container_clears_the_crash() -> None:
    # A start that WT did not see (Docker reconnect).
    state = HealthState()
    handle(state, die())
    crashes(state, X)

    state.baseline([make_info("web", docker_id="id-1", state="running")])

    assert crashes(state, 2 * X) == []
    assert handle(state, event("start", 2 * X)) == []


def test_baseline_keeps_the_crash_of_a_container_that_is_not_running() -> None:
    state = HealthState()
    handle(state, die())

    state.baseline([make_info("web", docker_id="id-1", state="exited")])

    assert crashes(state, X) == [Crash("web", exit_code=1, oom=False, wait=X)]


# Out-of-memory alert.


def test_an_oom_gives_one_alert_in_the_quiet_time() -> None:
    state = HealthState()

    # One problem can kill many processes: Docker sends one oom for each.
    assert state.oom_alert("web", T0) is True
    assert state.oom_alert("web", T0 + timedelta(milliseconds=20)) is False
    assert state.oom_alert("web", T0 + OOM_QUIET - timedelta(seconds=1)) is False
    assert state.oom_alert("web", T0 + OOM_QUIET) is True


def test_the_quiet_time_starts_at_the_alert_not_at_the_last_oom() -> None:
    state = HealthState()
    state.oom_alert("web", T0)
    state.oom_alert("web", T0 + timedelta(minutes=59))

    assert state.oom_alert("web", T0 + timedelta(minutes=61)) is True


def test_each_container_has_its_own_oom_quiet_time() -> None:
    state = HealthState()

    assert state.oom_alert("web", T0) is True
    assert state.oom_alert("db", T0) is True


def test_a_restart_and_a_resync_keep_the_oom_quiet_time() -> None:
    state = HealthState()
    handle(state, event("oom"))
    state.oom_alert("web", T0)
    handle(state, die(code=137))
    handle(state, event("start", timedelta(seconds=1)))
    state.baseline([make_info("web", docker_id="id-1", state="running")])

    assert state.oom_alert("web", T0 + timedelta(minutes=1)) is False


def test_a_removed_container_loses_its_oom_quiet_time() -> None:
    # For example a recreate with a new memory limit.
    state = HealthState()
    handle(state, event("oom"))
    state.oom_alert("web", T0)
    handle(state, event("destroy", timedelta(minutes=1)))
    handle(state, event("start", timedelta(minutes=2), docker_id="id-2"))

    assert state.oom_alert("web", T0 + timedelta(minutes=3)) is True


# Running: the uptime check runs only while the container runs.


def test_running_follows_start_and_die() -> None:
    state = HealthState()
    assert state.running("web") is False

    handle(state, event("start"))
    assert state.running("web") is True

    handle(state, die(timedelta(seconds=1)))
    assert state.running("web") is False


def test_baseline_sets_running_from_the_state() -> None:
    state = HealthState()

    state.baseline(
        [
            make_info("web", docker_id="id-1", state="running"),
            make_info("db", docker_id="id-2", state="exited"),
        ]
    )

    assert (state.running("web"), state.running("db")) == (True, False)
