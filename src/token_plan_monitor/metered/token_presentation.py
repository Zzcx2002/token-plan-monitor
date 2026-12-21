"""Cross-platform presentation models, burst delta tracker, and sparkline geometry."""
from __future__ import annotations

import csv
import io
import zlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from ..core.export import sanitize_csv_cell
from ..core.model_display import format_model_display_name
from .presentation import format_tokens
from .token_stats import (
    TOKEN_RANGE_LABELS,
    TOKEN_SOURCE_LABELS,
    ModelTokenStats,
    TokenDimensionCounts,
    TokenIslandSummary,
    TokenStatsSnapshot,
    short_model_label,
)

# Color role tuples: (windows_core_appearance_key, macos_theme_key)
DIMENSION_COLOR_ROLES: dict[str, tuple[str, str]] = {
    "input": ("metered_official", "cost_official"),
    "cache_read": ("metered_cache", "token_cache"),
    "cache_write": ("metered_points", "points"),
    "pure_output": ("metered_estimate", "cost_estimate"),
    "reasoning": ("metered_reasoning", "token_reasoning"),
}

MODEL_PALETTE_ROLES: tuple[tuple[str, str], ...] = (
    ("metered_official", "cost_official"),
    ("metered_cache", "token_cache"),
    ("metered_reasoning", "token_reasoning"),
    ("metered_estimate", "cost_estimate"),
    ("metered_points", "points"),
)


def model_color_roles(model_key: str) -> tuple[str, str]:
    """Deterministically map a model key to a WCAG-verified semantic color pair."""
    idx = zlib.crc32(model_key.encode("utf-8")) % len(MODEL_PALETTE_ROLES)
    return MODEL_PALETTE_ROLES[idx]


def format_exact_tokens(count: int) -> str:
    return f"{max(0, int(count)):,}"


def format_delta_tokens(delta: int) -> str:
    return f"+{format_tokens(delta)}" if delta > 0 else ""


def format_pct(ratio: float) -> str:
    pct = max(0.0, min(100.0, ratio * 100.0))
    return f"{pct:.1f}%" if pct < 99.95 else "100%"


class TokenDeltaTracker:
    """Accumulates short-lived ``+Δ`` burst increments per counter key."""

    def __init__(self, hold_seconds: float = 2.4) -> None:
        self.hold_seconds = hold_seconds
        self._baselines: dict[str, int] = {}
        self._bursts: dict[str, tuple[int, float]] = {}
        self._scope: tuple[str, str, str | None] | None = None

    def reset(self) -> None:
        """Clear baselines and active bursts (call on filter/range switches)."""
        self._baselines.clear()
        self._bursts.clear()

    def sync_scope(self, scope: tuple[str, str, str | None]) -> None:
        """Reset tracked baselines when the active filter/range scope changes."""
        if self._scope is not None and self._scope != scope:
            self.reset()
        self._scope = scope

    def has_active_bursts(self, now_mono: float) -> bool:
        """Return True if any burst pill has not yet expired."""
        return any(amt > 0 and now_mono < exp for amt, exp in self._bursts.values())

    def observe(self, key: str, total: int, now_mono: float) -> int:
        prev = self._baselines.get(key)
        self._baselines[key] = total
        if prev is None:
            return 0
        if total > prev:
            delta = total - prev
            old_amt, exp = self._bursts.get(key, (0, 0.0))
            accum = (old_amt + delta) if now_mono < exp else delta
            self._bursts[key] = (accum, now_mono + self.hold_seconds)
            return accum
        if total < prev:
            self._bursts.pop(key, None)
            return 0
        amt, exp = self._bursts.get(key, (0, 0.0))
        if amt > 0 and now_mono < exp:
            return amt
        self._bursts.pop(key, None)
        return 0


@dataclass(frozen=True)
class TokenSegmentSpec:
    key: str
    label: str
    count: int
    ratio: float
    win_color_key: str
    mac_color_key: str


@dataclass(frozen=True)
class ModelShareSegmentSpec:
    model_key: str
    model: str
    short_label: str
    total_tokens: int
    ratio: float
    win_color_key: str
    mac_color_key: str
    is_focused: bool
    display_name: str = ""

    def __post_init__(self) -> None:
        if not self.display_name:
            object.__setattr__(self, "display_name", format_model_display_name(self.model))


@dataclass(frozen=True)
class TokenKpiCardModel:
    title: str
    value_text: str
    raw_value: int
    subtitle: str
    delta_text: str = ""
    tone: str = "neutral"
    hit_ratio: float | None = None


