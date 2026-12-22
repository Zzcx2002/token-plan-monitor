"""Tests for Wave 5B features: pricing CRUD, env proxy toggle, Claude proxy picker, agent expand-all, macOS theme toggle."""
from __future__ import annotations

import sys
import tkinter as tk
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core import claude_code
from token_plan_monitor.core.appearance import DARK, AppearancePreferences
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredPreferences,
    MeteredViewState,
)
from token_plan_monitor.metered.pricing import ModelPriceRule


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.data.pop((service, username), None)


def _sample_metered_state(accounts: tuple[MeteredAccountConfig, ...], *, proxy_running: bool = True) -> MeteredViewState:
    return MeteredViewState(
        accounts=tuple(
            MeteredAccountState(config=cfg, status="ok")
            for cfg in accounts
        ),
        proxy_running=proxy_running,
        proxy_port=18923,
        updated_at=datetime.now(UTC),
    )


def _walk_widgets(root: tk.Misc) -> list[tk.Misc]:
    out = [root]
    for child in root.winfo_children():
        out.extend(_walk_widgets(child))
    return out


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk UI tests")
def test_windows_metered_pricing_crud_and_env_proxy_toggle(tmp_path: Path, tk_root: tk.Tk) -> None:
    from token_plan_monitor.ui_tk.metered_settings import MeteredSettingsPanel

    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    storage.save_metered_preferences(MeteredPreferences(proxy_respect_env_proxy=True))

    page_frame = ttk.Frame(tk_root)
    try:
        metered_monitor = MagicMock()
        metered_monitor.get_proxy_token.return_value = "tok-123"
        app = SimpleNamespace(
            root=tk_root,
            storage=storage,
            metered_monitor=metered_monitor,
            colors=dict(DARK.colors),
            font_family="Segoe UI",
            px=lambda n: int(n),
            theme=DARK,
        )
        dialog = SimpleNamespace(
            window=tk_root,
            page="metered",
            app=app,
            messages={},
            entries={},
            errors={},
            _clear_errors=lambda keys: None,
            _show_validation_error=lambda msg, field=None: None,
            show_form_message=lambda msg, tone="error": app.__dict__.setdefault("last_msg", (msg, tone)),
        )
        panel = MeteredSettingsPanel(dialog, page_frame)

        assert panel.proxy_respect_env_var.get() is True
        panel.proxy_respect_env_var.set(False)
        panel.save()
        assert storage.load_metered_preferences().proxy_respect_env_proxy is False

        panel.entries["m_price_prefix"].delete(0, "end")
        panel.entries["m_price_prefix"].insert(0, "deepseek-chat")
        panel.entries["m_price_in"].delete(0, "end")
        panel.entries["m_price_in"].insert(0, "2.0")
        panel.entries["m_price_out"].delete(0, "end")
        panel.entries["m_price_out"].insert(0, "8.0")
        panel._add_price()

        overrides = storage.load_pricing_overrides()
        assert len(overrides) == 1
        assert overrides[0].model_prefix == "deepseek-chat"
        assert "1 条" in panel._override_count_label.cget("text")

        del_btns = [
            w for w in _walk_widgets(panel._overrides_frame)
            if isinstance(w, ttk.Button) and w.cget("text") == "删除"
        ]
        assert len(del_btns) == 1
        del_btns[0].invoke()

        assert storage.load_pricing_overrides() == ()
        assert "0 条" in panel._override_count_label.cget("text")
    finally:
        page_frame.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk UI tests")
def test_windows_claude_proxy_account_picker_selects_chosen_account(tmp_path: Path, tk_root: tk.Tk) -> None:
    from token_plan_monitor.ui_tk.claude_panel import ClaudePanel

    acct1 = MeteredAccountConfig(
        account_id="ds-1", provider="deepseek", label="DeepSeek 主账号", enabled=True, proxy_inject_key=True,
    )
    acct2 = MeteredAccountConfig(
        account_id="ds-2", provider="deepseek", label="DeepSeek 备用", enabled=True, proxy_inject_key=True,
    )
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())

    container = ttk.Frame(tk_root)
    try:
        metered_monitor = MagicMock()
        metered_monitor.get_proxy_token.return_value = "proxy-secret-token"
        app = SimpleNamespace(
            root=tk_root,
            storage=storage,
            metered_monitor=metered_monitor,
            _metered_state=_sample_metered_state((acct1, acct2)),
            colors=dict(DARK.colors),
            font_family="Segoe UI",
            px=lambda n: int(n),
            claude_ctrl=SimpleNamespace(
                stored_inference_key=lambda p: False,
                effective_claude_options=lambda p, **_kw: (),
                catalog_status_for=lambda p, **_kw: ("", "muted"),
            ),
        )
        dialog = SimpleNamespace(
            window=tk_root,
            app=app,
            claude_provider="volcengine",
            apply_claude=lambda: None,
            _claude_feedback=lambda msg, tone="ok": app.__dict__.setdefault("claude_msg", (msg, tone)),
            claude_model_catalog=None,
            refresh_models=lambda: None,
            entries={},
            errors={},
            error_labels={},
            _clear_errors=lambda keys: None,
            _register_tooltip=lambda *a, **kw: None,
            toggle_claude_advanced=lambda: None,
            claude_advanced=False,
            claude_advanced_button=None,
        )
        from collections import defaultdict
        seed: dict[str, str] = defaultdict(str)
        panel = ClaudePanel(dialog, container, seed)
        assert panel.proxy_account_select is not None
        panel.proxy_account_select.current(1)
        panel._fill_metered_proxy()

        expected_url = claude_code.metered_proxy_anthropic_url(18923, "ds-2")
        assert panel.entries["base_url"].get() == expected_url
        assert panel.entries["api_key"].get() == "proxy-secret-token"
        assert "DeepSeek 备用" in app.claude_msg[0]
    finally:
        container.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk UI tests")
