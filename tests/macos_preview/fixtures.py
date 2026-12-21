"""Fake monitors, keyring, and deterministic fixture states for macOS preview & smoke."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentPreferences, AgentSession
from token_plan_monitor.core.history import HistoryEntry, account_fingerprint
from token_plan_monitor.core.model_catalog import ModelCatalogError
from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
from token_plan_monitor.core.trends import trends_for_snapshot


class MemoryKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, value):
        self.values[service, username] = value

    def delete_password(self, service, username):
        self.values.pop((service, username), None)


def offline_fetch(base_url, api_key, **_kw):
    raise ModelCatalogError("离线（smoke 桩）")


def states():
    now = datetime.now(UTC)
    snapshot = UsageSnapshot("agent_plan", now, tuple(
        QuotaWindow(kind, percent, now + timedelta(hours=4), 100, percent)
        for kind, percent in (("five_hour", 28), ("weekly", 64), ("monthly", 81))
    ), "Agent Plan Large")
    ok = MonitorViewState(status="ok", snapshot=snapshot)
    bailian_token = MonitorViewState(status="ok", provider="bailian", snapshot=UsageSnapshot(
        "token_plan", now,
        (QuotaWindow("monthly", 37.5, now + timedelta(days=12)),),
        "Token Plan 个人版 Standard"))
    bailian_coding = MonitorViewState(status="ok", provider="bailian", snapshot=UsageSnapshot(
        "coding_plan", now, tuple(
            QuotaWindow(kind, percent, now + timedelta(hours=4), 1000, percent * 10)
            for kind, percent in (("five_hour", 28), ("weekly", 64), ("monthly", 81))),
        "Coding Plan Standard"))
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

    trend = with_trends(ok, [(3, 64, 81), (8, 64, 81), (13, 64, 81),
                             (18, 64, 81), (23, 64, 81), (28, 64, 81)])
    trend_percent_only = with_trends(
        bailian_token, [(22.5,), (25.5,), (28.5,), (31.5,), (34.5,), (37.5,)])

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
        "antigravity": MonitorViewState(
            status="ok",
            provider="antigravity",
            snapshot=UsageSnapshot(
                "antigravity_plan",
                now,
                (
                    QuotaWindow("five_hour", 24, now + timedelta(hours=3, minutes=40), label="Gemini 主模型"),
                    QuotaWindow("weekly", 61, now + timedelta(days=4), label="Claude · GPT 5 小时"),
                    QuotaWindow("monthly", 12, now + timedelta(days=12), label="Gemini Flash"),
                ),
                "Antigravity 2.0",
            ),
            last_attempt_at=now,
        ),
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
    def __init__(self, state, storage=None):
        self.state = state
        self._storage = storage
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
        if self._storage is not None and settings is not None:
            current = self._storage.load_settings()
            self._storage.save_settings(
                replace(current, refresh_minutes=settings.refresh_minutes, alert=settings.alert),
            )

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
    subagents = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                "claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1",
                "执行 Task", now - timedelta(seconds=64), now, 101,
            ),
            AgentSession(
                "claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                "执行 Grep", now - timedelta(seconds=21), now, 101,
                is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
            ),
            AgentSession(
                "claude_code", "Claude Code", "waiting_approval", "hook", "hook:claude_code:s1:sub:a2",
                "等待确认 · Bash", now - timedelta(seconds=9), now, 101,
                is_subagent=True, parent_session_id="s1", subagent_id="a2", subagent_type="Plan",
            ),
            AgentSession(
                "codex", "Codex", "running", "session_log", "log:codex:t2",
                "思考中", now - timedelta(seconds=33), now, None,
            ),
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
    return {
        "running": running,
        "waiting": waiting,
        "subagents": subagents,
        "completed": completed,
        "empty": AgentActivitySnapshot(),
    }


def multi_plan_smoke_state() -> MultiPlanViewState:
    base = states()
    volc = replace(
        base["history_agent"],
        account_id="volc_main",
        account_label="方舟主号",
        target_id="volc_main:agent_plan",
        plan_type_filter="agent_plan",
    )
    bailian = replace(
        base["history_percent_only"],
        account_id="bailian_work",
        account_label="百炼团队",
        target_id="bailian_work:token_plan",
        plan_type_filter="token_plan",
    )
    ag = replace(
        base["antigravity"],
        account_id="default_antigravity",
        account_label="",
        target_id="default_antigravity:antigravity_plan",
        plan_type_filter="antigravity_plan",
    )
    accounts = (
        PlanAccountConfig("volc_main", "volcengine", "cn-beijing", "方舟主号", True, "all"),
        PlanAccountConfig("bailian_work", "bailian", "cn-beijing", "百炼团队", True, "token_plan"),
        PlanAccountConfig("default_antigravity", "antigravity", "local", "", True, "all"),
    )
    return MultiPlanViewState(
        items=(volc, bailian, ag),
        accounts=accounts,
        active_target_id=volc.target_id,
        revision=1,
        is_refreshing=False,
        overview_mode="all",
    )
