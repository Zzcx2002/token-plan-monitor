from dataclasses import replace
from datetime import UTC, datetime, timedelta

from token_plan_monitor.core.alerts import AlertEvent
from token_plan_monitor.core.history_chart import ChartSample
from token_plan_monitor.core.models import (
    MonitorViewState,
    QuotaWindow,
    UsageSnapshot,
    WindowTrend,
)
from token_plan_monitor.core.presentation import (
    HISTORY_EMPTY_NO_DATA,
    HISTORY_EMPTY_UNCONFIGURED,
    HISTORY_RANGE_LABELS,
    HISTORY_THIN,
    PLAN_LABELS,
    alert_notification,
    card_shows_updated,
    card_title,
    compact_remaining,
    detail_caption,
    format_datetime,
    headroom_level,
    history_absolute_header,
    history_axis_time,
    history_chart_accessibility,
    history_chart_title,
    history_context_line,
    history_empty_text,
    history_table_time,
    history_threshold_label,
    history_tooltip_lines,
    hover_summary,
    menu_lines,
    quota_display,
    reset_countdown,
    state_tone,
    tray_tooltip,
    trend_line,
    truncate_utf16,
)


def sample_state() -> MonitorViewState:
    return MonitorViewState(
        status="ok",
        snapshot=UsageSnapshot(
            plan_type="agent_plan",
            plan_name="Agent Plan Large",
            queried_at=datetime(2026, 11, 3, 9, 30, tzinfo=UTC),
            windows=(
                QuotaWindow(kind="five_hour", used_percent=24.6),
                QuotaWindow(kind="weekly", used_percent=58.2),
                QuotaWindow(kind="monthly", used_percent=91.4),
            ),
        ),
    )


def test_hover_is_concise_and_menu_has_all_three_windows():
    state = sample_state()
    assert "5 小时 剩余 75.4% · 每周 剩余 41.8% · 每月 剩余 8.6% 偏低" in hover_summary(state)
    lines = menu_lines(state)
    assert len(lines) == 4
    assert "5 小时：剩余 75.4% · 已用 24.6%" in lines
    assert "每周：剩余 41.8% · 已用 58.2%" in lines
    assert "每月：剩余 8.6% · 偏低 · 已用 91.4%" in lines
    assert "更新于" in lines[0]
    assert all("AFP" not in line for line in lines)


def test_display_clamps_out_of_range_remaining_but_keeps_reported_used():
    # Overage (used > quota) makes remaining negative; the UI must show 0.0%,
    # while the model keeps the reported value for charts/alerts/trends.
    state = sample_state()
    over = replace(state.snapshot.windows[0], used_percent=103.2)
    assert over.remaining_percent < 0
    state = replace(state, snapshot=replace(state.snapshot, windows=(over,)))
    assert compact_remaining(state, "five_hour") == "0.0%"
    line = menu_lines(state)[1]
    assert "剩余 0.0%" in line
    assert "已用 103.2%" in line
    negative = replace(state.snapshot.windows[0], used_percent=-5.0)
    state = replace(state, snapshot=replace(state.snapshot, windows=(negative,)))
    assert compact_remaining(state, "five_hour") == "100.0%"


def test_history_context_line_labels_data_age_not_failed_attempt():
    # A stale state keeps the previous snapshot: "更新于" must name the data's
    # query time (like the tray menu), not the later failed attempt.
    state = replace(
        sample_state(),
        status="stale",
        last_attempt_at=datetime(2026, 11, 3, 10, 0, tzinfo=UTC),
    )
    line = history_context_line(state)
    assert f"更新于 {format_datetime(state.snapshot.queried_at)}" in line
    # Without a snapshot there is no data age: the attempt time is all there is.
    bare = replace(state, snapshot=None)
    assert f"上次尝试 {format_datetime(state.last_attempt_at)}" in history_context_line(bare)


def test_missing_windows_and_empty_states_are_explicit():
    state = sample_state()
    state = replace(
        state,
        snapshot=replace(state.snapshot, windows=(state.snapshot.windows[0],)),
    )
    assert compact_remaining(state, "five_hour") == "75.4%"
    assert compact_remaining(state, "weekly") == "—"
    assert len(menu_lines(state)) == 2
    monthly = replace(state, provider="bailian", snapshot=replace(
        state.snapshot, plan_type="token_plan", windows=(QuotaWindow("monthly", 37.5),)))
    assert "每月 剩余 62.5%" in hover_summary(monthly)
    assert "5 小时" not in hover_summary(monthly)

    unconfigured = MonitorViewState(status="unconfigured")
    assert hover_summary(unconfigured) == "火山方舟 · 尚未连接\n打开设置以查询容量"
    assert menu_lines(unconfigured) == ("状态：尚未连接",)


