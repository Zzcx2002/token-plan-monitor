"""Unit tests for Batch A settings layout: unified collapsible primitive, 5-tab layering, validation, and cross-view jump."""
from __future__ import annotations

import sys
import tkinter as tk
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_macos import fake_cocoa  # noqa: F401

from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.core.models import Credentials, Settings
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredViewState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.ui_tk.popup_metered_rows import _render_account_breakdown
from token_plan_monitor.ui_tk.settings_form_helpers import show_settings_validation_error
from token_plan_monitor.ui_tk.tk_collapsible import CollapsibleSection
from token_plan_monitor.ui_tk.tk_containers import ScrollableBody
from token_plan_monitor.ui_tk.tk_widgets import RoundedPanel


def _make_ui(tmp_path: Path):
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.macos.ui import MonitorUI

    mon = SimpleNamespace(
        get_state=lambda: MonitorViewState(),
        refresh_if_due=lambda: None,
        request_refresh=lambda: None,
        stop=lambda: None,
        on_state=None,
        notifier=None,
    )
    return MonitorUI(mon, Storage(tmp_path, _MemKeyring()))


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
    def __init__(self) -> None:
        self.pref_updates: list[Settings] = []

    def update_preferences(self, settings: Settings) -> None:
        self.pref_updates.append(settings)

    def update_configuration(self, settings, credentials, *, query=False):
        return (1, 1)

    def stop(self, timeout: float = 0.0) -> None:
        return None


@pytest.fixture(scope="module")
def tk_root():
    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


# ---------------------------------------------------------------------------
# 1. Windows Tk CollapsibleSection primitive & guardrails
# ---------------------------------------------------------------------------