@dataclass(frozen=True)
class TokenModelCardModel:
    model: str
    model_key: str
    short_label: str
    sources_text: str
    total_tokens: int
    total_text: str
    share_text: str
    input_text: str
    output_text: str
    reasoning_note: str
    cache_read_text: str
    cache_hit_text: str
    cache_write_text: str
    requests_text: str
    is_active: bool
    is_focused: bool
    delta_text: str
    segments: tuple[TokenSegmentSpec, ...]
    display_name: str = ""

    def __post_init__(self) -> None:
        if not self.display_name:
            object.__setattr__(self, "display_name", format_model_display_name(self.model))


@dataclass(frozen=True)
class TokenSparklineSlice:
    key: str
    label: str
    value: int
    y0: float
    y1: float
    win_color_key: str
    mac_color_key: str


@dataclass(frozen=True)
class TokenSparklineBarGeometry:
    index: int
    label: str
    x0: float
    x1: float
    total_tokens: int
    is_current: bool
    tooltip_text: str
    slices: tuple[TokenSparklineSlice, ...]


@dataclass(frozen=True)
class TokenSparklineGeometry:
    mode: str
    max_value: int
    plot_left: float
    plot_top: float
    plot_right: float
    plot_bottom: float
    bars: tuple[TokenSparklineBarGeometry, ...]


@dataclass(frozen=True)
class TokenStatsViewModel:
    kpis: tuple[TokenKpiCardModel, ...]
    live_badge_text: str
    live_active: bool
    model_share_segments: tuple[ModelShareSegmentSpec, ...]
    global_segments: tuple[TokenSegmentSpec, ...]
    models: tuple[TokenModelCardModel, ...]
    available_model_options: tuple[tuple[str, str], ...]
    available_source_options: tuple[tuple[str, str], ...]
    focused_model_label: str | None
    empty_title: str
    empty_subtitle: str
    show_enable_logs_cta: bool


def build_dimension_segments(usage: TokenDimensionCounts) -> tuple[TokenSegmentSpec, ...]:
    total = usage.total_tokens
    if total <= 0:
        return ()
    raw = (
        ("input", "输入", usage.input_tokens),
        ("cache_read", "缓存读", usage.cache_read_tokens),
        ("cache_write", "缓存写", usage.cache_write_tokens),
        ("pure_output", "输出", usage.pure_output_tokens),
        ("reasoning", "思考", usage.reasoning_tokens),
    )
    out: list[TokenSegmentSpec] = []
    for key, label, count in raw:
        if count <= 0:
            continue
        wkey, mkey = DIMENSION_COLOR_ROLES[key]
        out.append(
            TokenSegmentSpec(
                key=key,
                label=label,
                count=count,
                ratio=count / total,
                win_color_key=wkey,
                mac_color_key=mkey,
            )
        )
    return tuple(out)


def _build_model_share_segments(
    all_models: Sequence[ModelTokenStats],
    all_totals: TokenDimensionCounts,
    focused_key: str | None,
) -> tuple[ModelShareSegmentSpec, ...]:
    grand = all_totals.total_tokens
    if grand <= 0:
        return ()
    out: list[ModelShareSegmentSpec] = []
    for m in all_models:
        if m.usage.total_tokens <= 0:
            continue
        wkey, mkey = model_color_roles(m.model_key)
        out.append(
            ModelShareSegmentSpec(
                model_key=m.model_key,
                model=m.model,
                short_label=m.short_label,
                total_tokens=m.usage.total_tokens,
                ratio=m.usage.total_tokens / grand,
                win_color_key=wkey,
                mac_color_key=mkey,
                is_focused=(focused_key == m.model_key),
                display_name=m.display_name,
            )
        )
    return tuple(out)