def test_refreshing_stale_and_error_states_remain_textual():
    state = sample_state()
    refreshing = replace(state, is_refreshing=True)
    assert "正在刷新" in hover_summary(refreshing)
    assert "75.4%" in hover_summary(refreshing)

    stale = replace(state, status="stale", error="网络超时")
    assert "刷新失败" in hover_summary(stale)
    assert "上次记录" in hover_summary(replace(stale, is_refreshing=True))
    assert state_tone(stale) == "warning"

    error = MonitorViewState(status="error", error="网络超时")
    assert hover_summary(error) == "火山方舟 · 查询失败\n可右键重试或打开详情"
    assert state_tone(error) == "error"


def test_low_quota_and_unconfigured_tones():
    assert state_tone(sample_state()) == "warning"
    assert state_tone(MonitorViewState(status="unconfigured")) == "unconfigured"


def test_cache_and_expired_cycles_keep_the_record_without_forecasting():
    state = sample_state()
    now = state.snapshot.queried_at
    window = QuotaWindow("five_hour", 80, now + timedelta(hours=2))
    trend = WindowTrend("five_hour", 6, 3600, 20.0, now + timedelta(hours=1), False)
    state = replace(state, snapshot=replace(state.snapshot, windows=(window,)), trends=(trend,))
    assert quota_display(state, now).readings[0].forecast.startswith("预计")
    cached = quota_display(replace(state, snapshot_from_cache=True), now)
    assert cached.status == "待核验" and cached.updated.startswith("上次记录")
    assert cached.readings[0].trend is None
    retry = quota_display(replace(state, status="stale", is_refreshing=True), now)
    assert retry.status == "正在重试…" and not retry.action_enabled
    assert retry.readings[0].trend is None
    passed = quota_display(state, now + timedelta(hours=1))
    assert passed.readings[0].forecast == "" and passed.readings[0].trend.exhausted_at is None
    expired = quota_display(state, window.reset_at)
    assert expired.readings[0].value == "20.0%" and expired.readings[0].risk == "重置待确认"
    assert expired.updated.startswith("上次记录")


def test_quota_risk_distinguishes_empty_equal_and_almost_equal():
    state = sample_state()
    state = replace(state, snapshot=replace(state.snapshot, windows=(
        QuotaWindow("five_hour", 100), QuotaWindow("weekly", 90), QuotaWindow("monthly", 90.01))))
    assert [(row.value, row.risk) for row in quota_display(state).readings] == [
        ("0.0%", "已耗尽"), ("10.0%", ""), ("<10%", "偏低")]


def test_low_quota_tone_follows_the_configured_threshold():
    # sample_state's monthly window has 8.6% remaining.
    state = sample_state()
    assert state_tone(replace(state, alert_threshold_percent=5)) == "ok"
    assert state_tone(replace(state, alert_threshold_percent=50)) == "warning"
    healthy = replace(
        state,
        snapshot=replace(
            state.snapshot, windows=(QuotaWindow(kind="five_hour", used_percent=10),)
        ),
    )
    assert state_tone(healthy) == "ok"
    assert state_tone(replace(healthy, alert_threshold_percent=95)) == "warning"


def test_trend_line_is_honest_about_evidence_and_predictions():
    now = datetime.now(UTC)
    window = QuotaWindow("five_hour", 70, now + timedelta(hours=4))
    assert trend_line(None, window, "AFP") == ""
    thin = WindowTrend(kind="five_hour", sample_count=1, span_seconds=0)
    assert trend_line(thin, window, "AFP") == "记录不足，持续使用后可预测"
    idle = WindowTrend(kind="five_hour", sample_count=3, span_seconds=1800,
                       percent_per_hour=0.0)
    assert trend_line(idle, window, "AFP") == "近期无消耗"
    burning = WindowTrend(
        kind="five_hour", sample_count=4, span_seconds=2700,
        percent_per_hour=20.0, exhausted_at=now + timedelta(hours=1.5),
        resets_before_exhaustion=False, absolute_per_hour=2.5,
    )
    line = trend_line(burning, window, "AFP")
    assert "消耗约 20.0%/小时" in line
    assert "约 2.5 AFP/小时" in line
    assert "预计" in line and "耗尽" in line and "早于" in line
    # Percent-only plans keep the prediction but never gain an absolute.
    percent_only = replace(burning, absolute_per_hour=None)
    line = trend_line(percent_only, window, "Credits")
    assert "%/小时" in line and "预计" in line
    assert "Credits" not in line and "AFP" not in line
    safe = replace(burning, resets_before_exhaustion=True)
    assert trend_line(safe, window, "AFP").endswith("预计重置前不会耗尽")
    no_reset = QuotaWindow("five_hour", 70)
    assert "早于" not in trend_line(replace(burning, resets_before_exhaustion=None),
                                    no_reset, "AFP")


