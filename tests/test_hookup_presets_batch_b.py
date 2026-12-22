"""Unit and UI integration tests for Batch B: hookup presets, credential isolation, MiMo reuse, dual-entry push/pull, and 3 bug regressions."""
from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from tests.test_macos import fake_cocoa  # noqa: F401

from token_plan_monitor.core.hookup_presets import (
    AK_SK_INFERENCE_KEY_HINT,
    PLAN_ENDPOINT_PRESETS,
    MeteredSourceInfo,
    build_hookup_sources,
    derive_hookup_preset,
    is_mimo_official_token_plan_url,
    is_reusable_mimo_monitor_key,
    resolve_account_region,
    resolve_active_plan_type,
    resolve_metered_proxy_fill,
)
from token_plan_monitor.core.models import (
    Credentials,
    MonitorViewState,
    QuotaWindow,
    Settings,
    UsageSnapshot,
    api_key_credentials,
)
from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_VOLCENGINE,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredViewState,
)


class _MemKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class _FakeMonitor:
    def update_preferences(self, _settings: Settings) -> None:
        return None

    def update_configuration(self, _settings, _credentials, *, query: bool = False):
        return (1, 1)

    def stop(self, timeout: float = 0.0) -> None:
        return None


def _snap(_provider: str, plan_type: str) -> UsageSnapshot:
    return UsageSnapshot(
        plan_type=plan_type,
        plan_name=plan_type,
        queried_at=datetime.now(UTC),
        windows=(QuotaWindow(kind="five_hour", used_percent=10.0),),
    )


# ---------------------------------------------------------------------------
# 1. Pure core/hookup_presets.py: source aggregation, derivation & 3 bug fixes
# ---------------------------------------------------------------------------


def test_build_hookup_sources_expands_multi_plan_excludes_local_and_respects_proxy() -> None:
    settings = Settings(
        provider="volcengine",
        region="cn-beijing",
        accounts=(
            PlanAccountConfig("volc_main", "volcengine", "cn-beijing", "火山主号", True, "all"),
            PlanAccountConfig("bailian_1", "bailian", "cn-beijing", "百炼个人", True, "coding_plan"),
            PlanAccountConfig("mimo_sgp", "xiaomi_mimo", "sgp", "小米新加坡", True, "token_plan"),
            PlanAccountConfig("volc_off", "volcengine", "cn-beijing", "停用火山", False, "all"),
            PlanAccountConfig("ag_local", "antigravity", "local", "AG本地", True, "antigravity_plan"),
            PlanAccountConfig("cx_local", "codex", "local", "Codex本地", True, "codex_plan"),
        ),
    )
    states = (
        MonitorViewState(provider="volcengine", account_id="volc_main", snapshot=_snap("volcengine", "agent_plan")),
        MonitorViewState(provider="volcengine", account_id="volc_main", snapshot=_snap("volcengine", "coding_plan")),
    )
    metered = (
        MeteredSourceInfo("ds-1", METERED_PROVIDER_DEEPSEEK, "DeepSeek 主号", enabled=True, proxy_inject_key=True),
        MeteredSourceInfo("ds-off", METERED_PROVIDER_DEEPSEEK, "停用按量", enabled=False, proxy_inject_key=True),
    )

    opts_no_proxy = build_hookup_sources(settings, plan_states=states, metered_accounts=metered, proxy_running=False)
    ids_no_proxy = [o.source_id for o in opts_no_proxy]
    assert ids_no_proxy == [
        "manual",
        "plan:volc_main:agent_plan",
        "plan:volc_main:coding_plan",
        "plan:bailian_1:coding_plan",
        "plan:mimo_sgp:token_plan",
    ]

    opts_with_proxy = build_hookup_sources(settings, plan_states=states, metered_accounts=metered, proxy_running=True)
    assert [o.source_id for o in opts_with_proxy] == [*ids_no_proxy, "proxy:ds-1"]

    # Local-only plans + stopped proxy => only "manual" (auto-hide Row 2)
    local_only = Settings(
        provider="antigravity",
        region="local",
        accounts=(
            PlanAccountConfig("ag_local", "antigravity", "local", "AG", True, "antigravity_plan"),
            PlanAccountConfig("cx_local", "codex", "local", "Codex", True, "codex_plan"),
        ),
    )
    assert [o.source_id for o in build_hookup_sources(local_only, metered_accounts=metered, proxy_running=False)] == [
        "manual"
    ]
    assert "volcengine" in PLAN_ENDPOINT_PRESETS and "bailian" in PLAN_ENDPOINT_PRESETS