def build_token_stats_view_model(
    snap: TokenStatsSnapshot,
    *,
    delta_tracker: TokenDeltaTracker | None = None,
    now_mono: float = 0.0,
) -> TokenStatsViewModel:
    if delta_tracker is not None:
        delta_tracker.sync_scope((snap.range_key, snap.source_filter, snap.model_filter))
    t = snap.totals
    total_delta = delta_tracker.observe("__total__", t.total_tokens, now_mono) if delta_tracker else 0
    if snap.live_active and snap.live_tokens_per_min > 0:
        live_text = f"LIVE {format_tokens(snap.live_tokens_per_min)}/m"
    elif snap.live_active:
        live_text = "LIVE 活跃中"
    else:
        live_text = "空闲"

    kpis = (
        TokenKpiCardModel(
            title="总 Token",
            value_text=format_tokens(t.total_tokens),
            raw_value=t.total_tokens,
            subtitle=f"{t.requests:,} 次请求 · {len(snap.models)} 模型",
            delta_text=format_delta_tokens(total_delta),
            tone="ok" if snap.live_active else "neutral",
        ),
        TokenKpiCardModel(
            title="输入 / 输出",
            value_text=f"入 {format_tokens(t.input_tokens)}",
            raw_value=t.input_tokens,
            subtitle=(
                f"出 {format_tokens(t.output_tokens)} (思 {format_tokens(t.reasoning_tokens)})"
                if t.reasoning_tokens > 0
                else f"出 {format_tokens(t.output_tokens)}"
            ),
        ),
        TokenKpiCardModel(
            title="缓存读 / 写",
            value_text=f"读 {format_tokens(t.cache_read_tokens)}",
            raw_value=t.cache_read_tokens,
            subtitle=f"写 {format_tokens(t.cache_write_tokens)}",
            tone="ok" if t.cache_read_tokens > 0 else "neutral",
        ),
        TokenKpiCardModel(
            title="缓存命中率",
            value_text=format_pct(t.cache_hit_ratio),
            raw_value=round(t.cache_hit_ratio * 1000),
            subtitle="读 / (入+读+写)" if t.total_tokens > 0 else "暂无缓存样本",
            tone="ok" if t.cache_hit_ratio >= 0.5 else "neutral",
            hit_ratio=t.cache_hit_ratio,
        ),
    )

    model_cards: list[TokenModelCardModel] = []
    for m in snap.models:
        u = m.usage
        m_delta = delta_tracker.observe(f"m:{m.model_key}", u.total_tokens, now_mono) if delta_tracker else 0
        tags = [*m.sources, *(h for h in getattr(m, "hosts", ()) if h not in m.sources)]
        srcs = " · ".join(TOKEN_SOURCE_LABELS.get(s, s) for s in tags)
        model_cards.append(
            TokenModelCardModel(
                model=m.model,
                model_key=m.model_key,
                short_label=m.short_label,
                sources_text=srcs,
                total_tokens=u.total_tokens,
                total_text=format_tokens(u.total_tokens),
                share_text=f"占比 {format_pct(m.share_of_total)}",
                input_text=format_tokens(u.input_tokens),
                output_text=format_tokens(u.output_tokens),
                reasoning_note=f"思 {format_tokens(u.reasoning_tokens)}" if u.reasoning_tokens > 0 else "",
                cache_read_text=format_tokens(u.cache_read_tokens),
                cache_hit_text=f"命中 {format_pct(u.cache_hit_ratio)}",
                cache_write_text=format_tokens(u.cache_write_tokens),
                requests_text=f"{u.requests:,} 次",
                is_active=m.is_active,
                is_focused=(snap.model_filter == m.model_key),
                delta_text=format_delta_tokens(m_delta),
                segments=build_dimension_segments(u),
                display_name=m.display_name,
            )
        )

    name_counts = Counter(m.display_name for m in snap.all_models)
    model_options: list[tuple[str, str]] = [("__all__", "全部模型")]
    for m in snap.all_models:
        opt_label = f"{m.display_name} ({m.model_key})" if name_counts[m.display_name] > 1 else m.display_name
        model_options.append((m.model_key, opt_label))
    focused_label = next((lbl for k, lbl in model_options if k == snap.model_filter), None)
    if snap.model_filter is not None and focused_label is None:
        filter_label = format_model_display_name(snap.model_filter)
        model_options.append((snap.model_filter, filter_label))
        focused_label = filter_label
    source_options = [(k, TOKEN_SOURCE_LABELS.get(k, k)) for k in snap.available_sources]

    if not snap.log_reader_active and not snap.proxy_running and not snap.has_any_data:
        empty_title = "本机日志被动计量未开启"
        empty_sub = "开启本机日志读取或本地代理后，将自动按模型统计输入、输出与缓存 Token。"
        show_cta = True
    else:
        empty_title = "当前筛选范围内暂无 Token 记录"
        empty_sub = "运行 Claude Code / Codex / Antigravity / MiMo Code / OpenCode / Hermes / OpenClaw / Orca 或切换时间范围后，数字会在此实时增长。"
        show_cta = False

    return TokenStatsViewModel(
        kpis=kpis,
        live_badge_text=live_text,
        live_active=snap.live_active,
        model_share_segments=_build_model_share_segments(snap.all_models, snap.all_totals, snap.model_filter),
        global_segments=build_dimension_segments(t),
        models=tuple(model_cards),
        available_model_options=tuple(model_options),
        available_source_options=tuple(source_options),
        focused_model_label=focused_label,
        empty_title=empty_title,
        empty_subtitle=empty_sub,
        show_enable_logs_cta=show_cta,
    )


