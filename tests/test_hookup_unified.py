"""Unified tests for declarative multi-CLI hookup core, state, storage, runtime, and UI."""
from __future__ import annotations

import json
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
                                account_id="m_bailian",
                                provider="bailian",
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

        # Local metered proxy one-click fill
        app.hookup_ctrl.fill_metered_proxy("hermes", "bailian")
        assert dialog.entries["hookup_base_url"].get() == "http://127.0.0.1:18765/p/m_bailian/v1"
        assert dialog.entries["hookup_api_key"].get() == "proxy-tok-123"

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