def test_bug2_volcengine_hermes_openclaw_and_bailian_all_4_clis_active_plan_type() -> None:
    settings = Settings(
        provider="bailian",
        region="cn-beijing",
        accounts=(
            PlanAccountConfig("volc_a", "volcengine", "cn-beijing", "火山", True, "all"),
            PlanAccountConfig("bl_coding", "bailian", "cn-beijing", "百炼Coding", True, "all"),
        ),
    )
    states = (
        MonitorViewState(provider="volcengine", account_id="volc_a", snapshot=_snap("volcengine", "coding_plan")),
        MonitorViewState(provider="bailian", account_id="bl_coding", snapshot=_snap("bailian", "coding_plan")),
    )
    assert resolve_active_plan_type("volcengine", states, account_id="volc_a") == "coding_plan"
    assert resolve_active_plan_type("bailian", states, account_id="bl_coding") == "coding_plan"

    opts = {o.source_id: o for o in build_hookup_sources(settings, plan_states=states)}
    volc_opt = opts["plan:volc_a:coding_plan"]
    bl_opt = opts["plan:bl_coding:coding_plan"]

    # Volcengine Hermes & OpenClaw resolve coding_plan endpoint
    assert derive_hookup_preset("hermes", volc_opt, settings=settings, plan_states=states).base_url == (
        "https://ark.cn-beijing.volces.com/api/coding/v3"
    )
    assert derive_hookup_preset("openclaw", volc_opt, settings=settings, plan_states=states).base_url == (
        "https://ark.cn-beijing.volces.com/api/coding/v3"
    )

    # Bailian Coding Plan across all 4 CLIs (Codex switches wire_api="chat")
    p_claude = derive_hookup_preset("claude", bl_opt, settings=settings, plan_states=states)
    p_codex = derive_hookup_preset("codex", bl_opt, settings=settings, plan_states=states)
    p_hermes = derive_hookup_preset("hermes", bl_opt, settings=settings, plan_states=states)
    p_openclaw = derive_hookup_preset("openclaw", bl_opt, settings=settings, plan_states=states)
    assert p_claude.base_url == "https://coding.dashscope.aliyuncs.com/apps/anthropic"
    assert p_codex.base_url == "https://coding.dashscope.aliyuncs.com/v1"
    assert p_codex.wire_api == "chat"
    assert p_hermes.base_url == "https://coding.dashscope.aliyuncs.com/v1"
    assert p_openclaw.base_url == "https://coding.dashscope.aliyuncs.com/v1"
    assert p_claude.key_hint == AK_SK_INFERENCE_KEY_HINT


def test_bug3_multi_account_region_resolution_across_all_4_clis() -> None:
    settings = Settings(
        provider="volcengine",
        region="cn-beijing",
        accounts=(
            PlanAccountConfig("volc_1", "volcengine", "cn-beijing", "火山北京", True, "all"),
            PlanAccountConfig("mimo_sgp", "xiaomi_mimo", "sgp", "小米新加坡", True, "token_plan"),
        ),
    )
    assert resolve_account_region(settings, "xiaomi_mimo") == "sgp"
    assert resolve_account_region(settings, "xiaomi_mimo", account_id="mimo_sgp") == "sgp"
    opts = {o.source_id: o for o in build_hookup_sources(settings)}
    mimo_opt = opts["plan:mimo_sgp:token_plan"]
    assert derive_hookup_preset("claude", mimo_opt, settings=settings).base_url == "https://token-plan-sgp.xiaomimimo.com/anthropic"
    assert derive_hookup_preset("codex", mimo_opt, settings=settings).base_url == "https://token-plan-sgp.xiaomimimo.com/v1"
    assert derive_hookup_preset("hermes", mimo_opt, settings=settings).base_url == "https://token-plan-sgp.xiaomimimo.com/v1"
    assert derive_hookup_preset("openclaw", mimo_opt, settings=settings).base_url == "https://token-plan-sgp.xiaomimimo.com/v1"


