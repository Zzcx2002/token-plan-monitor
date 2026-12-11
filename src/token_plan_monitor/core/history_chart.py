"""Pure chart geometry over history rows: range filtering, cycle segmentation,
pixel bucketing, scales and ticks.

No IO and no platform imports -- the same testable split as ``trends.py``. The
monitor carries history rows in ``MonitorViewState``; this module turns them
into draw-ready geometry and the macOS ``chart.py`` renders it with CALayer /
CAShapeLayer only.

Honesty rules inherited from the rest of the app:

* A window cycle is a separate line segment. The line NEVER connects across a
  reset -- a reset is a break, not a slope.
* Percent-only plans never gain a fabricated absolute amount: ``quota``/``used``
  stay ``None`` wherever the API did not report them.
* Thin evidence yields an ``empty_reason`` instead of a confident-looking chart.
* ``used_percent`` is clamped for DRAWING only (the model does not clamp it);
  samples, tooltip lookups and table rows keep the reported value.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby

from .history import HistoryEntry
from .trends import RESET_JUMP_TOLERANCE_PERCENT, is_reset_boundary

#: Selectable time ranges, oldest last. 90 days is the retention cap
#: (history.HISTORY_MAX_AGE_DAYS), so a longer range would only show air.
RANGE_KEYS = ("24h", "7d", "30d", "90d")
RANGE_DELTAS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
}
#: X-axis tick steps per range, anchored at the right edge walking back.
_TICK_STEPS = {
    "24h": timedelta(hours=4),
    "7d": timedelta(days=1),
    "30d": timedelta(days=5),
    "90d": timedelta(days=15),
}

# Plot geometry constants shared with macos/chart.py (points).
PLOT_HEIGHT = 160.0
Y_AXIS_WIDTH = 34.0
X_AXIS_HEIGHT = 18.0
#: One drawing bucket per this many points of plot width.
BUCKET_PIXELS = 2.0
#: Reset captions only render when neighboring marks are at least this far
#: apart; a 90-day five-hour chart has ~432 cycles and cannot label them all.
RESET_CAPTION_MIN_GAP = 44.0
#: Above this many cycle cuts the reset hairlines themselves are omitted --
#: the segment breaks still communicate every reset.
MAX_RESET_MARKS = 24
MIN_CHART_SAMPLES = 2
SAMPLE_HIT_DISTANCE = 12.0


@dataclass(frozen=True)
class ChartSample:
    """One reported observation of one window, values exactly as reported."""

    queried_at: datetime
    used_percent: float
    quota: float | None
    used: float | None
    reset_at: datetime | None
    plan_segment: int = 0


@dataclass(frozen=True)
class ChartCycle:
    """One window cycle: bucketed draw points plus the raw samples behind them."""

    #: (x, y) in plot coordinates (origin top-left, y down), time order.
    points: tuple[tuple[float, float], ...]
    samples: tuple[ChartSample, ...]


@dataclass(frozen=True)
class ChartBucketRow:
    """One 数据列表 row: the newest observation inside a drawing bucket."""

    queried_at: datetime
    used_percent: float
    quota: float | None
    used: float | None
    cycle_index: int


@dataclass(frozen=True)
class ChartGeometry:
    kind: str
    range_key: str
    range_start: datetime
    range_end: datetime
    plot_width: float
    plot_height: float
    #: Every in-range sample, time order -- the tooltip lookup population.
    samples: tuple[ChartSample, ...]
    #: x_scale of each sample, computed once at build time: the hover path
    #: (nearest_sample) bisects this instead of re-scaling every mouse move.
    sample_xs: tuple[float, ...]
    cycles: tuple[ChartCycle, ...]
    #: (x, show_caption) per cycle cut; () when cuts exceed MAX_RESET_MARKS.
    reset_marks: tuple[tuple[float, bool], ...]
    #: (percent, y) for 0 / 50 / 100.
    y_ticks: tuple[tuple[float, float], ...]
    #: (x, time) along the range.
    x_ticks: tuple[tuple[float, datetime], ...]
    threshold_y: float
    threshold_percent: float
    #: Bucket rows, newest first (the table's order).
    rows: tuple[ChartBucketRow, ...]
    latest: ChartSample | None
    sample_count: int
    #: True when ANY in-range sample reported both quota and used; per-row
    #: values stay None-honest regardless.
    has_absolute: bool
    #: None | "no_history" (0 samples) | "thin" (1 sample).
    empty_reason: str | None
    #: True count of cycle reset cuts before MAX_RESET_MARKS visual suppression.
    reset_count: int = 0


def window_samples(
    entries: Sequence[HistoryEntry], kind: str, start: datetime, end: datetime,
    plan_type: str | None = None,
) -> tuple[ChartSample, ...]:
    """In-range observations of one window kind, ascending by time.

    Rows missing the kind are skipped, never fatal (mirrors trends.py).
    """
    ordered = sorted(
        (
            entry
            for entry in entries
            if start <= entry.queried_at <= end
            and (plan_type is None or entry.plan_type == plan_type)
        ),
        key=lambda entry: entry.queried_at,
    )
    return tuple(
        ChartSample(
            queried_at=entry.queried_at,
            used_percent=window.used_percent,
            quota=window.quota,
            used=window.used,
            reset_at=window.reset_at,
            plan_segment=segment,
        )
        for segment, (_, rows) in enumerate(groupby(ordered, key=lambda entry: entry.plan_type))
        for entry in rows
        for window in entry.windows
        if window.kind == kind
    )


def _plan_changed(previous: ChartSample, sample: ChartSample) -> bool:
    return previous.plan_segment != sample.plan_segment or (
        previous.quota is not None and sample.quota is not None and previous.quota != sample.quota
    )


def split_cycles(
    samples: Sequence[ChartSample],
) -> tuple[tuple[ChartSample, ...], ...]:
    """Forward walk cutting cycles on the same two signals trends.py uses.

    A cut happens when both neighboring reset_at values are known and differ,
    OR usage drops more than the shared tolerance (a reset when reset_at is
    missing or drifting). Splitting BEFORE bucketing is what guarantees a
    reset survives as a path break even inside a single pixel bucket.
    """
    cycles: list[list[ChartSample]] = []
    for sample in samples:
        if cycles:
            previous = cycles[-1][-1]
            reset_changed = is_reset_boundary(previous.reset_at, sample.reset_at)
            usage_dropped = (
                sample.used_percent
                < previous.used_percent - RESET_JUMP_TOLERANCE_PERCENT
            )
            if _plan_changed(previous, sample) or reset_changed or usage_dropped:
                cycles.append([])
        if not cycles:
            cycles.append([])
        cycles[-1].append(sample)
    return tuple(tuple(cycle) for cycle in cycles)


def _bucket_groups(
    samples: Sequence[ChartSample], origin: datetime, bucket_seconds: float
) -> list[list[ChartSample]]:
    """Group samples into time buckets anchored at ``origin`` so buckets align
    across charts. Empty buckets are dropped; groups stay in time order."""
    groups: dict[int, list[ChartSample]] = {}
    for sample in samples:
        index = int((sample.queried_at - origin).total_seconds() // bucket_seconds)
        groups.setdefault(index, []).append(sample)
    return [groups[index] for index in sorted(groups)]


def _cycle_points(groups: Sequence[Sequence[ChartSample]]) -> tuple[tuple[datetime, float], ...]:
    """Min/max draw points from already-bucketed groups (time order).

    Each bucket keeps its min-value AND max-value sample (first occurrence of
    each, one point when they coincide) so spikes and dips survive
    aggregation instead of being averaged away.
    """
    points: list[tuple[datetime, float]] = []
    for group in groups:
        low = min(group, key=lambda sample: sample.used_percent)
        high = max(group, key=lambda sample: sample.used_percent)
        kept = [low] if low is high else sorted(
            [low, high], key=lambda sample: sample.queried_at
        )
        points.extend((sample.queried_at, sample.used_percent) for sample in kept)
    return tuple(points)


def bucket_cycle(
    samples: Sequence[ChartSample], origin: datetime, bucket_seconds: float
) -> tuple[tuple[datetime, float], ...]:
    """Downsample one cycle to ~one point per BUCKET_PIXELS of plot width."""
    return _cycle_points(_bucket_groups(samples, origin, bucket_seconds))


def time_ticks(
    start: datetime, end: datetime, range_key: str
) -> tuple[datetime, ...]:
    """Tick times anchored at ``end`` walking back by the range's step."""
    step = _TICK_STEPS[range_key]
    ticks: list[datetime] = []
    moment = end
    while moment >= start:
        ticks.append(moment)
        moment -= step
    return tuple(reversed(ticks))


