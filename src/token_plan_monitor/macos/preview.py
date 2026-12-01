"""Isolated fake-data native preview and deterministic GUI smoke checks."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import AppKit as A
import Foundation as F
import Quartz
from PyObjCTools import AppHelper

from ..agent_activity import AgentActivitySnapshot, AgentPreferences, AgentSession
from ..appearance import (
    CARD_RING_SIZE, DETAIL_RING_SIZE, QUOTA_STYLE_LABEL, RING_CARD_FOOTER_INSET,
    RING_CARD_MARGIN, RING_CARD_MIN_HEIGHT, RING_CARD_VALUE_WIDTH, RING_DETAIL_MAX_HEIGHT, ring_card_layout,
)
from ..history import HistoryEntry, account_fingerprint
from ..history_chart import Y_AXIS_WIDTH, build_chart, x_scale
from ..model_catalog import ModelCatalogError
from ..models import (
    AlertSettings, CARD_MIN_HEIGHT, CARD_MIN_WIDTH, CacheError, Credentials, MonitorViewState, QuotaWindow,
    UsageSnapshot,
)
from ..presentation import WINDOW_LABELS, card_shows_updated, card_title, display_remaining, format_datetime, headroom_for_reading, history_table_time
from ..providers import get_provider
from ..storage import Storage
from ..trends import trends_for_snapshot
from . import theme as T
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .ui import (
    DESKTOP_CARD_BEHAVIOR, DESKTOP_CARD_LEVEL, FLOATING_CARD_BEHAVIOR,
    HISTORY_HEIGHT, HISTORY_MIN_HEIGHT, HISTORY_WIDTH, SETTINGS_MAX_HEIGHT,
    SETTINGS_MIN_HEIGHT, SETTINGS_WIDTH, MonitorUI, status_presentation,
)


class MemoryKeyring:
    def __init__(self):
        self.values = {}
    def get_password(self, service, username):
        return self.values.get((service, username))
    def set_password(self, service, username, value):
        self.values[service, username] = value


def states():
    now = datetime.now(UTC)
    snapshot = UsageSnapshot("agent_plan", now, tuple(
        QuotaWindow(kind, percent, now + timedelta(hours=4), 100, percent)
        for kind, percent in (("five_hour", 28), ("weekly", 64), ("monthly", 81))
    ), "Agent Plan Large")
    ok = MonitorViewState(status="ok", snapshot=snapshot)
    # Bailian Token Plan is metered monthly and reports usage ratios only, so
    # there are no absolute quota numbers to render.
    bailian_token = MonitorViewState(status="ok", provider="bailian", snapshot=UsageSnapshot(
        "token_plan", now,
        (QuotaWindow("monthly", 37.5, now + timedelta(days=12)),),
        "Token Plan 个人版 Standard"))
    # Bailian Coding Plan reports absolute Credits per window.
    bailian_coding = MonitorViewState(status="ok", provider="bailian", snapshot=UsageSnapshot(
        "coding_plan", now, tuple(
            QuotaWindow(kind, percent, now + timedelta(hours=4), 1000, percent * 10)
            for kind, percent in (("five_hour", 28), ("weekly", 64), ("monthly", 81))),
        "Coding Plan Standard"))
    # Trend demos feed synthetic observations through the *real* pure rules,
    # so the preview shows exactly what production computes. Six samples at
    # 15-minute intervals; the last sample matches the live snapshot.
    account = account_fingerprint("AKLT-preview")

    def with_trends(state, percent_rows):
        entries = [
            HistoryEntry(
                queried_at=now - timedelta(minutes=15 * (len(percent_rows) - 1 - index)),
                account=account,
                plan_type=state.snapshot.plan_type,
                windows=tuple(
                    QuotaWindow(
                        window.kind, percent, window.reset_at, window.quota,
                        percent / 100 * window.quota if window.quota is not None else None,
                    )
                    for window, percent in zip(state.snapshot.windows, row)
                ),
            )
            for index, row in enumerate(percent_rows)
        ]
        return replace(state, trends=trends_for_snapshot(entries, state.snapshot))

    # five_hour burns 20%/h: exhaustion lands before the 4-hour reset (warning
    # line); weekly/monthly sit still ("近期无消耗").
    trend = with_trends(ok, [(3, 64, 81), (8, 64, 81), (13, 64, 81),
                             (18, 64, 81), (23, 64, 81), (28, 64, 81)])
    # Percent-only Token Plan: a prediction without any absolute amount.
    trend_percent_only = with_trends(
        bailian_token, [(22.5,), (25.5,), (28.5,), (31.5,), (34.5,), (37.5,)])

    # History demos feed 36 hours of synthetic 15-minute observations through
    # the *real* contract and pure rules, same philosophy as with_trends: the
    # five_hour window sawtooths across >=7 cycles (reset_at advances every
    # 5h AND usage drops at each boundary, so both cut signals agree), weekly
    # rises, monthly sits flat unless a pattern says otherwise. The last row
    # always equals the live snapshot.
    def with_history(state, hours=36, patterns=None):
        patterns = patterns or {}
        total = hours * 60
        steps = total // 15
        entries = []
        for k in range(steps + 1):
            elapsed = 15 * k
            minutes_ago = total - elapsed
            windows = []
            for window in state.snapshot.windows:
                default = ("sawtooth" if window.kind == "five_hour"
                           else "rise" if window.kind == "weekly" else "flat")
                pattern = patterns.get(window.kind, default)
                if k == steps:
                    percent, reset = window.used_percent, window.reset_at
                elif pattern == "sawtooth":
                    cycle_pos = (300 - minutes_ago % 300) % 300
                    percent = 3 + (window.used_percent - 3) * cycle_pos / 300
                    # The boundary sample (cycle_pos 0, the post-reset low)
                    # already belongs to the NEW cycle, so the usage drop and
                    # the reset_at change land on the same step -- one cut,
                    # exactly like real observations, never a stranded sample.
                    reset = (window.reset_at or now) - timedelta(
                        minutes=300 * max(0, (minutes_ago - 1) // 300))
                elif pattern == "rise":
                    percent = window.used_percent * (0.6 + 0.4 * elapsed / total)
                    reset = window.reset_at
                else:
                    percent, reset = window.used_percent, window.reset_at
                used = (percent / 100 * window.quota
                        if window.quota is not None else None)
                windows.append(QuotaWindow(
                    window.kind, round(percent, 1), reset, window.quota, used))
            entries.append(HistoryEntry(
                now - timedelta(minutes=minutes_ago), account,
                state.snapshot.plan_type, tuple(windows)))
        return replace(
            state, history=tuple(entries), last_attempt_at=now,
            trends=trends_for_snapshot(entries, state.snapshot))

    thin_entry = HistoryEntry(now, account, ok.snapshot.plan_type, ok.snapshot.windows)
    return {
        "agent": ok,
        "alert_low": replace(ok, snapshot=replace(ok.snapshot, windows=tuple(
            QuotaWindow("five_hour", 92, now + timedelta(hours=4), 100, 92)
            if w.kind == "five_hour" else w for w in ok.snapshot.windows))),
        "trend": trend,
        "cached": replace(trend, snapshot_from_cache=True),
        "expired": replace(trend, snapshot=replace(trend.snapshot, windows=(
            replace(trend.snapshot.windows[0], reset_at=now - timedelta(minutes=1)),
            *trend.snapshot.windows[1:]))),
        "trend_percent_only": trend_percent_only,
        "history_agent": with_history(ok),
        "history_percent_only": with_history(bailian_token, patterns={"monthly": "rise"}),
        "history_empty": replace(ok, history=()),
        "history_thin": replace(ok, history=(thin_entry,), last_attempt_at=now,
                                trends=trends_for_snapshot((thin_entry,), ok.snapshot)),
        "bailian_token": bailian_token,
        "bailian_coding": bailian_coding,
        "bailian_unconfigured": MonitorViewState(status="unconfigured", provider="bailian"),
        "bailian_error": MonitorViewState(
            status="error", provider="bailian",
            error="AK/SK 鉴权失败，请检查凭据、权限和系统时间。", error_category="authentication"),
        "coding": replace(ok, snapshot=UsageSnapshot("coding_plan", now, tuple(
            QuotaWindow(w.kind, w.used_percent, w.reset_at) for w in snapshot.windows), "Coding Plan")),
        "refreshing": replace(ok, is_refreshing=True),
        "stale": replace(ok, status="stale", error="网络暂时不可用，请检查连接后重试。", error_category="network"),
        "unconfigured": MonitorViewState(status="unconfigured"),
        "error": MonitorViewState(status="error", error="AK/SK 鉴权失败，请检查凭据和系统时间。", error_category="authentication"),
        "long": replace(ok, status="stale", snapshot=replace(snapshot, plan_name="套餐名称用于验证自动换行 " * 12),
                        error="错误详情用于验证小屏幕下的滚动和完整显示。" * 60, error_category="network"),
        "limits": replace(ok, snapshot=replace(snapshot, windows=(
            QuotaWindow("five_hour", 0), QuotaWindow("weekly", 100), QuotaWindow("monthly", 95)))),
        "missing": replace(ok, snapshot=replace(snapshot, windows=(QuotaWindow("weekly", 40),))),
        "tied": replace(ok, snapshot=replace(snapshot, windows=tuple(QuotaWindow(k, 50) for k in ("five_hour", "weekly", "monthly")))),
    }


class FakeMonitor:
    def __init__(self, state):
        self.state = state
        self.on_state = None
        self.refresh_count = 0
    def start(self):
        pass
    def stop(self):
        pass
    def get_state(self):
        return self.state
    def request_refresh(self):
        self.refresh_count += 1
        if self.on_state:
            self.on_state(self.state)
    def refresh_if_due(self):
        pass
    def update_configuration(self, settings, credentials, *, query=False):
        self.state = replace(self.state, status="empty", snapshot=None, is_refreshing=True,
                             provider=settings.provider, region=settings.region,
                             revision=self.state.revision + 1)
        self.request_refresh()
        return self.state.revision, self.state.attempt_id

    def update_preferences(self, settings):
        pass

    def finish_query(self, *, error=None):
        result = states()["bailian_token" if self.state.provider == "bailian" else "agent"]
        self.state = replace(self.state, status="error" if error else "ok",
                             error=error, error_category="authentication" if error else None,
                             snapshot=None if error else result.snapshot, is_refreshing=False,
                             attempt_id=self.state.attempt_id + 1)
        self.on_state(self.state)


class FakeAgentMonitor:
    def __init__(self, snapshot=None):
        self.snapshot = snapshot or AgentActivitySnapshot()
        self.prefs = AgentPreferences()
        self.state_dir = None
    def start(self):
        pass
    def stop(self):
        pass
    def get_snapshot(self):
        return self.snapshot
    def update_preferences(self, prefs):
        self.prefs = prefs


def agent_smoke_snapshots():
    now = datetime.now(UTC)
    running = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:1",
                         "执行 Edit · card_window.py", now - timedelta(seconds=84), now, 101),
            AgentSession("antigravity", "Antigravity", "idle", "process", "proc:antigravity",
                         "进程待机", None, now, 102),
        ),
        observed_at=now,
    )
    waiting = AgentActivitySnapshot(
        sessions=(
            AgentSession("codex", "Codex", "waiting_approval", "hook", "hook:codex:1",
                         "等待确认 · Bash", now - timedelta(seconds=19), now, 201),
            AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:2",
                         "思考中", now - timedelta(seconds=42), now, 202),
            AgentSession("antigravity", "Antigravity", "running", "process_active", "proc:antigravity",
                         "进程活跃", now - timedelta(seconds=15), now, 203),
        ),
        observed_at=now,
    )
    completed = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "completed", "hook", "hook:claude_code:1",
                         "任务已完成", now - timedelta(seconds=120), now, 101),
        ),
        observed_at=now,
    )
    return {"running": running, "waiting": waiting, "completed": completed, "empty": AgentActivitySnapshot()}


def check_metered_ui(ui, storage, artifacts):
    """Exercise pay-as-you-go card, details, history, and settings surfaces offline."""
    from datetime import date, timedelta
    from decimal import Decimal
    from token_plan_monitor.metered_models import (
        FxConversionConfig,
        MeteredAccountConfig,
        MeteredBalance,
        MeteredLedgerEvent,
        MeteredPreferences,
        MeteredProxyConfig,
        OfficialDailyBill,
        PointsBalance,
        TokenUsageBreakdown,
    )
    from token_plan_monitor.metered_reconciler import build_view_state, reconcile_account

    now = datetime.now(UTC)
    today_d = now.astimezone().date()
    ds_cfg = MeteredAccountConfig(
        account_id="ds-main", provider="deepseek", label="DeepSeek 主力",
        currency="CNY", monthly_budget=Decimal("100"), balance_alert_threshold=Decimal("20"),
    )
    mimo_cfg = MeteredAccountConfig(
        account_id="mimo-main", provider="xiaomi_mimo", label="小米 MiMo",
        currency="CNY", daily_budget=Decimal("25"), monthly_budget=Decimal("200"),
    )
    compat_cfg = MeteredAccountConfig(
        account_id="openrouter-usd", provider="openai_compatible", label="OpenRouter",
        base_url="https://openrouter.ai/api/v1", currency="USD",
    )

    ds_bal = MeteredBalance(
        currency="CNY",
        total_available=Decimal("18.40"),
        cash_balance=Decimal("12.40"),
        granted_balance=Decimal("6.00"),
        points=(PointsBalance("赠金余额", Decimal("6.00"), unit="CNY"),),
        queried_at=now,
        is_available=True,
    )
    mimo_bal = MeteredBalance(
        currency="CNY",
        total_available=Decimal("142.50"),
        cash_balance=Decimal("100.00"),
        granted_balance=Decimal("22.50"),
        credit_balance=Decimal("20.00"),
        points=(
            PointsBalance("赠金余额", Decimal("22.50"), unit="CNY"),
            PointsBalance("平台积分", Decimal("12500"), Decimal("20000"), unit="积分"),
        ),
        queried_at=now,
        is_available=True,
    )

    bills = [
        OfficialDailyBill(
            date=(today_d - timedelta(days=2)).isoformat(),
            account_id="mimo-main", model="mimo-v2.6-pro",
            usage=TokenUsageBreakdown(120_000, 35_000, 80_000, 0, 0, 42),
            actual_cost=Decimal("4.85"), currency="CNY",
            original_cost=Decimal("6.10"), discount_cost=Decimal("1.25"),
        ),
        OfficialDailyBill(
            date=(today_d - timedelta(days=1)).isoformat(),
            account_id="mimo-main", model="mimo-v2.6-pro",
            usage=TokenUsageBreakdown(90_000, 28_000, 60_000, 0, 0, 31),
            actual_cost=Decimal("3.70"), currency="CNY",
        ),
    ]
    events = [
        MeteredLedgerEvent(
            event_id="ev-1", timestamp=now - timedelta(minutes=15),
            account_id="ds-main", provider="deepseek", model="deepseek-chat",
            usage=TokenUsageBreakdown(45_000, 12_000, 180_000, 0, 0, 18),
            estimated_cost=Decimal("2.42"), cache_saved_cost=Decimal("0.32"),
            currency="CNY", pricing_rule_id="builtin.deepseek.chat",
        ),
        MeteredLedgerEvent(
            event_id="ev-2", timestamp=now - timedelta(minutes=5),
            account_id="openrouter-usd", provider="openai_compatible", model="claude-sonnet-4",
            usage=TokenUsageBreakdown(20_000, 6_000, 50_000, 0, 0, 8),
            estimated_cost=Decimal("0.48"), cache_saved_cost=Decimal("0.14"),
            currency="USD", pricing_rule_id="builtin.global.claude-sonnet-4",
        ),
    ]

    acct_states = (
        reconcile_account(ds_cfg, balance=ds_bal, bills=(), events=events, now=now),
        reconcile_account(mimo_cfg, balance=mimo_bal, bills=bills, events=events, now=now),
        reconcile_account(compat_cfg, balance=None, bills=(), events=events, now=now),
    )
    fx = FxConversionConfig(enabled=True, target_currency="CNY", rates=(("USD", Decimal("7.25")),))
    m_state = build_view_state(
        acct_states, events=events, bills=bills, fx_config=fx,
        proxy_running=True, proxy_port=18765, log_reader_active=True, revision=1, now=now,
    )
    ui.render_metered(m_state)
    ui.set_view_mode("metered", animate=False)

    # 1. Card in metered mode
    assert not ui.card_mode_pill.isHidden()
    assert not ui.card_metered_slots[0].isHidden()
    ui.card.displayIfNeeded()
    capture(ui.card, artifacts / "card-metered.png")

    # 2. Details in metered mode (including expanded model breakdown & points chips)
    ui.metered_expanded_accounts.add("ds-main")
    ui.show_details()
    assert_details_width(ui)
    details_texts = collect_texts(ui.details_scroll.documentView())
    assert any("DeepSeek" in t for t in details_texts), details_texts
    assert any("平台积分" in t for t in details_texts), details_texts
    assert any("参考 ≈" in t for t in details_texts), details_texts
    ui.details.displayIfNeeded()
    capture(ui.details, artifacts / "details-metered.png")
    ui.details.orderOut_(None)

    # 3. History in metered mode (cost + tokens + table)
    ui.show_history()
    ui.set_history_range("7d")
    ui.history_metered_metric_control.setSelectedSegment_(0)
    ui.select_metered_history_metric()
    ui.toggle_history_table("metered-cost")
    assert "metered-cost" in ui._history_charts
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-metered-cost.png")
    ui.history_metered_metric_control.setSelectedSegment_(1)
    ui.select_metered_history_metric()
    assert "metered-tokens" in ui._history_charts
    ui.history.orderOut_(None)

    # 4. Settings metered page
    prefs = MeteredPreferences(
        accounts=(ds_cfg, mimo_cfg),
        proxy=MeteredProxyConfig(enabled=False, port=18765),
        fx=fx,
    )
    storage.save_metered_preferences(prefs)
    ui.open_settings("metered")
    assert ui.settings_page == "metered"
    ui.settings.displayIfNeeded()
    capture(ui.settings, artifacts / "settings-metered.png")
    ui.close_settings()

    # Restore plan mode cleanly
    ui.set_view_mode("plan", animate=False)
    ui.render_metered(type(m_state)())


def check_agent_indicators(ui, storage, artifacts):
    snaps = agent_smoke_snapshots()
    base_h = ui.card.frame().size.height
    ui.render_agents(snaps["running"])
    assert ui.agent_island is not None and ui.agent_island.isVisible()
    assert not ui.card_agent_strip.isHidden()
    assert ui.card.frame().size.height >= base_h + 20
    assert ui.card_agent_strip.frame().origin.y >= 90
    ui.card.displayIfNeeded()
    ui.agent_island.displayIfNeeded()
    capture(ui.card, artifacts / "card-agent-running.png")
    capture(ui.agent_island, artifacts / "island-compact.png")

    ui.render_agents(snaps["waiting"])
    assert ui.make_menu().numberOfItems() >= 10
    assert not ui.island_overflow.isHidden()
    ui.toggle_agent_island_expanded(True)
    assert ui._island_expanded
    assert not ui.island_rows_container.isHidden()
    ui.agent_island.displayIfNeeded()
    capture(ui.agent_island, artifacts / "island-expanded.png")
    ui.toggle_agent_island_expanded(False)

    ui.show_details()
    assert_details_width(ui)
    details_texts = collect_texts(ui.details_scroll.documentView())
    assert any("本机 Agent 状态" in t for t in details_texts), details_texts
    assert any("Codex" in t for t in details_texts), details_texts
    ui.details.displayIfNeeded()
    capture(ui.details, artifacts / "details-agent-running.png")
    ui.details.orderOut_(None)

    ui.open_settings("agents")
    assert ui.settings_page == "agents"
    assert ui.settings_tabs.segmentCount() == 5
    ui.fields["agent_custom"].setStringValue_("bad;token!")
    ui.save_settings()
    assert "无效" in ui.setting_error.stringValue()
    ui.fields["agent_custom"].setStringValue_("aider, goose")
    ui.save_settings()
    saved = storage.load_agent_preferences()
    assert [s.label for s in saved.custom_agents] == ["aider", "goose"]
    ui._confirm_override = True
    ui.install_claude_hook_action()
    ui._confirm_override = None
    assert "已接入" in ui.agent_hook_status_label.stringValue()
    ui.settings.displayIfNeeded()
    capture(ui.settings, artifacts / "settings-agents.png")
    ui.remove_claude_hook_action()
    assert "未接入" in ui.agent_hook_status_label.stringValue()
    ui.close_settings()

    ui.render_agents(snaps["completed"])
    assert ui.agent_island.isVisible()
    ui.render_agents(snaps["empty"])
    assert not ui.agent_island.isVisible()
    assert ui.card_agent_strip.isHidden()
    assert abs(ui.card.frame().size.height - base_h) < 1.0


def collect_texts(view):
    """Every NSTextField string under `view`, recursively.

    Recursive because the settings controls live inside a scroll document and a
    pinned footer, so a single-level subviews scan would silently stop checking.
    """
    found = [str(child.stringValue()) for child in view.subviews()
             if isinstance(child, A.NSTextField)]
    for child in view.subviews():
        found += collect_texts(child)
    return found


def edge_profile(bitmap, scale, well, root):
    """Colors down a well's left edge, in content-view space.

    Compared against the same column with the well unlit rather than matched to
    a hue: the ring follows the system accent color, so a Graphite or Green Mac
    would fail any blue assumption, and the accent also draws translucently.
    """
    frame = well.convertRect_toView_(well.bounds(), root)
    x = int(round((frame.origin.x + 1) * scale))
    out = []
    for y_pt in range(int(frame.origin.y + 5), int(frame.origin.y + frame.size.height - 5)):
        y = int(y_pt * scale)
        if not (0 <= y < bitmap.pixelsHigh() and 0 <= x < bitmap.pixelsWide()):
            continue
        c = bitmap.colorAtX_y_(x, y).colorUsingColorSpace_(A.NSColorSpace.sRGBColorSpace())
        out.append((c.redComponent(), c.greenComponent(), c.blueComponent()))
    return out


def profile_delta(a, b):
    """Largest per-pixel channel difference between two edge profiles."""
    if len(a) != len(b):
        return float("inf")           # the row moved between captures
    if not a:
        return 0.0                    # off screen: nothing was sampled either way
    return max(max(abs(x - y) for x, y in zip(pa, pb)) for pa, pb in zip(a, b))


def settings_bitmap(ui):
    root = ui.settings.contentView()
    bitmap = root.bitmapImageRepForCachingDisplayInRect_(root.bounds())
    root.cacheDisplayInRect_toBitmapImageRep_(root.bounds(), bitmap)
    return root, bitmap, bitmap.pixelsWide() / root.bounds().size.width


def assert_centered_field(ui, key, sample, *, scrolls=False):
    field, well = ui.fields[key], ui.field_wells[key]
    root = ui.settings_body
    original = field.stringValue()
    ui.settings.makeFirstResponder_(ui.settings_tabs)
    field.setStringValue_(sample)
    ui.reveal_setting(well)
    well_bounds = well.convertRect_toView_(well.bounds(), root)
    display_line = field.convertRect_toView_(
        field.cell().drawingRectForBounds_(field.bounds()), root)
    middle = F.NSMidY(well_bounds)
    assert abs(F.NSMidY(display_line) - middle) <= 1, (key, display_line, well_bounds)

    # The well's padding should hit the same native editor as its text.
    parent = well.superview()
    padding = well.convertPoint_toView_(F.NSMakePoint(30, 4), parent.superview())
    assert parent.hitTest_(padding) == well, key
    well.mouseDown_(None)
    editor = field.currentEditor()
    assert editor is not None and ui.settings.firstResponder() == editor, key
    layout = editor.layoutManager()
    layout.ensureLayoutForTextContainer_(editor.textContainer())
    if sample:
        line, _ = layout.lineFragmentRectForGlyphAtIndex_effectiveRange_(0, None)
    else:
        line = layout.extraLineFragmentRect()
    line.origin.y += editor.textContainerOrigin().y
    edit_line = editor.convertRect_toView_(line, root)
    assert abs(F.NSMidY(edit_line) - middle) <= 1, (key, edit_line, well_bounds)
    assert abs(F.NSMidY(edit_line) - F.NSMidY(display_line)) <= 1, (key, edit_line, display_line)
    if scrolls:
        end = F.NSMakeRange(len(sample), 0)
        editor.setSelectedRange_(end)
        editor.scrollRangeToVisible_(end)
        assert editor.visibleRect().origin.x > 0, (key, editor.visibleRect())
    ui.settings.makeFirstResponder_(ui.settings_tabs)
    field.setStringValue_(original)


def assert_ring_drawn(ui, key):
    """Lighting a well changes exactly that well's edge, and nothing else.

    Not checkable through the layer: ``NSViewBackingLayer`` will not report a
    border it was told to draw (reading its ``backgroundColor`` fails the same
    way), and the stock focus ring never rasterizes at all -- the pre-redesign
    baseline captured none either. So this compares rendered pixels before and
    after lighting, which also keeps the test independent of the user's accent
    color. Which rows *should* be lit is assert_focus_matches_key_state's job and
    the unit tests; this proves what lighting looks like.
    """
    wells = {name: well for name, well in ui.field_wells.items() if well.superview() == ui.settings_body}
    for well in wells.values():
        well.set_focused(False)
    root, bitmap, scale = settings_bitmap(ui)
    before = {name: edge_profile(bitmap, scale, well, root) for name, well in wells.items()}

    wells[key].set_focused(True)
    root, bitmap, scale = settings_bitmap(ui)
    after = {name: edge_profile(bitmap, scale, well, root) for name, well in wells.items()}
    try:
        assert len(after[key]) > 15, ("row is off screen", key, len(after[key]))
        delta = profile_delta(before[key], after[key])
        assert delta > 0.10, ("lighting the well changed nothing", key, delta)
        # Rows scrolled out of the document's visible band have no samples to
        # compare; require the ones that do exist, so this can't pass by
        # quietly checking nothing.
        checked = 0
        for name in wells:
            if name == key or not before[name]:
                continue
            checked += 1
            other = profile_delta(before[name], after[name])
            assert other < 0.02, ("neighbour ring changed", name, other)
        assert checked >= 2, ("too many rows off screen to compare", checked)
    finally:
        wells[key].set_focused(False)


def assert_focus_matches_key_state(ui):
    """The lit rows match the rule for the window's actual key state.

    The window is key by the time the smoke reaches this point, so the rule can
    be checked directly against AppKit's own state: a row is lit exactly when it
    owns the field editor. Whether a *non-key* window dims every row cannot be
    set up here, so that half lives in tests/test_macos_theme.py, and what a lit
    row looks like is proven by assert_ring_drawn below.
    """
    ui.refresh_field_focus()
    key = ui.settings.isKeyWindow()
    responder = ui.settings.firstResponder() if key else None
    expected = sorted(name for name, field in ui.fields.items()
                      if responder is not None and responder is field.currentEditor())
    lit = sorted(name for name, well in ui.field_wells.items() if well.focused)
    assert lit == expected, (lit, expected)
    if not key:
        # Still a real assertion: a ring left lit on a row that no longer owns
        # the editor (or survives the window going inactive) fails here. It is
        # not proof that a key window lights the right row -- the harness has no
        # run loop, so isKeyWindow() never turns true here and that half is a
        # manual check. Returned so smoke-result.txt says which half ran.
        assert lit == [], lit
    return "key" if key else "inactive"


def srgb(color):
    """Comparable RGB triple for any color, dynamic or not."""
    c = color.colorUsingColorSpace_(A.NSColorSpace.sRGBColorSpace())
    return tuple(round(v, 3) for v in (c.redComponent(), c.greenComponent(),
                                       c.blueComponent(), c.alphaComponent()))


def assert_status_tone(ui, state, name):
    """The status line actually carries the tone the state implies.

    This is a regression guard against a real failure: colors registered through
    colorWithName:dynamicProvider: are stored by name, so sharing one name made
    every tone resolve to whichever was assigned first -- stale and error
    headers rendered "all good" green while the text said otherwise. Nothing
    else in this suite looks at color, so the check belongs here.
    """
    _, expected = status_presentation(state)
    assert srgb(ui.header_status.textColor()) == srgb(expected), (
        name, "details status tone", srgb(ui.header_status.textColor()), srgb(expected))
    if not ui.card_status_pill.isHidden():
        assert srgb(ui.card_status.textColor()) == srgb(expected), (name, "card status tone")
    if state.status == "error":
        assert srgb(ui.header_reason.textColor()) == srgb(expected), (
            name, "reason tone follows the failing state")


def capture(window, path):
    view = window.contentView()
    bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
    data = bitmap.representationUsingType_properties_(A.NSBitmapImageFileTypePNG, {})
    if not data.writeToFile_atomically_(str(path), True):
        raise RuntimeError(f"Could not save {path}")


def key_event(window, key, code):
    return A.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        A.NSEventTypeKeyDown, F.NSMakePoint(0, 0), 0, 0, window.windowNumber(), None, key, key, False, code)


class FakeMouseEvent:
    def __init__(self, location):
        self.location = location

    def modifierFlags(self):
        return 0

    def locationInWindow(self):
        return self.location


def check_card_modes(ui, storage):
    # The production constants, not a re-invented copy: the smoke must verify
    # what the app actually sets.
    desktop_level = DESKTOP_CARD_LEVEL
    desktop_behavior = DESKTOP_CARD_BEHAVIOR
    # Exercise the menu command route for both prior floating preferences.
    for topmost in (False, True):
        ui.preferences = replace(ui.preferences, topmost=topmost)
        ui.command("floating-mode")
        origin = ui.card.frame().origin
        for visible in (False, True):
            if ui.preferences.visible != visible:
                ui.toggle_card()
            ui.command("desktop-mode")
            assert ui.card.level() == desktop_level < A.NSNormalWindowLevel
            assert ui.card.collectionBehavior() == desktop_behavior
            assert ui.card.isVisible() == visible
            assert ui.card.frame().origin == origin
            menu = ui.make_menu()
            assert not menu.itemWithTitle_("卡片置顶").isEnabled()
            assert menu.itemWithTitle_("卡片置顶").state() == int(topmost)
            modes = menu.itemWithTitle_("显示模式").submenu()
            assert modes.itemWithTitle_("桌面组件").state() == A.NSControlStateValueOn
            assert modes.itemWithTitle_("悬浮卡片").state() == A.NSControlStateValueOff
            ui.toggle_topmost()
            assert ui.preferences.topmost == topmost
            assert ui.card.level() == desktop_level
            # Button-driven background updates and opening details must leave the card at desktop level.
            ui.card_refresh_button.performClick_(None)
            ui.drain_events()
            ui.command("details")
            assert ui.details.isVisible()
            assert ui.card.level() == desktop_level
            assert ui.card.isVisible() == visible
            assert storage.load_widget_preferences() == ui.preferences
            # Restore a new native card from disk as on application restart.
            restored = MonitorUI(FakeMonitor(ui.state), Storage(storage.data_dir, MemoryKeyring()))
            try:
                restored.create_card()
                assert restored.preferences == ui.preferences
                assert restored.card.level() == desktop_level
                assert restored.card.collectionBehavior() == desktop_behavior
                assert restored.card.isVisible() == visible
                assert restored.card.frame().origin == origin
                assert restored.card.frame().size.width == ui.card.frame().size.width
                assert restored.card.frame().size.height == ui.card.frame().size.height
            finally:
                restored.card.orderOut_(None)
                restored.card.close()
                ui.app.setDelegate_(ui.actions)
            ui.command("floating-mode")
            assert ui.preferences.topmost == topmost
            assert ui.card.level() == (A.NSFloatingWindowLevel if topmost else A.NSNormalWindowLevel)
            assert ui.card.collectionBehavior() == FLOATING_CARD_BEHAVIOR
            assert ui.card.isVisible() == visible
            assert ui.card.frame().origin == origin
            menu = ui.make_menu()
            assert menu.itemWithTitle_("卡片置顶").isEnabled()
            modes = menu.itemWithTitle_("显示模式").submenu()
            assert modes.itemWithTitle_("悬浮卡片").state() == A.NSControlStateValueOn
            assert modes.itemWithTitle_("桌面组件").state() == A.NSControlStateValueOff
    # Keep desktop mode active through movement, hiding, and a final reload.
    ui.command("desktop-mode")
    ui.card.setFrameOrigin_(F.NSMakePoint(origin.x - 20, origin.y - 20))
    ui.clamp_and_save_card()
    assert storage.load_widget_preferences() == ui.preferences
    ui.hide_card()
    assert not ui.card.isVisible()
    ui.toggle_card()
    assert ui.card.isVisible() and ui.card.level() == desktop_level
    assert storage.load_widget_preferences() == ui.preferences


def check_quota_rings(ui, storage, artifacts):
    scenarios = states()
    limits = scenarios["limits"]
    windows = limits.snapshot.windows
    edges = replace(limits, snapshot=replace(limits.snapshot, windows=(
        windows[0], replace(windows[1], used_percent=75), replace(windows[2], used_percent=104))))
    ui.render(edges)
    ui.show_details()

    frame = ui.card.frame()
    ui.card.setFrame_display_(F.NSMakeRect(frame.origin.x, frame.origin.y, CARD_MIN_WIDTH, CARD_MIN_HEIGHT), True)
    ui.clamp_and_save_card()
    if ui.settings.isVisible():
        ui.close_settings()
    ui.open_settings("preferences")
    refreshes = ui.monitor.refresh_count
    original = storage.load_appearance()
    assert ui.quota_style_popup.accessibilityLabel() == QUOTA_STYLE_LABEL
    assert ui.quota_style_popup.titleOfSelectedItem() == "默认"
    ui.quota_style_popup.selectItemWithTitle_("圆环")
    assert ui.quota_style == "default"
    ui.close_settings()
    ui.open_settings("preferences")
    assert ui.quota_style_popup.titleOfSelectedItem() == "默认"
    assert storage.load_appearance() == original

    ui.quota_style_popup.selectItemWithTitle_("圆环")
    save_appearance = storage.save_appearance

    def fail_save(preferences):
        raise CacheError("无法写入外观偏好")

    storage.save_appearance = fail_save
    try:
        ui.save_button.performClick_(None)
        assert ui.setting_error.stringValue() == "无法写入外观偏好"
        assert ui.quota_style == "default"
        assert storage.load_appearance() == original
    finally:
        storage.save_appearance = save_appearance
    ui.save_button.performClick_(None)
    assert ui.setting_error.stringValue() == "偏好已保存"
    assert ui.quota_style == "ring"
    assert storage.load_appearance() == replace(original, quota_style="ring")
    assert ui.card.frame().size.height == ui.card.contentMinSize().height == RING_CARD_MIN_HEIGHT
    assert storage.load_widget_preferences().height == RING_CARD_MIN_HEIGHT
    capture(ui.settings, artifacts / "settings-quota-style.png")
    ui.close_settings()
    capture(ui.card, artifacts / "card-quota-rings.png")
    capture(ui.details, artifacts / "details-quota-rings.png")

    two_windows = replace(edges, snapshot=replace(edges.snapshot, windows=edges.snapshot.windows[:2]))
    for state in (edges, limits, two_windows, scenarios["bailian_token"], scenarios["alert_low"],
                  scenarios["trend"], scenarios["expired"], scenarios["stale"], scenarios["unconfigured"]):
        ui.render(state)
        ui.details.displayIfNeeded()
        ui.card.displayIfNeeded()
        children = ui.details_scroll.documentView().subviews()
        detail_rings = [child for child in children if isinstance(child, QuotaRing)]
        assert not any(isinstance(child, QuotaBar) for child in children)
        readings = ui.display.readings
        assert len(detail_rings) == len(readings)
        assert sum(not item.isHidden() for item in ui.card_rings.values()) == len(readings)
        assert_card_refresh_layout(ui)
        size = ui.card_view.bounds().size
        layout = ring_card_layout(size.width, size.height, len(readings))
        assert ui.card_updated.isHidden() == (not card_shows_updated(state, ui.display))
        if not ui.card_updated.isHidden():
            assert abs(F.NSMidY(ui.card_updated.frame()) - layout.footer_center) <= 2
        for reading, detail, center in zip(readings, detail_rings, layout.centers):
            ring = ui.card_rings[reading.kind]
            assert ring.frame().size.width == CARD_RING_SIZE
            assert detail.frame().size.width == DETAIL_RING_SIZE
            assert isclose(F.NSMidX(ring.frame()), center)
            assert ui.card_titles[reading.kind].stringValue() == WINDOW_LABELS[reading.kind]
            assert ui.card_slots[reading.kind].border_width == 0.0
            for indicator in (detail, ring):
                percent = display_remaining(reading.window)
                assert isclose(indicator._fill.strokeEnd(), percent / 100, abs_tol=1e-6), (
                    reading.kind, percent, indicator._fill.strokeEnd())
                assert indicator._fill.isHidden() == (percent == 0)
                assert indicator._headroom == headroom_for_reading(reading, state.alert_threshold_percent)
            value = ui.card_values[reading.kind]
            assert value.stringValue() == reading.value
            assert value.accessibilityLabel().endswith("剩余容量")
            assert isclose(F.NSMidX(value.frame()), F.NSMidX(ring.frame()))
            assert abs(F.NSMidY(value.frame()) - F.NSMidY(ring.frame())) <= 3
            measured = value.attributedStringValue().size()
            assert measured.width <= RING_CARD_VALUE_WIDTH, (reading.value, measured.width)
            assert F.NSMaxY(ui.card_risks[reading.kind].frame()) <= size.height
    compact_frame = ui.card.frame()
    ui.card.setFrame_display_(F.NSMakeRect(compact_frame.origin.x, compact_frame.origin.y, 520, 208), True)
    ui.render(scenarios["stale"])
    assert ui.card_titles["weekly"].frame().size.width == 104
    assert F.NSMidX(ui.card_rings["weekly"].frame()) == 260
    assert_card_refresh_layout(ui)
    capture(ui.card, artifacts / "card-quota-rings-wide.png")
    ui.card.setFrame_display_(compact_frame, True)
    ui.render(edges)

    restored = MonitorUI(FakeMonitor(edges), Storage(storage.data_dir, MemoryKeyring()))
    try:
        restored.create_card()
        assert restored.quota_style == "ring"
        assert restored.card.frame().size.height == RING_CARD_MIN_HEIGHT
        assert not restored.card_rings["weekly"].isHidden()
        restored.show_details()
        height = restored.details.contentView().bounds().size.height
        assert 360 <= height <= RING_DETAIL_MAX_HEIGHT
        capture(restored.details, artifacts / "details-quota-rings-compact.png")
        restored.details.setContentSize_(F.NSMakeSize(520, 500))
        restored.details.orderOut_(None)
        restored.show_details()
        assert restored.details.contentView().bounds().size.height == 500
    finally:
        if restored.details is not None:
            restored.details.orderOut_(None)
        restored.card.orderOut_(None)
        restored.card.close()
        ui.app.setDelegate_(ui.actions)

    ui.open_settings("preferences")
    assert ui.quota_style_popup.titleOfSelectedItem() == "圆环"
    ui.quota_style_popup.selectItemWithTitle_("默认")
    ui.save_button.performClick_(None)
    assert ui.card.contentMinSize().height == CARD_MIN_HEIGHT
    assert ui.card.frame().size.height == RING_CARD_MIN_HEIGHT
    assert all(ring.isHidden() for ring in ui.card_rings.values())
    assert any(isinstance(view, QuotaBar) for view in ui.details_scroll.documentView().subviews())
    assert ui.monitor.refresh_count == refreshes
    ui.close_settings()


def card_hit_test(ui, point):
    native_point = ui.card_view.convertPoint_toView_(point, ui.card_view.superview())
    return ui.card_view.hitTest_(native_point)


def card_refresh_probe_points(ui):
    button = ui.card_refresh_button
    hit = button.hitFrame()
    x, y, width, height = hit.origin.x, hit.origin.y, hit.size.width, hit.size.height
    cx, cy = x + width / 2, y + height / 2
    inside = [
        F.NSMakePoint(cx, cy),
        F.NSMakePoint(x + 0.5, cy), F.NSMakePoint(x + width - 0.5, cy),
        F.NSMakePoint(cx, y + 0.5), F.NSMakePoint(cx, y + height - 0.5),
    ]
    outside = [
        F.NSMakePoint(x - 0.5, cy), F.NSMakePoint(x + width + 0.5, cy),
        F.NSMakePoint(cx, y - 0.5), F.NSMakePoint(cx, y + height + 0.5),
    ]
    # The old implementation exposed this vertically mirrored area instead of the visible button.
    card_height = ui.card_view.bounds().size.height
    outside.append(F.NSMakePoint(cx, card_height - cy))
    for px in (x + 1, x + width - 1):
        for py in (y + 1, y + height - 1):
            inside.append(F.NSMakePoint(px, py))
    for label in (ui.card_updated,) if not ui.card_updated.isHidden() else ():
        bounds = label.frame()
        outside.append(F.NSMakePoint(
            bounds.origin.x + bounds.size.width / 2,
            bounds.origin.y + bounds.size.height / 2,
        ))
    return inside, outside


def assert_card_refresh_layout(ui):
    button = ui.card_refresh_button
    frame = button.frame()
    hit = button.hitFrame()
    size = ui.card_view.bounds().size
    show_text = bool(button.title())
    if show_text:
        assert frame.size.width >= 32 and frame.size.height >= 28
        right = RING_CARD_MARGIN if ui.quota_style == "ring" else 12
        bottom = RING_CARD_FOOTER_INSET if ui.quota_style == "ring" else 8
        assert round(size.width - frame.origin.x - frame.size.width) == right
        assert round(size.height - frame.origin.y - frame.size.height) == bottom
        assert button.alphaValue() == 1.0
    else:
        assert frame.size.width >= 24 and frame.size.height >= 24
        margin = RING_CARD_MARGIN if ui.quota_style == "ring" else 14
        assert round(size.width - frame.origin.x - frame.size.width) == margin
        assert frame.origin.y <= 16
        ui.set_card_hovered(False)
        if not ui.state.is_refreshing:
            assert button.alphaValue() == 0.0
        ui.set_card_hovered(True)
        assert button.alphaValue() == 1.0
        ui.set_card_hovered(False)
    assert hit == frame
    inside, outside = card_refresh_probe_points(ui)
    for point in inside:
        assert card_hit_test(ui, point) == button
    for point in outside:
        assert card_hit_test(ui, point) == ui.card_view
    native_center = ui.card_view.convertPoint_toView_(inside[0], ui.card_view.superview())
    assert native_center.y != inside[0].y
    assert ui.card_view.hitTest_(native_center) == button
    right_resize = F.NSMakePoint(size.width - 2, hit.origin.y + hit.size.height / 2)
    bottom_resize = F.NSMakePoint(hit.origin.x + hit.size.width / 2, size.height - 2)
    assert card_hit_test(ui, right_resize) == ui.card_view
    assert ui.card_view._edges_at(right_resize) == frozenset({"right"})
    assert card_hit_test(ui, bottom_resize) == ui.card_view
    assert ui.card_view._edges_at(bottom_resize) == frozenset({"bottom"})
    corner = F.NSMakePoint(size.width - 2, size.height - 2)
    assert card_hit_test(ui, corner) == ui.card_view
    assert ui.card_view._edges_at(corner) == frozenset({"right", "bottom"})
    if show_text and not ui.card_updated.isHidden():
        assert ui.card_updated.frame().origin.x + ui.card_updated.frame().size.width <= frame.origin.x
    expected_tip = ui.display.action
    assert button.toolTip() == expected_tip
    assert button.view_stringForToolTip_point_userData_(
        button, 0, F.NSMakePoint(0, 0), None,
    ) == expected_tip
    return inside, outside


def click_card_at(ui, point):
    target = card_hit_test(ui, point)
    if target == ui.card_refresh_button:
        target.performClick_(None)
    else:
        assert target == ui.card_view
        event = FakeMouseEvent(ui.card_view.convertPoint_toView_(point, None))
        target.mouseDown_(event)
        target.mouseUp_(event)


def assert_card_refresh_activation(ui, should_refresh):
    inside, outside = assert_card_refresh_layout(ui)
    refresh_count = ui.monitor.refresh_count
    frame = ui.card.frame()
    for point in outside:
        click_card_at(ui, point)
    assert ui.monitor.refresh_count == refresh_count
    assert ui.card.frame().origin == frame.origin and ui.card.frame().size == frame.size
    click_card_at(ui, inside[0])
    assert ui.monitor.refresh_count == refresh_count + int(should_refresh)
    assert ui.card.frame().origin == frame.origin and ui.card.frame().size == frame.size
    assert not ui.details.isVisible()


def assert_details_width(ui):
    document = ui.details_scroll.documentView()
    expected_width = max(1, ui.details_scroll.contentView().bounds().size.width - 24)
    assert abs(document.frame().size.width - expected_width) < 0.01
    content_width = max(1, expected_width - 48)
    for view in document.subviews():
        frame = view.frame()
        assert frame.origin.x >= 0 and F.NSMaxX(frame) <= expected_width + 0.01
        if isinstance(view, QuotaBar):
            assert abs(view.frame().size.width - content_width) < 0.01


def assert_history_width(ui):
    """The history document mirrors the details width contract, and every
    chart's plot width is exactly the inner width minus the y-axis gutter --
    the same number build_chart was handed."""
    document = ui.history_scroll.documentView()
    expected_width = max(1, ui.history_scroll.contentView().bounds().size.width - 24)
    assert abs(document.frame().size.width - expected_width) < 0.01
    content_width = max(1, expected_width - 48)
    for kind, chart in ui._history_charts.items():
        assert abs(chart.frame().size.width - content_width) < 0.01
        assert abs(chart.frame().origin.x - (T.PAGE_INSET + T.GUTTER)) < 0.01
        geometry = ui._history_geometries[kind]
        assert abs(geometry.plot_width - (content_width - Y_AXIS_WIDTH)) < 0.01


def layer_names(chart):
    return [str(layer.name()) for layer in chart.chart_layers()]


def history_table_view(ui, kind):
    """The expanded 数据列表 table for one window, or None when collapsed."""
    for child in ui.history_scroll.documentView().subviews():
        if isinstance(child, A.NSScrollView):
            document = child.documentView()
            if (isinstance(document, A.NSTableView)
                    and str(document.identifier()) == f"history-table-{kind}"):
                return document
    return None


def check_card_interactions_and_resize(ui, storage):
    assert not hasattr(ui, "card_menu_button")
    assert not hasattr(ui, "card_details_button")
    assert ui.make_menu().itemWithTitle_("打开用量详情") is not None
    card_menu = ui.make_menu(include_details=False)
    assert card_menu.itemWithTitle_("打开用量详情") is None
    assert card_menu.itemWithTitle_("立即刷新") is not None
    assert card_menu.itemWithTitle_("显示模式") is not None
    ui.details.orderOut_(None)
    assert_card_refresh_activation(ui, should_refresh=True)
    state = ui.state
    ui.render(replace(state, is_refreshing=True))
    assert not ui.card_refresh_button.isEnabled()
    assert ui.card_refresh_button.accessibilityLabel() == "正在刷新…"
    assert_card_refresh_activation(ui, should_refresh=False)
    ui.render(state)
    assert ui.card_refresh_button.isEnabled()
    assert ui.card_refresh_button.accessibilityLabel() == "立即刷新"
    assert not ui.details.isVisible()
    frame = ui.card.frame()
    current = [F.NSMakePoint(frame.origin.x + 180, frame.origin.y + 80)]
    ui.card_view._mouse_location = lambda: current[0]
    event = FakeMouseEvent(F.NSMakePoint(180, 80))
    ui.card_view.mouseDown_(event)
    ui.card_view.mouseUp_(event)
    assert not ui.details.isVisible()
    for point in (F.NSMakePoint(200, 20), F.NSMakePoint(300, 100), F.NSMakePoint(30, 120)):
        assert card_hit_test(ui, point) == ui.card_view
    assert ui.card_view._edges_at(F.NSMakePoint(0, 0)) == frozenset({"left", "top"})
    assert ui.card_view._edges_at(F.NSMakePoint(383, 132)) == frozenset({"right", "bottom"})
    assert ui.card_view._edges_at(F.NSMakePoint(180, 80)) == frozenset()
    assert ui.card.contentMinSize().width == 320
    assert ui.card.contentMinSize().height == CARD_MIN_HEIGHT

    # Drive the production press/drag/release path from the bottom-right corner.
    visible = ui.card.screen().visibleFrame()
    ui.card.setFrameOrigin_(F.NSMakePoint(
        visible.origin.x + (visible.size.width - frame.size.width) / 2,
        visible.origin.y + (visible.size.height - frame.size.height) / 2,
    ))
    frame = ui.card.frame()
    width = min(520, round(visible.size.width))
    height = min(240, round(visible.size.height))
    current[0] = F.NSMakePoint(frame.origin.x + frame.size.width - 2, frame.origin.y + 2)
    event = FakeMouseEvent(F.NSMakePoint(frame.size.width - 2, 2))
    ui.card_view.mouseDown_(event)
    assert ui.card_view.resize_edges == frozenset({"right", "bottom"})
    current[0] = F.NSMakePoint(current[0].x + width - frame.size.width, current[0].y - height + frame.size.height)
    ui.card_view.mouseDragged_(event)
    ui.card_view.mouseUp_(event)
    resized = ui.card.frame()
    assert round(resized.size.width) == width
    assert round(resized.size.height) == height

    # A center drag still moves rather than resizes, and release persists both geometry fields.
    current[0] = F.NSMakePoint(resized.origin.x + resized.size.width / 2, resized.origin.y + resized.size.height / 2)
    event = FakeMouseEvent(F.NSMakePoint(resized.size.width / 2, resized.size.height / 2))
    ui.card_view.mouseDown_(event)
    assert ui.card_view.resize_edges == frozenset()
    current[0] = F.NSMakePoint(current[0].x + 30, current[0].y + 20)
    ui.card_view.mouseDragged_(event)
    ui.card_view.mouseUp_(event)
    expected = ui.card.frame()
    assert round(expected.origin.x - resized.origin.x) == 30
    assert round(expected.origin.y - resized.origin.y) == 20
    assert round(expected.size.width) == width and round(expected.size.height) == height
    assert storage.load_widget_preferences() == ui.preferences
    assert (ui.preferences.width, ui.preferences.height) == (round(expected.size.width), round(expected.size.height))
    column_widths = {round(view.frame().size.width, 2) for view in ui.card_values.values()}
    assert len(column_widths) == 1
    for view in list(ui.card_values.values()) + [ui.card_title, ui.card_status, ui.card_updated]:
        assert view.frame().origin.x + view.frame().size.width <= ui.card_view.bounds().size.width + 0.01
    assert_card_refresh_layout(ui)
    restored = MonitorUI(FakeMonitor(ui.state), Storage(storage.data_dir, MemoryKeyring()))
    try:
        restored.create_card()
        assert restored.preferences == ui.preferences
        assert restored.card.frame().size.width == expected.size.width
        assert restored.card.frame().size.height == expected.size.height
    finally:
        restored.card.orderOut_(None)
        restored.card.close()
        ui.app.setDelegate_(ui.actions)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--state", choices=states(), default="agent")
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts/macos"))
    # Screenshots are the review artifact for a visual change, and the shell now
    # follows the system appearance, so a run has to say which appearance it
    # proves. "system" leaves it alone; light/dark pin NSApp for the session.
    # View captures never include blur, window shadows or the stock focus ring,
    # so these PNGs prove layout, color and hierarchy only.
    parser.add_argument("--appearance", choices=("system", "light", "dark"), default="system")
    args = parser.parse_args(argv)
    with TemporaryDirectory(prefix="token-monitor-preview-") as temporary:
        storage = Storage(Path(temporary), MemoryKeyring())
        storage.save_credentials(Credentials("preview-ak", "preview-secret"))
        if args.appearance != "system":
            A.NSApplication.sharedApplication().setAppearance_(A.NSAppearance.appearanceNamed_(
                A.NSAppearanceNameAqua if args.appearance == "light"
                else A.NSAppearanceNameDarkAqua))
        ui = MonitorUI(FakeMonitor(states()[args.state]), storage, agent_monitor=FakeAgentMonitor())
        # Deterministic smoke in bare preview AND inside the bundle: never pop
        # a real authorization dialog from a save. Real delivery/authorization
        # is exercised by the manual bundle checklist, not by smoke.
        ui.notifier = SimpleNamespace(
            authorization_status=lambda: "unavailable",
            request_authorization=lambda: None,
            notify=lambda event: None,
            notify_agent=lambda event: None,
        )
        # Hermetic Claude Code target: never read or write a real ~/.claude.
        claude_home = Path(temporary) / "claude-home"
        ui.claude_paths_override = (claude_home / "settings.json",
                                    claude_home / ".claude.json")
        # Hermetic model catalogue: never hit the network. The default stub
        # simulates offline so the static catalogue is preserved throughout the
        # existing checks; the dedicated catalogue section below swaps in a stub
        # that returns new models to prove the in-place refresh.
        def _offline_fetch(base_url, api_key):
            raise ModelCatalogError("离线（smoke 桩）")
        ui._fetch_model_ids = _offline_fetch
        ui.setup()
        ui.show_details()
        failure = []
        # Which focus branch the harness could really exercise, reported in
        # smoke-result.txt so nobody reads the inactive-window case as proof.
        focus_modes = []
        def smoke():
            try:
                args.artifacts.mkdir(parents=True, exist_ok=True)
                if getattr(sys, "frozen", False):
                    import certifi
                    import keyring.backends.macOS as backend
                    import requests
                    import ssl
                    import objc
                    import PIL.Image
                    contents = Path(sys.executable).resolve().parents[1]
                    for module in (certifi, backend, requests, ssl, objc, PIL.Image, sys.modules[__name__]):
                        assert Path(module.__file__).resolve().is_relative_to(contents), module.__file__
                    assert Path(certifi.where()).is_file()
                    assert backend.Keyring.priority > 0
                for name, state in states().items():
                    ui.render(state)
                    assert_status_tone(ui, state, name)
                    ui.details.displayIfNeeded()
                    ui.card.displayIfNeeded()
                    capture(ui.details, args.artifacts / f"details-{name}.png")
                    capture(ui.card, args.artifacts / f"card-{name}.png")
                    assert ui.make_menu().numberOfItems() >= 8
                    progress = [v for v in ui.details_scroll.documentView().subviews() if isinstance(v, QuotaBar)]
                    expected = {w.kind: w for w in state.snapshot.windows} if state.snapshot else {}
                    assert [v.value_percent for v in progress] == [max(0, min(100, expected[k].remaining_percent)) for k in ("five_hour", "weekly", "monthly") if k in expected]
                    assert [v.headroom for v in progress] == [r.headroom for r in ui.display.readings]
                    assert all(v.accessibilityLabel().endswith("剩余容量") for v in progress)
                    assert {k for k, value in ui.card_values.items() if not value.isHidden()} == set(expected)
                    for reading in ui.display.readings:
                        assert ui.card_values[reading.kind].stringValue() == reading.value
                        assert ui.card_risks[reading.kind].stringValue() == reading.risk
                    if name in ("cached", "expired"):
                        assert not ui.card_updated.isHidden()
                        assert ui.card_updated.stringValue().startswith("上次记录")
                        assert not any("预计" in text for text in collect_texts(ui.details_scroll.documentView()))
                    if name == "agent":
                        assert ui.card_updated.isHidden()
                        assert ui.card_status_pill.isHidden()
                    assert ui.card_title.stringValue() == card_title(state)
                    # The status must fit on one line: a frame narrower than the
                    # cell needs wraps it onto a second, clipped line.
                    if not ui.card_status_pill.isHidden():
                        assert ui.card_status.frame().size.width >= ui.card_status.cell().cellSizeForBounds_(
                            F.NSMakeRect(0, 0, 10000, 10000)).width
                    assert_details_width(ui)
                    assert_card_refresh_layout(ui)
                    assert ui.card_refresh_button.isEnabled() == ui.display.action_enabled
                    assert ui.card_refresh_button.accessibilityLabel() == ui.display.action
                    if name == "unconfigured":
                        refreshes = ui.monitor.refresh_count
                        ui.card_refresh_button.performClick_(None)
                        assert ui.settings.isVisible()
                        ui.settings.orderOut_(None)
                        ui.card_refresh_button.keyDown_(SimpleNamespace(charactersIgnoringModifiers=lambda: " "))
                        assert ui.settings.isVisible() and ui.monitor.refresh_count == refreshes
                        ui.settings.orderOut_(None)
                    if name == "error":
                        assert ui.primary_button.title() == "检查凭据"
                    ui.details.setContentSize_(F.NSMakeSize(480, 338))
                    ui.layout_details()
                    ui.render_details_document()
                    assert_details_width(ui)
                    footer = ui.details_footer.frame()
                    visible = ui.details_scroll.documentVisibleRect()
                    assert all(F.NSContainsRect(visible, view.frame())
                               for view in ui.details_scroll.documentView().subviews()
                               if isinstance(view, QuotaBar)), (name, visible)
                    assert footer.origin.y + footer.size.height <= ui.details_root.bounds().size.height
                    assert footer.origin.y >= ui.details_scroll.frame().origin.y + ui.details_scroll.frame().size.height
                    ui.details.displayIfNeeded()
                    capture(ui.details, args.artifacts / f"details-{name}-small.png")
                    ui.details.setContentSize_(F.NSMakeSize(720, 650))
                    ui.layout_details()
                    ui.render_details_document()
                    assert_details_width(ui)
                    ui.details.displayIfNeeded()
                    capture(ui.details, args.artifacts / f"details-{name}-wide.png")
                    ui.details.setContentSize_(F.NSMakeSize(480, 650))
                    ui.layout_details()
                    ui.render_details_document()
                    assert_details_width(ui)
                # Inline details omit verbose filler strings ("仅提供百分比", "暂无速率记录", "未知")
                # and surface reset countdown + exhaustion forecasts directly.
                ui.render(states()["trend"])
                ui.render_details_document()
                texts = collect_texts(ui.details_scroll.documentView())
                assert any("预计" in t and "耗尽" in t for t in texts), texts
                assert any("后重置" in t for t in texts), texts
                assert all("仅提供百分比" not in t and "暂无速率记录" not in t and t != "未知" for t in texts), texts
                ui.render(states()["trend_percent_only"])
                texts = collect_texts(ui.details_scroll.documentView())
                assert all("仅提供百分比" not in t and "Credits" not in t and "AFP" not in t for t in texts), texts

                # --- History window: charts built by the real pure rules ---
                # Layers are asserted by NAME and count, never by reading a
                # backing layer's color (NSViewBackingLayer colors cannot be
                # read back, so color claims are covered indirectly).
                ui.render(states()["history_agent"])
                ui.command("history")
                assert ui.history is not None and ui.history.isVisible()
                assert ui.history.title().endswith("用量历史")
                assert any(str(i.title()) == "用量历史" for i in ui.make_menu().itemArray())
                assert not any(str(i.title()) == "用量历史"
                               for i in ui.make_menu(include_details=False).itemArray())
                assert ui.history_range_control.selectedSegment() == 0
                assert ui.history_range == "24h"
                ui.history_kind_control.keyDown_(SimpleNamespace(
                    charactersIgnoringModifiers=lambda: A.NSRightArrowFunctionKey))
                assert set(ui._history_charts) == {"weekly"}
                ui.history_kind_control.keyDown_(SimpleNamespace(
                    charactersIgnoringModifiers=lambda: A.NSLeftArrowFunctionKey))
                kinds = {w.kind for w in ui.state.snapshot.windows}
                assert set(ui._history_charts) == {"five_hour"}
                chart = ui._history_charts["five_hour"]
                geometry = ui._history_geometries["five_hour"]
                # The UI wired the pure module with exactly the state's data.
                history_now = ui.history_end
                assert geometry == build_chart(
                    ui.state.history, "five_hour", now=history_now, range_key="24h",
                    plot_width=chart.frame().size.width - Y_AXIS_WIDTH,
                    alert_threshold_percent=ui.state.alert_threshold_percent, plan_type="agent_plan")
                assert len(geometry.cycles) >= 2, "36h of sawtooth must cut cycles"
                names = layer_names(chart)
                assert sum(1 for n in names if n.startswith("series-")) == len(geometry.cycles)
                assert sum(1 for n in names if n.startswith("area-")) == len(geometry.cycles)
                assert {"grid-0", "grid-50", "grid-100", "threshold",
                        "endpoint", "crosshair"} <= set(names)
                crosshair = next(l for l in chart.chart_layers()
                                 if str(l.name()) == "crosshair")
                assert crosshair.isHidden()
                assert "5 小时" in chart.accessibilityLabel()
                ui.history.displayIfNeeded()
                capture(ui.history, args.artifacts / "history-agent.png")
                # Tooltip: value leads, absolutes only when reported, snap.
                sample = geometry.samples[len(geometry.samples) // 2]
                x = x_scale(sample.queried_at, geometry.range_start,
                            geometry.range_end, geometry.plot_width)
                lines = chart.tooltip_lines_at(x)
                assert lines[0].startswith("剩余") and f"已用 {sample.used_percent:.1f}%" in lines[0]
                assert any("AFP" in line for line in lines)
                assert chart.tooltip_lines_at(x - 0.1)[0] == lines[0]
                assert chart.tooltip_lines_at(-1) is None
                chart.show_tooltip_at(x)
                assert not crosshair.isHidden()
                assert chart._tooltip is not None
                chart.hide_tooltip()
                assert crosshair.isHidden() and chart._tooltip is None
                # Range switch rescopes everything below the selector.
                ui.history_range_control.setSelectedSegment_(3)
                ui.command("history-range")
                assert ui.history_range == "90d"
                g90 = ui._history_geometries["five_hour"]
                assert g90.range_end - g90.range_start == timedelta(days=90)
                assert len(g90.x_ticks) == 7
                assert ui._history_charts["five_hour"].tooltip_lines_at(0) is None
                assert len(g90.rows) <= (int(g90.plot_width / 2) + 1) * len(g90.cycles)
                ui.history.displayIfNeeded()
                capture(ui.history, args.artifacts / "history-agent-90d.png")
                ui.history_range_control.setSelectedSegment_(0)
                ui.command("history-range")
                # Table twin: every bucket row reachable without hover.
                ui.command("history-table:five_hour")
                assert "five_hour" in ui.history_table_expanded
                table = history_table_view(ui, "five_hour")
                assert table is not None
                g = ui._history_geometries["five_hour"]
                assert table.numberOfRows() == g.sample_count
                assert len(table.tableColumns()) == 4
                source = table.dataSource()
                assert source.tableView_objectValueForTableColumn_row_(
                    table, table.tableColumns()[0], 0) == history_table_time(g.rows[0].queried_at)
                assert source.tableView_objectValueForTableColumn_row_(
                    table, table.tableColumns()[1], 0) == f"{100 - g.latest.used_percent:.1f}%"
                ui.history.displayIfNeeded()
                capture(ui.history, args.artifacts / "history-agent-table.png")
                ui.command("history-table:five_hour")
                assert history_table_view(ui, "five_hour") is None
                # Percent-only plan: one monthly chart, never an absolute.
                ui.render(states()["history_percent_only"])
                assert set(ui._history_charts) == {"monthly"}
                po = ui._history_geometries["monthly"]
                po_chart = ui._history_charts["monthly"]
                assert not po.has_absolute
                s = po.samples[-1]
                px = x_scale(s.queried_at, po.range_start, po.range_end, po.plot_width)
                po_lines = po_chart.tooltip_lines_at(px)
                assert len(po_lines) == 2
                assert all("额度" not in l and "AFP" not in l for l in po_lines)
                ui.command("history-table:monthly")
                po_table = history_table_view(ui, "monthly")
                assert po_table is not None and len(po_table.tableColumns()) == 3
                ui.command("history-table:monthly")
                ui.history.displayIfNeeded()
                capture(ui.history, args.artifacts / "history-percent-only.png")
                # Empty / thin / unconfigured states stay honest.
                offline = states()["history_agent"]
                rows = offline.history[-3:]
                failed_at = rows[-1].queried_at + timedelta(minutes=15)
                ui.render(replace(offline, snapshot=None, history=rows, status="error",
                                  error="离线", last_attempt_at=failed_at))
                assert set(ui._history_charts) == {"five_hour"}
                assert "最近查询失败：离线" in collect_texts(ui.history_scroll.documentView())
                assert format_datetime(rows[-1].queried_at) in ui.history_context.stringValue()
                ui.toggle_history_table("five_hour")
                assert history_table_view(ui, "five_hour").numberOfRows() == 3
                capture(ui.history, args.artifacts / "history-offline.png")
                ui.toggle_history_table("five_hour")

                ui.render(states()["history_empty"])
                assert ui._history_charts == {}
                assert any("尚无历史记录" in t
                           for t in collect_texts(ui.history_scroll.documentView()))
                ui.history.displayIfNeeded()
                capture(ui.history, args.artifacts / "history-empty.png")
                ui.render(states()["history_thin"])
                assert any("记录不足" in t
                           for t in collect_texts(ui.history_scroll.documentView()))
                assert set(ui._history_charts) == {"five_hour"}
                ui.render(states()["unconfigured"])
                assert any("请先连接账号" in t
                           for t in collect_texts(ui.history_scroll.documentView()))
                # Responsive width, scroll preservation, refresh hold.
                ui.render(states()["history_agent"])
                ui.toggle_history_table("five_hour")
                ui.history_scroll.contentView().scrollToPoint_(F.NSMakePoint(0, 100))
                ui.render(states()["history_agent"])
                assert ui.history_scroll.contentView().bounds().origin.y == 100
                ui.history.setContentSize_(F.NSMakeSize(720, 640))
                ui.layout_history()
                ui.render_history_document()
                assert_history_width(ui)
                ui.history.setContentSize_(F.NSMakeSize(HISTORY_WIDTH, HISTORY_MIN_HEIGHT))
                ui.layout_history()
                ui.render_history_document()
                assert_history_width(ui)
                footer = ui.history_footer.frame()
                assert footer.origin.y + footer.size.height <= ui.history_root.bounds().size.height
                assert footer.origin.y >= (ui.history_scroll.frame().origin.y
                                           + ui.history_scroll.frame().size.height)
                ui.history.setContentSize_(F.NSMakeSize(HISTORY_WIDTH, HISTORY_HEIGHT))
                ui.layout_history()
                ui.render_history_document()
                assert_history_width(ui)
                ui.render(replace(states()["history_agent"], is_refreshing=True))
                assert set(ui._history_charts) == {"five_hour"}, "refresh must hold, not blank"
                assert ui.history_refresh_button.title() == "正在刷新…"
                assert not ui.history_refresh_button.isEnabled()
                # Close hides the reusable window; the menu reopens it.
                assert not ui.actions.windowShouldClose_(ui.history)
                assert not ui.history.isVisible()
                ui.command("history")
                assert ui.history.isVisible()
                ui.history.orderOut_(None)

                # The configured threshold drives the same tone path: 25%
                # remaining is healthy at the default 10, low at 30.
                agent = states()["agent"]
                threshold_state = replace(
                    agent, alert_threshold_percent=30,
                    snapshot=replace(agent.snapshot, windows=(
                        QuotaWindow("five_hour", 75,
                                    datetime.now(UTC) + timedelta(hours=4), 100, 75),)),
                )
                ui.render(threshold_state)
                assert_status_tone(ui, threshold_state, "threshold-30")
                assert ui.card_risks["five_hour"].stringValue() == "偏低"
                default_state = replace(threshold_state, alert_threshold_percent=10)
                ui.render(default_state)
                assert_status_tone(ui, default_state, "threshold-10")
                assert ui.card_risks["five_hour"].stringValue() == ""
                ui.render(states()["long"])
                ui.details_scroll.contentView().scrollToPoint_(F.NSMakePoint(0, 120))
                ui.details.makeFirstResponder_(ui.settings_button)
                before_focus = ui.details.firstResponder()
                ui.render(states()["long"])
                assert ui.details_scroll.contentView().bounds().origin.y == 120
                assert ui.details.firstResponder() == before_focus
                ui.details.setContentSize_(F.NSMakeSize(720, 650))
                ui.layout_details()
                ui.render_details_document()
                assert_details_width(ui)
                view = ui.details_scroll.contentView()
                maximum = max(0, ui.details_scroll.documentView().frame().size.height - view.bounds().size.height)
                wide_offset = view.bounds().origin.y
                assert abs(wide_offset - min(120, maximum)) < 1
                assert ui.details.firstResponder() == before_focus
                ui.details.setContentSize_(F.NSMakeSize(480, 650))
                ui.layout_details()
                ui.render_details_document()
                assert abs(ui.details_scroll.contentView().bounds().origin.y - wide_offset) < 1
                assert ui.details.firstResponder() == before_focus
                ui.render(states()["agent"])
                check_card_interactions_and_resize(ui, storage)
                ui.card.displayIfNeeded()
                capture(ui.card, args.artifacts / "card-resized.png")
                resized_frame = ui.card.frame()
                ui.card.setFrame_display_(F.NSMakeRect(
                    resized_frame.origin.x, resized_frame.origin.y, 320, CARD_MIN_HEIGHT,
                ), True)
                assert_card_refresh_layout(ui)
                ui.card.displayIfNeeded()
                capture(ui.card, args.artifacts / "card-minimum.png")
                ui.card.setFrame_display_(resized_frame, True)
                ui.open_settings()
                assert ui.settings.isVisible()
                capture(ui.settings, args.artifacts / "settings.png")
                settings_size = ui.settings.contentView().bounds().size
                ui.settings.setContentSize_(F.NSMakeSize(SETTINGS_WIDTH, SETTINGS_MIN_HEIGHT))
                ui.layout_settings()
                assert_centered_field(ui, "region", "cn-beijing")
                assert_centered_field(ui, "ak", "示例 Key-id")
                assert_centered_field(ui, "sk", "preview-key")
                assert_centered_field(ui, "sk", "")
                ui.settings.setContentSize_(settings_size)
                ui.show_settings_page("preferences")
                # Alert group: controls exist, the bundle guard reports honestly
                # in preview, and a bad threshold is a field error that keeps
                # the dialog open with focus on the offending row.
                assert ui.alert_enabled_button is not None
                assert "alert_threshold" in ui.fields
                texts = collect_texts(ui.settings_root)
                assert any("当前运行方式不支持系统通知" in t for t in texts), texts
                assert ui.field_wells["interval"].frame().size.width == T.NUMERIC_FIELD_WIDTH
                assert_centered_field(ui, "interval", "15")
                capture(ui.settings, args.artifacts / "settings-preferences.png")
                ui.fields["alert_threshold"].setStringValue_("0")
                ui.save_settings()
                assert ui.settings.isVisible()
                assert ui.setting_error.stringValue() == "阈值必须在 1–99 之间"
                assert ui.settings.firstResponder() == ui.fields["alert_threshold"].currentEditor()
                ui.fields["alert_threshold"].setStringValue_("10")
                ui.show_settings_page("account")
                ui.toggle_credential_help()
                assert not ui.help_text.isHidden()
                original_size = ui.settings.contentView().bounds().size
                for help_width in (720, SETTINGS_WIDTH):
                    ui.settings.setContentSize_(F.NSMakeSize(help_width, original_size.height))
                    ui.layout_settings()
                    frame = ui.help_text.frame()
                    ui.settings_body.scrollRectToVisible_(frame)
                    assert F.NSContainsRect(ui.settings_body.visibleRect(), frame), frame
                    assert frame.size.width > SETTINGS_WIDTH * 0.75
                    assert F.NSMaxY(ui.help_button.frame()) <= frame.origin.y
                    assert F.NSMaxY(ui.field_wells["region"].frame()) <= ui.help_button.frame().origin.y
                    assert F.NSContainsRect(ui.credential_card.frame(), frame), frame
                capture(ui.settings, args.artifacts / "settings-help.png")
                ui.toggle_credential_help()
                ui.fields["sk"].setStringValue_("")
                ui.save_settings()
                assert ui.settings.isVisible()
                assert storage.load_credentials().secret_access_key == "preview-secret"
                ui.monitor.finish_query()
                ui.drain_events()
                assert not ui.settings.isVisible()
                storage._keyring.values.clear()
                ui.open_settings()
                assert ui.existing is None
                ui.save_settings()
                assert ui.setting_error.stringValue() == "请填写 AccessKey ID"
                # The message must read as an error. Ordering matters: the label
                # is built in the error tone, so a first failure proves nothing
                # about a writer that skips the tone. Show a success note first,
                # then fail -- save_settings used to set the string directly and
                # would render this error in success green.
                ui.show_form_message("已写入 Claude 配置", "ok")
                assert srgb(ui.setting_error.textColor()) == srgb(T.tone("ok"))
                ui.save_settings()
                assert srgb(ui.setting_error.textColor()) == srgb(T.tone("error")), (
                    "error kept the previous message's tone",
                    srgb(ui.setting_error.textColor()))
                assert ui.settings.firstResponder() == ui.fields["ak"].currentEditor()
                # Inputs are borderless on purpose, so the focus cue lives on the
                # well that is the visible row: ring on the focused row, none on
                # any other. This replaces the stock bezel's own highlight.
                focus_modes.append(assert_focus_matches_key_state(ui))
                assert_ring_drawn(ui, "ak")
                ui.fields["ak"].setStringValue_("test-ak")
                ui.save_settings()
                assert ui.fields["ak"].stringValue() == "test-ak"
                assert ui.setting_error.stringValue() == "首次连接请填写 Secret AccessKey"
                assert ui.settings.firstResponder() == ui.fields["sk"].currentEditor()
                # The ring follows a focus move the code asked for, not just a click.
                focus_modes.append(assert_focus_matches_key_state(ui))
                assert_ring_drawn(ui, "sk")
                capture(ui.settings, args.artifacts / "settings-first-use.png")
                # Provider switching: rebuild is deferred, regions are revalidated
                # and each provider owns its own vault entries.
                ui.settings.orderOut_(None)
                ui.open_settings()
                assert [i.title() for i in ui.provider_popup.itemArray()] == ["火山方舟", "阿里云百炼"]
                assert ui.settings_provider == "volcengine"
                assert ui.fields["region"].stringValue() == "cn-beijing"
                ui.fields["region"].setStringValue_("cn-shanghai")
                # Alert choices are provider-independent and must survive the
                # rebuild exactly like region and interval do.
                ui.fields["alert_threshold"].setStringValue_("25")
                ui.alert_reset_button.setState_(A.NSControlStateValueOn)
                ui.show_settings_page("preferences")
                ui.save_settings()
                ui.show_settings_page("account")
                ui.provider_popup.selectItemAtIndex_(1)
                ui.provider_changed()
                assert ui.settings_provider == "volcengine", "rebuild must not be synchronous"
                ui.flush_settings_rebuild()
                assert ui.settings_provider == "bailian"
                assert ui.fields["region"].stringValue() == "cn-beijing"
                assert ui.fields["alert_threshold"].stringValue() == "25"
                assert ui.alert_reset_button.state() == A.NSControlStateValueOn
                assert ui.fields["ak"].accessibilityLabel() == "阿里云 AccessKey ID"
                assert ui.existing is None and ui.fields["ak"].stringValue() == ""
                capture(ui.settings, args.artifacts / "settings-bailian.png")
                ui.fields["ak"].setStringValue_("LTAI-preview")
                ui.fields["sk"].setStringValue_("bailian-secret")
                ui.save_settings()
                assert ui.settings.isVisible() and not ui.save_button.isEnabled()
                ui.monitor.finish_query(error="鉴权失败，请检查 AK/SK。")
                ui.drain_events()
                assert ui.settings.isVisible() and ui.save_button.isEnabled()
                assert ui.setting_error.stringValue().startswith("已保存，查询失败")
                assert ui.fields["ak"].stringValue() == "LTAI-preview"
                capture(ui.settings, args.artifacts / "settings-query-failed.png")
                ui.save_settings()
                ui.monitor.finish_query()
                ui.drain_events()
                assert not ui.settings.isVisible()
                saved = storage.load_settings()
                assert (saved.provider, saved.region) == ("bailian", "cn-beijing")
                assert saved.alert == AlertSettings(threshold_percent=25, notify_on_reset=True)
                assert storage.load_credentials("bailian") == Credentials("LTAI-preview", "bailian-secret")
                # Saving Bailian credentials must not touch the Volcengine entries.
                assert {name for _, name in storage._keyring.values} == {
                    "bailian_credentials"}
                assert "bailian-secret" not in storage.config_path.read_text(encoding="utf-8")

                # --- Claude Code hookup, confined to the temp claude home ---
                settings_target = claude_home / "settings.json"
                ui.settings.orderOut_(None)
                ui.open_settings("claude")
                assert ui.save_button.superview() == ui.settings_footer
                assert ui.save_button.identifier() == "apply-claude" and not ui.save_button.keyEquivalent()
                assert ui.claude_advanced_body.isHidden()
                assert ui.claude_advanced_button.nextKeyView() == ui.cancel_button
                capture(ui.settings, args.artifacts / "settings-claude-default.png")
                assert_centered_field(ui, "base_url", "https://preview.example/" + "long-path/" * 13,
                                      scrolls=True)
                catalog = get_provider("bailian").claude_models
                titles = [item.title() for item in ui.model_popup.itemArray()]
                assert titles == [option.label for option in catalog] + ["自定义模型 ID…"]
                assert ui.fields["base_url"].stringValue() == ""      # nothing live yet
                assert ui.fields["api_key"].stringValue() == ""
                ui.model_popup.selectItemAtIndex_(1)                  # qwen3.8-max
                ui.fields["api_key"].setStringValue_("sk-sp-preview")
                ui.fields["auto_model"].setStringValue_("invalid model id")
                ui.save_button.performClick_(None)
                assert not settings_target.exists()
                assert not ui.claude_advanced_body.isHidden()
                assert ui.settings.firstResponder() == ui.fields["auto_model"].currentEditor()
                well = ui.field_wells["auto_model"]
                assert F.NSContainsRect(ui.settings_scroll.documentVisibleRect(),
                                       well.convertRect_toView_(well.bounds(), ui.settings_body))
                assert ui.claude_advanced_button.nextKeyView() == ui.auto_popup
                assert ui.fields["auto_model"].stringValue() == "invalid model id"
                capture(ui.settings, args.artifacts / "settings-claude-advanced.png")
                ui.claude_advanced_button.keyDown_(key_event(ui.settings, " ", 49))
                assert ui.claude_advanced_body.isHidden()
                assert ui.claude_advanced_button.nextKeyView() == ui.cancel_button
                assert ui.fields["auto_model"].stringValue() == "invalid model id"
                ui.fields["auto_model"].setStringValue_("")
                ui._confirm_override = True
                ui.save_button.performClick_(None)
                ui._confirm_override = None
                assert not ui.claude_feedback_scroll.isHidden()
                assert F.NSMaxY(ui.claude_feedback_scroll.frame()) < ui.save_button.frame().origin.y
                written = json.loads(settings_target.read_text(encoding="utf-8"))
                assert written["env"]["ANTHROPIC_MODEL"] == "qwen3.8-max"
                assert written["env"]["ANTHROPIC_BASE_URL"] == (
                    "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic")
                assert written["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-sp-preview"
                assert written["model"] == "qwen3.8-max"
                # No alias existed on a fresh file, so every tier got filled.
                assert written["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "qwen3.8-max"
                # Unselected subagent on a fresh file backfills the main model.
                assert written["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.8-max"
                assert ui.subagent_popup.indexOfSelectedItem() == 0
                assert storage.load_inference_key("bailian") == "sk-sp-preview"
                assert "sk-sp-preview" not in storage.claude_path.read_text(encoding="utf-8")
                assert json.loads((claude_home / ".claude.json").read_text("utf-8"))[
                    "hasCompletedOnboarding"] is True
                capture(ui.settings, args.artifacts / "settings-claude.png")
                ui.show_claude_message("\n".join(str(i) + " 写入状态" for i in range(18)), "warning")
                feedback = ui.claude_feedback_scroll
                assert feedback.documentView().frame().size.height > feedback.documentVisibleRect().size.height
                assert F.NSMaxY(feedback.frame()) < ui.save_button.frame().origin.y
                ui.show_settings_page("preferences")
                assert feedback.isHidden()

                # Re-apply against a hand-tuned live config: the opus alias is
                # what actually selects the model, and everything else survives.
                hand_tuned = {
                    "env": {
                        "ANTHROPIC_BASE_URL": "https://token-plan.maas.qianwenaiapi.com/apps/anthropic",
                        "ANTHROPIC_MODEL": "auto",
                        "ANTHROPIC_DEFAULT_SONNET_MODEL": "qwen3.8-flash",
                        "ANTHROPIC_DEFAULT_OPUS_MODEL": "qwen3.8-max",
                        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "983616",
                    },
                    "permissions": {"deny": ["WebSearch"]},
                    "model": "opus",
                }
                settings_target.write_text(json.dumps(hand_tuned), encoding="utf-8")
                ui.settings.orderOut_(None)
                ui.open_settings("claude")
                # Prefill comes from the live file, so a proxy host is never reset.
                assert ui.fields["base_url"].stringValue().endswith("qianwenaiapi.com/apps/anthropic")
                assert titles[ui.model_popup.indexOfSelectedItem()].startswith("auto")
                assert ui.fields["api_key"].stringValue() == ""       # token not surfaced
                assert ui.inference_key == "sk-sp-preview"
                ui.model_popup.selectItemAtIndex_(1)
                ui._confirm_override = True
                ui.apply_claude_config()
                ui._confirm_override = None
                merged = json.loads(settings_target.read_text(encoding="utf-8"))
                assert merged["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "qwen3.8-max"
                assert merged["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "qwen3.8-flash"
                assert merged["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "983616"
                assert merged["permissions"] == {"deny": ["WebSearch"]}
                assert merged["env"]["ANTHROPIC_BASE_URL"].endswith("qianwenaiapi.com/apps/anthropic")
                assert any(p.name.startswith("settings.json.bak.") for p in claude_home.iterdir())
                # hand_tuned carried no subagent key, so it was backfilled too.
                assert merged["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.8-max"

                # An explicit subagent choice overrides the backfill/preserve rule.
                known_ids = [o.id for o in ui._claude_options]
                ui.subagent_popup.selectItemAtIndex_(1 + known_ids.index("qwen3.6-flash"))
                ui._confirm_override = True
                ui.apply_claude_config()
                ui._confirm_override = None
                chosen = json.loads(settings_target.read_text(encoding="utf-8"))
                assert chosen["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.6-flash"
                # Returning to "default" preserves the now hand-set value.
                ui.subagent_popup.selectItemAtIndex_(0)
                ui._confirm_override = True
                ui.apply_claude_config()
                ui._confirm_override = None
                kept = json.loads(settings_target.read_text(encoding="utf-8"))
                assert kept["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.6-flash"

                # A pending provider switch must not tear down the form mid-write.
                ui._applying_claude = True
                ui._settings_dirty = "claude"
                ui.claude_provider_popup.selectItemAtIndex_(0)
                ui.flush_settings_rebuild()
                assert ui._settings_dirty == "claude"
                assert ui.claude_provider == "bailian"
                ui._applying_claude = False
                ui._settings_dirty = None

                # Ark: unverified endpoint is warned about and never guessed.
                ui.settings.orderOut_(None)
                ui.open_settings("claude")
                ui.claude_provider_popup.selectItemAtIndex_(0)
                ui.provider_changed("claude")
                ui.flush_settings_rebuild()
                assert ui.claude_provider == "volcengine"
                # With Bailian still monitoring, Ark needs its own endpoint choice.
                assert ui.settings_provider == "bailian" and ui.fields["base_url"].stringValue() == ""
                assert ui.fields["model"].stringValue() == "qwen3.8-max"
                assert ui.ark_plan_popup.numberOfItems() == 3
                before_bytes = settings_target.read_bytes()
                # No Ark inference key is known, so the write is refused instead
                # of shipping the Bailian key to another provider's endpoint.
                ui.ark_plan_popup.selectItemAtIndex_(1)
                ui.command("ark-plan")
                ui._confirm_override = True
                ui.apply_claude_config()
                ui._confirm_override = None
                assert "API Key" in ui.setting_error.stringValue()
                assert settings_target.read_bytes() == before_bytes
                # Clearing the URL requires a plan choice or a custom proxy.
                ui.fields["base_url"].setStringValue_("")
                ui.fields["api_key"].setStringValue_("ark-preview-key")
                ui._confirm_override = True
                ui.apply_claude_config()
                ui._confirm_override = None
                assert "Anthropic" in ui.setting_error.stringValue()
                assert settings_target.read_bytes() == before_bytes
                for index, suffix in ((1, "/api/plan"), (2, "/api/coding")):
                    ui.ark_plan_popup.selectItemAtIndex_(index)
                    ui.command("ark-plan")
                    ui._confirm_override = True
                    ui.apply_claude_config()
                    ui._confirm_override = None
                    written = json.loads(settings_target.read_text())
                    assert written["env"]["ANTHROPIC_BASE_URL"] == "https://ark.cn-beijing.volces.com" + suffix
                capture(ui.settings, args.artifacts / "settings-ark.png")

                # --- Live model catalogue, driven offline through the real path ---
                # Activate a Bailian document with automatic fetching suspended.
                auto_fetch = ui._maybe_auto_fetch
                ui._maybe_auto_fetch = lambda provider: None
                ui._build_claude_page("bailian", storage.load_settings())
                ui.show_settings_page("claude")
                ui._maybe_auto_fetch = auto_fetch
                assert ui.claude_provider == "bailian"
                assert ui.model_refresh_button is not None
                static_titles = [item.title() for item in ui.model_popup.itemArray()]
                assert "qwen4-max" not in static_titles
                # Select a curated model so we can prove the selection survives.
                known_static = [o.id for o in ui._claude_options]
                ui.model_popup.selectItemAtIndex_(known_static.index("qwen3.8-max"))
                # A successful fetch adds new models. Drive the worker synchronously
                # (it uses the injectable transport) so the smoke never depends on
                # thread timing, then drain on the main thread exactly as tick_ does.
                ui._fetch_model_ids = lambda base_url, api_key: (
                    "auto", "qwen3.8-max", "qwen3.8-flash", "qwen4-max", "qwen4-flash")
                ui._fetch_models_worker(
                    "bailian",
                    "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic",
                    "sk-sp-preview")
                ui.drain_model_catalog()
                titles = [item.title() for item in ui.model_popup.itemArray()]
                assert "qwen4-max" in titles and "qwen4-flash" in titles
                assert ui.model_status_label.stringValue().startswith("已在线更新")
                known_now = [o.id for o in ui._claude_options]
                assert known_now[ui.model_popup.indexOfSelectedItem()] == "qwen3.8-max"
                assert "qwen4-max" in storage.load_model_catalog("bailian")
                # Bring the model dropdown into view so the capture proves the new
                # models render, not just the refresh row above the fold.
                ui.reveal_setting(ui.model_popup)
                ui.settings.displayIfNeeded()
                capture(ui.settings, args.artifacts / "settings-models-live.png")
                # A selected model the plan retires is demoted to the custom field.
                ui.model_popup.selectItemAtIndex_(known_now.index("qwen3.8-flash"))
                ui._fetch_model_ids = lambda base_url, api_key: ("auto", "qwen3.8-max", "qwen4-max")
                ui._fetch_models_worker(
                    "bailian",
                    "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic",
                    "sk-sp-preview")
                ui.drain_model_catalog()
                assert ui.fields["model"].stringValue() == "qwen3.8-flash"
                # Manual refresh with no key warns instead of fetching.
                saved_key = ui.inference_key
                ui.inference_key = None
                ui._claude_key_drafts.clear()
                ui.fields["api_key"].setStringValue_("")
                ui.refresh_models()
                assert "API Key" in ui.model_status_label.stringValue()
                ui.inference_key = saved_key
                ui._fetch_model_ids = _offline_fetch

                # --- window geometry: capped height, width that actually follows ---
                height = ui.settings.contentView().bounds().size.height
                assert 480 <= height <= SETTINGS_MAX_HEIGHT + 1, height
                assert ui.settings_body.frame().size.height > (
                    ui.settings_scroll.contentView().bounds().size.height), "form must be scrollable"
                # The visible row is its input well; the text view is inset
                # inside it, so the left-inset and width checks land on the well
                # and the field-to-well relationship is checked separately.
                row = ui.field_wells["base_url"]
                pad = T.WELL_PAD_X
                narrow = ui.fields["base_url"].frame().size.width
                ui.settings.setContentSize_(F.NSMakeSize(720, SETTINGS_MAX_HEIGHT))
                ui.layout_settings()
                wide = ui.fields["base_url"].frame().size.width
                assert wide > narrow + 100, (narrow, wide)
                assert row.frame().origin.x == 24
                assert abs(row.frame().size.width - (wide + 2 * pad)) < 1
                footer = ui.settings_footer.frame()
                save = ui.save_button.frame()
                assert abs(footer.size.width - (save.origin.x + save.size.width) - 24) < 1
                cancel = ui.cancel_button.frame()
                assert abs(save.origin.x - 12 - (cancel.origin.x + cancel.size.width)) < 1
                ui.settings.setContentSize_(F.NSMakeSize(SETTINGS_WIDTH, height))
                ui.layout_settings()
                assert abs(ui.fields["base_url"].frame().size.width - narrow) < 1

                # --- provider round trip must not discard typed Claude input ---
                ui.claude_provider_popup.selectItemAtIndex_(1)
                ui.provider_changed("claude")
                ui.flush_settings_rebuild()
                assert ui.claude_provider == "bailian"
                existing = json.loads(settings_target.read_text(encoding="utf-8"))
                existing["env"]["CLAUDE_CODE_AUTO_MODE_MODEL"] = "qwen3.8-flash"
                existing["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] = "qwen3.6-flash"
                settings_target.write_text(json.dumps(existing), encoding="utf-8")
                ui.auto_popup.selectItemAtIndex_(0)
                ui.subagent_popup.selectItemAtIndex_(0)
                ui.fields["auto_model"].setStringValue_("")
                ui.fields["subagent_model"].setStringValue_("")
                ui.fields["base_url"].setStringValue_("https://typed.example/apps/anthropic")
                ui.fields["model"].setStringValue_("qwen-new")
                ui.fields["api_key"].setStringValue_("sk-sp-draft")
                ui.claude_provider_popup.selectItemAtIndex_(0)
                ui.provider_changed("claude")
                ui.flush_settings_rebuild()
                assert ui.claude_provider == "volcengine"
                ui.claude_provider_popup.selectItemAtIndex_(1)
                ui.provider_changed("claude")
                ui.flush_settings_rebuild()
                assert ui.fields["base_url"].stringValue() == "https://typed.example/apps/anthropic"
                assert ui.fields["model"].stringValue() == "qwen-new"
                assert ui.auto_popup.indexOfSelectedItem() == 0
                assert ui.subagent_popup.indexOfSelectedItem() == 0
                assert ui.fields["auto_model"].stringValue() == ""
                assert ui.fields["subagent_model"].stringValue() == ""
                # The key is never echoed back into the field, yet it is remembered:
                # the label says so, and an apply with a blank field still writes it.
                assert ui.fields["api_key"].stringValue() == ""
                assert any("推理 API Key（已保存" in text for text in collect_texts(ui.settings.contentView()))
                ui._confirm_override = True
                ui.apply_claude_config()
                ui._confirm_override = None
                written = json.loads(settings_target.read_text(encoding="utf-8"))
                assert written["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-sp-draft"
                assert written["env"]["ANTHROPIC_MODEL"] == "qwen-new"
                assert written["env"]["ANTHROPIC_BASE_URL"] == "https://typed.example/apps/anthropic"
                assert written["env"]["CLAUDE_CODE_AUTO_MODE_MODEL"] == "qwen3.8-flash"
                assert written["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.6-flash"
                # Drafts persisted to disk must stay secret-free.
                for path in (storage.claude_path, storage.config_path):
                    assert "sk-sp-draft" not in path.read_text(encoding="utf-8")
                capture(ui.settings, args.artifacts / "settings-restored.png")

                ui.toggle_card()
                assert not ui.card.isVisible()
                ui.toggle_card()
                assert ui.card.isVisible()
                ui.toggle_topmost()
                assert ui.card.level() == A.NSNormalWindowLevel
                check_card_modes(ui, storage)
                ui.preferences = replace(ui.preferences, x=-100000, y=-100000)
                ui.position_card()
                ui.clamp_and_save_card()
                assert storage.load_widget_preferences() == ui.preferences
                ui.show_details()
                ui.details.sendEvent_(key_event(ui.details, "\x1b", 53))
                assert not ui.details.isVisible()
                ui.show_details()
                ui.details.performClose_(None)
                assert not ui.details.isVisible()
                check_quota_rings(ui, storage, args.artifacts)
                check_agent_indicators(ui, storage, args.artifacts)
                check_metered_ui(ui, storage, args.artifacts)
                assert "winreg" not in __import__("sys").modules
                # Explicit UTF-8: inside the py2app bundle the preferred
                # encoding is ASCII, and the report carries non-ASCII copy.
                (args.artifacts / "smoke-result.txt").write_text(
                    f"PASS: appearance={args.appearance} (captures never include blur, window shadows or the stock focus ring)\n"
                    + f"NOTE: focus-ring end-to-end branch exercised = {sorted(set(focus_modes)) or 'none'}"
                      " (key-window lighting needs the on-display check)\n"
                    + f"PASS: {len(states())} fake states across both providers, capped/scrollable settings window with width-following footer, default/small/wide responsive windows, remaining progress and AX labels, focus/scroll preservation, settings validation/help, card refresh button, click/move/resize gestures and no details buttons, geometry preferences, desktop/floating modes and menus, hidden/visible restart, shutdown\n"
                    + "PASS: history window — menu entry/exclusion, per-cycle line+area layers against the real pure rules, grid/threshold/endpoint/crosshair by layer name, tooltip value-first honesty (percent-only never gains absolutes), 24h/90d range rescope, table twin rows/columns and collapse, empty/thin/unconfigured copy, width-following charts, scroll preservation, refresh hold, close/reopen\n"
                    + "PASS: centered native field/editor, long URL scrolling, padded hit targets, collapsed Claude options and validation focus, pinned write feedback, Escape and titlebar close\n"
                    + "PASS: quota style save, retry, cancel, restart, ring values, minimum card layout and details focus\n"
                    + ("PASS: bundled runtime, certificates and Keychain backend imports\n" if getattr(sys, "frozen", False) else ""),
                    encoding="utf-8")
                print("Native macOS smoke checks passed", flush=True)
            except BaseException as exc:
                import traceback
                traceback.print_exc()
                failure.append(exc)
            finally:
                ui.shutdown()
                ui.app.stop_(None)
                # Wake NSApplication.run so stop takes effect immediately.
                event = A.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                    A.NSEventTypeApplicationDefined, F.NSMakePoint(0, 0), 0, 0, 0, None, 0, 0, 0)
                ui.app.postEvent_atStart_(event, True)
        if args.smoke_test:
            AppHelper.callLater(0.5, smoke)
        try:
            ui.app.run()
        finally:
            ui.shutdown()
        if failure:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