def test_bug1_codex_metered_proxy_provider_mapping_and_passthrough() -> None:
    accounts = (
        MeteredSourceInfo("ds-1", METERED_PROVIDER_DEEPSEEK, "DeepSeek", enabled=True, proxy_inject_key=True),
        MeteredSourceInfo("bl-1", METERED_PROVIDER_BAILIAN, "百炼按量", enabled=True, proxy_inject_key=False, allow_unauthenticated_passthrough=True),
        MeteredSourceInfo("vc-1", METERED_PROVIDER_VOLCENGINE, "火山按量", enabled=True, proxy_inject_key=True),
    )
    # Volcengine maps to volcengine_metered (not DeepSeek)
    res_vc = resolve_metered_proxy_fill("codex", "volcengine", accounts, proxy_running=True, proxy_port=19001, proxy_token="tok-vc")
    assert res_vc.account_id == "vc-1"
    assert res_vc.base_url == "http://127.0.0.1:19001/p/vc-1/v1"
    assert res_vc.api_key == "tok-vc"
    assert res_vc.auth_style == "bearer"

    # Bailian maps to bailian_metered and honors account-level passthrough
    res_bl_nokey = resolve_metered_proxy_fill("codex", "bailian", accounts, proxy_running=True, proxy_port=19001, has_existing_key=False)
    assert res_bl_nokey.account_id == "bl-1"
    assert res_bl_nokey.feedback_tone == "warning" and "透传模式" in res_bl_nokey.feedback_message
    res_bl_key = resolve_metered_proxy_fill("codex", "bailian", accounts, proxy_running=True, proxy_port=19001, has_existing_key=True)
    assert res_bl_key.feedback_tone == "ok" and "透传模式" in res_bl_key.feedback_message


# ---------------------------------------------------------------------------
# 2. Scoped plan_inference:{account_id} vault isolation & legacy fallback
# ---------------------------------------------------------------------------


def test_inference_key_scoped_isolation_and_readonly_legacy_fallback(tmp_path: Path) -> None:
    kr = _MemKeyring()
    storage = Storage(tmp_path, kr)

    # Legacy single-slot key exists before upgrade
    storage.save_inference_key("legacy-volc-key", "volcengine")
    assert storage.load_inference_key("volcengine") == "legacy-volc-key"
    assert storage.load_inference_key("volcengine", account_id="volc_a") == "legacy-volc-key"
    assert storage.load_inference_key("volcengine", account_id="volc_b") == "legacy-volc-key"

    # Saving scoped key for volc_a isolates it without overwriting legacy or volc_b
    storage.save_inference_key("scoped-a-key", "volcengine", account_id="volc_a")
    assert storage.load_inference_key("volcengine", account_id="volc_a") == "scoped-a-key"
    assert storage.load_inference_key("volcengine") == "legacy-volc-key"
    assert storage.load_inference_key("volcengine", account_id="volc_b") == "legacy-volc-key"

    # Separate scoped key for volc_b
    storage.save_inference_key("scoped-b-key", "volcengine", account_id="volc_b")
    assert storage.load_inference_key("volcengine", account_id="volc_b") == "scoped-b-key"
    assert storage.load_inference_key("volcengine", account_id="volc_a") == "scoped-a-key"

    # Deleting scoped control-plane credentials preserves unrelated scoped inference key for volc_b
    storage.delete_credentials("volcengine", account_id="volc_a", include_legacy=False, include_scoped=True)
    assert storage.load_inference_key("volcengine", account_id="volc_b") == "scoped-b-key"
    assert ("TokenPlanMonitor", "plan_inference:volc_a") in kr.values


# ---------------------------------------------------------------------------
# 3. Xiaomi MiMo official domain guard & key format redlines
# ---------------------------------------------------------------------------


def test_mimo_official_url_and_key_redlines() -> None:
    assert is_mimo_official_token_plan_url("https://token-plan-cn.xiaomimimo.com/anthropic") is True
    assert is_mimo_official_token_plan_url("https://token-plan-sgp.xiaomimimo.com/v1") is True
    assert is_mimo_official_token_plan_url("https://token-plan-ams.xiaomimimo.com/anthropic") is True
    assert is_mimo_official_token_plan_url("http://token-plan-cn.xiaomimimo.com/anthropic") is False
    assert is_mimo_official_token_plan_url("https://token-plan-cn.xiaomimimo.com.evil.com/v1") is False
    assert is_mimo_official_token_plan_url("https://token-plan-cn.xiaomimimo.com:8443/v1") is False
    assert is_mimo_official_token_plan_url("https://api.xiaomimimo.com/v1") is False

    assert is_reusable_mimo_monitor_key("tp-valid-token-plan-key") is True
    assert is_reusable_mimo_monitor_key("ttp-team-token-plan-key") is True
    assert is_reusable_mimo_monitor_key("sk-metered-key-forbidden") is False
    assert is_reusable_mimo_monitor_key("SK-UPPER-FORBIDDEN") is False
    assert is_reusable_mimo_monitor_key("   ") is False