def test_alert_notification_copy_names_provider_window_and_threshold():
    event = AlertEvent("low_quota", "five_hour", "volcengine", 8.0, 10, "Agent Plan")
    title, body = alert_notification(event, "火山方舟")
    assert title == "火山方舟 · 5 小时额度偏低"
    assert "剩余 8.0%" in body and "阈值 10%" in body
    reset = AlertEvent("reset", "weekly", "bailian", 100.0, 10)
    title, body = alert_notification(reset, "阿里云百炼")
    assert title == "阿里云百炼 · 每周窗口已重置"
    assert "100.0%" in body
    burning = replace(
        event,
        exhausted_at=datetime.now(UTC) + timedelta(hours=1),
        resets_before_exhaustion=False,
    )
    _, body = alert_notification(burning, "火山方舟")
    assert "预计" in body and "耗尽" in body and "早于重置" in body
    overage = AlertEvent("low_quota", "five_hour", "volcengine", -3.2, 10, "Agent Plan")
    _, overage_body = alert_notification(overage, "火山方舟")
    assert "剩余 0.0%" in overage_body and "-3.2" not in overage_body


def test_native_tooltip_is_bounded_without_splitting_surrogate_pairs():
    assert len(tray_tooltip(sample_state()).encode("utf-16-le")) // 2 <= 127
    assert truncate_utf16("A😀B", max_units=2) == "A"
    assert truncate_utf16("A😀B", max_units=3) == "A😀"


def test_heading_and_labels_follow_the_active_provider():
    assert PLAN_LABELS["token_plan"] == "Token Plan"
    assert MonitorViewState(provider="bailian").provider_label == "阿里云百炼"
    snapshot = replace(
        sample_state().snapshot, plan_type="token_plan", plan_name="Token Plan 个人版"
    )
    bailian = replace(sample_state(), provider="bailian", snapshot=snapshot)
    assert hover_summary(bailian).startswith("阿里云百炼 · Token Plan 个人版 · 数据正常\n")
    # The default provider keeps the original branding.
    assert hover_summary(sample_state()).startswith("火山方舟 · Agent Plan Large · 数据正常\n")


# --- History window copy -----------------------------------------------------

HISTORY_MOMENT = datetime(2026, 11, 16, 8, 30, tzinfo=UTC)


def test_history_tooltip_leads_with_value_and_never_invents_absolutes():
    reported = ChartSample(HISTORY_MOMENT, 42.3, 5000.0, 2115.0, None)
    lines = history_tooltip_lines(reported, "AFP")
    assert lines[0] == "剩余 57.7% · 已用 42.3%"
    assert lines[1] == history_table_time(HISTORY_MOMENT)
    assert lines[2] == "AFP 2115 / 5000"
    percent_only = ChartSample(HISTORY_MOMENT, 42.3, None, None, None)
    lines = history_tooltip_lines(percent_only, "AFP")
    assert len(lines) == 2
    assert all("AFP" not in line for line in lines)
    # A half-reported sample is still percent-only: no fabricated amount.
    half = ChartSample(HISTORY_MOMENT, 42.3, 5000.0, None, None)
    assert len(history_tooltip_lines(half, "额度")) == 2


def test_history_axis_and_table_time_formats_follow_the_range():
    assert HISTORY_RANGE_LABELS == {"24h": "24小时", "7d": "7天", "30d": "30天", "90d": "90天"}
    day_axis = history_axis_time(HISTORY_MOMENT, "24h")
    assert ":" in day_axis and "-" not in day_axis
    for key in ("7d", "30d", "90d"):
        label = history_axis_time(HISTORY_MOMENT, key)
        assert "-" in label and ":" not in label
    table = history_table_time(HISTORY_MOMENT)
    assert "-" in table and ":" in table