def test_win_collapsible_primitive_prebuilt_summary_and_no_fit_or_update_idletasks(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    sb = ScrollableBody(tk_root, LIGHT.colors)
    sb.pack(fill="both", expand=True)
    sb._wrap_dirty = False

    content_changed_calls = 0
    bind_calls = 0
    orig_cc = sb._content_changed
    orig_bind = sb._schedule_bind_children

    def _spy_cc(ev):
        nonlocal content_changed_calls
        content_changed_calls += 1
        return orig_cc(ev)

    def _spy_bind():
        nonlocal bind_calls
        bind_calls += 1
        return orig_bind()

    monkeypatch.setattr(sb, "_content_changed", _spy_cc)
    monkeypatch.setattr(sb, "_schedule_bind_children", _spy_bind)

    update_calls = 0
    orig_uid = tk_root.update_idletasks

    def _forbid_uid():
        nonlocal update_calls
        update_calls += 1
        return orig_uid()

    monkeypatch.setattr(tk_root, "update_idletasks", _forbid_uid)

    store: dict[str, bool] = {}
    sec = CollapsibleSection(
        sb.content, LIGHT.colors, "Segoe UI", "高级设置",
        summary="运行中 :18765", summary_tone="info",
        section_key="demo:adv", state_store=store, scroll_body=sb,
    )
    sec.grid(row=0, column=0, sticky="ew")
    entry = tk.Entry(sec.body)
    entry.insert(0, "prebuilt-val")
    entry.grid(row=0, column=0, sticky="ew")

    # Collapsed initially: child is pre-built, body wrapper hidden, summary pill visible
    assert not sec.expanded
    assert entry.get() == "prebuilt-val"
    assert not sec._body_wrap.winfo_manager()
    assert bool(sec._summary_lbl.grid_info())
    assert sec._summary_lbl.cget("bg") == LIGHT.colors["status_info_tint"]
    assert sec._summary_lbl.cget("fg") == LIGHT.colors["status_info_text"]

    # Default tone uses muted gray text with no capsule background
    sec.set_summary("已关闭", tone="default")
    assert sec._summary_lbl.cget("bg") == LIGHT.colors["card"]
    assert sec._summary_lbl.cget("fg") == LIGHT.colors["muted"]
    assert int(str(sec._summary_lbl.cget("padx"))) == 0

    # Expand: summary hidden, body shown, _wrap_dirty=True, zero update_idletasks
    sec.expand()
    assert sec.expanded
    assert store["demo:adv"] is True
    assert bool(sec._body_wrap.winfo_manager())
    assert not sec._summary_lbl.grid_info()
    assert sb._wrap_dirty is True
    assert content_changed_calls >= 1
    assert bind_calls >= 1
    assert update_calls == 0

    # Theme switch updates colors without destroying pre-built entry
    sec.set_theme(DARK.colors)
    assert sec._title_lbl.cget("fg") == DARK.colors["text"]
    assert entry.get() == "prebuilt-val"

    # Toggle back to collapsed: summary returns, state persisted
    sec.toggle()
    assert not sec.expanded
    assert store["demo:adv"] is False
    assert bool(sec._summary_lbl.grid_info())
    assert update_calls == 0

    # Re-building with same session state_store restores expanded state
    sec.expand()
    sec2 = CollapsibleSection(
        sb.content, LIGHT.colors, "Segoe UI", "高级设置",
        section_key="demo:adv", state_store=store, scroll_body=sb,
    )
    assert sec2.expanded is True


def test_win_validation_error_auto_expands_section(tk_root: tk.Tk) -> None:
    from tkinter import ttk

    host = tk.Frame(tk_root)
    host.pack(fill="both", expand=True)
    sb = ScrollableBody(host, LIGHT.colors)
    sb.pack(fill="both", expand=True)
    sec = CollapsibleSection(sb.content, LIGHT.colors, "Segoe UI", "低额度告警", scroll_body=sb)
    sec.grid(row=0, column=0, sticky="ew")
    entry = ttk.Entry(sec.body)
    entry.grid(row=0, column=0, sticky="ew")
    err_lbl = ttk.Label(sec.body)
    dialog = SimpleNamespace(
        app=SimpleNamespace(px=lambda n: n),
        window=tk_root,
        body=sb,
        entries={"alert_threshold": entry},
        errors={"alert_threshold": err_lbl},
        _field_sections={"alert_threshold": sec},
        _fit=lambda: None,
        show_form_message=lambda msg, tone="error": None,
    )
    try:
        assert not sec.expanded
        show_settings_validation_error(dialog, "阈值必须在 1–99 之间", "alert_threshold")
        assert sec.expanded is True
        assert err_lbl.cget("text") == "阈值必须在 1–99 之间"
    finally:
        host.destroy()


# ---------------------------------------------------------------------------
# 2. Windows Tk 5-tab naming, metered proxy_error/openai_compatible/alert_enabled,
#    account Option B, and clickable model breakdown jump
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk UI tests")
def test_win_settings_5_tabs_and_metered_layering_and_save_transaction(tmp_path: Path) -> None:
    from token_plan_monitor.ui_tk.ui import MonitorUI

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing"))
    storage.save_credentials(Credentials("ak-1", "sk-1"), "volcengine")
    app = MonitorUI(_FakeMonitor(), storage)
    try:
        app._create_popup()
        app._metered_state = MeteredViewState(
            accounts=(),
            proxy_running=False,
            proxy_error="端口 18765 已被占用",
        )
        app.open_settings("account")
        dialog = app._settings_dialog
        assert dialog is not None

        # 5 unified tab labels
        tab_labels = tuple(lbl for _k, lbl in dialog.page_segment.items)
        assert tab_labels == ("套餐", "按量", "偏好", "Agent 监控", "Agent 接入")

        # Account page Option B: label/ak/sk/region in L1; plan_scope in L2
        assert "account_label" in dialog.entries
        assert "region" in dialog.entries
        assert dialog.account_advanced_section is not None
        assert not dialog.account_advanced_section.expanded
        assert dialog.plan_scope_combo is not None

        # Metered page: proxy_error banner shown + L2-2 auto-expanded
        dialog.show_page("metered")
        mp = dialog.metered_panel
        assert mp is not None
        assert mp._proxy_error_banner is not None
        assert "18765" in mp._proxy_error_banner.label.cget("text")
        assert mp.pipeline_section.expanded is True
        assert mp.budget_section.expanded is False
        assert mp.fx_section.expanded is False

        # Non-openai_compatible: m_base_url lives inside L2-2 pipeline_section
        assert dialog._field_sections.get("m_base_url") is mp.pipeline_section

        # Migrated alert_enabled lives in L2-1 budget_section and saves in same transaction
        assert mp.alert_enabled_var.get() is True
        mp.alert_enabled_var.set(False)
        if "m_api_key" in mp.entries:
            mp.entries["m_api_key"].insert(0, "sk-test-metered")
        else:
            mp.entries["m_ak"].insert(0, "ak-test-metered")
            mp.entries["m_sk"].insert(0, "sk-test-metered")
        mp.save()
        saved_prefs = storage.load_metered_preferences()
        assert saved_prefs.alert_enabled is False

        # openai_compatible: m_base_url stays in L1 (NOT registered in pipeline_section)
        mp.build(override_provider="openai_compatible", creating_new=True)
        assert "m_base_url" in mp.entries
        assert dialog._field_sections.get("m_base_url") is None

        # Agents page: all 14 catalog vars prebuilt even when L2-2 collapsed
        dialog.show_page("agents")
        assert len(dialog._agent_catalog_vars) == 14
        assert dialog.agents_notif_section.expanded is False
        assert dialog.agents_extended_section.expanded is False

        # Claude page: Win Claude advanced options collapsed by default, base_url in L1
        dialog.show_page("claude")
        assert dialog.claude_panel is not None
        assert dialog.claude_panel.advanced_section.expanded is False
        assert "base_url" in dialog.entries
        assert dialog._field_sections.get("base_url") is None
        assert dialog._field_sections.get("claude_auto_model") is dialog.claude_panel.advanced_section

        # Codex / Hermes / OpenClaw targets also default L2 collapsed with base_url in L1
        dialog.hookup_target = "codex"
        dialog._build_claude(dialog.claude_provider)
        assert dialog.codex_panel is not None
        assert dialog.codex_panel.advanced_section.expanded is False
        assert dialog._field_sections.get("codex_base_url") is None
        dialog.hookup_target = "hermes"
        dialog._build_claude(dialog.claude_provider)
        assert dialog.hookup_panel is not None
        assert dialog.hookup_panel.advanced_section.expanded is False
        assert dialog._field_sections.get("hookup_base_url") is None
        dialog.hookup_target = "openclaw"
        dialog._build_claude(dialog.claude_provider)
        assert dialog.hookup_panel is not None
        assert dialog.hookup_panel.advanced_section.expanded is False
        assert dialog._field_sections.get("hookup_base_url") is None
    finally:
        app.shutdown()


def test_win_popup_metered_model_row_clicks_open_token_stats(tk_root: tk.Tk) -> None:
    opened: list[str | None] = []
    app = SimpleNamespace(
        colors=LIGHT.colors,
        font_family="Segoe UI",
        px=lambda n: n,
        toggle_metered_account_expand=lambda _aid: None,
        open_token_stats=lambda model_filter=None: opened.append(model_filter),
    )
    acard = RoundedPanel(tk_root, radius=10, fill=LIGHT.colors["card"], outline=LIGHT.colors["border"], background=LIGHT.colors["surface"])
    acard.pack(fill="x")
    acct = SimpleNamespace(
        account_id="ds-main",
        model_rows=(
            ModelCostSummary(
                model="deepseek-chat",
                usage=TokenUsageBreakdown(1000, 500, 1500, 0, 0, 2),
                cost=Decimal("0.42"),
                currency="CNY",
                has_unpriced=False,
            ),
        ),
    )
    refs = _render_account_breakdown(app, acard, acct, {"ds-main"})
    assert refs is not None and len(refs["row_frames"]) == 1
    row_f = refs["row_frames"][0]
    tk_root.deiconify()
    try:
        tk_root.update()
        row_f.event_generate("<Button-1>")
        tk_root.update()
    finally:
        tk_root.withdraw()
    assert opened == ["deepseek-chat"]


# ---------------------------------------------------------------------------
# 3. macOS AppKit stub tests: CollapsibleSection, relayout_sections,
#    validation shift, focus_settings_field, Option B account, metered, claude,
#    and clickable details_metered jump
# ---------------------------------------------------------------------------


def test_macos_collapsible_relayout_validation_shift_and_focus_expand(fake_cocoa, tmp_path: Path) -> None:  # noqa: F811
    from token_plan_monitor.macos.collapsible import CollapsibleSection, register_section, relayout_sections

    ui = _make_ui(tmp_path)
    ui.open_settings("account")

    # 5 unified tab labels & segmentCount == 5
    assert ui.settings_tabs.segmentCount() == 5
    labels = tuple(ui.settings_tabs.labelForSegment_(i) for i in range(5))
    assert labels == ("套餐", "按量", "偏好", "Agent 监控", "Agent 接入")

    # Account page Option B: plan_label, ak, sk, region directly on ui.settings_body
    for key in ("plan_label", "ak", "sk", "region"):
        assert ui.field_wells[key].superview() == ui.settings_body
    assert ui.account_advanced_section is not None
    assert ui.account_advanced_section.expanded is False
    assert ui.field_wells["region"].frame().origin.y + ui.field_wells["region"].frame().size.height <= ui.help_button.frame().origin.y

    # Metered page: proxy_error banner + L2-2 auto-expand + alert_enabled in L2-1 + openai_compatible L1 base_url
    ui.metered_state = MeteredViewState(accounts=(), proxy_running=False, proxy_error="Address already in use :18765")
    ui.show_settings_page("metered")
    assert ui.metered_proxy_error_banner is not None
    assert ui.metered_pipeline_section.expanded is True
    assert ui.metered_budget_section.expanded is False
    assert ui.metered_fx_section.expanded is False
    assert ui.metered_alert_enabled_btn.superview() == ui.metered_budget_section.body_view
    assert ui.field_wells["m_base_url"].superview() == ui.metered_pipeline_section.body_view

    # show_field_error inside expanded budget_section shifts downstream pipeline_section down; clear restores
    ui.metered_budget_section.expand(animate=False)
    pipe_y_before = ui.metered_pipeline_section.container.frame().origin.y
    ui.settings_ctrl.show_field_error("m_daily_budget", "必须为正数")
    pipe_y_err = ui.metered_pipeline_section.container.frame().origin.y
    assert pipe_y_err > pipe_y_before
    ui.settings_ctrl.clear_field_errors(page="metered")
    assert abs(ui.metered_pipeline_section.container.frame().origin.y - pipe_y_before) < 1.0

    # Toggling section clears active field errors first
    ui.settings_ctrl.show_field_error("m_daily_budget", "必须为正数")
    assert "m_daily_budget" in ui._field_error_states
    ui.metered_budget_section.collapse(animate=False)
    assert "m_daily_budget" not in ui._field_error_states

    # focus_settings_field auto-expands collapsed section + updates key order
    assert ui.metered_fx_section.expanded is False
    ui.settings_ctrl.focus_settings_field("m_fx_usd")
    assert ui.metered_fx_section.expanded is True

    # openai_compatible keeps m_base_url directly on settings_body (L1)
    ui.metered_settings_ctrl._build_metered_page(override_provider="openai_compatible", creating_new=True)
    ui.show_settings_page("metered")
    assert ui.field_wells["m_base_url"].superview() == ui.settings_body

    # Preferences page: interval in L1 (directly on settings_body); L2-1/L2-2 collapsed by default
    ui.show_settings_page("preferences")
    assert ui.fields["interval"].superview() == ui.settings_body
    assert ui.prefs_alerts_section.expanded is False
    assert ui.prefs_about_section.expanded is False
    ui.settings_ctrl.focus_settings_field("alert_threshold")
    assert ui.prefs_alerts_section.expanded is True

    # Agents page: all 14 catalog buttons prebuilt even with L2-2 collapsed; focus auto-expands agent_custom
    ui.show_settings_page("agents")
    assert len(ui.agent_catalog_buttons) == 14
    assert ui.agents_notif_section.expanded is False
    assert ui.agents_extended_section.expanded is False
    ui.settings_ctrl.focus_settings_field("agent_custom")
    assert ui.agents_extended_section.expanded is True

    # Claude page: initial hidden, nextKeyView contracts, scrollable collapsed height > 530pt
    ui.claude_advanced_expanded = False
    ui._section_expanded_state.pop("hookup:claude:advanced", None)
    ui.show_settings_page("claude")
    assert ui.claude_advanced_body.isHidden() is True
    assert ui.claude_advanced_button._next_key == ui.cancel_button
    assert ui.settings_body.frame().size.height > 530.0
    ui.settings_ctrl.focus_settings_field("auto_model")
    assert ui.claude_advanced_body.isHidden() is False
    assert ui.claude_advanced_button._next_key == ui.auto_popup

    # Standalone CollapsibleSection summary pill vs default gray visibility
    host = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 500, 100))
    s = CollapsibleSection(host, 0, 500, "测试区", summary="运行中 :18765", summary_tone="info")
    s.finish_body(60.0)
    register_section(host, s)
    assert s.summary_label.isHidden() is False and s.summary_pill.isHidden() is False
    s.set_summary("默认", tone="default")
    assert s.summary_label.isHidden() is False and s.summary_pill.isHidden() is True
    s.expand(animate=False)
    assert s.summary_label.isHidden() is True and s.summary_pill.isHidden() is True
    assert relayout_sections(host) > 60.0


