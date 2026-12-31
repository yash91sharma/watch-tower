"""The traffic and log alerts of an app (pure): server errors, slow responses, error
lines and failed logins.

Each alert looks at the counts of the last 10 minutes. The preset (the setting "Traffic
and log alerts") gives the limits. A number in the settings of the app replaces the limit
of the preset and the "normal" rule. Error alerts need a minimum number of requests:
with 2 requests, 1 failure is 50%, and that is not a real problem. The slow alert uses the
p75 (1 of 4 requests is slower): with few requests, the p95 is almost the slowest request.
It also needs a minimum number of slow requests, in different minutes: 1 page load can send
many slow requests at once.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from wt.alerts.detect import alert_key
from wt.alerts.presets import ActivePreset, AlertPreset, AlertPresetOut
from wt.db.models import MAX_PERCENTILE_MS, AlertKind, Container, Severity
from wt.logs.counts import Counts, format_ms

TRAFFIC_KINDS = (
    AlertKind.CONTAINER_ERRORS,
    AlertKind.CONTAINER_SLOW,
    AlertKind.CONTAINER_LOG_ERRORS,
    AlertKind.CONTAINER_AUTH,
)
WINDOW_MINUTES = 10
# An alert closes when its value stays below the close limit for this many minutes.
CLOSE_MINUTES = 3
_CLOSE_FACTOR = 0.5
_SLOW_CLOSE_FACTOR = 0.7
# A slow alert always needs a p75 of at least this many times the normal.
_MIN_SLOW_FACTOR = 2
# A slow alert needs slow requests in this many of the 10 minutes.
_MIN_SLOW_MINUTES = 3
# Half or more of the requests fail: a critical alert (a high-priority push).
_CRITICAL_ERROR_PERCENT = 50.0
# WT uses a normal only with this much data.
NORMAL_MIN_MINUTES = 6 * 60
_NORMAL_MIN_REQUESTS = 100
# The most alert lines in a push with 2 or more alerts.
_MAX_PUSH_LINES = 4


@dataclass(frozen=True)
class TrafficRules:
    """The limits of one preset, for 10 minutes."""

    # Server errors: the part of the requests (%), and the minimum requests and errors.
    error_percent: float
    min_requests: int
    min_errors: int
    # Slow responses: p75 at least `slow_factor` times the normal and at least
    # `slow_min_ms`. With no normal: at least `slow_no_normal_ms`.
    slow_factor: float
    slow_min_ms: float
    slow_no_normal_ms: float
    min_slow_requests: int
    # Error lines and failed logins: at least this many, and `normal_factor` times the
    # normal.
    error_lines: int
    failed_logins: int
    normal_factor: float


TRAFFIC_RULES: dict[ActivePreset, TrafficRules] = {
    "low": TrafficRules(
        error_percent=20,
        min_requests=30,
        min_errors=5,
        slow_factor=5,
        slow_min_ms=3000,
        slow_no_normal_ms=MAX_PERCENTILE_MS,
        min_slow_requests=15,
        error_lines=50,
        failed_logins=100,
        normal_factor=10,
    ),
    "medium": TrafficRules(
        error_percent=10,
        min_requests=20,
        min_errors=3,
        slow_factor=3,
        slow_min_ms=1000,
        slow_no_normal_ms=2500,
        min_slow_requests=10,
        error_lines=20,
        failed_logins=50,
        normal_factor=5,
    ),
    "high": TrafficRules(
        error_percent=5,
        min_requests=10,
        min_errors=2,
        slow_factor=2,
        slow_min_ms=500,
        slow_no_normal_ms=2500,
        min_slow_requests=5,
        error_lines=10,
        failed_logins=20,
        normal_factor=3,
    ),
}


def _preset_text(lead: str, rules: TrafficRules) -> str:
    return (
        f"{lead} in {WINDOW_MINUTES} min: {rules.error_percent:g}% server errors"
        f" ({rules.min_requests} requests or more), p75 {rules.slow_factor:g}× normal"
        f" and at least {format_ms(rules.slow_min_ms)}, or"
        f" {format_ms(rules.slow_no_normal_ms)} with no normal"
        f" ({rules.min_slow_requests} slow requests or more, in {_MIN_SLOW_MINUTES}"
        f" different minutes or more),"
        f" {rules.error_lines} error lines, {rules.failed_logins} failed logins."
    )


# The options of the setting "Traffic and log alerts", made from the rules.
TRAFFIC_PRESETS: tuple[AlertPresetOut, ...] = (
    AlertPresetOut(key="off", label="Off", description="No traffic or log alerts."),
    AlertPresetOut(
        key="low",
        label="Low",
        description=_preset_text("Alerts only on large problems", TRAFFIC_RULES["low"]),
    ),
    AlertPresetOut(
        key="medium",
        label="Medium",
        description=_preset_text("Balanced alerts", TRAFFIC_RULES["medium"]),
    ),
    AlertPresetOut(
        key="high",
        label="High",
        description=_preset_text("Sensitive alerts", TRAFFIC_RULES["high"]),
    ),
)


def traffic_rules(preset: AlertPreset) -> TrafficRules | None:
    """The limits of the preset. None when the traffic alerts are off."""
    return None if preset == "off" else TRAFFIC_RULES[preset]


@dataclass(frozen=True)
class AppSettings:
    """The alert settings of one app. A None number uses the preset."""

    errors: bool = True
    slow: bool = True
    log_errors: bool = True
    auth: bool = True
    error_percent: float | None = None
    min_requests: int | None = None
    slow_ms: int | None = None
    error_lines: int | None = None
    failed_logins: int | None = None

    @classmethod
    def from_row(cls, row: Container) -> AppSettings:
        return cls(
            errors=row.alert_errors is not False,
            slow=row.alert_slow is not False,
            log_errors=row.alert_log_errors is not False,
            auth=row.alert_auth is not False,
            error_percent=row.alert_error_percent,
            min_requests=row.alert_min_requests,
            slow_ms=row.alert_p95_ms,
            error_lines=row.alert_error_lines,
            failed_logins=row.alert_failed_logins,
        )


@dataclass(frozen=True)
class Normal:
    """The counts of the 24 hours before the 10 minutes, and their number of minutes."""

    minutes: int
    counts: Counts

    def per_window(self, value: int) -> float:
        """The average of a count for 10 minutes."""
        return value / self.minutes * WINDOW_MINUTES

    @property
    def error_percent(self) -> float | None:
        return self.counts.server_error_percent if self.counts.requests else None

    @property
    def p75_ms(self) -> float | None:
        if self.counts.requests < _NORMAL_MIN_REQUESTS:
            return None
        return self.counts.p75_ms


def normal(history: Counts, minutes: int) -> Normal | None:
    """The normal, or None if WT has less than 6 hours of data."""
    return Normal(minutes, history) if minutes >= NORMAL_MIN_MINUTES else None


@dataclass(frozen=True)
class Extra:
    """More data for the alert texts."""

    # The text of the error type with the most lines, and if it is new.
    top_error: str | None = None
    top_error_new: bool = False
    # The top 3 error types, most first, for the LLM. For example: "disk full" (20 lines, new).
    error_types: tuple[str, ...] = ()
    # The client IP address and the request with the most failed logins.
    top_client: str | None = None
    top_request: str | None = None


@dataclass(frozen=True)
class TrafficFinding:
    """An alert rule that is true now."""

    kind: AlertKind
    container_name: str
    severity: Severity
    limit: float
    title: str
    # The fixed text of the push (when the LLM gives no answer).
    message: str
    # The values, for the alert list and the LLM.
    detail: str
    # The top error types of an error lines alert, for the LLM.
    error_types: tuple[str, ...] = ()

    @property
    def alert_key(self) -> str:
        return alert_key(self.kind, self.container_name)


@dataclass(frozen=True)
class TrafficEval:
    triggered: TrafficFinding | None
    # True: an open alert of this kind closes.
    recovered: bool


def alert_lines(lines: Sequence[str]) -> str:
    """The body of a push with 2 or more alerts: max 4 lines, then "and {k} more"."""
    shown = list(lines[:_MAX_PUSH_LINES])
    if len(lines) > _MAX_PUSH_LINES:
        shown.append(f"and {len(lines) - _MAX_PUSH_LINES} more")
    return "\n".join(shown)


def evaluate_app(
    name: str,
    windows: Sequence[Counts],
    minutes: Sequence[Counts],
    usual: Normal | None,
    rules: TrafficRules,
    app: AppSettings,
    extra: Extra,
) -> dict[AlertKind, TrafficEval]:
    """Check the alerts of one app that are on. `windows`: the counts of the 10 minutes
    that end now, 1 minute ago and 2 minutes ago (the newest first). `minutes`: the
    counts of each minute of the newest window.
    """
    if not windows:
        return {}
    evals: dict[AlertKind, TrafficEval] = {}
    min_requests = app.min_requests or rules.min_requests
    if app.errors:
        evals[AlertKind.CONTAINER_ERRORS] = _errors(
            name, windows, usual, rules, app, min_requests
        )
    if app.slow:
        evals[AlertKind.CONTAINER_SLOW] = _slow(
            name, windows, minutes, usual, rules, app, min_requests
        )
    if app.log_errors:
        evals[AlertKind.CONTAINER_LOG_ERRORS] = _log_errors(
            name, windows, usual, rules, app, extra
        )
    if app.auth:
        evals[AlertKind.CONTAINER_AUTH] = _failed_logins(
            name, windows, usual, rules, app, extra
        )
    return evals


def _errors(
    name: str,
    windows: Sequence[Counts],
    usual: Normal | None,
    rules: TrafficRules,
    app: AppSettings,
    min_requests: int,
) -> TrafficEval:
    limit = app.error_percent or rules.error_percent
    now = windows[0]
    value = now.server_error_percent
    recovered = now.requests < min_requests or all(
        item.server_error_percent < limit * _CLOSE_FACTOR for item in windows
    )
    if not (
        now.requests >= min_requests
        and now.status_5xx >= rules.min_errors
        and value >= limit
    ):
        return TrafficEval(None, recovered)
    text = f"{value:.0f}% of {now.requests} requests failed (5xx) in 10 min."
    if usual is not None and usual.error_percent is not None:
        text += f" Normal: {usual.error_percent:.1f}%."
    if now.gateway_errors * 2 > now.status_5xx:
        text += " Most are 502, 503 or 504: the app may be down or slow."
    finding = TrafficFinding(
        kind=AlertKind.CONTAINER_ERRORS,
        container_name=name,
        severity=Severity.CRITICAL
        if value >= _CRITICAL_ERROR_PERCENT
        else Severity.NORMAL,
        limit=limit,
        title=f"{name}: requests fail",
        message=text,
        detail=f"5xx {value:.0f}% of {now.requests} requests (limit {limit:g}%)",
    )
    return TrafficEval(finding, recovered)


def _slow(
    name: str,
    windows: Sequence[Counts],
    minutes: Sequence[Counts],
    usual: Normal | None,
    rules: TrafficRules,
    app: AppSettings,
    min_requests: int,
) -> TrafficEval:
    usual_p75 = usual.p75_ms if usual is not None else None
    limit = _slow_limit(app.slow_ms, usual_p75, rules)
    now = windows[0]
    value = now.p75_ms or 0.0
    recovered = now.requests < min_requests or all(
        (item.p75_ms or 0.0) < limit * _SLOW_CLOSE_FACTOR for item in windows
    )
    slow_minutes = sum(item.slow_requests(limit) > 0 for item in minutes)
    if (
        now.requests < min_requests
        or value < limit
        # A lower minimum of requests in the settings of the app is also the limit here.
        or now.slow_requests(limit) < min(rules.min_slow_requests, min_requests)
        or slow_minutes < _MIN_SLOW_MINUTES
    ):
        return TrafficEval(None, recovered)
    text = f"1 of 4 requests took {format_ms(value)} or more in 10 min."
    if usual_p75 is not None:
        text += f" Normal: {format_ms(usual_p75)}."
    finding = TrafficFinding(
        kind=AlertKind.CONTAINER_SLOW,
        container_name=name,
        severity=Severity.NORMAL,
        limit=limit,
        title=f"{name} is slow",
        message=text,
        detail=(
            f"p75 {format_ms(value)} of {now.requests} requests "
            f"(limit {format_ms(limit)})"
        ),
    )
    return TrafficEval(finding, recovered)


def _log_errors(
    name: str,
    windows: Sequence[Counts],
    usual: Normal | None,
    rules: TrafficRules,
    app: AppSettings,
    extra: Extra,
) -> TrafficEval:
    usual_errors = usual.per_window(usual.counts.errors) if usual is not None else None
    limit = _count_limit(app.error_lines, rules.error_lines, usual_errors, rules)
    now = windows[0].errors
    recovered = all(item.errors < limit * _CLOSE_FACTOR for item in windows)
    if now < limit:
        return TrafficEval(None, recovered)
    text = f"{now} error lines in 10 min."
    if usual_errors is not None:
        text += f" Normal: {usual_errors:.0f}."
    if extra.top_error:
        new = " (new)" if extra.top_error_new else ""
        text += f' Top: "{extra.top_error}"{new}.'
    finding = TrafficFinding(
        kind=AlertKind.CONTAINER_LOG_ERRORS,
        container_name=name,
        severity=Severity.NORMAL,
        limit=limit,
        title=f"{name}: many error lines",
        message=text,
        detail=f"{now} error lines (limit {limit:.0f})",
        error_types=extra.error_types,
    )
    return TrafficEval(finding, recovered)


def _failed_logins(
    name: str,
    windows: Sequence[Counts],
    usual: Normal | None,
    rules: TrafficRules,
    app: AppSettings,
    extra: Extra,
) -> TrafficEval:
    usual_logins = (
        usual.per_window(usual.counts.failed_logins) if usual is not None else None
    )
    limit = _count_limit(app.failed_logins, rules.failed_logins, usual_logins, rules)
    now = windows[0].failed_logins
    recovered = all(item.failed_logins < limit * _CLOSE_FACTOR for item in windows)
    if now < limit:
        return TrafficEval(None, recovered)
    text = f"{now} responses with 401/403 in 10 min"
    if extra.top_client:
        text += f", most from {extra.top_client}"
        if extra.top_request:
            text += f" ({extra.top_request})"
    finding = TrafficFinding(
        kind=AlertKind.CONTAINER_AUTH,
        container_name=name,
        severity=Severity.NORMAL,
        limit=limit,
        title=f"{name}: many failed logins",
        message=f"{text}.",
        detail=f"{now} failed logins (limit {limit:.0f})",
    )
    return TrafficEval(finding, recovered)


def _slow_limit(
    app_limit: int | None, usual_p75: float | None, rules: TrafficRules
) -> float:
    """The number of the app, or the preset limit. WT cannot measure a p75 above
    MAX_PERCENTILE_MS, so a higher limit becomes MAX_PERCENTILE_MS. But an app that is
    always slow keeps the higher limit: it gives no alert, because its normal is too near
    to MAX_PERCENTILE_MS.
    """
    if app_limit is not None:
        return float(min(app_limit, MAX_PERCENTILE_MS))
    if usual_p75 is None:
        return rules.slow_no_normal_ms
    limit = max(rules.slow_factor * usual_p75, rules.slow_min_ms)
    if usual_p75 * _MIN_SLOW_FACTOR <= MAX_PERCENTILE_MS:
        return min(limit, MAX_PERCENTILE_MS)
    return limit


def _count_limit(
    app_limit: int | None,
    preset_limit: int,
    usual: float | None,
    rules: TrafficRules,
) -> float:
    """The number of the app, or the preset limit (more if the normal is high)."""
    if app_limit is not None:
        return float(app_limit)
    if usual is None:
        return float(preset_limit)
    return max(float(preset_limit), rules.normal_factor * usual)
