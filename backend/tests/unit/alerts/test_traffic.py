"""Tests for wt.alerts.traffic: the 4 traffic and log alert rules (pure)."""

import pytest

from wt.alerts.presets import ActivePreset
from wt.alerts.traffic import (
    TRAFFIC_RULES,
    AppSettings,
    Extra,
    Normal,
    TrafficEval,
    TrafficFinding,
    TrafficRules,
    alert_lines,
    evaluate_app,
    normal,
    traffic_rules,
)
from wt.db.models import MAX_PERCENTILE_MS, AlertKind, Container, Severity
from wt.logs.counts import Counts, format_ms

MEDIUM = TRAFFIC_RULES["medium"]
ERRORS = AlertKind.CONTAINER_ERRORS
SLOW = AlertKind.CONTAINER_SLOW
LOG_ERRORS = AlertKind.CONTAINER_LOG_ERRORS
AUTH = AlertKind.CONTAINER_AUTH


def counts(
    requests: int = 0,
    errors_5xx: int = 0,
    gateway: int = 0,
    *,
    lines: int = 0,
    error_lines: int = 0,
    failed_logins: int = 0,
    durations: list[int] | None = None,
) -> Counts:
    """The counts of 10 minutes. With no `durations`, all requests take <= 100 ms."""
    return Counts(
        lines=lines,
        errors=error_lines,
        requests=requests,
        status_2xx=requests - errors_5xx - failed_logins,
        status_4xx=failed_logins,
        status_5xx=errors_5xx,
        failed_logins=failed_logins,
        gateway_errors=gateway,
        durations=durations or [requests, 0, 0, 0, 0, 0, 0],
    )


def slow(requests: int) -> Counts:
    """All requests take more than 5 s: p75 = 5,000 ms (the last range)."""
    return counts(requests, durations=[0, 0, 0, 0, 0, 0, requests])


def spread(window: Counts, minutes: int = 10) -> list[Counts]:
    """The response times of a window, spread evenly over this many minutes."""
    return [
        Counts(
            durations=[
                count // minutes + (minute < count % minutes)
                for count in window.durations
            ]
        )
        for minute in range(minutes)
    ]


def evaluate(
    name: str,
    windows: list[Counts],
    usual: Normal | None,
    rules: TrafficRules,
    app: AppSettings,
    extra: Extra,
    minutes: list[Counts] | None = None,
) -> dict[AlertKind, TrafficEval]:
    """`evaluate_app`. With no `minutes`, the requests are in all 10 minutes."""
    if minutes is None:
        minutes = spread(windows[0]) if windows else []
    return evaluate_app(name, windows, minutes, usual, rules, app, extra)


def run(
    windows: list[Counts],
    normal_counts: Normal | None = None,
    app: AppSettings | None = None,
    extra: Extra | None = None,
    minutes: list[Counts] | None = None,
) -> dict[AlertKind, TrafficFinding | None]:
    evals = evaluate(
        "photos",
        windows,
        normal_counts,
        MEDIUM,
        app or AppSettings(),
        extra or Extra(),
        minutes,
    )
    return {kind: value.triggered for kind, value in evals.items()}


def test_traffic_rules_of_each_preset() -> None:
    assert traffic_rules("off") is None
    assert traffic_rules("medium") == MEDIUM
    assert (MEDIUM.error_percent, MEDIUM.min_requests, MEDIUM.min_errors) == (10, 20, 3)
    assert TRAFFIC_RULES["high"].error_percent < MEDIUM.error_percent


def test_no_alerts_for_normal_traffic() -> None:
    evals = evaluate(
        "photos", [counts(500, 2)] * 3, None, MEDIUM, AppSettings(), Extra()
    )

    assert set(evals) == {ERRORS, SLOW, LOG_ERRORS, AUTH}
    assert all(item.triggered is None for item in evals.values())
    assert evals[ERRORS].recovered


