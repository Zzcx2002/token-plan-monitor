"""Unit and integration tests for Hermes / OpenClaw Batch 1."""
from __future__ import annotations

import ast
import io
import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from token_plan_monitor.core import agent_discovery_probe as probe_mod
from token_plan_monitor.core.agent_discovery_probe import (
    AGENT_SOURCE_BADGES,
    probe_local_agents,
)
from token_plan_monitor.core.agent_log_common import (
    discover_openclaw_roots_from_homes,
    normalize_openclaw_agents_dir,
)
from token_plan_monitor.core.agent_prefs import AGENT_CATALOG
from token_plan_monitor.core.brand_icons import (
    load_brand_icon_image,
    load_brand_icon_png_bytes,
    metered_account_brand_icon,
)
from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache, OrcaSessionIndex, OrcaSessionInfo
from token_plan_monitor.metered.hermes_sqlite_reader import (
    MAX_HERMES_PK_CURSORS,
    HermesDbCursor,
    HermesSqliteTokenReader,
    is_local_proxy_base_url,
)
from token_plan_monitor.metered.log_line_parsers import parse_openclaw_line
from token_plan_monitor.metered.log_reader import MeteredLogReader
from token_plan_monitor.metered.log_sources import (
    HERMES_LOG_ACCOUNT_ID,
    LOCAL_LOG_ACCOUNT_IDS,
    LOG_SOURCES,
    OPENCLAW_LOG_ACCOUNT_ID,
)
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_RETENTION_DAYS,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.pricing import estimate_cost
from token_plan_monitor.metered.reconciler import deduplicate_events
from token_plan_monitor.metered.settings_rules import (
    MeteredSettingsFormInput,
    save_metered_settings_form,
)
from token_plan_monitor.metered.state_builder import compute_rebuilt_state
from token_plan_monitor.metered.token_presentation import build_token_stats_view_model
from token_plan_monitor.metered.token_sources import (
    TOKEN_SOURCE_KEYS,
    TOKEN_SOURCE_LABELS,
    classify_event_source,
)
from token_plan_monitor.metered.token_stats import build_token_stats


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _chan(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(rgb[0]) + 0.7152 * _chan(rgb[1]) + 0.0722 * _chan(rgb[2])


def _contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    l1, l2 = sorted((_relative_luminance(a), _relative_luminance(b)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _touch_mtime(path: Path, delta_ns: int = 2_000_000_000) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + delta_ns))


def _create_hermes_db(db_path: Path, *, with_smu: bool = True) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                model TEXT,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cache_read_tokens INTEGER,
                cache_write_tokens INTEGER,
                reasoning_tokens INTEGER,
                requests INTEGER,
                last_activity_at REAL,
                cwd TEXT
            )
            """
        )
        if with_smu:
            conn.execute(
                """
                CREATE TABLE session_model_usage (
                    session_id TEXT,
                    model TEXT,
                    billing_provider TEXT,
                    billing_base_url TEXT,
                    billing_mode TEXT,
                    task TEXT,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    cache_read_tokens INTEGER,
                    cache_write_tokens INTEGER,
                    reasoning_tokens INTEGER,
                    requests INTEGER,
                    last_seen REAL,
                    PRIMARY KEY (session_id, model, billing_provider, billing_base_url, billing_mode, task)
                )
                """
            )
        conn.commit()
    finally:
        conn.close()


def test_log_sources_table_and_config_compat() -> None:
    assert [s.label for s in LOG_SOURCES] == [
        "Claude Code",
        "Codex",
        "Antigravity",
        "MiMo Code",
        "OpenCode",
        "Hermes",
        "OpenClaw",
    ]
    assert HERMES_LOG_ACCOUNT_ID == "local_hermes_log"
    assert OPENCLAW_LOG_ACCOUNT_ID == "local_openclaw_log"
    assert HERMES_LOG_ACCOUNT_ID in LOCAL_LOG_ACCOUNT_IDS
    assert OPENCLAW_LOG_ACCOUNT_ID in LOCAL_LOG_ACCOUNT_IDS
    assert "hermes" in TOKEN_SOURCE_KEYS and "openclaw" in TOKEN_SOURCE_KEYS
    assert TOKEN_SOURCE_LABELS["hermes"] == "Hermes"
    assert TOKEN_SOURCE_LABELS["openclaw"] == "OpenClaw"

    legacy = MeteredLogReaderConfig.from_dict({"enabled": True, "claude_enabled": False})
    assert legacy.claude_enabled is False
    assert legacy.hermes_enabled is True
    assert legacy.openclaw_enabled is True
    dumped = legacy.to_dict()
    assert dumped["hermes_enabled"] is True
    assert dumped["openclaw_enabled"] is True


def test_hermes_per_pk_delta_rollback_proxy_skip_and_retention(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    _create_hermes_db(db_path, with_smu=True)
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    recent_ts = now.timestamp()
    old_ts = (now - timedelta(days=METERED_RETENTION_DAYS + 5)).timestamp()

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s1", "claude-sonnet-4", 0, 0, 0, 0, 0, 0, recent_ts, str(tmp_path)),
        )
        # Normal row (reasoning <= output)
        conn.execute(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s1", "claude-sonnet-4", "anthropic", "https://api.anthropic.com/v1", "api", "chat",
             1000, 400, 200, 50, 150, 2, recent_ts),
        )
        # Local proxy row -> must be skipped
        conn.execute(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s1", "claude-sonnet-4", "anthropic", "http://127.0.0.1:18765/proxy/a1/v1", "api", "chat",
             9999, 9999, 0, 0, 0, 9, recent_ts),
        )
        # Localhost non-proxy port (e.g. Ollama) -> must NOT be skipped
        conn.execute(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s1", "qwen3-max", "ollama", "http://localhost:11434/v1", "local", "chat",
             500, 100, 0, 0, 0, 1, recent_ts),
        )
        # Expired cold-start row -> must be filtered by retention window
        conn.execute(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s_old", "claude-sonnet-4", "anthropic", "https://api.anthropic.com/v1", "api", "chat",
             777, 333, 0, 0, 0, 1, old_ts),
        )
        conn.commit()
    finally:
        conn.close()

    assert is_local_proxy_base_url("http://127.0.0.1:18765/v1", {18765}) is True
    assert is_local_proxy_base_url("http://localhost:18765/v1", {18765}) is True
    assert is_local_proxy_base_url("http://localhost:11434/v1", {18765}) is False

    reader = HermesSqliteTokenReader()
    evs1, dirty1 = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert dirty1 is True
    assert len(evs1) == 2
    by_model = {ev.model: ev for ev in evs1}
    assert set(by_model) == {"claude-sonnet-4", "qwen3-max"}
    c_ev = by_model["claude-sonnet-4"]
    assert c_ev.account_id == HERMES_LOG_ACCOUNT_ID
    assert c_ev.usage.reasoning_included_in_output is True
    assert c_ev.usage.input_tokens == 1000
    assert c_ev.usage.output_tokens == 400
    assert c_ev.usage.reasoning_tokens == 150
    assert c_ev.usage.total_tokens == 1000 + 400 + 200 + 50  # reasoning not double-counted

    # Unchanged DB signature -> skipped without re-reading
    evs_noop, dirty_noop = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert evs_noop == [] and dirty_noop is False

    # Incremental growth -> exact delta emitted
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE session_model_usage SET input_tokens=1600, output_tokens=550, reasoning_tokens=200, requests=3 "
            "WHERE session_id='s1' AND billing_base_url='https://api.anthropic.com/v1'"
        )
        conn.commit()
    finally:
        conn.close()
    _touch_mtime(db_path)

    evs2, dirty2 = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert dirty2 is True and len(evs2) == 1
    assert evs2[0].usage.input_tokens == 600
    assert evs2[0].usage.output_tokens == 150
    assert evs2[0].usage.reasoning_tokens == 50
    assert evs2[0].usage.requests == 1

    # Counter rollback -> resets baseline cleanly, emits zero events (never negative)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE session_model_usage SET input_tokens=200, output_tokens=50, reasoning_tokens=10, requests=1 "
            "WHERE session_id='s1' AND billing_base_url='https://api.anthropic.com/v1'"
        )
        conn.commit()
    finally:
        conn.close()
    _touch_mtime(db_path, 4_000_000_000)

    evs3, dirty3 = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert dirty3 is True and evs3 == []

    # Subsequent growth from reset baseline -> exact positive delta
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE session_model_usage SET input_tokens=320, output_tokens=90, reasoning_tokens=25, requests=2 "
            "WHERE session_id='s1' AND billing_base_url='https://api.anthropic.com/v1'"
        )
        conn.commit()
    finally:
        conn.close()
    _touch_mtime(db_path, 6_000_000_000)

    evs4, dirty4 = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert dirty4 is True and len(evs4) == 1
    assert evs4[0].usage.input_tokens == 120
    assert evs4[0].usage.output_tokens == 40
    assert evs4[0].usage.reasoning_tokens == 15


def test_hermes_fallback_sessions_table_and_cursor_cap(tmp_path: Path) -> None:
    db_path = tmp_path / "fallback.db"
    _create_hermes_db(db_path, with_smu=False)
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s_fb", "gpt-5", 300, 120, 40, 0, 30, 2, now.timestamp(), str(tmp_path)),
        )
        conn.commit()
    finally:
        conn.close()

    orca_idx = OrcaSessionIndex(
        (OrcaSessionInfo(orca_session_id="os1", agent_id="hermes", native_session_ids=("s_fb",)),)
    )
    reader = HermesSqliteTokenReader()
    evs, dirty = reader.poll_db(db_path, overrides=(), orca_index=orca_idx, now_utc=now)
    assert dirty is True and len(evs) == 1
    assert evs[0].model == "gpt-5"
    assert evs[0].host == "orca"
    assert evs[0].usage.reasoning_included_in_output is True

    # LRU cursor cap <= MAX_HERMES_PK_CURSORS
    cur = HermesDbCursor()
    for i in range(MAX_HERMES_PK_CURSORS + 50):
        cur.set_watermark(f"pk-{i}", (i, 0, 0, 0, 0, 1))
    assert len(cur.watermarks) == MAX_HERMES_PK_CURSORS
    assert "pk-0" not in cur.watermarks
    assert f"pk-{MAX_HERMES_PK_CURSORS + 49}" in cur.watermarks


def test_openclaw_parser_trajectory_filter_proxy_dedup_and_orca_discovery(tmp_path: Path) -> None:
    oc_home = tmp_path / "orca_openclaw_home"
    sess_dir = oc_home / "agents" / "main" / "sessions"
    sess_dir.mkdir(parents=True)

    normal_file = sess_dir / "sess-abc.jsonl"
    traj_file = sess_dir / "sess-abc.trajectory.jsonl"
    mixed_traj_file = sess_dir / "sess-1.Trajectory.jsonl"
    ts_iso = "2026-12-20T12:00:00Z"
    assistant_line = json.dumps({
        "type": "message",
        "timestamp": ts_iso,
        "message": {
            "role": "assistant",
            "model": "claude-sonnet-4",
            "provider": "anthropic",
            "responseId": "resp_oc_12345",
            "usage": {
                "input": 2000,
                "output": 500,
                "cacheRead": 1000,
                "cacheWrite": 100,
                "cost": {"total": 9999.99},  # must be ignored in favor of estimate_cost()
            },
        },
    })
    user_line = json.dumps({
        "type": "message",
        "timestamp": ts_iso,
        "message": {"role": "user", "content": "secret prompt", "usage": {"input": 100, "output": 50}},
    })
    normal_file.write_text(user_line + "\n" + assistant_line + "\n", encoding="utf-8")
    traj_file.write_text(assistant_line + "\n", encoding="utf-8")
    mixed_traj_file.write_text(assistant_line + "\n", encoding="utf-8")

    # Parser itself rejects trajectory filename (case-insensitive)
    assert parse_openclaw_line(assistant_line, path=traj_file, offset_hint=0, overrides=()) is None
    assert parse_openclaw_line(assistant_line, path=mixed_traj_file, offset_hint=0, overrides=()) is None

    # Orca OPENCLAW_HOME discovery via agent_log_common + OrcaDiscoveryCache
    assert normalize_openclaw_agents_dir(oc_home) == oc_home / "agents"
    assert discover_openclaw_roots_from_homes([oc_home, oc_home]) == (oc_home / "agents",)

    orca_dir = tmp_path / "orca_user_data"
    orca_dir.mkdir()
    domain_db = orca_dir / "agent-session-domain.db"
    conn = sqlite3.connect(domain_db)
    try:
        conn.execute(
            "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT, updatedAt INTEGER)"
        )
        rec = {
            "provider": "openclaw",
            "launchedAccount": {"accountHome": {"variable": "OPENCLAW_HOME", "path": str(oc_home)}},
            "updatedAt": 1_766_232_000_000,
        }
        conn.execute(
            "INSERT INTO agent_session_records VALUES (?, ?, ?, ?)",
            ("orca-oc-1", "sess-abc", json.dumps(rec), 1_766_232_000_000),
        )
        conn.commit()
    finally:
        conn.close()

    orca_cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    roots, _idx = orca_cache.refresh_index()
    assert roots.openclaw_roots == (oc_home / "agents",)

    # MeteredLogReader discovers Orca OPENCLAW_HOME, skips trajectory, maps responseId -> request_id
    reader = MeteredLogReader(
        claude_root=tmp_path / "empty_c",
        codex_root=tmp_path / "empty_x",
        antigravity_root=tmp_path / "empty_a",
        orca_discovery=orca_cache,
    )
    cfg = MeteredLogReaderConfig(
        enabled=True, claude_enabled=False, codex_enabled=False, antigravity_enabled=False,
        mimocode_enabled=False, opencode_enabled=False, hermes_enabled=False,
        openclaw_enabled=True, orca_enabled=True,
    )
    events = reader.poll(cfg)
    assert len(events) == 1
    ev = events[0]
    assert ev.account_id == OPENCLAW_LOG_ACCOUNT_ID
    assert ev.request_id == "resp_oc_12345"
    assert ev.host == "orca"
    expected_est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT, ev.model, ev.usage, ev.timestamp, fallback_currency="USD"
    )
    assert ev.estimated_cost == expected_est.cost
    assert ev.estimated_cost != Decimal("9999.99")

    # 1:1 proxy deduplication via request_id
    proxy_ev = MeteredLedgerEvent(
        event_id="px-1",
        timestamp=ev.timestamp + timedelta(seconds=2),
        account_id="acct-1",
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model="claude-sonnet-4",
        usage=ev.usage,
        estimated_cost=ev.estimated_cost,
        cache_saved_cost=ev.cache_saved_cost,
        currency=ev.currency,
        pricing_rule_id=ev.pricing_rule_id,
        status_code=200,
        latency_ms=100,
        source="local_proxy",
        request_id="resp_oc_12345",
    )
    deduped = deduplicate_events((ev, proxy_ev))
    assert len(deduped) == 1
    assert deduped[0].source == "local_proxy"


def test_agent_discovery_probe_single_shot_extra_ids_and_unsafe_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Verify module has zero agent/ imports
    probe_src = Path(probe_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(probe_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module != "agent" and not node.module.startswith("agent.")
            assert ".agent." not in node.module and not node.module.endswith(".agent")

    monkeypatch.setattr(probe_mod, "_candidate_paths_by_agent", lambda: {
        "hermes": (tmp_path / "hermes" / "state.db",),
        "openclaw": (tmp_path / "unsafe_oc" / "agents",),
    })
    monkeypatch.setattr(probe_mod.shutil, "which", lambda cmd: "/usr/bin/codex" if cmd == "codex" else None)

    (tmp_path / "hermes").mkdir()
    (tmp_path / "hermes" / "state.db").write_bytes(b"")
    (tmp_path / "unsafe_oc" / "agents").mkdir(parents=True)

    # Mark unsafe_oc as unsafe via is_unsafe_path guard
    real_is_unsafe = probe_mod.is_unsafe_path
    monkeypatch.setattr(
        probe_mod,
        "is_unsafe_path",
        lambda p: True if "unsafe_oc" in str(p) else real_is_unsafe(p),
    )

    result = probe_local_agents({"cursor"}, extra_detected_ids={"claude_code"})
    assert set(result) == {e.agent_id for e in AGENT_CATALOG}
    assert set(AGENT_SOURCE_BADGES) == {e.agent_id for e in AGENT_CATALOG}
    assert result["cursor"].detected is True and result["cursor"].badge == "进程"
    assert result["claude_code"].detected is True and result["claude_code"].badge == "Hook"
    assert result["hermes"].detected is True and result["hermes"].badge == "SQLite"
    assert result["codex"].detected is True and result["codex"].badge == "JSONL"
    assert result["openclaw"].detected is False and result["openclaw"].badge == "JSONL"


def test_openclaw_dark_backing_contrast_and_local_log_icon_map() -> None:
    assert metered_account_brand_icon(None, HERMES_LOG_ACCOUNT_ID) == "hermes"
    assert metered_account_brand_icon(None, OPENCLAW_LOG_ACCOUNT_ID) == "openclaw"

    light_bytes = load_brand_icon_png_bytes("openclaw", dark=False)
    dark_bytes = load_brand_icon_png_bytes("openclaw", dark=True)
    assert light_bytes and dark_bytes and light_bytes != dark_bytes

    dark_png = Image.open(io.BytesIO(dark_bytes)).convert("RGBA")
    assert dark_png.size == (64, 64)

    for size in (16, 24, 64):
        icon = load_brand_icon_image("openclaw", size, dark=True)
        assert icon is not None and icon.size == (size, size)
        for bg_hex, bg_rgb in (
            ("#1B1E25", (0x1B, 0x1E, 0x25)),
            ("#20232B", (0x20, 0x23, 0x2B)),
            ("#000000", (0x00, 0x00, 0x00)),
        ):
            comp = load_brand_icon_image("openclaw", size, dark=True, background=bg_hex)
            assert comp is not None
            pixels = list(comp.get_flattened_data())
            ratios = sorted(_contrast_ratio(p[:3], bg_rgb) for p in pixels if p[:3] != bg_rgb)
            assert ratios, f"no visible pixels for size={size} on {bg_hex}"
            p90 = ratios[int(len(ratios) * 0.9)]
            assert p90 >= 3.0, f"openclaw dark contrast {p90:.2f} < 3.0 on {bg_hex} at size={size}"


def test_metered_settings_form_and_end_to_end_token_stats_aggregation() -> None:
    saved_prefs: list[MeteredPreferences] = []

    class _FakeStorage:
        def load_metered_preferences(self) -> MeteredPreferences:
            return saved_prefs[-1] if saved_prefs else MeteredPreferences()

        def save_metered_preferences(self, prefs: MeteredPreferences) -> None:
            saved_prefs.append(prefs)

        def load_metered_secret(self, _aid: str, _field: str) -> str | None:
            return None

    form = MeteredSettingsFormInput(
        proxy_enabled=False, proxy_port="18765", inject_stream_usage=True,
        log_enabled=True, log_claude=True, log_codex=True, log_antigravity=True,
        log_mimocode=True, log_opencode=True, log_hermes=False, log_openclaw=True,
        log_orca=True, fx_enabled=False, fx_usd="7.25", alert_enabled=True,
        account_form=None, creating_new=False, selected_id=None,
        has_entered_secret=False, reuse_checked=False,
    )
    next_prefs, _ = save_metered_settings_form(form, storage=_FakeStorage())
    assert next_prefs.log_reader.hermes_enabled is False
    assert next_prefs.log_reader.openclaw_enabled is True

    # End-to-end state builder + Token Stats + Island Summary + empty copy
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    hm_ev = MeteredLedgerEvent(
        event_id="hm-e2e-1", timestamp=now, account_id=HERMES_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT, model="claude-sonnet-4",
        usage=TokenUsageBreakdown(input_tokens=800, output_tokens=300, reasoning_tokens=100, requests=1, reasoning_included_in_output=True),
        estimated_cost=Decimal("0.0069"), cache_saved_cost=Decimal("0"), currency="USD",
        pricing_rule_id="builtin.global.claude-sonnet-4", status_code=200, latency_ms=0, source="local_log",
    )
    oc_ev = MeteredLedgerEvent(
        event_id="ocl-e2e-1", timestamp=now, account_id=OPENCLAW_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT, model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=1200, output_tokens=400, cache_read_tokens=500, requests=1),
        estimated_cost=Decimal("0.0057"), cache_saved_cost=Decimal("0.0009"), currency="CNY",
        pricing_rule_id="builtin.deepseek.chat", status_code=200, latency_ms=0, source="local_log",
    )
    assert classify_event_source(hm_ev) == "hermes"
    assert classify_event_source(oc_ev) == "openclaw"

    _, view_state, _, _, _ = compute_rebuilt_state(
        now_dt=now,
        prefs=MeteredPreferences(log_reader=MeteredLogReaderConfig()),
        events=(hm_ev, oc_ev),
        bills_by_id={},
        balances_by_id={},
        errors_by_id={},
        last_sync_by_id={},
        truncated_by_id={},
        armed_alerts={},
        spike_cooldowns={},
        proxy_running=False,
        proxy_port=18765,
        proxy_error=None,
        revision=1,
        evaluate_alerts=False,
    )
    acct_ids = {a.config.account_id for a in view_state.accounts}
    assert HERMES_LOG_ACCOUNT_ID in acct_ids
    assert OPENCLAW_LOG_ACCOUNT_ID in acct_ids
    assert view_state.island_summary.today_total == (800 + 300) + (1200 + 400 + 500)

    snap_hm = build_token_stats(view_state, range_key="today", source_filter="hermes", now=now)
    assert snap_hm.totals.total_tokens == 1100
    snap_oc = build_token_stats(view_state, range_key="today", source_filter="openclaw", now=now)
    assert snap_oc.totals.total_tokens == 2100

    empty_snap = build_token_stats(
        SimpleNamespace(
            events=(), bills=(), accounts=(), log_reader_active=True, proxy_running=False, live_tokens_per_min=0,
        ),
        range_key="today",
        now=now,
    )
    vm = build_token_stats_view_model(empty_snap)
    for required_name in ("OpenCode", "Hermes", "OpenClaw"):
        assert required_name in vm.empty_subtitle


def test_tk_cached_brand_photo_reuses_single_handle_and_macos_log_switches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from token_plan_monitor.ui_tk import brand_icons as tk_icons

    created: list[object] = []

    class _FakePhoto:
        def __init__(self, img, master=None):
            self.size = img.size
            self.master = master
            created.append(self)

    class _FakeToplevel:
        def winfo_toplevel(self):
            return self

        def bind(self, *_a, **_kw):
            return None

    monkeypatch.setattr(tk_icons.ImageTk, "PhotoImage", _FakePhoto)
    host = _FakeToplevel()
    try:
        p1 = tk_icons.cached_brand_photo(host, "openclaw", 16, dark=True, background="#1B1E25")
        p2 = tk_icons.cached_brand_photo(host, "openclaw", 16, dark=True, background="#1B1E25")
        assert p1 is not None and p1 is p2
        assert len(created) == 1
        assert len(host._brand_photo_cache) == 1
    finally:
        tk_icons._cleanup_toplevel_brand_cache(host, host)

    # Verify macOS switch attr list in source stays derived from LOG_SOURCES
    mac_cards_src = (
        Path(__file__).resolve().parents[1]
        / "src" / "token_plan_monitor" / "macos" / "metered_settings_cards.py"
    ).read_text(encoding="utf-8")
    assert "from ..metered.log_sources import LOG_SOURCES" in mac_cards_src
    assert "spec.macos_btn_attr for spec in LOG_SOURCES" in mac_cards_src
    assert "spec.form_field" in mac_cards_src


def test_hermes_expired_and_proxy_rows_do_not_evict_active_lru(tmp_path: Path) -> None:
    db_path = tmp_path / "lru.db"
    _create_hermes_db(db_path, with_smu=True)
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    recent_ts = now.timestamp()
    old_ts = (now - timedelta(days=METERED_RETENTION_DAYS + 10)).timestamp()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("active-1", "claude-sonnet-4", "anthropic", "https://api.anthropic.com/v1", "api", "chat",
             1000, 300, 0, 0, 0, 1, recent_ts),
        )
        rows = [
            (f"exp-{i}", "claude-sonnet-4", "anthropic", "https://api.anthropic.com/v1", "api", "chat", 100, 50, 0, 0, 0, 1, old_ts)
            for i in range(MAX_HERMES_PK_CURSORS + 50)
        ] + [
            (f"px-{i}", "claude-sonnet-4", "anthropic", "http://127.0.0.1:18765/p/a1/v1", "api", "chat", 100, 50, 0, 0, 0, 1, recent_ts)
            for i in range(100)
        ]
        conn.executemany("INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()

    reader = HermesSqliteTokenReader()
    evs1, dirty1 = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert dirty1 is True and len(evs1) == 1 and evs1[0].usage.input_tokens == 1000
    assert len(reader._cursors[db_path].watermarks) == 1

    # Second poll with bumped mtime must NOT double-count active-1
    _touch_mtime(db_path)
    evs2, dirty2 = reader.poll_db(db_path, overrides=(), local_proxy_ports={18765}, now_utc=now)
    assert dirty2 is True and evs2 == []