# ---------------------------------------------------------------------------
# 4. Windows Tk live UI tests: Entry A/B, auto-hide, MiMo reuse, Codex Bug #1
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk UI tests")
def test_win_dual_entry_auto_hide_and_mimo_safe_reuse(tmp_path: Path) -> None:
    from token_plan_monitor.ui_tk.hookup_source_bar import apply_plan_to_hookup
    from token_plan_monitor.ui_tk.ui import MonitorUI

    # Part A: local-only accounts + no proxy => Row 2 auto-hidden & Account page hides 应用到 CLI
    storage_local = Storage(tmp_path / "local", _MemKeyring())
    storage_local.save_settings(
        Settings(
            provider="antigravity",
            region="local",
            accounts=(PlanAccountConfig("ag_1", "antigravity", "local", "AG本地", True, "antigravity_plan"),),
        )
    )
    app_local = MonitorUI(_FakeMonitor(), storage_local)
    try:
        app_local._create_popup()
        app_local.open_settings("account")
        dlg_l = app_local._settings_dialog
        assert dlg_l is not None
        assert getattr(dlg_l, "account_hookup_button", None) is None
        dlg_l.show_page("claude")
        assert dlg_l.hookup_source_bar is not None
        assert dlg_l.hookup_source_bar.visible is False
        assert not dlg_l.hookup_source_bar.row_frame.grid_info()
    finally:
        app_local.shutdown()

    # Part B: Volcengine + Bailian + MiMo accounts => Entry A push, Entry B pull, MiMo safe reuse
    kr = _MemKeyring()
    storage = Storage(tmp_path / "cloud", kr)
    volc_acct = PlanAccountConfig("volc_1", "volcengine", "cn-beijing", "火山主号", True, "all")
    bl_acct = PlanAccountConfig("bl_1", "bailian", "cn-beijing", "百炼Coding", True, "coding_plan")
    mimo_acct = PlanAccountConfig("mimo_1", "xiaomi_mimo", "sgp", "小米新加坡", True, "token_plan")
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing", accounts=(volc_acct, bl_acct, mimo_acct)))
    storage.save_credentials(Credentials("ak-v", "sk-v"), "volcengine", account_id="volc_1")
    storage.save_credentials(api_key_credentials("tp-mimo-monitor-secret"), "xiaomi_mimo", account_id="mimo_1")

    app = MonitorUI(_FakeMonitor(), storage)
    confirmed_lines: list[list[str]] = []
    app._confirm_override = lambda lines: (confirmed_lines.append(list(lines)), True)[1]
    claude_settings = tmp_path / "claude" / "settings.json"
    claude_onboard = tmp_path / "claude" / ".claude.json"
    app.claude_paths_override = (claude_settings, claude_onboard)
    app._multi_state = MultiPlanViewState(
        items=(
            MonitorViewState(provider="bailian", account_id="bl_1", snapshot=_snap("bailian", "coding_plan")),
        ),
        active_target_id="bl_1:coding_plan",
    )
    try:
        app._create_popup()
        app.open_settings("account")
        dlg = app._settings_dialog
        assert dlg is not None
        assert getattr(dlg, "account_hookup_button", None) is not None

        # Entry A: push Bailian Coding Plan to Codex -> locks target=codex, wire_api="chat", Coding URL
        apply_plan_to_hookup(app, bl_acct, "codex", snapshot=_snap("bailian", "coding_plan"))
        assert dlg.page == "claude"
        assert dlg.hookup_target == "codex"
        assert dlg.codex_provider == "bailian"
        assert dlg.entries["codex_base_url"].get().strip() == "https://coding.dashscope.aliyuncs.com/v1"
        assert dlg.codex_panel.wire_var.get() == "chat"
        assert dlg.hookup_source_bar.visible is True
        assert AK_SK_INFERENCE_KEY_HINT in dlg.hookup_source_bar.hint_label.cget("text")

        # Entry A: push MiMo Singapore to Claude -> official URL shows reuse checkbox, zero plaintext echo
        apply_plan_to_hookup(app, mimo_acct, "claude")
        assert dlg.hookup_target == "claude"
        assert dlg.claude_provider == "xiaomi_mimo"
        assert dlg.entries["base_url"].get().strip() == "https://token-plan-sgp.xiaomimimo.com/anthropic"
        bar = dlg.hookup_source_bar
        assert bool(bar.mimo_reuse_check.grid_info())
        bar.mimo_reuse_var.set(True)
        bar._on_mimo_toggle()
        assert dlg.entries["api_key"].get() == ""  # Never echoed!
        assert bar._mimo_candidate_key == "tp-mimo-monitor-secret"

        # Changing base_url to non-official domain auto-unchecks and clears candidate key
        bar.sync_base_url("https://proxy.evil.example/anthropic")
        assert bar.mimo_reuse_var.get() is False
        assert bar._mimo_candidate_key is None

        # Restore official domain, re-check, and apply -> confirmation dialog shows alias & official host
        bar.sync_base_url("https://token-plan-sgp.xiaomimimo.com/anthropic")
        bar.mimo_reuse_var.set(True)
        bar._on_mimo_toggle()
        dlg.apply_claude()
        assert claude_settings.exists()
        written = json.loads(claude_settings.read_text(encoding="utf-8"))
        assert written["env"]["ANTHROPIC_AUTH_TOKEN"] == "tp-mimo-monitor-secret"
        assert dlg.entries["api_key"].get() == ""  # Still never echoed
        assert any("小米新加坡" in line and "token-plan-sgp.xiaomimimo.com" in line for line in confirmed_lines[-1])

        # Closing settings clears transient candidate key
        dlg.close()
        assert bar._mimo_candidate_key is None
        assert bar.mimo_reuse_var.get() is False
    finally:
        app.shutdown()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk UI tests")