def build_token_sparkline_geometry(
    snap: TokenStatsSnapshot,
    width: float,
    height: float,
    *,
    mode: str = "dimension",
) -> TokenSparklineGeometry:
    """Compute stacked bar rectangles for either dimension-split or model-split sparkline."""
    m = "model" if mode == "model" else "dimension"
    pad_l, pad_r, pad_t, pad_b = 6.0, 6.0, 6.0, 18.0
    buckets = snap.buckets
    max_val = max((b.usage.total_tokens for b in buckets), default=0)
    if width <= pad_l + pad_r + 2.0 or height <= pad_t + pad_b + 2.0:
        return TokenSparklineGeometry(
            mode=m,
            max_value=max_val,
            plot_left=0.0,
            plot_top=0.0,
            plot_right=max(0.0, width),
            plot_bottom=max(0.0, height),
            bars=(),
        )
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    n = max(1, len(buckets))
    step = plot_w / n
    gap = 0.0 if step <= 2.0 else max(1.0, min(4.0, step * 0.22))
    bar_w = min(step, max(1.0, step - gap))

    display_by_key = {m.model_key: m.display_name for m in snap.all_models}
    for m_item in snap.models:
        display_by_key.setdefault(m_item.model_key, m_item.display_name)

    bars: list[TokenSparklineBarGeometry] = []
    for idx, b in enumerate(buckets):
        x0 = pad_l + idx * step + (step - bar_w) / 2.0
        x1 = x0 + bar_w
        total = b.usage.total_tokens
        slices: list[TokenSparklineSlice] = []
        if total > 0 and max_val > 0:
            total_h = max(2.0, (total / max_val) * plot_h)
            cur_y = pad_t + plot_h
            if m == "dimension":
                segs = build_dimension_segments(b.usage)
                items: list[tuple[str, str, int, str, str]] = [
                    (s.key, s.label, s.count, s.win_color_key, s.mac_color_key) for s in segs
                ]
            else:
                items = []
                for mkey, u in b.by_model:
                    if u.total_tokens <= 0:
                        continue
                    wk, mk = model_color_roles(mkey)
                    items.append((mkey, short_model_label(display_by_key.get(mkey, mkey), 16), u.total_tokens, wk, mk))
            for k, lbl, val, wk, mk in items:
                h_slice = (val / total) * total_h
                y1 = cur_y
                y0 = max(pad_t, cur_y - h_slice)
                slices.append(TokenSparklineSlice(k, lbl, val, y0, y1, wk, mk))
                cur_y = y0

        if total == 0:
            tip = f"{b.label} · 0"
        elif m == "dimension":
            u = b.usage
            tip = (
                f"{b.label} · 总 {format_exact_tokens(total)}\n"
                f"入 {format_exact_tokens(u.input_tokens)} · 出 {format_exact_tokens(u.output_tokens)} · "
                f"缓读 {format_exact_tokens(u.cache_read_tokens)} · 缓写 {format_exact_tokens(u.cache_write_tokens)}"
            )
        else:
            top_parts = [
                f"{short_model_label(display_by_key.get(mk, mk), 14)} {format_tokens(mu.total_tokens)}"
                for mk, mu in b.by_model[:4]
            ]
            tip = f"{b.label} · 总 {format_exact_tokens(total)}\n" + " · ".join(top_parts)

        bars.append(
            TokenSparklineBarGeometry(
                index=idx,
                label=b.label,
                x0=x0,
                x1=x1,
                total_tokens=total,
                is_current=b.is_current,
                tooltip_text=tip,
                slices=tuple(slices),
            )
        )

    return TokenSparklineGeometry(
        mode=m,
        max_value=max_val,
        plot_left=pad_l,
        plot_top=pad_t,
        plot_right=pad_l + plot_w,
        plot_bottom=pad_t + plot_h,
        bars=tuple(bars),
    )


