"""Pure trend rules over history rows: cycle slicing, rate, exhaustion guess.

No IO and no platform imports -- the monitor feeds rows in and carries the
result in MonitorViewState, the same testable split as history.py. Honesty
rules: rates come only from numbers the API reported, percent-only plans
never gain a fabricated absolute amount, and thin evidence yields None
fields instead of a confident guess.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import cast

from .history import HistoryEntry
from .models import UsageSnapshot, WindowTrend

#: Below either bound the slope is noise, so no rate is reported.
MIN_SAMPLES = 2
MIN_SPAN_SECONDS = 10 * 60
#: Rates at or below this count as "no consumption lately", not a prediction.
MIN_RATE_PERCENT_PER_HOUR = 0.01
#: Walking back in time, usage should never rise; a rise bigger than this
#: tolerance means a window reset happened between the two rows. Shared with
#: history_chart.py so the chart's cycle cuts and the trend's current-cycle
#: slice can never disagree about what counts as a reset.
RESET_JUMP_TOLERANCE_PERCENT = 1.0
RESET_TIME_TOLERANCE_SECONDS = 60.0


def is_reset_boundary(
    prev_reset: datetime | None,
    curr_reset: datetime | None,
    tolerance_seconds: float = RESET_TIME_TOLERANCE_SECONDS,
) -> bool:
    """Return True when two known reset timestamps differ beyond clock-jitter tolerance."""
    if prev_reset is None or curr_reset is None:
        return False
    return abs((curr_reset - prev_reset).total_seconds()) > tolerance_seconds


def _slope_per_hour(points: list[tuple[float, float]]) -> float | None:
    """Least-squares slope of (seconds, value) samples, scaled to per-hour."""
    count = len(points)
    mean_x = sum(x for x, _ in points) / count
    mean_y = sum(y for _, y in points) / count
    denominator = sum((x - mean_x) ** 2 for x, _ in points)
    if denominator == 0:
        return None
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in points)
    return numerator / denominator * 3600.0


def _cycle_samples(
    entries: Sequence[HistoryEntry], kind: str, reset_at: datetime | None,
    *,
    latest_used_percent: float | None = None,
    latest_quota: float | None = None,
    plan_type: str | None = None,
    max_queried_at: datetime | None = None,
) -> list[tuple[datetime, float, float | None, float | None]]:
    """Newest-first walk keeping only rows from the current window cycle.

    Three independent signals cut the cycle, so a missing or drifting reset_at
    still cannot pull last cycle's consumption into this one: a differing
    known reset_at, a quota change, or usage rising as we walk back in time.
    """
    samples: list[tuple[datetime, float, float | None, float | None]] = []
    for entry in reversed(entries):
        if max_queried_at is not None and entry.queried_at > max_queried_at:
            continue
        if plan_type is not None and entry.plan_type != plan_type:
            continue
        window = next((item for item in entry.windows if item.kind == kind), None)
        if window is None:
            continue
        if is_reset_boundary(window.reset_at, reset_at):
            break
        if (
            latest_quota is not None
            and window.quota is not None
            and window.quota != latest_quota
        ):
            break
        if (latest_used_percent is not None
                and window.used_percent > latest_used_percent + RESET_JUMP_TOLERANCE_PERCENT):
            break
        samples.append((entry.queried_at, window.used_percent, window.quota, window.used))
        latest_used_percent = window.used_percent
        if window.quota is not None:
            latest_quota = window.quota
    samples.reverse()
    return samples


def compute_trend(
    entries: Sequence[HistoryEntry],
    kind: str,
    observed_at: datetime,
    reset_at: datetime | None,
    *,
    observed_used_percent: float | None = None,
    observed_quota: float | None = None,
    observed_used: float | None = None,
    plan_type: str | None = None,
    max_queried_at: datetime | None = None,
) -> WindowTrend:
    samples = _cycle_samples(
        entries,
        kind,
        reset_at,
        latest_used_percent=observed_used_percent,
        latest_quota=observed_quota,
        plan_type=plan_type,
        max_queried_at=max_queried_at,
    )
    if not samples:
        return WindowTrend(kind=kind, sample_count=0, span_seconds=0.0)

    if observed_used_percent is not None and observed_at > samples[-1][0]:
        samples.append((observed_at, observed_used_percent, observed_quota, observed_used))

    origin = samples[0][0]
    tail_end = samples[-1][0]
    percent_points = [
        ((queried_at - origin).total_seconds(), used_percent)
        for queried_at, used_percent, _, _ in samples
    ]

    if len(samples) < MIN_SAMPLES:
        return WindowTrend(kind=kind, sample_count=len(samples), span_seconds=0.0)
    span = (tail_end - origin).total_seconds()
    if span < MIN_SPAN_SECONDS:
        return WindowTrend(kind=kind, sample_count=len(samples), span_seconds=span)

    rate = _slope_per_hour(percent_points)
    if rate is None:
        return WindowTrend(kind=kind, sample_count=len(samples), span_seconds=span)

    exhausted_at: datetime | None = None
    resets_before: bool | None = None
    if rate > MIN_RATE_PERCENT_PER_HOUR:
        used = samples[-1][1] if observed_used_percent is None else observed_used_percent
        remaining = max(0.0, 100.0 - used)
        if remaining > 0.0:
            try:
                exhausted_at = observed_at + timedelta(hours=remaining / rate)
            except OverflowError:
                exhausted_at = None
            if exhausted_at is not None and reset_at is not None:
                resets_before = reset_at <= exhausted_at

    absolute_rate: float | None = None
    if all(quota is not None and used is not None for _, _, quota, used in samples):
        absolute_points = [
            # ``all()`` above guarantees ``used`` is set here; mypy can't carry
            # that narrowing through the comprehension.
            ((queried_at - origin).total_seconds(), cast(float, used))
            for queried_at, _, _, used in samples
        ]
        absolute_rate = _slope_per_hour(absolute_points)

    return WindowTrend(
        kind=kind,
        sample_count=len(samples),
        span_seconds=span,
        percent_per_hour=rate,
        exhausted_at=exhausted_at,
        resets_before_exhaustion=resets_before,
        absolute_per_hour=absolute_rate,
    )


def trends_for_snapshot(
    entries: Sequence[HistoryEntry], snapshot: UsageSnapshot,
) -> tuple[WindowTrend, ...]:
    """Fit from history as of the snapshot and forecast from its observation.

    History deduplication can omit the observation itself. Conversely, a cached
    snapshot can predate some history rows if a later cache write failed.
    """
    return tuple(
        compute_trend(
            entries,
            window.kind,
            snapshot.queried_at,
            window.reset_at,
            observed_used_percent=window.used_percent,
            observed_quota=window.quota,
            observed_used=window.used,
            plan_type=snapshot.plan_type,
            max_queried_at=snapshot.queried_at,
        )
        for window in snapshot.windows
    )