def x_scale(t: datetime, start: datetime, end: datetime, width: float) -> float:
    span = (end - start).total_seconds()
    if span <= 0:
        return 0.0
    return (t - start).total_seconds() / span * width


def y_scale(percent: float, height: float) -> float:
    """Flipped y (origin top-left); clamps to [0, 100] for DRAWING only."""
    clamped = max(0.0, min(100.0, percent))
    return height - clamped / 100.0 * height


def build_chart(
    entries: Sequence[HistoryEntry],
    kind: str,
    *,
    now: datetime,
    range_key: str,
    plot_width: float,
    plot_height: float = PLOT_HEIGHT,
    alert_threshold_percent: int = 10,
    plan_type: str | None = None,
) -> ChartGeometry:
    """Full draw-ready geometry for one window over one range.

    The x domain is fixed to [now - delta, now] (not data-driven) so every
    chart aligns and range switches are predictable. ``now`` is a parameter:
    the UI passes the last attempt / query time so the right edge is
    deterministic between refreshes and honest when stale.
    """
    delta = RANGE_DELTAS[range_key]
    start = now - delta
    end = now
    samples = window_samples(entries, kind, start, end, plan_type)
    sample_count = len(samples)
    if sample_count == 0:
        empty_reason: str | None = "no_history"
    elif sample_count < MIN_CHART_SAMPLES:
        empty_reason = "thin"
    else:
        empty_reason = None

    span_seconds = (end - start).total_seconds()
    bucket_count = max(1.0, plot_width / BUCKET_PIXELS)
    bucket_seconds = span_seconds / bucket_count

    cycles: list[ChartCycle] = []
    rows: list[ChartBucketRow] = []
    for cycle_index, cycle_samples in enumerate(split_cycles(samples)):
        # One bucketing pass serves both the draw points and the table rows.
        groups = _bucket_groups(cycle_samples, start, bucket_seconds)
        points = tuple(
            (x_scale(t, start, end, plot_width), y_scale(100 - percent, plot_height))
            for t, percent in _cycle_points(groups)
        )
        cycles.append(ChartCycle(points=points, samples=tuple(cycle_samples)))
        for group in groups:
            newest = group[-1]
            rows.append(
                ChartBucketRow(
                    queried_at=newest.queried_at,
                    used_percent=newest.used_percent,
                    quota=newest.quota,
                    used=newest.used,
                    cycle_index=cycle_index,
                )
            )
    rows.reverse()  # newest first for the table

    reset_marks, reset_count = _reset_marks(cycles, start, end, plot_width)
    return ChartGeometry(
        kind=kind,
        range_key=range_key,
        range_start=start,
        range_end=end,
        plot_width=plot_width,
        plot_height=plot_height,
        samples=samples,
        sample_xs=tuple(
            x_scale(sample.queried_at, start, end, plot_width) for sample in samples
        ),
        cycles=tuple(cycles),
        reset_marks=reset_marks,
        y_ticks=(
            (0.0, y_scale(0.0, plot_height)),
            (50.0, y_scale(50.0, plot_height)),
            (100.0, y_scale(100.0, plot_height)),
        ),
        x_ticks=tuple(
            (x_scale(t, start, end, plot_width), t)
            for t in time_ticks(start, end, range_key)
        ),
        threshold_y=y_scale(alert_threshold_percent, plot_height),
        threshold_percent=float(alert_threshold_percent),
        rows=tuple(rows),
        latest=samples[-1] if samples else None,
        sample_count=sample_count,
        has_absolute=any(
            sample.quota is not None and sample.used is not None
            for sample in samples
        ),
        empty_reason=empty_reason,
        reset_count=reset_count,
    )