def test_server_errors_alert() -> None:
    finding = run([counts(120, 41)])[ERRORS]

    assert finding is not None
    assert finding.alert_key == "container:errors:photos"
    assert finding.severity is Severity.NORMAL
    assert finding.title == "photos: requests fail"
    assert finding.message == "34% of 120 requests failed (5xx) in 10 min."
    assert finding.detail == "5xx 34% of 120 requests (limit 10%)"


@pytest.mark.parametrize(
    "window",
    [
        # Too few requests: 50% of 10 is not a real problem.
        counts(10, 5),
        # Enough requests, too few errors.
        counts(20, 2),
        # Below the limit.
        counts(100, 9),
    ],
)
def test_no_server_errors_alert(window: Counts) -> None:
    assert run([window])[ERRORS] is None


def test_half_of_the_requests_fail_is_critical() -> None:
    finding = run([counts(40, 20)])[ERRORS]

    assert finding is not None
    assert finding.severity is Severity.CRITICAL


def test_the_text_says_when_most_failures_are_gateway_errors() -> None:
    finding = run([counts(100, 30, gateway=20)], Normal(360, counts(3600, 7)))[ERRORS]

    assert finding is not None
    assert finding.message == (
        "30% of 100 requests failed (5xx) in 10 min. Normal: 0.2%. "
        "Most are 502, 503 or 504: the app may be down or slow."
    )


def test_server_errors_close_below_half_the_limit_for_3_minutes() -> None:
    def recovered(windows: list[Counts]) -> bool:
        evals = evaluate("photos", windows, None, MEDIUM, AppSettings(), Extra())
        return evals[ERRORS].recovered

    assert recovered([counts(100, 4)] * 3)
    assert not recovered([counts(100, 4), counts(100, 4), counts(100, 6)])
    # Too few requests: close at once.
    assert recovered([counts(5, 5), counts(100, 50), counts(100, 50)])


def test_slow_responses_with_no_normal() -> None:
    finding = run([slow(40)])[SLOW]

    assert finding is not None
    assert finding.title == "photos is slow"
    assert finding.message == "1 of 4 requests took 5.0 s or more in 10 min."
    # 2.5 to 5 s with no normal.
    assert run([counts(40, durations=[0, 0, 0, 0, 0, 40, 0])])[SLOW] is not None
    # Under 2.5 s with no normal: no alert.
    assert run([counts(40, durations=[0, 0, 0, 0, 40, 0, 0])])[SLOW] is None
    # Too few requests.
    assert run([slow(10)])[SLOW] is None


def test_slow_responses_against_the_normal() -> None:
    usual = Normal(360, counts(3600, durations=[0, 3600, 0, 0, 0, 0, 0]))
    # 1 to 2.5 s: p75 = 2,125 ms. Normal p75 = 212.5 ms: limit max(3 x 212.5, 1 s).
    window = counts(40, durations=[0, 0, 0, 0, 40, 0, 0])

    finding = run([window], usual)[SLOW]

    assert finding is not None
    assert finding.message == (
        "1 of 4 requests took 2.1 s or more in 10 min. Normal: 213 ms."
    )
    assert finding.detail == "p75 2.1 s of 40 requests (limit 1.0 s)"
    assert finding.limit == 1000


@pytest.mark.parametrize("rules", TRAFFIC_RULES.values(), ids=TRAFFIC_RULES.keys())
def test_each_preset_can_give_a_slow_alert_with_no_normal(rules: TrafficRules) -> None:
    evals = evaluate("photos", [slow(40)], None, rules, AppSettings(), Extra())

    assert evals[SLOW].triggered is not None


def test_a_slow_limit_that_wt_cannot_measure_is_the_longest_time() -> None:
    # A number of the app that an older WT saved.
    finding = run([slow(40)], app=AppSettings(slow_ms=8000))[SLOW]
    assert finding is not None
    assert finding.limit == MAX_PERCENTILE_MS

    # Normal p75 = 2,125 ms: 3 x normal is more than WT can measure.
    usual = Normal(360, counts(3600, durations=[0, 0, 0, 0, 3600, 0, 0]))
    finding = run([slow(40)], usual)[SLOW]
    assert finding is not None
    assert finding.limit == MAX_PERCENTILE_MS