def test_windows_popup_agents_expand_all_and_collapse(tmp_path: Path, tk_root: tk.Tk) -> None:
    from token_plan_monitor.ui_tk.popup_agents import create_agent_panel, render_popup_agents

    now = datetime.now(UTC)
    sessions = tuple(
        AgentSession(
            agent_id="claude_code",
            label="Claude Code",
            phase="running",
            source="hook",
            session_key=f"sess-{i}",
            detail=f"Task {i}",
            started_at=now,
            updated_at=now,
        )
        for i in range(26)
    )
    snap = AgentActivitySnapshot(sessions=sessions)

    container = ttk.Frame(tk_root)
    try:
        app = SimpleNamespace(
            root=tk_root,
            colors=dict(DARK.colors),
            font_family="Segoe UI",
            px=lambda n: int(n),
            theme=DARK,
            agent_preferences=SimpleNamespace(enabled=True),
            _agent_snapshot=snap,
            collapsed_agent_groups=set(),
            open_settings=lambda page: None,
        )
        create_agent_panel(app, container)
        render_popup_agents(app)

        assert len(app._agent_group_widgets) == 24
        toggle_btns = [
            w for w in _walk_widgets(app.agent_rows_frame)
            if isinstance(w, ttk.Button) and w.cget("text") == "展开全部 (+2)"
        ]
        assert len(toggle_btns) == 1

        toggle_btns[0].invoke()
        assert app._agent_groups_expanded_all is True
        assert len(app._agent_group_widgets) == 26

        collapse_btns = [
            w for w in _walk_widgets(app.agent_rows_frame)
            if isinstance(w, ttk.Button) and w.cget("text") == "收起"
        ]
        assert len(collapse_btns) == 1

        collapse_btns[0].invoke()
        assert app._agent_groups_expanded_all is False
        assert len(app._agent_group_widgets) == 24
    finally:
        container.destroy()