def test_macos_details_metered_model_row_jump_command(fake_cocoa, tmp_path: Path) -> None:  # noqa: F811
    from token_plan_monitor.macos.details_metered import render_metered_details_document
    from token_plan_monitor.macos.details_plans import dispatch_macos_command

    ui = _make_ui(tmp_path)
    shown: list[str | None] = []
    ui.token_stats_ctrl.show_token_stats = lambda model_filter=None: shown.append(model_filter)
    ui.metered_state = MeteredViewState(
        accounts=(
            MeteredAccountState(
                config=MeteredAccountConfig(account_id="ds", provider="deepseek", label="DeepSeek"),
                status="ok",
                model_breakdown=(
                    ModelCostSummary(
                        model="deepseek-reasoner",
                        usage=TokenUsageBreakdown(2000, 800, 2800, 0, 0, 3),
                        cost=Decimal("1.20"),
                        currency="CNY",
                        has_unpriced=False,
                    ),
                ),
            ),
        ),
    )
    ui.metered_expanded_accounts.add("ds")
    content = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 500, 600))
    render_metered_details_document(ui, content, 10.0, 452.0, 500.0, visible=True)

    # Find clickable row overlay button with open-token-model:deepseek-reasoner identifier
    found_ids: list[str] = []

    def _walk(view) -> None:
        ident = view.identifier() if hasattr(view, "identifier") else None
        if isinstance(ident, str) and ident.startswith("open-token-model:"):
            found_ids.append(ident)
        for sub in (view.subviews() if hasattr(view, "subviews") else ()):
            _walk(sub)

    _walk(content)
    assert "open-token-model:deepseek-reasoner" in found_ids
    dispatch_macos_command(ui, "open-token-model:deepseek-reasoner")
    assert shown == ["deepseek-reasoner"]

    # None model id never produces "open-token-model:None" and dispatches model_filter=None
    ui.metered_state = MeteredViewState(
        accounts=(
            MeteredAccountState(
                config=MeteredAccountConfig(account_id="ds", provider="deepseek", label="DeepSeek"),
                status="ok",
                model_breakdown=(
                    ModelCostSummary(
                        model=None,  # type: ignore[arg-type]
                        usage=TokenUsageBreakdown(100, 50, 150, 0, 0, 1),
                        cost=Decimal("0.10"),
                        currency="CNY",
                        has_unpriced=False,
                    ),
                ),
            ),
        ),
    )
    content2 = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 500, 600))
    render_metered_details_document(ui, content2, 10.0, 452.0, 500.0, visible=True)
    found_ids2: list[str] = []

    def _walk2(view) -> None:
        ident = view.identifier() if hasattr(view, "identifier") else None
        if isinstance(ident, str) and ident.startswith("open-token-model:"):
            found_ids2.append(ident)
        for sub in (view.subviews() if hasattr(view, "subviews") else ()):
            _walk2(sub)

    _walk2(content2)
    assert "open-token-model:" in found_ids2
    assert "open-token-model:None" not in found_ids2
    dispatch_macos_command(ui, "open-token-model:")
    assert shown[-1] is None