def test_a_slow_alert_needs_more_than_1_of_4_slow_requests() -> None:
    def triggered(slow_requests: int) -> bool:
        durations = [100 - slow_requests, 0, 0, 0, 0, 0, slow_requests]
        return run([counts(100, durations=durations)])[SLOW] is not None

    # The slowest 25 of 100 requests do not change the p75.
    assert not triggered(25)
    assert triggered(26)


@pytest.mark.parametrize(
    ("preset", "limit"), [("low", 15), ("medium", 10), ("high", 5)]
)
def test_a_slow_alert_needs_a_minimum_of_slow_requests(
    preset: ActivePreset, limit: int
) -> None:
    rules = TRAFFIC_RULES[preset]
    total = rules.min_requests

    def triggered(slow_requests: int) -> bool:
        window = counts(
            total, durations=[total - slow_requests, 0, 0, 0, 0, 0, slow_requests]
        )
        evals = evaluate("photos", [window], None, rules, AppSettings(), Extra())
        return evals[SLOW].triggered is not None

    # The p75 is 5 s in both cases.
    assert not triggered(limit - 1)
    assert triggered(limit)


def test_a_slow_alert_needs_slow_requests_in_3_minutes() -> None:
    # One page load sends many requests at once.
    window = slow(40)

    assert run([window], minutes=spread(window, 1))[SLOW] is None
    assert run([window], minutes=spread(window, 2))[SLOW] is None
    assert run([window], minutes=spread(window, 3))[SLOW] is not None


def test_requests_with_no_response_time_are_not_slow() -> None:
    # 15 of the 20 requests are WebSocket starts. 2 of the other 5 are slow.
    window = counts(20, durations=[3, 0, 0, 0, 0, 0, 2])

    assert run([window])[SLOW] is None


def test_a_lower_minimum_of_requests_also_lowers_the_minimum_of_slow_requests() -> None:
    window = slow(5)

    assert run([window], app=AppSettings(min_requests=6))[SLOW] is None
    assert run([window], app=AppSettings(min_requests=5))[SLOW] is not None
    # A higher number does not change the 10 slow requests of the preset.
    window = counts(30, durations=[20, 0, 0, 0, 0, 0, 10])
    assert run([window], app=AppSettings(min_requests=30))[SLOW] is not None


def test_an_app_that_is_always_slow_gives_no_slow_alert() -> None:
    # Normal p75 = 4,375 ms: WT cannot measure 2 times this value.
    usual = Normal(360, counts(3600, durations=[0, 0, 0, 0, 0, 3600, 0]))

    evals = evaluate("photos", [slow(40)] * 3, usual, MEDIUM, AppSettings(), Extra())

    assert evals[SLOW].triggered is None
    assert evals[SLOW].recovered


def test_a_normal_needs_6_hours_and_100_requests() -> None:
    assert normal(counts(3600), 359) is None
    usual = normal(counts(90, error_lines=36), 360)
    assert usual is not None
    assert usual.p75_ms is None
    assert usual.per_window(usual.counts.errors) == 1
    assert usual.error_percent == 0
    assert Normal(360, Counts()).error_percent is None


def test_slow_responses_close_below_70_percent_of_the_limit() -> None:
    fast = counts(40, durations=[0, 0, 0, 40, 0, 0, 0])
    evals = evaluate("photos", [fast] * 3, None, MEDIUM, AppSettings(), Extra())
    assert evals[SLOW].recovered
    evals = evaluate(
        "photos", [fast, fast, slow(40)], None, MEDIUM, AppSettings(), Extra()
    )
    assert not evals[SLOW].recovered