def test_macos_details_cycle_theme_and_pricing_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _NSObject:
        def init(self):
            return self

        @classmethod
        def alloc(cls):
            return cls()

    class _FakeBtn:
        def __init__(self) -> None:
            self.title = ""
            self.image = None
            self.tooltip = ""

        def setImage_(self, img) -> None:
            self.image = img

        def setTitle_(self, title: str) -> None:
            self.title = title

        def setImagePosition_(self, pos) -> None:
            pass

        def setFont_(self, font) -> None:
            pass

        def setToolTip_(self, tip: str) -> None:
            self.tooltip = tip

    fake_appkit = SimpleNamespace(
        NSImage=SimpleNamespace(imageWithSystemSymbolName_accessibilityDescription_=lambda n, d: f"sym:{n}"),
        NSImageOnly=1,
        NSBezelStyleRounded=1,
        NSControlStateValueOn=1,
        NSColor=SimpleNamespace(clearColor=lambda: None),
        NSFont=SimpleNamespace(systemFontOfSize_weight_=lambda s, w: None),
        NSFontWeightRegular=0,
        NSFontWeightMedium=0,
        NSFontWeightSemibold=0,
        NSFontWeightBold=0,
        NSAppearance=SimpleNamespace(currentAppearance=lambda: None),
        NSAppearanceNameAqua="aqua",
        NSAppearanceNameDarkAqua="dark",
    )
    fake_foundation = SimpleNamespace(NSObject=_NSObject, NSMakeRect=lambda x, y, w, h: (x, y, w, h))
    before_mods = set(sys.modules)
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setitem(sys.modules, "Foundation", fake_foundation)
    monkeypatch.setitem(sys.modules, "Quartz", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(super=super, python_method=lambda fn: fn))
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.theme",
        SimpleNamespace(
            PAGE_INSET=16, CARD_PAD=12, ROW_GAP=8, SEAM_HEIGHT=1, GUTTER=8,
            sized_font=lambda s, w="regular": None,
            surface=lambda *a, **kw: None,
            tone=lambda *a, **kw: None,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.widgets",
        SimpleNamespace(
            SECONDARY=None, TITLE=None, DetailsWindow=object, FocusButton=object, StatusPill=object,
            _stretch=lambda v: v, alert=lambda *a, **kw: None, button=lambda *a, **kw: None,
            card_surface=lambda *a, **kw: None, checkbox=lambda *a, **kw: (None, 0),
            document_begin=lambda *a, **kw: None, document_end=lambda *a, **kw: None,
            end_group=lambda *a, **kw: 0, form_row=lambda *a, **kw: (0, None, None),
            group_title=lambda *a, **kw: 0, kv_numeric_row=lambda *a, **kw: (0, None, None),
            label=lambda *a, **kw: None, rect=lambda x, y, w, h: (x, y, w, h),
            text_label=lambda *a, **kw: None, window_scaffold=lambda *a, **kw: None,
            popup_row=lambda *a, **kw: (0, None), stretch_label=lambda *a, **kw: 0,
            text_field=lambda *a, **kw: None,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.controller_base",
        SimpleNamespace(UiController=object, resolve_running_proxy_token=lambda _ui: ""),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.brand_icons",
        SimpleNamespace(
            BrandIconView=object,
            add_brand_icon=lambda *a, **kw: None,
            set_popup_brand_icons=lambda *a, **kw: None,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.controls",
        SimpleNamespace(FocusButton=object),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.metered_views",
        SimpleNamespace(CopyPillButton=object, SegmentedPillView=object),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.details_metered",
        SimpleNamespace(render_metered_details_document=lambda *a, **kw: None),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.details_plans",
        SimpleNamespace(
            plan_overview_header_meta=lambda *a, **kw: None,
            read_plan_switcher_selection=lambda *a, **kw: None,
            render_all_plans_document=lambda *a, **kw: None,
            render_plan_switcher=lambda *a, **kw: None,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.details_quota",
        SimpleNamespace(render_bar_row=lambda *a, **kw: None, render_ring_grid=lambda *a, **kw: None),
    )
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.layout",
        SimpleNamespace(lowest_windows=lambda *a, **kw: None, FieldValidationError=Exception),
    )

    try:
        for mod_name in (
            "token_plan_monitor.macos.details_window",
            "token_plan_monitor.macos.metered_settings_cards",
        ):
            sys.modules.pop(mod_name, None)

        storage = Storage(tmp_path, keyring_backend=_MemKeyring())
        storage.save_appearance(AppearancePreferences(theme="light"))
        rule = ModelPriceRule(
            rule_id="custom.deepseek.deepseek-chat",
            provider="deepseek",
            model_prefix="deepseek-chat",
            currency="CNY",
            input_per_m=Decimal("2"),
            output_per_m=Decimal("8"),
        )
        storage.save_pricing_overrides((rule,))

        from token_plan_monitor.macos.metered_settings_cards import delete_custom_price_rule

        updated = delete_custom_price_rule(storage, rule.rule_id)
        assert updated == ()
        assert storage.load_pricing_overrides() == ()

        from token_plan_monitor.macos.details_window import DetailsWindowController

        ctrl = DetailsWindowController.__new__(DetailsWindowController)
        ctrl._ui = ctrl
        ctrl.storage = storage
        ctrl.theme_mode = "light"
        ctrl.details_theme_button = _FakeBtn()
        applied: list[str] = []
        ctrl.apply_appearance_theme = lambda mode: (applied.append(mode), setattr(ctrl, "theme_mode", mode))

        ctrl.cycle_appearance_theme()
        assert applied == ["dark"]
        assert storage.load_appearance().theme == "dark"
        assert ctrl.details_theme_button.image == "sym:moon"

        ctrl.cycle_appearance_theme()
        assert applied == ["dark", "system"]
        assert storage.load_appearance().theme == "system"
        assert ctrl.details_theme_button.image == "sym:circle.lefthalf.filled"
    finally:
        for mod_name in list(sys.modules):
            if (
                mod_name not in before_mods
                or mod_name in (
                    "token_plan_monitor.macos.details_window",
                    "token_plan_monitor.macos.metered_settings_cards",
                )
            ) and mod_name.startswith("token_plan_monitor.macos"):
                sys.modules.pop(mod_name, None)
