"""Unified tests for declarative multi-CLI hookup core, state, storage, runtime, and UI."""
from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

import pytest

from token_plan_monitor.core.hermes_cli import apply_hermes_config, read_hermes_document
from token_plan_monitor.core.hookup_state import AgentHookupState, metered_proxy_url_for_target
from token_plan_monitor.core.hookup_targets import (
    GENERIC_HOOKUP_TARGET_IDS,
    HOOKUP_TARGET_ORDER,
    HOOKUP_TARGETS,
    GenericHookupPrefs,
    get_hookup_target,
)
from token_plan_monitor.core.model_catalog import resolve_catalog_endpoint
from token_plan_monitor.core.openclaw_cli import resolve_openclaw_paths
from token_plan_monitor.core.settings_rules import FieldValidationError, validate_generic_hookup_form
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.providers import HOOKUP_PROVIDERS, get_provider
from token_plan_monitor.runtime import AppRuntime


class _FakeKeyring:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._data.pop((service, username), None)


def test_hookup_target_order_names_capabilities_and_reload_hints() -> None:
    assert HOOKUP_TARGET_ORDER == ("claude", "codex", "hermes", "openclaw")
    assert GENERIC_HOOKUP_TARGET_IDS == ("hermes", "openclaw")
    assert [HOOKUP_TARGETS[k].display_name for k in HOOKUP_TARGET_ORDER] == [
        "Claude Code",
        "Codex",
        "Hermes",
        "OpenClaw",
    ]
    # Never abbreviate OpenClaw to OC
    for spec in HOOKUP_TARGETS.values():
        assert spec.display_name != "OC"
    hermes = get_hookup_target("hermes")
    openclaw = get_hookup_target("openclaw")
    assert hermes.supports_reasoning_effort is True
    assert openclaw.supports_reasoning_effort is False
    assert "默认热加载" in openclaw.reload_hint
    assert "Gateway" in openclaw.reload_hint
    # Built-in providers exclude keyless Antigravity and Codex
    ids = tuple(p.id for p in HOOKUP_PROVIDERS)
    assert ids == ("volcengine", "bailian", "xiaomi_mimo")
    assert "antigravity" not in ids and "codex" not in ids


def test_protocol_catalog_scope_sharing_isolation_and_invalid_scope(tmp_path: Path) -> None:
    fresh_storage = Storage(tmp_path / "missing_models", _FakeKeyring())
    assert not fresh_storage.models_path.exists()
    with pytest.raises(ValueError, match="Unknown model catalog scope"):
        fresh_storage.load_model_catalog("bailian", scope="invalid_scope")
    with pytest.raises(ValueError, match="Unknown model catalog scope"):
        fresh_storage.load_model_catalog_entry("bailian", scope="invalid_scope")

    storage = Storage(tmp_path, _FakeKeyring())
    url = "https://coding.dashscope.aliyuncs.com/v1"
    storage.save_model_catalog("bailian", ("m-openai-1",), scope="openai", base_url=url)
    assert storage.load_model_catalog("bailian", scope="codex", base_url=url) == ("m-openai-1",)
    assert storage.load_model_catalog("bailian", scope="claude", base_url=url) == ()
    assert storage.load_model_catalog("bailian", scope="anthropic", base_url=url) == ()

    anth_url = "https://ark.cn-beijing.volces.com/api/coding"
    storage.save_model_catalog("volcengine", ("m-anth-1",), scope="anthropic", base_url=anth_url)
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=anth_url) == ("m-anth-1",)
    assert storage.load_model_catalog("volcengine", scope="openai", base_url=anth_url) == ()

    ep = resolve_catalog_endpoint("https://proxy.example.com/custom", scope="openai")
    assert ep.models_url == "https://proxy.example.com/custom/models"

    with pytest.raises(ValueError, match="Unknown model catalog scope"):
        storage.load_model_catalog("bailian", scope="invalid_scope")
    with pytest.raises(ValueError, match="Unknown model catalog scope"):
        storage.save_model_catalog("bailian", ("x",), scope="invalid_scope")
    with pytest.raises(ValueError, match="Unknown model catalog scope"):
        storage.clear_model_catalog("bailian", scope="invalid_scope")