def test_macos_collapsed_show_field_error_survives_focus_and_summary_single_line(fake_cocoa, tmp_path: Path) -> None:  # noqa: F811
    from token_plan_monitor.macos.collapsible import CollapsibleSection

    ui = _make_ui(tmp_path)
    ui.open_settings("metered")
    assert ui.metered_budget_section.expanded is False

    # show_field_error -> focus_settings_field on collapsed section keeps error state intact
    ui.settings_ctrl.show_field_error("m_daily_budget", "必须为正数")
    assert ui.metered_budget_section.expanded is True
    assert "m_daily_budget" in ui._field_error_states
    ui.settings_ctrl.focus_settings_field("m_daily_budget", shake=True)
    assert ui.metered_budget_section.expanded is True
    assert "m_daily_budget" in ui._field_error_states
    assert ui._field_error_states["m_daily_budget"]["label"] is not None

    # Same contract on collapsed prefs:alerts section
    ui.show_settings_page("preferences")
    assert ui.prefs_alerts_section.expanded is False
    ui.settings_ctrl.show_field_error("alert_threshold", "阈值需在 1-99")
    ui.settings_ctrl.focus_settings_field("alert_threshold", shake=True)
    assert ui.prefs_alerts_section.expanded is True
    assert "alert_threshold" in ui._field_error_states

    # Single-line summary_label sizes beyond 56pt without wrapping/clipping
    host = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 500, 120))
    sec = CollapsibleSection(host, 0, 500, "预算与告警", summary="3 项已配置 · 日 ¥100", summary_tone="info")
    sec.finish_body(40.0)
    assert sec.summary_label.frame().size.width > 56.0
    assert sec.summary_label.frame().size.height <= 20.0
    assert sec.summary_pill.frame().size.width >= sec.summary_label.frame().size.width + 14.0


