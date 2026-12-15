"""Pure chart geometry builder for pay-as-you-go cost trends, token stacks, and cache rates.

No IO and no platform imports. Both macOS CAShapeLayer and Windows Tk Canvas
consume this exact geometry along with accessible table rows.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from ..core.history_chart import PLOT_HEIGHT, RANGE_DELTAS, RANGE_KEYS
from .models import DailyCostBucket, MeteredLedgerEvent, TokenUsageBreakdown
from .presentation import format_money, format_tokens
from .reconciler import CN_BILLING_TZ
from .token_stats import normalize_breakdown

METERED_METRIC_KEYS = ("cost", "tokens", "cache_rate")
METERED_METRIC_LABELS = {
    "cost": "花费趋势",
    "tokens": "Token 构成",
    "cache_rate": "缓存命中率",
}
ZERO = Decimal("0")


@dataclass(frozen=True)
class CostBarGeometry:
    x: float
    y: float
    width: float
    height: float
    label: str
    value: Decimal
    currency: str
    style: str  # "official" | "reconciled" | "estimated"
    tooltip_lines: tuple[str, ...]


@dataclass(frozen=True)
class TokenStackBarGeometry:
    x: float
    width: float
    label: str
    # Segments from bottom up: (layer_key, y, height)
    segments: tuple[tuple[str, float, float], ...]
    total_tokens: int
    tooltip_lines: tuple[str, ...]


@dataclass(frozen=True)
class RatePointGeometry:
    x: float
    y: float
    label: str
    ratio: float
    tooltip_lines: tuple[str, ...]


@dataclass(frozen=True)
class MeteredChartTableRow:
    bucket_label: str
    source_label: str
    cost_text: str
    tokens_text: str
    cache_text: str


@dataclass(frozen=True)
class MeteredChartGeometry:
    metric_key: str
    range_key: str
    plot_width: float
    plot_height: float
    currency: str
    cost_bars: tuple[CostBarGeometry, ...] = ()
    token_bars: tuple[TokenStackBarGeometry, ...] = ()
    rate_points: tuple[RatePointGeometry, ...] = ()
    budget_y: float | None = None
    budget_label: str = ""
    y_ticks: tuple[tuple[str, float], ...] = ()
    x_ticks: tuple[tuple[float, str], ...] = ()
    rows: tuple[MeteredChartTableRow, ...] = ()
    empty_reason: str | None = None


def build_metered_chart(
    buckets: Sequence[DailyCostBucket],
    events: Sequence[MeteredLedgerEvent],
    range_key: str,
    metric_key: str,
    plot_width: float,
    *,
    account_id: str | None = None,
    daily_budget: Decimal | None = None,
    currency: str = "CNY",
    now: datetime | None = None,
) -> MeteredChartGeometry:
    """Build pure plot geometry and table rows for the selected range & metric."""
    if range_key not in RANGE_KEYS:
        range_key = "7d"
    if metric_key not in METERED_METRIC_KEYS:
        metric_key = "cost"

    current_now = (now or datetime.now(UTC)).astimezone()
    width = max(120.0, float(plot_width))
    height = PLOT_HEIGHT

    filter_currency = currency if metric_key == "cost" else None
    filtered_events = [
        e for e in events
        if (account_id is None or e.account_id == account_id)
        and e.timestamp.astimezone() >= current_now - RANGE_DELTAS[range_key]
    ]
    filtered_buckets = [
        b for b in buckets
        if (account_id is None or b.account_id == account_id)
        and (filter_currency is None or b.currency == filter_currency)
    ]

    if range_key == "24h":
        slots = _build_hourly_slots(
            filtered_events,
            current_now,
            currency=filter_currency,
            cost_currency=currency,
        )
    else:
        days = {"7d": 7, "30d": 30, "90d": 90}[range_key]
        slots = _build_daily_slots(
            filtered_buckets,
            current_now,
            days=days,
            currency=filter_currency,
            cost_currency=currency,
        )

    has_any_data = any(
        s["cost"] > ZERO or s["usage"].total_tokens > 0
        for s in slots
    )
    if not has_any_data:
        return MeteredChartGeometry(
            metric_key=metric_key,
            range_key=range_key,
            plot_width=width,
            plot_height=height,
            currency=currency,
            empty_reason="当前时间范围暂无按量计量记录",
        )

    n = max(1, len(slots))
    step = width / n
    bar_w = max(3.0, min(28.0, step * 0.66))
    x_ticks = _compute_x_ticks(slots, step)

    table_rows = tuple(
        MeteredChartTableRow(
            bucket_label=s["label"],
            source_label={"official": "官方", "reconciled": "官方+估算", "estimated": "估算"}.get(s["status"], "估算"),
            cost_text=format_money(s["cost"], currency),
            tokens_text=format_tokens(s["usage"].total_tokens),
            cache_text=(
                f"{s['usage'].cache_hit_ratio * 100:.0f}%"
                if s["usage"].cache_hit_ratio is not None
                else "—"
            ),
        )
        for s in reversed(slots)
        if s["cost"] > ZERO or s["usage"].total_tokens > 0
    )

    if metric_key == "cost":
        max_cost = max((s["cost"] for s in slots), default=ZERO)
        if daily_budget is not None and daily_budget > ZERO and range_key != "24h":
            max_cost = max(max_cost, daily_budget)
        top_val = _nice_decimal_ceiling(max_cost)
        y_ticks = _decimal_y_ticks(top_val, height, currency)
        budget_y = None
        budget_label = ""
        if daily_budget is not None and daily_budget > ZERO and range_key != "24h" and top_val > ZERO:
            budget_y = height * (1.0 - float(daily_budget / top_val))
            budget_label = f"日预算 {format_money(daily_budget, currency)}"

        cost_bars: list[CostBarGeometry] = []
        for i, s in enumerate(slots):
            cx = i * step + step * 0.5
            x = cx - bar_w * 0.5
            ratio = float(s["cost"] / top_val) if top_val > ZERO else 0.0
            bar_h = max(2.0, ratio * height) if s["cost"] > ZERO else 0.0
            y = height - bar_h
            src_txt = {"official": "官方账单", "reconciled": "官方对账", "estimated": "实时估算"}.get(s["status"], "估算")
            tips = [f"{s['label']} · {src_txt}", f"花费 {format_money(s['cost'], currency)}"]
            if s["usage"].total_tokens > 0:
                tips.append(f"Token {format_tokens(s['usage'].total_tokens)}")
            cost_bars.append(
                CostBarGeometry(
                    x=x,
                    y=y,
                    width=bar_w,
                    height=bar_h,
                    label=s["label"],
                    value=s["cost"],
                    currency=currency,
                    style=s["status"],
                    tooltip_lines=tuple(tips),
                )
            )
        return MeteredChartGeometry(
            metric_key=metric_key,
            range_key=range_key,
            plot_width=width,
            plot_height=height,
            currency=currency,
            cost_bars=tuple(cost_bars),
            budget_y=budget_y,
            budget_label=budget_label,
            y_ticks=y_ticks,
            x_ticks=x_ticks,
            rows=table_rows,
        )

    if metric_key == "tokens":
        max_tok = max((normalize_breakdown(s["usage"]).total_tokens for s in slots), default=0)
        top_tok = _nice_int_ceiling(max_tok)
        y_ticks = (
            ("0", height),
            (format_tokens(top_tok // 2), height * 0.5),
            (format_tokens(top_tok), 0.0),
        )
        token_bars: list[TokenStackBarGeometry] = []
        for i, s in enumerate(slots):
            u: TokenUsageBreakdown = s["usage"]
            dim = normalize_breakdown(u)
            cx = i * step + step * 0.5
            x = cx - bar_w * 0.5
            total = dim.total_tokens
            reasoning = dim.reasoning_tokens
            pure_output = dim.pure_output_tokens
            layers = (
                ("input", dim.input_tokens + dim.cache_write_tokens),
                ("cache_read", dim.cache_read_tokens),
                ("output", pure_output),
                ("reasoning", reasoning),
            )
            segs: list[tuple[str, float, float]] = []
            cursor_y = height
            for layer_key, count in layers:
                if count <= 0 or top_tok <= 0:
                    continue
                seg_h = max(1.0, (count / top_tok) * height)
                cursor_y = max(0.0, cursor_y - seg_h)
                segs.append((layer_key, cursor_y, seg_h))
            token_tips = (
                f"{s['label']} · {format_tokens(total)}",
                f"输入 {format_tokens(dim.input_tokens)} · 缓存 {format_tokens(dim.cache_read_tokens)}",
                f"输出 {format_tokens(pure_output)} · 推理 {format_tokens(reasoning)}",
            )
            token_bars.append(
                TokenStackBarGeometry(
                    x=x,
                    width=bar_w,
                    label=s["label"],
                    segments=tuple(segs),
                    total_tokens=total,
                    tooltip_lines=token_tips,
                )
            )
        return MeteredChartGeometry(
            metric_key=metric_key,
            range_key=range_key,
            plot_width=width,
            plot_height=height,
            currency=currency,
            token_bars=tuple(token_bars),
            y_ticks=y_ticks,
            x_ticks=x_ticks,
            rows=table_rows,
        )

    # cache_rate
    y_ticks = (("0%", height), ("50%", height * 0.5), ("100%", 0.0))
    rate_points: list[RatePointGeometry] = []
    for i, s in enumerate(slots):
        ratio = s["usage"].cache_hit_ratio
        if ratio is None:
            continue
        cx = i * step + step * 0.5
        y = height * (1.0 - max(0.0, min(1.0, ratio)))
        rate_points.append(
            RatePointGeometry(
                x=cx,
                y=y,
                label=s["label"],
                ratio=ratio,
                tooltip_lines=(
                    f"{s['label']}",
                    f"缓存命中率 {ratio * 100:.1f}%",
                    f"命中 {format_tokens(s['usage'].cache_read_tokens)}",
                ),
            )
        )
    return MeteredChartGeometry(
        metric_key=metric_key,
        range_key=range_key,
        plot_width=width,
        plot_height=height,
        currency=currency,
        rate_points=tuple(rate_points),
        y_ticks=y_ticks,
        x_ticks=x_ticks,
        rows=table_rows,
        empty_reason="当前时间范围无缓存命中统计" if not rate_points else None,
    )


def _build_hourly_slots(
    events: Sequence[MeteredLedgerEvent],
    local_now: datetime,
    *,
    currency: str | None,
    cost_currency: str | None = None,
) -> list[dict]:
    hour_end = local_now.replace(minute=0, second=0, microsecond=0)
    buckets_cost: dict[str, Decimal] = defaultdict(lambda: ZERO)
    buckets_usage: dict[str, TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    scoped_cost_currency = cost_currency or currency
    for ev in events:
        if currency is not None and ev.currency != currency:
            continue
        key = ev.timestamp.astimezone().strftime("%Y-%m-%d %H")
        if ev.estimated_cost is not None and (scoped_cost_currency is None or ev.currency == scoped_cost_currency):
            buckets_cost[key] += ev.estimated_cost
        buckets_usage[key] = buckets_usage[key] + ev.usage

    slots: list[dict] = []
    for offset in range(23, -1, -1):
        dt = hour_end - timedelta(hours=offset)
        key = dt.strftime("%Y-%m-%d %H")
        slots.append(
            {
                "label": dt.strftime("%H:00"),
                "cost": buckets_cost[key],
                "usage": buckets_usage[key],
                "status": "estimated",
            }
        )
    return slots


def _build_daily_slots(
    buckets: Sequence[DailyCostBucket],
    local_now: datetime,
    *,
    days: int,
    currency: str | None,
    cost_currency: str | None = None,
) -> list[dict]:
    today = local_now.date()
    cn_today = local_now.astimezone(CN_BILLING_TZ).date()
    latest_bucket_date: date | None = None
    cost_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    usage_map: dict[str, TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    status_map: dict[str, set[str]] = defaultdict(set)
    scoped_cost_currency = cost_currency or currency

    for b in buckets:
        if currency is not None and b.currency != currency:
            continue
        try:
            b_date = date.fromisoformat(b.date)
        except ValueError:
            b_date = None
        if b_date is not None and (latest_bucket_date is None or b_date > latest_bucket_date):
            latest_bucket_date = b_date
        if scoped_cost_currency is None or b.currency == scoped_cost_currency:
            cost_map[b.date] += b.primary_cost
        usage_map[b.date] = usage_map[b.date] + b.usage
        status_map[b.date].add(b.status)

    end_date = today
    if latest_bucket_date is not None:
        end_date = min(max(today, latest_bucket_date), max(today, cn_today))

    slots: list[dict] = []
    for offset in range(days - 1, -1, -1):
        d = end_date - timedelta(days=offset)
        d_str = d.isoformat()
        statuses = status_map[d_str]
        if "official" in statuses and "estimated" in statuses or "reconciled" in statuses:
            st = "reconciled"
        elif "official" in statuses:
            st = "official"
        else:
            st = "estimated"
        slots.append(
            {
                "label": d.strftime("%m-%d"),
                "cost": cost_map[d_str],
                "usage": usage_map[d_str],
                "status": st,
            }
        )
    return slots


def _compute_x_ticks(slots: list[dict], step: float) -> tuple[tuple[float, str], ...]:
    n = len(slots)
    if n <= 1:
        return ((step * 0.5, slots[0]["label"]),) if slots else ()
    desired = 5
    stride = max(1, (n - 1) // desired)
    ticks: list[tuple[float, str]] = []
    for idx in range(0, n, stride):
        ticks.append((idx * step + step * 0.5, slots[idx]["label"]))
    if (n - 1) % stride != 0 and (n - 1 - ticks[-1][0] / step) >= max(2, stride // 2):
        ticks.append(((n - 1) * step + step * 0.5, slots[-1]["label"]))
    return tuple(ticks)


def _nice_decimal_ceiling(val: Decimal) -> Decimal:
    if val <= ZERO:
        return Decimal("1")
    for step in (
        Decimal("0.1"),
        Decimal("0.5"),
        Decimal("1"),
        Decimal("2"),
        Decimal("5"),
        Decimal("10"),
        Decimal("20"),
        Decimal("50"),
        Decimal("100"),
        Decimal("200"),
        Decimal("500"),
        Decimal("1000"),
        Decimal("2000"),
        Decimal("5000"),
    ):
        if val <= step:
            return step
    return (val * Decimal("1.2")).quantize(Decimal("1"))


def _nice_int_ceiling(val: int) -> int:
    if val <= 0:
        return 1000
    mag = 10 ** max(2, len(str(val)) - 1)
    for mult in (1, 2, 5, 10):
        cand = mag * mult
        if val <= cand:
            return cand
    return val


def _decimal_y_ticks(top: Decimal, height: float, currency: str) -> tuple[tuple[str, float], ...]:
    mid = (top / Decimal("2")).quantize(Decimal("0.01"))
    return (
        (format_money(ZERO, currency), height),
        (format_money(mid, currency), height * 0.5),
        (format_money(top, currency), 0.0),
    )