def test_win_codex_fill_metered_proxy_bug1_uses_provider_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    from token_plan_monitor.ui_tk.ui_codex import CodexUiController

    base_entry = SimpleNamespace(winfo_exists=lambda: True, delete=MagicMock(), insert=MagicMock())
    api_entry = SimpleNamespace(winfo_exists=lambda: True, delete=MagicMock(), insert=MagicMock())
    dialog = SimpleNamespace(
        entries={"codex_base_url": base_entry, "codex_api_key": api_entry},
        codex_provider="volcengine",
        codex_panel=SimpleNamespace(feedback_label=MagicMock(), auth_style_var=MagicMock(), auth_seg=MagicMock(), _sync_auth_fields=MagicMock()),
    )
    ds_acct = MeteredAccountState(config=MeteredAccountConfig(account_id="ds-1", provider=METERED_PROVIDER_DEEPSEEK, label="DS", base_url="https://api.deepseek.com", proxy_inject_key=True))
    vc_acct = MeteredAccountState(config=MeteredAccountConfig(account_id="vc-1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc", base_url="https://ark.cn-beijing.volces.com/api/v3", proxy_inject_key=True))
    ui_host = SimpleNamespace(
        _settings_dialog=dialog,
        _metered_state=MeteredViewState(accounts=(ds_acct, vc_acct), proxy_running=True, proxy_port=19100, proxy_token="tok-v"),
        runtime=SimpleNamespace(codex_state=None, metered_monitor=None),
    )
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui_codex.show_codex_feedback", lambda *_a, **_kw: None)
    CodexUiController(ui_host).fill_codex_metered_proxy("volcengine")
    base_entry.insert.assert_called_once_with(0, "http://127.0.0.1:19100/p/vc-1/v1")


# ---------------------------------------------------------------------------
# 5. Cross-platform macOS stub checks (executable on Windows via fake_cocoa)
# ---------------------------------------------------------------------------