def test_history_titles_threshold_and_accessibility_copy():
    assert history_chart_title("five_hour") == "5 小时 · 剩余 %"
    assert history_chart_title("weekly") == "每周 · 剩余 %"
    assert history_threshold_label(10.0) == "告警线 · 剩余 10%"
    assert history_absolute_header("AFP") == "绝对值（AFP）"
    latest = ChartSample(HISTORY_MOMENT, 28.0, None, None, None)
    label = history_chart_accessibility("five_hour", latest, "24h")
    assert "5 小时" in label and "24小时" in label and "最新剩余 72.0%" in label
    assert history_chart_accessibility("weekly", None, "7d").endswith("暂无记录")


def test_history_empty_and_thin_copy_stay_honest():
    ok = sample_state()
    assert history_empty_text(ok, "no_history") == HISTORY_EMPTY_NO_DATA
    assert history_empty_text(ok, "thin") == HISTORY_THIN
    unconfigured = MonitorViewState(status="unconfigured")
    assert history_empty_text(unconfigured, "no_history") == HISTORY_EMPTY_UNCONFIGURED
    assert history_empty_text(unconfigured, None) == HISTORY_EMPTY_UNCONFIGURED


def test_history_context_line_names_provider_plan_account_and_update():
    line = history_context_line(sample_state())
    assert line.startswith("火山方舟 · cn-beijing · 当前账号 · Agent Plan · 更新于 ")
    assert "future_plan" in history_context_line(sample_state(), plan="future_plan")
    bare = MonitorViewState(status="empty", provider="bailian")
    assert history_context_line(bare) == "阿里云百炼 · cn-beijing · 当前账号 · 暂无数据"


def test_card_title_names_provider_and_plan_with_fallbacks():
    assert card_title(sample_state()) == "火山方舟 · Agent Plan Large"
    # Legacy cached snapshots may lack plan_name: fall back to PLAN_LABELS.
    unnamed = replace(sample_state(), snapshot=replace(sample_state().snapshot, plan_name=None))
    assert card_title(unnamed) == "火山方舟 · Agent Plan"
    # No snapshot yet (unconfigured/empty/error): provider alone.
    bare = MonitorViewState(status="unconfigured", provider="bailian")
    assert card_title(bare) == "阿里云百炼"


def test_provider_labels_and_card_title_deduplication():
    from token_plan_monitor.core.models import PROVIDER_LABELS

    assert PROVIDER_LABELS["antigravity"] == "Antigravity"
    assert PROVIDER_LABELS["codex"] == "Codex"
    ag = MonitorViewState(
        status="ok",
        provider="antigravity",
        snapshot=replace(sample_state().snapshot, plan_type="antigravity_plan", plan_name="Antigravity"),
    )
    assert card_title(ag) == "Antigravity"
    ag_pro = replace(ag, snapshot=replace(ag.snapshot, plan_name="Google AI Pro"))
    assert card_title(ag_pro) == "Antigravity · Google AI Pro"
    codex = MonitorViewState(
        status="ok",
        provider="codex",
        snapshot=replace(sample_state().snapshot, plan_type="codex_plan", plan_name="Codex Plus"),
    )
    assert card_title(codex) == "Codex Plus"

    from token_plan_monitor.core.plan_presentation import plan_short_label

    assert plan_short_label(replace(ag, snapshot=replace(ag.snapshot, plan_name="Google AI Ultra"))) == "Antigravity Ultra"
    assert plan_short_label(replace(ag, snapshot=replace(ag.snapshot, plan_name="Google AI Pro"))) == "Antigravity Pro"
    assert plan_short_label(replace(ag, snapshot=replace(ag.snapshot, plan_name="Google AI Plus"))) == "Antigravity Plus"
    assert plan_short_label(codex) == "Codex Plus"
    assert plan_short_label(replace(codex, snapshot=replace(codex.snapshot, plan_name="Codex Ultra"))) == "Codex Ultra"
    assert plan_short_label(replace(codex, account_label="Codex", snapshot=replace(codex.snapshot, plan_name="Codex Pro"))) == "Codex Pro"
    mimo = MonitorViewState(
        status="ok",
        provider="xiaomi_mimo",
        snapshot=replace(sample_state().snapshot, plan_type="token_plan", plan_name="Token Plan Pro"),
    )
    assert plan_short_label(mimo) == "MiMo Token Plan Pro"