def _reset_marks(
    cycles: Sequence[ChartCycle],
    start: datetime,
    end: datetime,
    plot_width: float,
) -> tuple[tuple[tuple[float, bool], ...], int]:
    """One hairline per cycle cut, density-gated, plus true reset cut count.

    The first cycle may begin mid-cycle (its earlier part is left of the
    range); that clipped edge is NOT a reset and gets no mark at x=0.
    """
    xs = [
        x_scale(cycle.samples[0].queried_at, start, end, plot_width)
        for before, cycle in zip(cycles, cycles[1:])
        if not _plan_changed(before.samples[-1], cycle.samples[0])
    ]
    reset_count = len(xs)
    if reset_count > MAX_RESET_MARKS:
        return (), reset_count
    marks: list[tuple[float, bool]] = []
    for index, x in enumerate(xs):
        previous = xs[index - 1] if index > 0 else 0.0
        following = xs[index + 1] if index + 1 < len(xs) else plot_width
        show_caption = (
            x - previous >= RESET_CAPTION_MIN_GAP
            and following - x >= RESET_CAPTION_MIN_GAP
        )
        marks.append((x, show_caption))
    return tuple(marks), reset_count


def nearest_sample(geometry: ChartGeometry, x: float, *, hit_distance: float = SAMPLE_HIT_DISTANCE) -> ChartSample | None:
    """The sample whose x is closest to ``x`` (the crosshair snaps to it).

    None when x is outside the plot or there are no samples -- the caller
    hides the crosshair instead of guessing.
    """
    if not geometry.samples or x < 0 or x > geometry.plot_width:
        return None
    xs = geometry.sample_xs
    index = bisect_left(xs, x)
    low = max(0, index - 1)
    high = min(index, len(xs) - 1)
    closest = low if abs(x - xs[low]) <= abs(x - xs[high]) else high
    return geometry.samples[closest] if abs(x - xs[closest]) <= hit_distance else None


@dataclass(frozen=True)
class HistoryKpiSummary:
    """Shared 3-card KPI summary for History views on Windows and macOS."""

    remaining_percent: float
    peak_used_percent: float
    peak_is_warning: bool
    reset_count: int


def history_kpi_summary(geometry: ChartGeometry) -> HistoryKpiSummary | None:
    """Compute remaining %, peak used %, and reset count from ``ChartGeometry``."""
    if not geometry.samples:
        return None
    latest_used = geometry.latest.used_percent if geometry.latest else geometry.samples[-1].used_percent
    rem = max(0.0, 100.0 - latest_used)
    peak_used = max(sample.used_percent for sample in geometry.samples)
    peak_warn = peak_used >= 100.0 - geometry.threshold_percent
    return HistoryKpiSummary(
        remaining_percent=rem,
        peak_used_percent=peak_used,
        peak_is_warning=peak_warn,
        reset_count=geometry.reset_count,
    )