def test_generic_hookup_prefs_and_runtime_stop_all_clears_all_secrets(tmp_path: Path) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    prefs = GenericHookupPrefs(
        model="qwen3.8-max",
        base_url="https://coding.dashscope.aliyuncs.com/v1",
        api_mode="codex_responses",
        auth_style="env_key",
        env_key="DASHSCOPE_API_KEY",
        reasoning_effort="medium",
    )
    storage.save_hookup_prefs(prefs, "hermes", "bailian")
    assert storage.load_hookup_prefs("hermes", "bailian") == prefs
    assert storage.load_hookup_prefs("openclaw", "bailian") == GenericHookupPrefs()
    assert not storage.claude_path.exists()
    assert not storage.codex_path.exists()

    # Provider protocol base_url helpers
    bailian = get_provider("bailian")
    assert bailian.default_openai_base_url("cn-beijing", "coding_plan") == "https://coding.dashscope.aliyuncs.com/v1"
    assert bailian.default_hookup_base_url("cn-beijing", api_mode="anthropic_messages") == "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic"
    assert bailian.default_hookup_base_url("cn-beijing", api_mode="chat_completions") == "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"

    # AppRuntime registers all 4 hookup targets and stop_all() wipes every secret
    stub_mon = SimpleNamespace(on_state=None, on_multi_state=None, notifier=None, stop=lambda **_kw: None)
    runtime = AppRuntime(storage, monitor=stub_mon, agent_monitor=None, metered_monitor=None)
    assert set(runtime.hookup_states.keys()) == {"claude", "codex", "hermes", "openclaw"}
    assert runtime.hookup_states["claude"] is runtime.claude_state
    assert runtime.hookup_states["codex"] is runtime.codex_state

    runtime.claude_state.key_drafts["bailian"] = "secret-c"
    runtime.codex_state.key_drafts["bailian"] = "secret-x"
    runtime.hookup_states["hermes"].key_drafts[("hermes", "bailian")] = "secret-h"
    runtime.hookup_states["openclaw"].key_drafts[("openclaw", "bailian")] = "secret-o"
    runtime.stop_all()
    assert runtime.claude_state.key_drafts == {}
    assert runtime.codex_state.key_drafts == {}
    assert runtime.hookup_states["hermes"].key_drafts == {}
    assert runtime.hookup_states["openclaw"].key_drafts == {}


def test_generic_validation_unofficial_https_and_proxy_url_helpers(tmp_path: Path) -> None:
    # Unofficial HTTPS domain is allowed but flagged base_url_verified=False for confirmation warning
    req = validate_generic_hookup_form(
        "hermes", "volcengine", "cn-beijing", "doubao-seed-2.0-code", "",
        "https://gateway.thirdparty.example/v1", "chat_completions", "api_key", "dummy-key", None,
    )
    assert req.base_url_verified is False

    # Official URL is verified
    req_ok = validate_generic_hookup_form(
        "openclaw", "bailian", "cn-beijing", "qwen3.8-max", "",
        "https://coding.dashscope.aliyuncs.com/v1", "openai-completions", "api_key", "dummy-key", None,
    )
    assert req_ok.base_url_verified is True

    # Antigravity is rejected
    with pytest.raises(FieldValidationError):
        validate_generic_hookup_form(
            "hermes", "antigravity", "local", "gemini-2.5-pro", "",
            "https://example.com/v1", "chat_completions", "api_key", "dummy-key", None,
        )

    # Local proxy URLs adapt to protocol
    assert metered_proxy_url_for_target("hermes", 18765, "acct1", "chat_completions") == "http://127.0.0.1:18765/p/acct1/v1"
    assert metered_proxy_url_for_target("hermes", 18765, "acct1", "anthropic_messages") == "http://127.0.0.1:18765/p/acct1/anthropic"
    assert metered_proxy_url_for_target("openclaw", 18765, "acct1", "anthropic-messages") == "http://127.0.0.1:18765/p/acct1/anthropic"

    # State seed reads live Hermes config when present
    storage = Storage(tmp_path, _FakeKeyring())
    state = AgentHookupState(storage, "hermes")
    hermes_cfg = tmp_path / "hermes" / "config.yaml"
    state.set_path_override("hermes", hermes_cfg)
    apply_hermes_config(
        hermes_cfg,
        validate_generic_hookup_form(
            "hermes", "bailian", "cn-beijing", "qwen3.8-max", "",
            "https://coding.dashscope.aliyuncs.com/v1", "codex_responses", "api_key", "dummy-k", None, "", "high",
        ),
    )
    seeded = state.seed("bailian", target_id="hermes")
    assert seeded["model"] == "qwen3.8-max"
    assert seeded["api_mode"] == "codex_responses"
    assert seeded["reasoning_effort"] == "high"


