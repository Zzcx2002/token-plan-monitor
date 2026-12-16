"""Platform-agnostic presentation models and formatters for pay-as-you-go API views."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import cast

from ..core.brand_icons import metered_account_brand_icon
from .alerts import MeteredAlertEvent
from .card_presentation import (
    METERED_CARD_MAX_VISIBLE as METERED_CARD_MAX_VISIBLE,
)
from .card_presentation import (
    MeteredCardAccountRow as MeteredCardAccountRow,
)
from .card_presentation import (
    enabled_metered_accounts as enabled_metered_accounts,
)
from .card_presentation import (
    has_multiple_metered_accounts as has_multiple_metered_accounts,
)
from .card_presentation import (
    metered_card_account_rows as _build_account_rows,
)
from .log_reader import LOCAL_LOG_ACCOUNT_IDS
from .models import (
    CURRENCY_SYMBOLS,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredViewState,
    ModelCostSummary,
    PointsBalance,
    TokenUsageBreakdown,
)
from .providers import get_metered_provider

ZERO = Decimal("0")


def currency_symbol(currency: str) -> str:
    return CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")


def format_money(amount: Decimal | None, currency: str = "CNY", *, precise: bool = False) -> str:
    if amount is None:
        return "—"
    sym = currency_symbol(currency)
    abs_val = abs(amount)
    if precise or (ZERO < abs_val < Decimal("0.01")):
        text = f"{amount:.4f}".rstrip("0").rstrip(".")
        if "." not in text:
            text += ".00"
        elif len(text.split(".")[1]) == 1:
            text += "0"
    else:
        text = f"{amount:.2f}"
    return f"-{sym}{text[1:]}" if text.startswith("-") else f"{sym}{text}"


def format_currency_pairs(
    pairs: Sequence[tuple[str, Decimal]],
    *,
    approx: tuple[str, Decimal] | None = None,
    empty: str = "¥0.00",
) -> tuple[str, str]:
    """Return ``(primary_text, secondary_approx_text)`` without ever adding differing currencies."""
    if not pairs:
        return empty, ""
    parts = [format_money(val, curr) for curr, val in pairs]
    primary = " + ".join(parts)
    approx_text = ""
    if approx is not None and len(pairs) > 0:
        approx_curr, approx_val = approx
        # Only show reference conversion if there is a foreign currency involved or multiple currencies
        if len(pairs) > 1 or pairs[0][0] != approx_curr:
            approx_text = f"参考 ≈ {format_money(approx_val, approx_curr)}"
    return primary, approx_text


def format_tokens(count: int) -> str:
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.2f}B"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K"
    return str(count)


def format_points_chip(pb: PointsBalance) -> str:
    if pb.unit in CURRENCY_SYMBOLS:
        rem = format_money(pb.remaining, pb.unit)
        if pb.total is not None:
            tot = format_money(pb.total, pb.unit)
            return f"{pb.label} {rem} / {tot}"
        return f"{pb.label} {rem}"
    rem_str = f"{pb.remaining:,.2f}".rstrip("0").rstrip(".")
    if pb.total is not None:
        tot_str = f"{pb.total:,.2f}".rstrip("0").rstrip(".")
        return f"{pb.label} {rem_str} / {tot_str} {pb.unit}"
    return f"{pb.label} {rem_str} {pb.unit}"


@dataclass(frozen=True)
class MeteredCardColumn:
    title: str
    value: str
    subtitle: str
    tone: str = "neutral"
    progress_ratio: float | None = None


@dataclass(frozen=True)
class MeteredCardViewModel:
    title: str
    status_badge: str
    status_tone: str
    columns: tuple[MeteredCardColumn, ...]
    live_rate_pill: str
    updated_text: str
    account_rows: tuple[MeteredCardAccountRow, ...] = ()
    summary_strip: str = ""
    summary_meta: str = ""
    summary_meta_tone: str = "neutral"


def metered_card_account_rows(
    accounts: Sequence[MeteredAccountState],
) -> tuple[MeteredCardAccountRow, ...]:
    """Order enabled metered accounts (balance/points first) and build card rows."""
    return _build_account_rows(
        accounts,
        format_money=format_money,
        format_points_chip=format_points_chip,
        format_tokens=format_tokens,
    )


@dataclass(frozen=True)
class MeteredKpiItem:
    title: str
    value: str
    subtitle: str
    tone: str = "neutral"


@dataclass(frozen=True)
class MeteredAccountCardModel:
    account_id: str
    title: str
    provider_label: str
    sf_symbol: str
    status: str
    status_label: str
    status_tone: str
    source_badge: str
    balance_value: str
    balance_breakdown: str
    points_chips: tuple[str, ...]
    today_text: str
    month_text: str
    budget_ratio: float | None
    budget_text: str
    cache_text: str
    error_text: str
    model_rows: tuple[ModelCostSummary, ...]
    provider: str = ""


@dataclass(frozen=True)
class MeteredDetailsViewModel:
    kpis: tuple[MeteredKpiItem, ...]
    proxy_banner: str
    proxy_tone: str
    accounts: tuple[MeteredAccountCardModel, ...]
    empty_hint: str


def _pick_budget_progress(accounts: Sequence[MeteredAccountState]) -> tuple[float | None, str]:
    ratios: list[tuple[float, str]] = []
    for acct in accounts:
        if not acct.config.enabled:
            continue
        budget = acct.config.monthly_budget
        if budget is not None and budget > ZERO and acct.display_currency == acct.config.currency:
            ratio = float(acct.month_cost / budget)
            ratios.append((ratio, f"月预算 {ratio * 100:.0f}%"))
    if not ratios:
        return None, ""
    top_ratio, label = max(ratios, key=lambda x: x[0])
    return min(1.0, max(0.0, top_ratio)), label


def _lowest_balance_column(accounts: Sequence[MeteredAccountState]) -> MeteredCardColumn:
    candidates: list[tuple[Decimal, str, str, str, bool]] = []
    points_only: list[tuple[str, PointsBalance, str]] = []
    for acct in accounts:
        if not acct.config.enabled:
            continue
        bal = acct.balance
        if bal is None:
            continue
        avail = bal.effective_available
        if avail is not None:
            thresh = acct.config.balance_alert_threshold
            low = thresh is not None and bal.currency == acct.config.currency and avail < thresh
            tone = "error" if avail <= ZERO else ("warning" if low else "ok")
            candidates.append((avail, acct.config.label, bal.currency, tone, low))
        elif bal.points:
            points_only.append((acct.config.label, bal.points[0], bal.currency))

    if candidates:
        currencies = {c[2] for c in candidates}
        if len(currencies) == 1:
            ranked = candidates
        else:
            # Never compare raw amounts across currencies: only rank within the currency
            # used by the most candidate accounts (CNY wins ties, then alphabetical).
            counts = {cur: sum(1 for c in candidates if c[2] == cur) for cur in currencies}
            dominant = min(counts, key=lambda cur: (-counts[cur], 0 if cur == "CNY" else 1, cur))
            ranked = [c for c in candidates if c[2] == dominant]
        # Keep the existing tone priority (error > warning > ok), then lowest numeric value.
        ranked.sort(key=lambda c: (0 if c[3] == "error" else (1 if c[3] == "warning" else 2), c[0]))
        avail, label, curr, tone, low = ranked[0]
        # Tone priority is cross-currency (unchanged by the same-currency rule):
        # an error/warning held only in a non-dominant currency must still
        # surface on the card instead of being filtered out by the pass above.
        worst = min(
            candidates,
            key=lambda c: (0 if c[3] == "error" else (1 if c[3] == "warning" else 2), c[0]),
        )
        cross_currency_alert = worst[3] != tone
        if cross_currency_alert:
            tone = worst[3]
        sub = f"{label} · {curr}" if len(currencies) > 1 else label
        if low:
            sub = f"{sub} · 偏低"
        if cross_currency_alert and (worst[1], worst[2]) != (label, curr):
            sub = f"{sub} · {worst[1]} {'余额异常' if worst[3] == 'error' else '余额偏低'}"
        return MeteredCardColumn(
            title="最低余额",
            value=format_money(avail, curr),
            subtitle=sub,
            tone=tone,
        )
    if points_only:
        label, pb, _ = points_only[0]
        return MeteredCardColumn(
            title="积分 / 赠金",
            value=format_points_chip(pb),
            subtitle=label,
            tone="info",
        )
    return MeteredCardColumn(
        title="余额 / 积分",
        value="—",
        subtitle="暂无余额接口",
        tone="neutral",
    )


def _fallback_empty_money(accounts: Sequence[MeteredAccountState]) -> str:
    currencies = {a.display_currency for a in accounts if a.config.enabled}
    # No enabled account or ambiguous multi-currency totals: show an explicit placeholder
    # instead of a hard-coded "¥0.00" that would imply a wrong currency and a real zero.
    if len(currencies) != 1:
        return "—"
    return format_money(ZERO, next(iter(currencies)))


def select_proxy_banner_account(
    accounts: Sequence[MeteredAccountState | MeteredAccountConfig],
) -> MeteredAccountState | MeteredAccountConfig | None:
    """Return the first enabled proxy-capable account excluding local-log synthetic accounts."""
    for item in accounts:
        # ``getattr(item, "config", item)`` is the account config whether a
        # state wrapper or the config itself was passed.
        cfg = cast(MeteredAccountConfig, getattr(item, "config", item))
        if not getattr(cfg, "enabled", True):
            continue
        if cfg.account_id in LOCAL_LOG_ACCOUNT_IDS:
            continue
        spec = get_metered_provider(cfg.provider)
        if (cfg.base_url or "").strip() or spec.default_upstream_url or spec.default_anthropic_url:
            return item
    return None


def select_primary_proxy_account(
    accounts: Sequence[MeteredAccountConfig | MeteredAccountState],
) -> MeteredAccountConfig | None:
    """Return the first enabled proxy-capable account config excluding local-log synthetic accounts."""
    match = select_proxy_banner_account(accounts)
    if match is None:
        return None
    return cast(MeteredAccountConfig | None, getattr(match, "config", match))


def build_metered_proxy_url(
    port: int,
    account: MeteredAccountConfig | MeteredAccountState | None = None,
) -> str:
    """Build local metered proxy URL, preserving trailing ``/v1`` when upstream uses it."""
    cfg = getattr(account, "config", account) if account is not None else None
    acct_id = (getattr(cfg, "account_id", "") or "").strip() or "default"
    base_norm = (getattr(cfg, "base_url", "") or "").strip().rstrip("/")
    proxy_suffix = "/v1" if base_norm.endswith("/v1") else ""
    return f"http://127.0.0.1:{port}/p/{acct_id}{proxy_suffix}"


def format_metered_model_row_meta(row: ModelCostSummary, *, precise: bool = True) -> str:
    """Format token count and cost metadata for a model breakdown row."""
    tok = format_tokens(row.usage.total_tokens) if row.usage.total_tokens else "—"
    if row.has_unpriced and row.cost == ZERO:
        cost_text = "未配置单价"
    elif row.has_unpriced:
        cost_text = f"{format_money(row.cost, row.currency, precise=precise)}（含未配置单价）"
    else:
        cost_text = format_money(row.cost, row.currency, precise=precise)
    return f"{tok} · {cost_text}"


METERED_HISTORY_SUBTITLES = {
    "cost": "实心柱为官方账单，虚线框为实时估算",
    "tokens": "蓝=输入 · 绿=缓存命中 · 琥珀=输出 · 紫=推理",
    "cache_rate": "提示词缓存命中占比",
}

METERED_HISTORY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("bucket", "时间"),
    ("source", "口径"),
    ("cost", "花费"),
    ("tokens", "Tokens"),
    ("cache", "缓存命中"),
)


def metered_history_subtitle(metric: str) -> str:
    """Shared subtitle copy for metered history charts across Windows and macOS."""
    return METERED_HISTORY_SUBTITLES.get(metric, METERED_HISTORY_SUBTITLES["cache_rate"])


def metered_history_columns() -> tuple[tuple[str, str], ...]:
    """Shared ``(key, label)`` column definitions for metered history tables."""
    return METERED_HISTORY_COLUMNS


def metered_card_view_model(state: MeteredViewState) -> MeteredCardViewModel:
    enabled_accounts = [a for a in state.accounts if a.config.enabled]
    empty_money = _fallback_empty_money(state.accounts)
    # On the compact 3-column HUD card, keep the primary number crisp (no multi-currency overflow)
    if state.totals_today:
        p_curr, p_val = state.totals_today[0]
        today_primary = format_money(p_val, p_curr)
        extra_today = [format_money(v, c) for c, v in state.totals_today[1:]]
    else:
        today_primary = empty_money
        extra_today = []

    if state.totals_month:
        m_curr, m_val = state.totals_month[0]
        month_primary = format_money(m_val, m_curr)
        extra_month = [format_money(v, c) for c, v in state.totals_month[1:]]
    else:
        month_primary = empty_money
        extra_month = []

    has_official_today = any(a.today_status in ("official", "reconciled") for a in enabled_accounts)
    if state.approx_today is not None and extra_today:
        today_sub = f"≈{format_money(state.approx_today[1], state.approx_today[0])}"
    elif extra_today:
        today_sub = f"+{' +'.join(extra_today)}"
    elif state.proxy_running:
        today_sub = f":{state.proxy_port} · {'官方' if has_official_today else '估算'}"
    else:
        today_sub = "官方已出账" if has_official_today else "实时估算"

    budget_ratio, budget_label = _pick_budget_progress(enabled_accounts)
    if budget_label:
        month_sub = f"{budget_label}" + (f" · +{'+'.join(extra_month)}" if extra_month else "")
    elif state.approx_month is not None and extra_month:
        month_sub = f"≈{format_money(state.approx_month[1], state.approx_month[0])}"
    elif extra_month:
        month_sub = f"+{' +'.join(extra_month)}"
    else:
        month_sub = f"{format_tokens(state.total_tokens_month)} tok" if state.total_tokens_month else "本月累计"

    col1 = MeteredCardColumn(title="今日花费", value=today_primary, subtitle=today_sub, tone="info")
    col2 = MeteredCardColumn(
        title="本月累计",
        value=month_primary,
        subtitle=month_sub,
        tone="warning" if (budget_ratio is not None and budget_ratio >= 0.8) else "neutral",
        progress_ratio=budget_ratio,
    )
    col3 = _lowest_balance_column(enabled_accounts)

    has_error = any(a.status in ("error", "stale") for a in enabled_accounts)
    has_low = col3.tone in ("warning", "error")
    if not enabled_accounts:
        badge, b_tone = "未配置", "neutral"
    elif has_error:
        badge, b_tone = "部分异常", "warning"
    elif has_low:
        badge, b_tone = "余额偏低", "warning"
    elif state.proxy_running:
        badge, b_tone = "实时计量", "info"
    else:
        badge, b_tone = "按量正常", "ok"

    rate_pill = f"{format_tokens(state.live_tokens_per_min)} tok/m" if state.live_tokens_per_min > 0 else ""
    updated = state.updated_at.astimezone().strftime("更新于 %H:%M") if state.updated_at else ""
    account_rows = metered_card_account_rows(enabled_accounts)
    today_extra = f" +{' +'.join(extra_today)}" if extra_today else ""
    month_extra = f" +{' +'.join(extra_month)}" if extra_month else ""
    today_all = f"{today_primary}{today_extra}"
    month_all = f"{month_primary}{month_extra}"
    summary_strip = f"今日 {today_all} · 本月 {month_all}" if enabled_accounts else ""
    if budget_label:
        summary_meta = budget_label
        summary_meta_tone = "warning" if (budget_ratio is not None and budget_ratio >= 0.8) else "neutral"
    else:
        summary_meta = today_sub if enabled_accounts else ""
        summary_meta_tone = "neutral"
    return MeteredCardViewModel(
        title="API 按量监控",
        status_badge=badge,
        status_tone=b_tone,
        columns=(col1, col2, col3),
        live_rate_pill=rate_pill,
        updated_text=updated,
        account_rows=account_rows,
        summary_strip=summary_strip,
        summary_meta=summary_meta,
        summary_meta_tone=summary_meta_tone,
    )


def metered_details_view_model(state: MeteredViewState) -> MeteredDetailsViewModel:
    enabled = [a for a in state.accounts if a.config.enabled]
    empty_money = _fallback_empty_money(state.accounts)
    today_val, today_approx = format_currency_pairs(state.totals_today, approx=state.approx_today, empty=empty_money)
    month_val, month_approx = format_currency_pairs(state.totals_month, approx=state.approx_month, empty=empty_money)

    # Cross-account aggregates must match the enabled-only account rows.
    total_reqs_today = sum(a.today_usage.requests for a in enabled)
    today_sub = today_approx or (f"{total_reqs_today} 次请求" if total_reqs_today else "等待调用记录")

    budget_ratio, budget_label = _pick_budget_progress(enabled)
    month_sub = month_approx or budget_label or f"{format_tokens(state.total_tokens_month)} tokens"

    # Cache savings / total tokens KPI
    agg_usage = TokenUsageBreakdown()
    for a in enabled:
        agg_usage = agg_usage + a.month_usage
    hit_ratio = agg_usage.cache_hit_ratio
    saved_text = "+".join(format_money(v, c) for c, v in state.cache_saved_month) if state.cache_saved_month else ""
    if hit_ratio is not None:
        cache_title = "缓存命中率"
        cache_val = f"{hit_ratio * 100:.0f}%"
        cache_sub = f"省费 {saved_text}" if saved_text else f"命中 {format_tokens(agg_usage.cache_read_tokens)}"
        cache_tone = "ok"
    else:
        cache_title = "本月 Token"
        cache_val = format_tokens(state.total_tokens_month) if state.total_tokens_month else "0"
        cache_sub = "本月累计 Token"
        cache_tone = "neutral"

    kpis = (
        MeteredKpiItem(title="今日消费", value=today_val, subtitle=today_sub, tone="info"),
        MeteredKpiItem(
            title="本月消费",
            value=month_val,
            subtitle=month_sub,
            tone="warning" if (budget_ratio is not None and budget_ratio >= 0.8) else "neutral",
        ),
        MeteredKpiItem(title=cache_title, value=cache_val, subtitle=cache_sub, tone=cache_tone),
    )

    if state.proxy_error:
        proxy_banner = state.proxy_error
        proxy_tone = "error"
    elif state.proxy_running and state.log_reader_active:
        proxy_banner = f"本地计量代理监听 127.0.0.1:{state.proxy_port} · 已同步本地 Agent 日志"
        proxy_tone = "info"
    elif state.proxy_running:
        proxy_banner = f"本地计量代理监听中：127.0.0.1:{state.proxy_port}"
        proxy_tone = "info"
    elif state.log_reader_active:
        proxy_banner = "已开启本地 Agent 日志被动计量（无需代理）"
        proxy_tone = "ok"
    else:
        proxy_banner = "仅控制面轮询（可在设置开启本地实时代理或日志解析）"
        proxy_tone = "neutral"

    acct_cards: list[MeteredAccountCardModel] = []
    for acct in state.accounts:
        cfg = acct.config
        spec = get_metered_provider(cfg.provider)
        bal = acct.balance

        if bal is not None and bal.effective_available is not None:
            bal_val = format_money(bal.effective_available, bal.currency)
            parts: list[str] = []
            if bal.cash_balance is not None:
                parts.append(f"现金 {format_money(bal.cash_balance, bal.currency)}")
            if bal.granted_balance is not None and bal.granted_balance > ZERO:
                parts.append(f"赠金 {format_money(bal.granted_balance, bal.currency)}")
            if bal.credit_balance is not None and bal.credit_balance > ZERO:
                parts.append(f"授信 {format_money(bal.credit_balance, bal.currency)}")
            if bal.frozen_balance is not None and bal.frozen_balance > ZERO:
                parts.append(f"冻结 {format_money(bal.frozen_balance, bal.currency)}")
            bal_breakdown = " · ".join(parts)
            points_chips = tuple(format_points_chip(p) for p in bal.points)
        elif bal is not None and bal.points:
            bal_val = format_points_chip(bal.points[0])
            bal_breakdown = "积分/额度账户"
            points_chips = tuple(format_points_chip(p) for p in bal.points[1:])
        else:
            bal_val = "未提供余额" if not spec.supports_balance else "—"
            bal_breakdown = ""
            points_chips = ()

        disp_curr = acct.display_currency
        b_ratio: float | None = None
        b_text = ""
        if cfg.monthly_budget is not None and cfg.monthly_budget > ZERO:
            if disp_curr == cfg.currency:
                b_ratio = min(1.0, max(0.0, float(acct.month_cost / cfg.monthly_budget)))
                b_text = f"月预算 {format_money(acct.month_cost, disp_curr)} / {format_money(cfg.monthly_budget, cfg.currency)}"
            else:
                b_text = f"月预算 {format_money(cfg.monthly_budget, cfg.currency)}（实际按 {disp_curr} 结算）"
        elif cfg.daily_budget is not None and cfg.daily_budget > ZERO:
            if disp_curr == cfg.currency:
                b_ratio = min(1.0, max(0.0, float(acct.today_cost / cfg.daily_budget)))
                b_text = f"日预算 {format_money(acct.today_cost, disp_curr)} / {format_money(cfg.daily_budget, cfg.currency)}"
            else:
                b_text = f"日预算 {format_money(cfg.daily_budget, cfg.currency)}（实际按 {disp_curr} 结算）"

        source_badge = {
            "official": "官方账单",
            "reconciled": "官方+估算",
            "estimated": "实时估算",
        }.get(acct.month_status, "实时估算")
        if acct.bills_truncated:
            source_badge = f"{source_badge} · 账单截断"

        status_label, status_tone = _account_status_badge(acct)
        cache_ratio = acct.month_usage.cache_hit_ratio
        cache_txt = (
            f"缓存命中 {cache_ratio * 100:.0f}% · {format_tokens(acct.month_usage.total_tokens)} tok"
            if cache_ratio is not None
            else (f"本月 {format_tokens(acct.month_usage.total_tokens)} tok" if acct.month_usage.total_tokens else "")
        )

        acct_cards.append(
            MeteredAccountCardModel(
                account_id=cfg.account_id,
                title=cfg.label,
                provider_label=spec.label,
                sf_symbol=spec.sf_symbol,
                status=acct.status,
                status_label=status_label,
                status_tone=status_tone,
                source_badge=source_badge,
                balance_value=bal_val,
                balance_breakdown=bal_breakdown,
                points_chips=points_chips,
                today_text=f"今日 {format_money(acct.today_cost, disp_curr)}",
                month_text=f"本月 {format_money(acct.month_cost, disp_curr)}",
                budget_ratio=b_ratio,
                budget_text=b_text,
                cache_text=cache_txt,
                error_text=acct.error or "",
                model_rows=acct.model_breakdown,
                provider=cfg.provider,
            )
        )

    empty_hint = (
        "尚未添加按量 API 账号。\n前往「设置 → 按量」添加火山、百炼、DeepSeek、小米 MiMo 或兼容接口。"
        if not state.accounts
        else ""
    )
    return MeteredDetailsViewModel(
        kpis=kpis,
        proxy_banner=proxy_banner,
        proxy_tone=proxy_tone,
        accounts=tuple(acct_cards),
        empty_hint=empty_hint,
    )


def _account_status_badge(acct: MeteredAccountState) -> tuple[str, str]:
    if acct.status == "disabled":
        return "已停用", "neutral"
    if acct.status == "unconfigured":
        return "待配置", "warning"
    if acct.status == "error":
        return "查询失败", "error"
    if acct.status == "stale":
        return "已过期", "warning"
    bal = acct.balance
    avail = bal.effective_available if bal is not None else None
    thresh = acct.config.balance_alert_threshold
    if avail is not None:
        if avail <= ZERO:
            return "余额耗尽", "error"
        if thresh is not None and bal is not None and bal.currency == acct.config.currency and avail < thresh:
            return "余额偏低", "warning"
    return "正常", "ok"


def metered_hover_line(state: MeteredViewState) -> str:
    real_accounts = [a for a in state.accounts if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS]
    if not real_accounts:
        return ""
    empty_money = _fallback_empty_money(real_accounts)
    today_val, _ = format_currency_pairs(state.totals_today, empty=empty_money)
    month_val, _ = format_currency_pairs(state.totals_month, empty=empty_money)
    return f"按量 API：今日 {today_val} · 本月 {month_val}"


def metered_menu_entries(state: MeteredViewState) -> list[tuple[str, str | None]]:
    """Tray/context-menu summary entries ``(text, brand_icon_id)`` for metered accounts."""
    real_accounts = [a for a in state.accounts if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS]
    if not real_accounts:
        return []
    empty_money = _fallback_empty_money(real_accounts)
    today_val, _ = format_currency_pairs(state.totals_today, empty=empty_money)
    month_val, _ = format_currency_pairs(state.totals_month, empty=empty_money)
    entries: list[tuple[str, str | None]] = [(f"按量 API · 今日 {today_val} / 本月 {month_val}", None)]
    shown = [a for a in real_accounts if a.config.enabled][:3]
    for acct in shown:
        if acct.balance and acct.balance.effective_available is not None:
            bal_txt = format_money(acct.balance.effective_available, acct.balance.currency)
            icon_id = metered_account_brand_icon(acct.config.provider, acct.config.account_id)
            entries.append((f"  {acct.config.label} · 余额 {bal_txt}", icon_id))
    return entries


def metered_menu_lines(state: MeteredViewState) -> list[str]:
    return [text for text, _ in metered_menu_entries(state)]


def metered_alert_notification(event: MeteredAlertEvent) -> tuple[str, str]:
    cur = format_money(event.current_value, event.currency)
    thr = format_money(event.threshold_value, event.currency)
    if event.category == "low_balance":
        return (
            f"{event.account_label} 余额偏低",
            f"当前可用余额 {cur}，低于预警阈值 {thr}。",
        )
    if event.category == "daily_budget_100":
        return (
            f"{event.account_label} 已达日预算上限",
            f"今日消费 {cur}，已达到日预算 {thr}。",
        )
    if event.category == "daily_budget_80":
        return (
            f"{event.account_label} 接近日预算上限",
            f"今日消费 {cur}，已超过日预算 {thr} 的 80%。",
        )
    if event.category == "monthly_budget_100":
        return (
            f"{event.account_label} 已达月预算上限",
            f"本月消费 {cur}，已达到月预算 {thr}。",
        )
    if event.category == "monthly_budget_80":
        return (
            f"{event.account_label} 接近月预算上限",
            f"本月消费 {cur}，已超过月预算 {thr} 的 80%。",
        )
    return (
        f"{event.account_label} 消费突增预警",
        f"最近 10 分钟消费 {cur}，已超过突增阈值 {thr}。",
    )