def test_headroom_level_classifies_remaining_bands_and_threshold():
    assert headroom_level(QuotaWindow("five_hour", 0.0), "neutral", "", 10) == "abundant"
    assert headroom_level(QuotaWindow("five_hour", 40.0), "neutral", "", 10) == "abundant"
    assert headroom_level(QuotaWindow("five_hour", 40.1), "neutral", "", 10) == "steady"
    assert headroom_level(QuotaWindow("five_hour", 70.0), "neutral", "", 10) == "steady"
    assert headroom_level(QuotaWindow("five_hour", 70.1), "neutral", "", 10) == "tight"
    assert headroom_level(QuotaWindow("five_hour", 90.0), "neutral", "", 10) == "tight"
    assert headroom_level(QuotaWindow("five_hour", 90.1), "warning", "偏低", 10) == "critical"
    assert headroom_level(QuotaWindow("five_hour", 103.0), "error", "已耗尽", 10) == "critical"
    # Higher user threshold shifts critical boundary accordingly.
    assert headroom_level(QuotaWindow("five_hour", 65.0), "warning", "偏低", 40) == "critical"
    # Reset pending stays tight rather than abundant when remaining is high.
    assert headroom_level(QuotaWindow("five_hour", 10.0), "warning", "重置待确认", 10) == "tight"


def test_reset_countdown_and_detail_caption_omit_filler():
    now = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)
    assert reset_countdown(None, now) == ""
    assert reset_countdown(now, now) == ""
    assert reset_countdown(now + timedelta(seconds=45), now) == "不到 1 分钟后重置"
    assert reset_countdown(now + timedelta(minutes=25), now) == "25 分钟后重置"
    assert reset_countdown(now + timedelta(hours=3, minutes=40), now) == "3 小时 40 分钟后重置"
    assert reset_countdown(now + timedelta(days=2, hours=5), now) == "2 天 5 小时后重置"

    # Percent-only window omits absolute quota filler, keeps countdown.
    state = sample_state()
    with_reset = replace(
        state,
        snapshot=replace(
            state.snapshot,
            windows=(
                QuotaWindow("five_hour", 25.0, reset_at=now + timedelta(hours=2)),
                QuotaWindow("weekly", 40.0, used=400.0, quota=1000.0, reset_at=now + timedelta(days=3)),
            ),
        ),
    )
    display = quota_display(with_reset, now)
    assert detail_caption(display.readings[0], "Credits") == "2 小时后重置"
    assert detail_caption(display.readings[1], "Credits") == "3 天后重置 · 剩 600 / 1000 Credits"

    assert not card_shows_updated(with_reset, display)
    stale = replace(with_reset, status="stale")
    assert card_shows_updated(stale, quota_display(stale, now))


def test_quota_window_custom_label_roundtrip_and_display():
    from token_plan_monitor.core.presentation import menu_window_line, window_label

    win_custom = QuotaWindow("five_hour", 30.0, label="Gemini 主模型")
    assert window_label(win_custom) == "Gemini 主模型"
    restored = QuotaWindow.from_dict(win_custom.to_dict())
    assert restored.label == "Gemini 主模型"

    win_default = QuotaWindow("five_hour", 30.0)
    assert "label" not in win_default.to_dict()
    assert window_label(win_default) == "5 小时"

    reading = quota_display(
        MonitorViewState(
            status="ok",
            snapshot=UsageSnapshot(
                "antigravity_plan",
                datetime(2026, 12, 3, 7, 0, tzinfo=UTC),
                (win_custom,),
            ),
            provider="antigravity",
        ),
        datetime(2026, 12, 3, 7, 0, tzinfo=UTC),
    ).readings[0]
    assert menu_window_line(reading).startswith("Gemini 主模型：剩余 70.0%")


def test_usage_snapshot_sanitizes_plan_name():
    from token_plan_monitor.core.models import QuotaWindow, UsageSnapshot

    snap = UsageSnapshot(
        plan_type="agent_plan",
        plan_name="Agent\x00\nPlan " + ("X" * 80),
        queried_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        windows=(QuotaWindow("five_hour", 10.0),),
    )
    assert "\x00" not in snap.plan_name
    assert "\n" not in snap.plan_name
    assert len(snap.plan_name) == 64