def test_windows_tk_hookup_ui_capabilities_proxy_confirmation_and_regression(tmp_path: Path) -> None:
    from token_plan_monitor.core.appearance import LIGHT
    from token_plan_monitor.core.models import Settings
    from token_plan_monitor.ui_tk.agent_hookup_page import apply_hookup_config
    from token_plan_monitor.ui_tk.settings_claude_page import build_claude_page
    from token_plan_monitor.ui_tk.settings_view import SettingsDialog
    from token_plan_monitor.ui_tk.ui_claude import ClaudeUiController
    from token_plan_monitor.ui_tk.ui_codex import CodexUiController
    from token_plan_monitor.ui_tk.ui_hookup import GenericHookupUiController

    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        storage = Storage(tmp_path, _FakeKeyring())
        stub_mon = SimpleNamespace(on_state=None, on_multi_state=None, notifier=None, stop=lambda **_kw: None)
        runtime = AppRuntime(storage, monitor=stub_mon, agent_monitor=None, metered_monitor=None)
        hermes_path = tmp_path / "hermes" / "config.yaml"
        oc_paths = resolve_openclaw_paths({"OPENCLAW_STATE_DIR": str(tmp_path / "oc")}, tmp_path)

        confirm_prompts: list[list[str]] = []
        confirm_answer = {"allow": False}

        class _FakeApp:
            def __init__(self) -> None:
                self.root = root
                self.storage = storage
                self.runtime = runtime
                self.colors = dict(LIGHT.colors)
                self.theme = LIGHT
                self.theme_mode = "light"
                self.quota_style = "ring"
                self.font_family = "Segoe UI"
                self.settings_window = None
                self.settings_body = None
                self._settings_dialog = None
                self._applying_claude = False
                self._applying_codex = False
                self._applying_hookup = False
                self._pending_claude_writes: dict = {}
                self.inference_key = None
                self.codex_inference_key = None
                self.hookup_inference_key = None
                self.claude_paths_override = (tmp_path / "claude" / "settings.json", tmp_path / "claude" / ".claude.json")
                self.codex_path_override = tmp_path / "codex" / "config.toml"
                self._fetch_model_ids = lambda *_a, **_kw: ()
                self.hookup_path_overrides = {"hermes": hermes_path, "openclaw": oc_paths}
                self._metered_state = SimpleNamespace(
                    proxy_running=True,
                    proxy_port=18765,
                    proxy_token="proxy-tok-123",
                    accounts=(
                        SimpleNamespace(
                            config=SimpleNamespace(
                                account_id="m_volc",
                                label="火山按量",
                                provider="volcengine_metered",
                                enabled=True,
                                proxy_inject_key=True,
                            )
                        ),
                        SimpleNamespace(
                            config=SimpleNamespace(
                                account_id="m_bailian",
                                label="百炼按量",
                                provider="bailian_metered",
                                enabled=True,
                                proxy_inject_key=True,
                            )
                        ),
                    ),
                )
                self.metered_monitor = SimpleNamespace(get_proxy_token=lambda: "proxy-tok-123")
                self.claude_ctrl = ClaudeUiController(self)
                self.codex_ctrl = CodexUiController(self)
                self.hookup_ctrl = GenericHookupUiController(self)

            def px(self, value: int) -> int:
                return int(value)

            def _confirm_override(self, lines: list[str]) -> bool:
                confirm_prompts.append(list(lines))
                return confirm_answer["allow"]

        app = _FakeApp()
        dialog = SettingsDialog(app)
        dialog.window = root
        dialog.settings = Settings(provider="bailian", region="cn-beijing")
        dialog.pages = {"claude": tk.Frame(root)}
        dialog.claude_provider_var = tk.StringVar(root)
        dialog.codex_provider_var = tk.StringVar(root)
        dialog.hookup_provider_var = tk.StringVar(root)
        app._settings_dialog = dialog

        # 0=claude & 1=codex regression
        dialog.hookup_target = "claude"
        build_claude_page(dialog, "bailian")
        assert dialog.claude_panel is not None
        assert dialog.codex_panel is None
        assert dialog.hookup_target_select.current() == 0

        dialog.hookup_target = "codex"
        build_claude_page(dialog, "bailian")
        assert dialog.codex_panel is not None
        assert dialog.claude_panel is None
        assert dialog.hookup_target_select.current() == 1

        # 2=hermes shows reasoning_effort
        dialog.hookup_target = "hermes"
        build_claude_page(dialog, "bailian")
        assert dialog.hookup_panel is not None
        assert dialog.hookup_target_select.current() == 2
        assert dialog.hookup_panel.effort_combo is not None
        assert str(hermes_path) in dialog.hookup_panel.path_preview_label.cget("text")

        # Unofficial HTTPS domain triggers confirmation warning; cancel does not write
        dialog.entries["hookup_base_url"].delete(0, "end")
        dialog.entries["hookup_base_url"].insert(0, "https://unofficial.proxy.example/v1")
        dialog.entries["hookup_api_key"].insert(0, "dummy-hermes-key")
        confirm_answer["allow"] = False
        apply_hookup_config(dialog, app, "hermes", "bailian")
        assert confirm_prompts and any("非官方 HTTPS 域名" in line for line in confirm_prompts[-1])
        assert not hermes_path.exists()

        # Approve writes Hermes config
        confirm_answer["allow"] = True
        apply_hookup_config(dialog, app, "hermes", "bailian")
        doc, _, _ = read_hermes_document(hermes_path)
        assert doc["providers"]["tpm-bailian"]["base_url"] == "https://unofficial.proxy.example/v1"

        # Local metered proxy one-click fill matches real *_metered provider IDs
        app.hookup_ctrl.fill_metered_proxy("hermes", "bailian")
        assert dialog.entries["hookup_base_url"].get() == "http://127.0.0.1:18765/p/m_bailian/v1"
        assert dialog.entries["hookup_api_key"].get() == "proxy-tok-123"
        app.hookup_ctrl.fill_metered_proxy("hermes", "volcengine")
        assert dialog.entries["hookup_base_url"].get() == "http://127.0.0.1:18765/p/m_volc/v1"

        # 3=openclaw hides reasoning_effort and shows Gateway hot-reload hint
        dialog.hookup_target = "openclaw"
        build_claude_page(dialog, "bailian")
        assert dialog.hookup_panel is not None
        assert dialog.hookup_target_select.current() == 3
        assert dialog.hookup_panel.effort_combo is None
        assert "Gateway" in dialog.hookup_panel.reload_hint_label.cget("text")
        dialog.entries["hookup_api_key"].insert(0, "dummy-oc-key")
        apply_hookup_config(dialog, app, "openclaw", "bailian")
        assert oc_paths.config_path.exists()
        oc_doc = json.loads(oc_paths.config_path.read_text(encoding="utf-8"))
        assert oc_doc["models"]["mode"] == "merge"
    finally:
        root.destroy()