def test_error_lines_alert_with_the_top_error_type() -> None:
    extra = Extra(
        top_error="connect to <*> refused",
        top_error_new=True,
        error_types=('"connect to <*> refused" (120 lines, new)',),
    )

    finding = run(
        [counts(error_lines=120)], Normal(360, counts(error_lines=108)), extra=extra
    )[LOG_ERRORS]

    assert finding is not None
    assert finding.title == "photos: many error lines"
    assert finding.message == (
        '120 error lines in 10 min. Normal: 3. Top: "connect to <*> refused" (new).'
    )
    assert finding.error_types == extra.error_types


def test_error_lines_need_5_times_the_normal() -> None:
    usual = Normal(360, counts(error_lines=360))  # 10 in 10 min: limit 50.

    assert run([counts(error_lines=49)], usual)[LOG_ERRORS] is None
    assert run([counts(error_lines=50)], usual)[LOG_ERRORS] is not None
    assert run([counts(error_lines=19)])[LOG_ERRORS] is None
    assert run([counts(error_lines=20)])[LOG_ERRORS] is not None


def test_failed_logins_alert_with_the_top_client() -> None:
    extra = Extra(top_client="203.0.113.7", top_request="POST /login")

    finding = run([counts(64, failed_logins=64)], extra=extra)[AUTH]

    assert finding is not None
    assert finding.title == "photos: many failed logins"
    assert finding.message == (
        "64 responses with 401/403 in 10 min, most from 203.0.113.7 (POST /login)."
    )
    assert run([counts(64, failed_logins=49)])[AUTH] is None
    only_ip = run([counts(64, failed_logins=64)], extra=Extra(top_client="10.0.0.9"))[
        AUTH
    ]
    assert only_ip is not None
    assert only_ip.message.endswith("most from 10.0.0.9.")


def test_the_settings_of_an_app_replace_the_preset_and_the_normal() -> None:
    usual = Normal(360, counts(error_lines=3600))
    app = AppSettings(
        error_percent=50, min_requests=5, slow_ms=200, error_lines=5, failed_logins=2
    )
    window = counts(
        10, 4, error_lines=5, failed_logins=2, durations=[0, 10, 0, 0, 0, 0, 0]
    )

    found = run([window], usual, app)

    assert found[ERRORS] is None  # 40% < 50%.
    assert found[SLOW] is not None
    assert found[LOG_ERRORS] is not None
    assert found[AUTH] is not None
    assert run([counts(6, 4)], app=app)[ERRORS] is not None


def test_an_alert_that_is_off_for_the_app_has_no_eval() -> None:
    app = AppSettings(errors=False, slow=False, log_errors=False, auth=False)

    evals = evaluate("photos", [counts(100, 90)], None, MEDIUM, app, Extra())

    assert evals == {}


def test_app_settings_from_the_container_row() -> None:
    row = Container(
        host_id=1,
        name="photos",
        alert_errors=False,
        alert_auth=True,
        alert_error_percent=25.0,
        alert_p95_ms=800,
    )

    app = AppSettings.from_row(row)

    assert (app.errors, app.slow, app.auth) == (False, True, True)
    assert (app.error_percent, app.slow_ms, app.min_requests) == (25.0, 800, None)


def test_no_windows_gives_no_evals() -> None:
    assert evaluate("photos", [], None, MEDIUM, AppSettings(), Extra()) == {}


@pytest.mark.parametrize(
    ("ms", "text"), [(0, "0 ms"), (242.5, "243 ms"), (999.4, "999 ms"), (2425, "2.4 s")]
)
def test_format_ms(ms: float, text: str) -> None:
    assert format_ms(ms) == text


def test_alert_lines_for_a_push_with_many_alerts() -> None:
    lines = [f"line {index}" for index in range(6)]

    assert alert_lines(lines[:4]) == "line 0\nline 1\nline 2\nline 3"
    assert alert_lines(lines) == "line 0\nline 1\nline 2\nline 3\nand 2 more"
