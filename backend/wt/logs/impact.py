"""The update check (pure): 60 minutes after a new version, WT compares the hour before
and the hour after the update. WT sends no push: the alerts already cover large changes.
"""

from dataclasses import dataclass

from wt.logs.counts import Counts, format_ms, percentile

# The requests that each hour needs for the server error and p95 checks.
MIN_REQUESTS = 20


@dataclass(frozen=True)
class Impact:
    # For example "Errors 0.2% → 4.1%".
    label: str
    worse: bool


def _percent(counts: Counts) -> float:
    return counts.status_5xx / counts.requests * 100


def impact(before: Counts | None, after: Counts | None) -> Impact | None:
    """The result of an update. None if WT has no counts of one of the 2 hours.

    - Server errors are worse at 2 times the % and 1 point more.
    - p95 is worse at 1.5 times.
    - Error lines are worse at 3 times and 10 more.

    The label has only the worse values, or all values when nothing is worse.
    """
    if before is None or after is None:
        return None
    parts: list[tuple[str, bool]] = []
    if before.requests >= MIN_REQUESTS and after.requests >= MIN_REQUESTS:
        old, new = _percent(before), _percent(after)
        parts.append(
            (f"Errors {old:.1f}% → {new:.1f}%", new >= 2 * old and new - old >= 1)
        )
        old_p95 = percentile(before.durations, 0.95)
        new_p95 = percentile(after.durations, 0.95)
        if old_p95 is not None and new_p95 is not None:
            parts.append(
                (
                    f"p95 {format_ms(old_p95)} → {format_ms(new_p95)}",
                    new_p95 >= 1.5 * old_p95,
                )
            )
    parts.append(
        (
            f"Error lines {before.errors} → {after.errors}",
            after.errors >= 3 * before.errors and after.errors - before.errors >= 10,
        )
    )
    worse = [label for label, is_worse in parts if is_worse]
    if worse:
        return Impact(", ".join(worse), worse=True)
    return Impact(", ".join(label for label, _ in parts), worse=False)