def test_async_model_fetch_mode_switch_does_not_pollute_new_scope(tmp_path: Path) -> None:
    import threading

    storage = Storage(tmp_path, _FakeKeyring())
    started = threading.Event()
    release = threading.Event()

    def _slow_openai_fetch(_url: str, _key: str, **_kw):
        started.set()
        release.wait(timeout=5.0)
        return ("openai-live-1", "openai-live-2")

    state = AgentHookupState(
        storage,
        "hermes",
        fetch_model_ids_fn=_slow_openai_fetch,
        fetch_anthropic_model_ids_fn=lambda *_a, **_kw: ("anth-only",),
    )
    url = "https://proxy.example.com/shared"
    state.sync_catalog_scope("chat_completions", target_id="hermes")
    assert state.start_model_fetch("bailian", url, "dummy-k", manual=True) is True
    assert started.wait(timeout=3.0)

    # User switches to anthropic_messages while OpenAI fetch is still in flight
    state.sync_catalog_scope("anthropic_messages", target_id="hermes")
    release.set()

    drained = []
    for _ in range(100):
        drained.extend(state.drain_catalog_events())
        if drained:
            break
        threading.Event().wait(0.02)
    assert drained == [("bailian", ("openai-live-1", "openai-live-2"), None)]
    assert state.last_fetched_scope["bailian"] == "openai"
    # Stored strictly under original openai scope; anthropic bucket remains clean
    assert storage.load_model_catalog("bailian", scope="openai", base_url=url) == ("openai-live-1", "openai-live-2")
    assert storage.load_model_catalog("bailian", scope="anthropic", base_url=url) == ()