def format_island_compact_token_text(summary: TokenIslandSummary, *, working: bool) -> str:
    """Return compact collapsed island token suffix only while working or bursting."""
    if not summary.has_data:
        return ""
    if not (working or summary.is_live or summary.recent_delta > 0):
        return ""
    if summary.recent_delta > 0:
        prefix = f"{summary.active_model_short} " if summary.active_model_short else ""
        return f"{prefix}+{format_tokens(summary.recent_delta)}"
    if summary.active_model_short:
        return f"{summary.active_model_short} · {format_tokens(summary.today_total)}"
    return format_tokens(summary.today_total)


def format_island_token_header(summary: TokenIslandSummary) -> tuple[str, str]:
    """Return ``(title_text, right_meta_text)`` for the expanded island token header."""
    if not summary.has_data:
        return "今日 Token  暂无记录", "点击查看"
    delta = f" +{format_tokens(summary.recent_delta)}" if summary.recent_delta > 0 else ""
    left = f"今日 Token  {format_tokens(summary.today_total)}{delta}"
    right = f"命中 {format_pct(summary.cache_hit_ratio)} ▸"
    return left, right


def format_island_model_rows(summary: TokenIslandSummary) -> tuple[tuple[str, str, str, str, bool], ...]:
    """Return ``(model, label, total_text, breakdown_text, is_active)`` for Top-3 island rows."""
    rows: list[tuple[str, str, str, str, bool]] = []
    for row in summary.top_models:
        detail = (
            f"入{format_tokens(row.input_tokens)} "
            f"出{format_tokens(row.output_tokens)} "
            f"缓{format_tokens(row.cache_tokens)}"
        )
        rows.append((row.model, row.short_label, format_tokens(row.total_tokens), detail, row.is_active))
    return tuple(rows)


def format_token_stats_clipboard(snap: TokenStatsSnapshot) -> str:
    """Format a concise per-model token usage summary for clipboard export."""
    r_label = TOKEN_RANGE_LABELS.get(snap.range_key, snap.range_key)
    s_label = TOKEN_SOURCE_LABELS.get(snap.source_filter, snap.source_filter)
    t = snap.totals
    lines = [
        f"Token 用量统计（{r_label} · {s_label}）",
        (
            f"总计: {t.total_tokens:,} | 输入: {t.input_tokens:,} | 输出: {t.output_tokens:,}"
            f" (思考 {t.reasoning_tokens:,}) | 缓存读: {t.cache_read_tokens:,} | 缓存写: {t.cache_write_tokens:,}"
            f" | 命中率: {t.cache_hit_ratio * 100:.1f}% | 请求: {t.requests}"
        ),
    ]
    if snap.models:
        lines.append("分模型明细:")
        for m in snap.models:
            u = m.usage
            tags = [*m.sources, *(h for h in getattr(m, "hosts", ()) if h not in m.sources)]
            srcs = ", ".join(TOKEN_SOURCE_LABELS.get(s, s) for s in tags)
            lines.append(
                f"- {m.model} [{srcs}] ({m.share_of_total * 100:.1f}%): "
                f"总 {u.total_tokens:,} | 入 {u.input_tokens:,} | 出 {u.output_tokens:,} | "
                f"缓读 {u.cache_read_tokens:,} | 缓写 {u.cache_write_tokens:,} | 命中 {u.cache_hit_ratio * 100:.1f}%"
            )
    return "\n".join(lines)


def format_token_stats_csv(snap: TokenStatsSnapshot) -> str:
    """Export per-model token usage statistics as UTF-8 CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "model",
        "sources",
        "total_tokens",
        "share_pct",
        "input_tokens",
        "output_tokens",
        "pure_output_tokens",
        "reasoning_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_hit_pct",
        "requests",
    ])
    for m in snap.models:
        u = m.usage
        tags = [*m.sources, *(h for h in getattr(m, "hosts", ()) if h not in m.sources)]
        writer.writerow([
            sanitize_csv_cell(m.model),
            sanitize_csv_cell(";".join(tags)),
            u.total_tokens,
            f"{m.share_of_total * 100:.2f}",
            u.input_tokens,
            u.output_tokens,
            u.pure_output_tokens,
            u.reasoning_tokens,
            u.cache_read_tokens,
            u.cache_write_tokens,
            f"{u.cache_hit_ratio * 100:.2f}",
            u.requests,
        ])
    return buf.getvalue()