def test_macos_prefs_alert_denied_and_legacy_dead_force_expand_over_cache(fake_cocoa, tmp_path: Path) -> None:  # noqa: F811
    from token_plan_monitor.core.models import AlertSettings

    ui = _make_ui(tmp_path)
    ui.storage.save_settings(Settings(provider="volcengine", region="cn-beijing", alert=AlertSettings(enabled=True, threshold_percent=15, notify_on_reset=True)))

    # 1. authorization_status() == "denied" overrides cached collapsed state
    ui.notifier = SimpleNamespace(authorization_status=lambda: "denied", legacy_dead=False, request_authorization=lambda: None)
    ui.open_settings("preferences")
    ui._section_expanded_state["prefs:alerts"] = False
    ui.settings_ctrl._build_preferences_page(ui.storage.load_settings())
    assert ui.prefs_alerts_section.expanded is True
    assert ui.prefs_alerts_section._summary_tone == "warning"
    assert ui.alert_status_box.fill == "warning-tint"

    # 2. legacy_dead=True overrides cached collapsed state even when status != "denied"
    ui.notifier = SimpleNamespace(authorization_status=lambda: "unavailable", legacy_dead=True, request_authorization=lambda: None)
    ui._section_expanded_state["prefs:alerts"] = False
    ui.settings_ctrl._build_preferences_page(ui.storage.load_settings())
    assert ui.prefs_alerts_section.expanded is True
    assert ui.prefs_alerts_section._summary_tone == "warning"
    assert ui.alert_status_box.fill == "warning-tint"