def test_macos_hookup_stubs_form_row_proxy_pill_modal_and_delete_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ast
    import importlib
    import sys

    repo_root = Path(__file__).resolve().parents[1]
    widgets_src = (repo_root / "src" / "token_plan_monitor" / "macos" / "widgets.py").read_text(encoding="utf-8")
    page_src = (repo_root / "src" / "token_plan_monitor" / "macos" / "agent_hookup_page.py").read_text(encoding="utf-8")

    # 1. Verify form_row call kwargs in agent_hookup_page.py match widgets.py signature (no invalid inline=True)
    w_tree = ast.parse(widgets_src)
    form_row_def = next(n for n in w_tree.body if isinstance(n, ast.FunctionDef) and n.name == "form_row")
    allowed_kw = {a.arg for a in (*form_row_def.args.args, *form_row_def.args.kwonlyargs)}
    p_tree = ast.parse(page_src)
    form_row_calls = [
        n for n in ast.walk(p_tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "form_row"
    ]
    assert len(form_row_calls) == 5
    for call in form_row_calls:
        for kw in call.keywords:
            assert kw.arg in allowed_kw, f"Unexpected form_row kwarg: {kw.arg}"

    # 2. Verify HookupTargetPopUp compatibility shims are marked @objc.python_method
    popup_cls = next(n for n in p_tree.body if isinstance(n, ast.ClassDef) and n.name == "HookupTargetPopUp")
    for m_name in ("selectedSegment", "setSelectedSegment_"):
        fn = next(n for n in popup_cls.body if isinstance(n, ast.FunctionDef) and n.name == m_name)
        assert any(
            isinstance(d, ast.Attribute) and d.attr == "python_method" for d in fn.decorator_list
        ), f"{m_name} must be decorated with @objc.python_method"

    # 3. Cross-platform stub execution of GenericHookupSettingsController & confirm_hookup_alert
    recorded_alerts: list[dict] = []

    class _FakeNSAlert:
        def __init__(self) -> None:
            self.title = ""
            self.info = ""
            self.buttons: list[str] = []

        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

        def setMessageText_(self, t: str) -> None:
            self.title = t

        def setInformativeText_(self, t: str) -> None:
            self.info = t

        def addButtonWithTitle_(self, t: str) -> None:
            self.buttons.append(t)

        def setAlertStyle_(self, _s) -> None:
            pass

        def runModal(self) -> int:
            recorded_alerts.append({"title": self.title, "info": self.info, "buttons": list(self.buttons)})
            return 1000

    class _FakeRect:
        def __init__(self, x: float, y: float, w: float, h: float) -> None:
            self.origin = SimpleNamespace(x=x, y=y)
            self.size = SimpleNamespace(width=w, height=h)

    fake_appkit = SimpleNamespace(
        NSPopUpButton=type("NSPopUpButton", (), {}),
        NSAlert=_FakeNSAlert,
        NSAlertStyleWarning=2,
        NSAlertFirstButtonReturn=1000,
    )
    fake_foundation = SimpleNamespace(NSMakeSize=lambda w, h: (w, h))
    fake_objc = SimpleNamespace(python_method=lambda fn: fn)
    fake_theme = SimpleNamespace(
        PAGE_INSET=16.0, CARD_PAD=12.0, ROW_GAP=8.0, FIELD_HEIGHT=24.0, BUTTON_HEIGHT=26.0,
        font=lambda *_a, **_kw: None, tone=lambda t: t,
    )
    fake_widgets = SimpleNamespace(
        SECONDARY="sec", _pin_right=lambda v: v, _stretch=lambda v: v,
        button=lambda *a, **kw: None, end_group=lambda *a, **kw: 0.0,
        form_row=lambda *a, **kw: (0.0, None, None), group_title=lambda *a, **kw: 0.0,
        popup_kv_row=lambda *a, **kw: (0.0, None), rect=_FakeRect,
        set_popup_titles=lambda *a, **kw: None, text_label=lambda *a, **kw: None,
    )
    fake_controls = SimpleNamespace(KeyboardSegments=object, StatusPill=object)

    stub_mods = (
        "token_plan_monitor.macos",
        "token_plan_monitor.macos.agent_hookup_page",
        "token_plan_monitor.macos.hookup_settings",
        "token_plan_monitor.macos.controller_base",
    )
    saved_mods = {name: sys.modules.get(name) for name in stub_mods}
    for mod_name in stub_mods:
        sys.modules.pop(mod_name, None)
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setitem(sys.modules, "Foundation", fake_foundation)
    monkeypatch.setitem(sys.modules, "objc", fake_objc)
    monkeypatch.setitem(sys.modules, "token_plan_monitor.macos.theme", fake_theme)
    monkeypatch.setitem(sys.modules, "token_plan_monitor.macos.widgets", fake_widgets)
    monkeypatch.setitem(sys.modules, "token_plan_monitor.macos.controls", fake_controls)
    monkeypatch.setitem(
        sys.modules,
        "token_plan_monitor.macos.settings_cache",
        SimpleNamespace(cached_cred_get=lambda _u, _k, fn: fn(), cached_cred_set=lambda *_a: None),
    )

    try:
        page_mod = importlib.import_module("token_plan_monitor.macos.agent_hookup_page")
        ctrl_mod = importlib.import_module("token_plan_monitor.macos.hookup_settings")

        # Confirm delete plan account uses primary button "删除" and preserves account title
        sw_src = (repo_root / "src" / "token_plan_monitor" / "macos" / "settings_window.py").read_text(encoding="utf-8")
        assert 'confirm_title="删除"' in sw_src and "将移除「{title}」" in sw_src
        dummy_ui = SimpleNamespace()
        assert page_mod.confirm_hookup_alert(
            dummy_ui,
            ["将移除「主账号A」的套餐监控配置与保存的凭据。"],
            title="删除套餐账号「主账号A」？",
            confirm_title="删除",
        ) is True
        assert recorded_alerts[-1]["buttons"] == ["删除", "取消"]
        assert "主账号A" in recorded_alerts[-1]["title"] and "主账号A" in recorded_alerts[-1]["info"]

        class _FakeField:
            def __init__(self, val: str = "") -> None:
                self._v = val

            def stringValue(self) -> str:
                return self._v

            def setStringValue_(self, v: str) -> None:
                self._v = v

            def setEnabled_(self, _e: bool) -> None:
                pass

        class _FakePill:
            def __init__(self) -> None:
                self._frame = _FakeRect(300.0, 16.0, 80.0, 20.0)
                self.statuses: list[tuple[str, str]] = []

            def set_status(self, text: str, tone: str) -> float:
                self.statuses.append((text, tone))
                return 120.0 if "已托管" in text else 60.0

            def frame(self):
                return self._frame

            def setFrame_(self, f) -> None:
                self._frame = f

            def superview(self):
                return SimpleNamespace(bounds=lambda: _FakeRect(0.0, 0.0, 400.0, 300.0))

        storage = Storage(tmp_path / "mac_stub", _FakeKeyring())
        hermes_cfg = tmp_path / "mac_hermes" / "config.yaml"
        messages: list[tuple[str, str]] = []
        visible = {"v": True}
        pill = _FakePill()
        popup = SimpleNamespace(
            _frame=_FakeRect(16.0, 12.0, 270.0, 28.0),
            frame=lambda: popup._frame,
            setFrame_=lambda f: setattr(popup, "_frame", f),
        )

        ui = SimpleNamespace(
            storage=storage,
            runtime=None,
            hookup_target="hermes",
            hookup_provider={"hermes": "volcengine"},
            hookup_path_overrides={"hermes": hermes_cfg},
            hookup_target_pill=pill,
            hookup_target_popup=popup,
            hookup_model_popup=SimpleNamespace(indexOfSelectedItem=lambda: 0),
            hookup_api_mode_popup=SimpleNamespace(indexOfSelectedItem=lambda: 0),
            hookup_effort_popup=SimpleNamespace(indexOfSelectedItem=lambda: 0),
            hookup_auth_segments=SimpleNamespace(selectedSegment=lambda: 0, setSelectedSegment_=lambda _i: None),
            _hookup_options=(),
            fields={
                "hookup_model": _FakeField("doubao-seed-2.0-code"),
                "hookup_base_url": _FakeField("https://ark.cn-beijing.volces.com/api/coding/v3"),
                "hookup_region": _FakeField("cn-beijing"),
                "hookup_api_key": _FakeField("mac-dummy-key"),
                "hookup_env_key": _FakeField("ARK_API_KEY"),
            },
            settings=SimpleNamespace(isVisible=lambda: visible["v"]),
            metered_state=SimpleNamespace(
                proxy_running=True,
                proxy_port=18765,
                proxy_token="mac-proxy-tok",
                accounts=(
                    SimpleNamespace(config=SimpleNamespace(account_id="m_dis", provider="openai_compatible", enabled=False, proxy_inject_key=True)),
                    SimpleNamespace(config=SimpleNamespace(account_id="m_en", provider="openai_compatible", enabled=True, proxy_inject_key=True)),
                    SimpleNamespace(config=SimpleNamespace(account_id="m_volc", provider="volcengine_metered", enabled=True, proxy_inject_key=True)),
                ),
            ),
            claude_ctrl=SimpleNamespace(show_claude_message=lambda msg, tone="ok": messages.append((msg, tone))),
            _confirm_override=lambda _lines: True,
        )
        ctrl = ctrl_mod.GenericHookupSettingsController(ui)
        assert ctrl._running_proxy_info() == (18765, "mac-proxy-tok")

        # Provider mapping & enabled fallback on macOS
        ctrl.fill_metered_proxy()
        assert ui.fields["hookup_base_url"].stringValue() == "http://127.0.0.1:18765/p/m_volc/v1"
        ui.hookup_provider["hermes"] = "bailian"
        ctrl.fill_metered_proxy()
        assert ui.fields["hookup_base_url"].stringValue() == "http://127.0.0.1:18765/p/m_en/v1"

        # Modal confirmation when window closes mid-modal aborts write
        ui.hookup_provider["hermes"] = "volcengine"
        ui.fields["hookup_base_url"].setStringValue_("https://ark.cn-beijing.volces.com/api/coding/v3")
        ui.fields["hookup_api_key"].setStringValue_("mac-dummy-key")
        ui._confirm_override = lambda _lines: (visible.__setitem__("v", False) or True)
        ctrl.apply_hookup_config()
        assert not hermes_cfg.exists()

        # Visible window writes config and refreshes pill text, tone & right-aligned frame
        visible["v"] = True
        ui._confirm_override = lambda _lines: True
        ctrl.apply_hookup_config()
        assert hermes_cfg.exists()
        assert pill.statuses[-1] == ("已托管 · tpm-volcengine", "ok")
        assert pill.frame().origin.x + pill.frame().size.width == pytest.approx(400.0 - 16.0)

        # Restore refreshes pill back to neutral and keeps right alignment
        ctrl.restore_hookup_default()
        assert pill.statuses[-1] == ("未写入", "neutral")
        assert pill.frame().origin.x + pill.frame().size.width == pytest.approx(400.0 - 16.0)
    finally:
        for name, prev in saved_mods.items():
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev
        root_pkg = sys.modules.get("token_plan_monitor")
        if root_pkg is not None:
            prev_macos = saved_mods["token_plan_monitor.macos"]
            if prev_macos is None:
                if hasattr(root_pkg, "macos"):
                    delattr(root_pkg, "macos")
            else:
                root_pkg.macos = prev_macos
        importlib.invalidate_caches()