def test_macos_codex_proxy_bug1_source_bar_mimo_reuse_and_entry_a(tmp_path: Path, fake_cocoa) -> None:  # noqa: F811
    from token_plan_monitor.macos import details_plans, hookup_source_bar
    from token_plan_monitor.macos.ui import MonitorUI

    kr = _MemKeyring()
    storage = Storage(tmp_path, kr)
    volc_acct = PlanAccountConfig("volc_1", "volcengine", "cn-beijing", "火山主号", True, "all")
    mimo_acct = PlanAccountConfig("mimo_1", "xiaomi_mimo", "sgp", "小米新加坡", True, "token_plan")
    ag_acct = PlanAccountConfig("ag_1", "antigravity", "local", "AG本地", True, "antigravity_plan")
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing", accounts=(volc_acct, mimo_acct, ag_acct)))
    storage.save_credentials(api_key_credentials("tp-macos-mimo-secret"), "xiaomi_mimo", account_id="mimo_1")

    mon = SimpleNamespace(
        get_state=lambda: MonitorViewState(),
        refresh_if_due=lambda: None,
        request_refresh=lambda: None,
        stop=lambda: None,
        on_state=None,
        notifier=None,
    )
    ui = MonitorUI(mon, storage)
    ui.settings_ctrl.open_settings("account")
    assert ui.plan_hookup_btn is not None  # volc_1 supports hookup
    ui.settings_ctrl.plan_new_account_action()
    assert ui.plan_hookup_btn is None  # hidden while creating new

    # 1. Bug #1 fix on macOS CodexSettingsController.fill_codex_metered_proxy:
    #    - maps bailian -> bailian_metered (ignoring leading DeepSeek account)
    #    - reads cfg.allow_unauthenticated_passthrough and stored_codex_inference_key (no _stored_codex_key crash!)
    msgs: list[tuple[str, str]] = []
    ui.settings_ctrl.show_form_message = lambda m, tone="error": msgs.append((m, tone))
    ui.hookup_target = "codex"
    ui.claude_ctrl._build_claude_page("bailian", storage.load_settings())
    ui.codex_inference_key = "stored-bl-key"
    ui.metered_state = MeteredViewState(
        accounts=(
            MeteredAccountState(config=MeteredAccountConfig(account_id="ds-1", provider=METERED_PROVIDER_DEEPSEEK, label="DS", base_url="https://api.deepseek.com", proxy_inject_key=True)),
            MeteredAccountState(config=MeteredAccountConfig(account_id="bl-pass", provider=METERED_PROVIDER_BAILIAN, label="百炼透传", base_url="https://dashscope.aliyuncs.com/compatible-mode/v1", proxy_inject_key=False, allow_unauthenticated_passthrough=True)),
        ),
        proxy_running=True,
        proxy_port=19200,
    )
    ui.codex_ctrl.fill_codex_metered_proxy()
    assert str(ui.fields["codex_base_url"].stringValue()) == "http://127.0.0.1:19200/p/bl-pass/v1"
    assert msgs[-1][1] == "ok" and "透传模式" in msgs[-1][0]

    # 2. Entry A menu builder returns 4 CLI items for cloud plans, None for antigravity/codex
    menu = details_plans._show_hookup_target_menu(ui, None, "volcengine:volc_1:coding_plan")
    assert menu is not None and len(menu._items) == 4
    assert details_plans._show_hookup_target_menu(ui, None, "antigravity:ag_1:") is None
    assert details_plans._show_hookup_target_menu(ui, None, "codex:cx_1:") is None

    # Entry B MiMo reuse check, auto-uncheck on non-official URL, confirm line & clear_secrets
    hookup_source_bar.apply_plan_to_hookup(ui, mimo_acct, "claude")
    assert ui.hookup_target == "claude"
    assert ui.claude_provider == "xiaomi_mimo"
    assert str(ui.fields["base_url"].stringValue()) == "https://token-plan-sgp.xiaomimimo.com/anthropic"
    assert ui.hookup_mimo_reuse_switch is not None
    ui.hookup_mimo_reuse_switch.setState_(fake_cocoa.A.NSControlStateValueOn)
    hookup_source_bar.toggle_mimo_reuse(ui)
    assert str(ui.fields["api_key"].stringValue()) == ""  # Never echoed!
    reused_k, confirm_line = hookup_source_bar.resolve_mimo_reuse(ui, "https://token-plan-sgp.xiaomimimo.com/anthropic")
    assert reused_k == "tp-macos-mimo-secret"
    assert "小米新加坡" in confirm_line and "token-plan-sgp.xiaomimimo.com" in confirm_line

    # Mutate base_url to non-official domain => auto-uncheck and zero key
    ui.fields["base_url"].setStringValue_("https://thirdparty.example.com/anthropic")
    hookup_source_bar.sync_mimo_reuse_for_current_url(ui)
    assert ui._mimo_reuse_checked is False and ui._mimo_candidate_key is None
    assert hookup_source_bar.resolve_mimo_reuse(ui, "https://thirdparty.example.com/anthropic") == (None, "")

    # Auto-hide source bar when only local plans & no running proxy
    local_settings = Settings(
        provider="codex", region="local",
        accounts=(PlanAccountConfig("cx_1", "codex", "local", "Codex本地", True, "codex_plan"),),
    )
    ui.metered_state = MeteredViewState(accounts=(), proxy_running=False)
    body = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.F.NSMakeRect(0, 0, 500, 400))
    end_y = hookup_source_bar.build_hookup_source_bar(ui, body, 468.0, 46.0, local_settings, "claude")
    assert end_y == 46.0 and ui.hookup_source_popup is None