def test_collapsed_save_preserves_all_hidden_l2_fields_macos_and_win(fake_cocoa, tmp_path: Path) -> None:  # noqa: F811
    from token_plan_monitor.core.models import AlertSettings

    # macOS preferences collapsed L2 save preserves alert enabled/threshold/reset
    ui = _make_ui(tmp_path / "mac")
    orig = Settings(
        provider="volcengine",
        region="cn-beijing",
        refresh_minutes=10,
        alert=AlertSettings(enabled=True, threshold_percent=23, notify_on_reset=True),
    )
    ui.storage.save_settings(orig)
    saved_prefs: list[Settings] = []
    ui.monitor.update_preferences = lambda s: (ui.storage.save_settings(s), saved_prefs.append(s))
    ui.notifier = SimpleNamespace(authorization_status=lambda: "authorized", legacy_dead=False, request_authorization=lambda: None)
    ui.open_settings("preferences")
    assert ui.prefs_alerts_section.expanded is False
    ui.fields["interval"].setStringValue_("15")
    ui.settings_ctrl.save_monitor_preferences()
    assert saved_prefs and saved_prefs[-1].refresh_minutes == 15
    assert saved_prefs[-1].alert == AlertSettings(enabled=True, threshold_percent=23, notify_on_reset=True)

    # Windows preferences collapsed L2 save preserves alert fields too
    import sys

    if sys.platform == "win32":
        from token_plan_monitor.ui_tk.ui import MonitorUI as WinMonitorUI

        storage_w = Storage(tmp_path / "win", _MemKeyring())
        storage_w.save_settings(orig)
        mon_w = _FakeMonitor()
        app_w = WinMonitorUI(mon_w, storage_w)
        try:
            app_w._create_popup()
            app_w.open_settings("preferences")
            dlg = app_w._settings_dialog
            assert dlg is not None
            assert dlg.prefs_alerts_section.expanded is False
            dlg.entries["refresh"].delete(0, "end")
            dlg.entries["refresh"].insert(0, "20")
            dlg._save_preferences()
            assert mon_w.pref_updates and mon_w.pref_updates[-1].refresh_minutes == 20
            assert mon_w.pref_updates[-1].alert == AlertSettings(enabled=True, threshold_percent=23, notify_on_reset=True)
        finally:
            app_w.shutdown()


