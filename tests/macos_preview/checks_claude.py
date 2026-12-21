"""Claude Code hookup and offline model catalog smoke checks."""
from __future__ import annotations

import json

import Foundation as F

from token_plan_monitor.providers import get_provider

from .assertions import assert_centered_field, capture, key_event
from .fixtures import offline_fetch


def check_claude_and_catalog(ui, storage, claude_home, artifacts):
    # --- Claude Code hookup, confined to the temp claude home ---
    settings_target = claude_home / "settings.json"
    ui.settings.orderOut_(None)
    ui.open_settings("claude")
    assert ui.save_button.superview() == ui.settings_footer
    assert ui.save_button.identifier() == "apply-claude" and not ui.save_button.keyEquivalent()
    assert ui.claude_advanced_body.isHidden()
    assert ui.claude_advanced_button.nextKeyView() == ui.cancel_button
    capture(ui.settings, artifacts / "settings-claude-default.png")
    assert_centered_field(ui, "base_url", "https://preview.example/" + "long-path/" * 13,
                          scrolls=True)
    from token_plan_monitor.core.model_display import format_model_option_label

    catalog = get_provider("bailian").claude_models
    titles = [item.title() for item in ui.model_popup.itemArray()]
    assert titles == [format_model_option_label(option.id, option.label) for option in catalog] + ["自定义模型 ID…"]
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
    capture(ui.settings, artifacts / "settings-claude-advanced.png")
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
    assert written["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "qwen3.8-max"
    assert written["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.8-max"
    assert ui.subagent_popup.indexOfSelectedItem() == 0
    assert storage.load_inference_key("bailian") == "sk-sp-preview"
    assert "sk-sp-preview" not in storage.claude_path.read_text(encoding="utf-8")
    assert json.loads((claude_home / ".claude.json").read_text("utf-8"))[
        "hasCompletedOnboarding"] is True
    capture(ui.settings, artifacts / "settings-claude.png")
    ui.show_claude_message("\n".join(str(i) + " 写入状态" for i in range(18)), "warning")
    feedback = ui.claude_feedback_scroll
    assert feedback.documentView().frame().size.height > feedback.documentVisibleRect().size.height
    assert F.NSMaxY(feedback.frame()) < ui.save_button.frame().origin.y
    ui.show_settings_page("preferences")
    assert feedback.isHidden()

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
    assert ui.fields["base_url"].stringValue().endswith("qianwenaiapi.com/apps/anthropic")
    assert titles[ui.model_popup.indexOfSelectedItem()].lower().startswith("auto")
    assert ui.fields["api_key"].stringValue() == ""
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
    assert merged["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.8-max"

    known_ids = [o.id for o in ui._claude_options]
    ui.subagent_popup.selectItemAtIndex_(1 + known_ids.index("qwen3.6-flash"))
    ui._confirm_override = True
    ui.apply_claude_config()
    ui._confirm_override = None
    chosen = json.loads(settings_target.read_text(encoding="utf-8"))
    assert chosen["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.6-flash"
    ui.subagent_popup.selectItemAtIndex_(0)
    ui._confirm_override = True
    ui.apply_claude_config()
    ui._confirm_override = None
    kept = json.loads(settings_target.read_text(encoding="utf-8"))
    assert kept["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "qwen3.6-flash"

    ui._applying_claude = True
    ui._settings_dirty = "claude"
    ui.claude_provider_popup.selectItemAtIndex_(0)
    ui.flush_settings_rebuild()
    assert ui._settings_dirty == "claude"
    assert ui.claude_provider == "bailian"
    ui._applying_claude = False
    ui._settings_dirty = None

    ui.settings.orderOut_(None)
    ui.open_settings("claude")
    ui.claude_provider_popup.selectItemAtIndex_(0)
    ui.provider_changed("claude")
    ui.flush_settings_rebuild()
    assert ui.claude_provider == "volcengine"
    assert ui.settings_provider == "bailian" and ui.fields["base_url"].stringValue() == ""
    assert ui.fields["model"].stringValue() == "qwen3.8-max"
    assert ui.ark_plan_popup.numberOfItems() == 3
    before_bytes = settings_target.read_bytes()
    ui.ark_plan_popup.selectItemAtIndex_(1)
    ui.command("ark-plan")
    ui._confirm_override = True
    ui.apply_claude_config()
    ui._confirm_override = None
    assert "API Key" in ui.setting_error.stringValue()
    assert settings_target.read_bytes() == before_bytes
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
    capture(ui.settings, artifacts / "settings-ark.png")

    # --- Live model catalogue, driven offline through the real path ---
    ui._maybe_auto_fetch = lambda provider: None
    ui._build_claude_page("bailian", storage.load_settings())
    ui.show_settings_page("claude")
    del ui._maybe_auto_fetch
    assert ui.claude_provider == "bailian"
    assert ui.model_refresh_button is not None
    static_titles = [item.title() for item in ui.model_popup.itemArray()]
    assert "qwen4-max" not in static_titles
    known_static = [o.id for o in ui._claude_options]
    ui.model_popup.selectItemAtIndex_(known_static.index("qwen3.8-max"))
    ui._fetch_model_ids = lambda base_url, api_key, **_kw: (
        "auto", "qwen3.8-max", "qwen3.8-flash", "qwen4-max", "qwen4-flash")
    cur_url = str(ui.fields["base_url"].stringValue()) or "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic"
    ui._claude_ctrl()._fetch_worker(
        "bailian",
        cur_url,
        "sk-sp-preview")
    ui.drain_model_catalog()
    titles = [item.title() for item in ui.model_popup.itemArray()]
    assert any("qwen4-max" in t for t in titles) and any("qwen4-flash" in t for t in titles)
    assert ui.model_status_label.stringValue().startswith("已在线更新")
    known_now = [o.id for o in ui._claude_options]
    assert known_now[ui.model_popup.indexOfSelectedItem()] == "qwen3.8-max"
    assert "qwen4-max" in storage.load_model_catalog("bailian")
    ui.reveal_setting(ui.model_popup)
    ui.settings.displayIfNeeded()
    capture(ui.settings, artifacts / "settings-models-live.png")
    ui.model_popup.selectItemAtIndex_(known_now.index("qwen3.8-flash"))
    ui._fetch_model_ids = lambda base_url, api_key, **_kw: ("auto", "qwen3.8-max", "qwen4-max")
    ui._claude_ctrl()._fetch_worker(
        "bailian",
        cur_url,
        "sk-sp-preview")
    ui.drain_model_catalog()
    assert ui.fields["model"].stringValue() == "qwen3.8-flash"
    saved_key = ui.inference_key
    ui.inference_key = None
    ui._claude_key_drafts.clear()
    ui.fields["api_key"].setStringValue_("")
    ui.refresh_models()
    assert "API Key" in ui.model_status_label.stringValue()
    ui.inference_key = saved_key
    ui._fetch_model_ids = offline_fetch