def test_macos_collapsible_set_expanded_calls_on_toggle_before_key_order(
    request: pytest.FixtureRequest,
) -> None:
    if sys.platform == "darwin":
        import AppKit as A

        A.NSApplication.sharedApplication()
        from token_plan_monitor.macos.controls import FlippedView

        host = FlippedView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 500, 120))
    else:
        cocoa = request.getfixturevalue("fake_cocoa")
        host = cocoa.A.NSView.alloc().initWithFrame_(cocoa.Rect(0, 0, 500, 120))

    from token_plan_monitor.macos.collapsible import CollapsibleSection, register_section

    events: list[tuple[str, bool | None]] = []
    ctrl = SimpleNamespace(
        clear_field_errors=lambda **_kw: None,
        update_settings_key_order=lambda: events.append(("key_order", None)),
    )
    sec = CollapsibleSection(
        host,
        0,
        500,
        "高级选项",
        ctrl=ctrl,
        on_toggle=lambda expanded: events.append(("on_toggle", expanded)),
    )
    sec.finish_body(40.0)
    register_section(host, sec)

    sec.set_expanded(True, animate=False)
    assert events == [("on_toggle", True), ("key_order", None)]

    events.clear()
    sec.set_expanded(False, animate=False)
    assert events == [("on_toggle", False), ("key_order", None)]

    none_events: list[str] = []
    ctrl_none = SimpleNamespace(
        clear_field_errors=lambda **_kw: None,
        update_settings_key_order=lambda: none_events.append("key_order"),
    )
    sec_none = CollapsibleSection(host, 0, 500, "默认区", ctrl=ctrl_none, on_toggle=None)
    sec_none.finish_body(40.0)
    register_section(host, sec_none)
    sec_none.set_expanded(True, animate=False)
    sec_none.set_expanded(False, animate=False)
    assert none_events == ["key_order", "key_order"]
