"""Settings validation, focus rings, provider switching, and window geometry checks."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import AppKit as A
import Foundation as F

from token_plan_monitor.core.models import (
    CARD_MIN_HEIGHT,
    PROVIDER_LABELS,
    AlertSettings,
    Credentials,
    QuotaWindow,
)
from token_plan_monitor.macos import theme as T
from token_plan_monitor.macos.ui import SETTINGS_MAX_HEIGHT, SETTINGS_MIN_HEIGHT, SETTINGS_WIDTH

from .assertions import (
    assert_centered_field,
    assert_details_width,
    assert_focus_matches_key_state,
    assert_ring_drawn,
    assert_status_tone,
    capture,
    collect_texts,
    srgb,
)
from .checks_card import assert_card_refresh_layout, check_card_interactions_and_resize
from .fixtures import states


def check_settings_and_providers(ui, storage, artifacts, focus_modes):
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
    capture(ui.card, artifacts / "card-resized.png")
    resized_frame = ui.card.frame()
    ui.card.setFrame_display_(F.NSMakeRect(
        resized_frame.origin.x, resized_frame.origin.y, 320, CARD_MIN_HEIGHT,
    ), True)
    assert_card_refresh_layout(ui)
    ui.card.displayIfNeeded()
    capture(ui.card, artifacts / "card-minimum.png")
    ui.card.setFrame_display_(resized_frame, True)

    ui.open_settings()
    assert ui.settings.isVisible()
    capture(ui.settings, artifacts / "settings.png")
    settings_size = ui.settings.contentView().bounds().size
    ui.settings.setContentSize_(F.NSMakeSize(SETTINGS_WIDTH, SETTINGS_MIN_HEIGHT))
    ui.layout_settings()
    assert_centered_field(ui, "region", "cn-beijing")
    assert_centered_field(ui, "ak", "示例 Key-id")
    assert_centered_field(ui, "sk", "preview-key")
    assert_centered_field(ui, "sk", "")
    ui.settings.setContentSize_(settings_size)
    ui.show_settings_page("preferences")
    assert ui.alert_enabled_button is not None
    assert "alert_threshold" in ui.fields
    texts = collect_texts(ui.settings_root)
    assert any("当前运行方式不支持系统通知" in t for t in texts), texts
    assert ui.field_wells["interval"].frame().size.width == T.NUMERIC_FIELD_WIDTH
    assert_centered_field(ui, "interval", "15")
    capture(ui.settings, artifacts / "settings-preferences.png")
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
    capture(ui.settings, artifacts / "settings-help.png")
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
    ui.show_form_message("已写入 Claude 配置", "ok")
    assert srgb(ui.setting_error.textColor()) == srgb(T.tone("ok"))
    ui.save_settings()
    assert srgb(ui.setting_error.textColor()) == srgb(T.tone("error")), (
        "error kept the previous message's tone",
        srgb(ui.setting_error.textColor()))
    assert ui.settings.firstResponder() == ui.fields["ak"].currentEditor()
    focus_modes.append(assert_focus_matches_key_state(ui))
    assert_ring_drawn(ui, "ak")
    ui.fields["ak"].setStringValue_("test-ak")
    ui.save_settings()
    assert ui.fields["ak"].stringValue() == "test-ak"
    assert ui.setting_error.stringValue() == "首次连接请填写 Secret AccessKey"
    assert ui.settings.firstResponder() == ui.fields["sk"].currentEditor()
    focus_modes.append(assert_focus_matches_key_state(ui))
    assert_ring_drawn(ui, "sk")
    capture(ui.settings, artifacts / "settings-first-use.png")

    ui.settings.orderOut_(None)
    ui.open_settings()
    assert [i.title() for i in ui.provider_popup.itemArray()] == list(PROVIDER_LABELS.values())
    assert ui.settings_provider == "volcengine"
    assert ui.fields["region"].stringValue() == "cn-beijing"
    ui.fields["region"].setStringValue_("cn-shanghai")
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
    capture(ui.settings, artifacts / "settings-bailian.png")
    ui.fields["ak"].setStringValue_("LTAI-preview")
    ui.fields["sk"].setStringValue_("bailian-secret")
    ui.save_settings()
    assert ui.settings.isVisible() and not ui.save_button.isEnabled()
    ui.monitor.finish_query(error="鉴权失败，请检查 AK/SK。")
    ui.drain_events()
    assert ui.settings.isVisible() and ui.save_button.isEnabled()
    assert ui.setting_error.stringValue().startswith("已保存，查询失败")
    assert ui.fields["ak"].stringValue() == "LTAI-preview"
    capture(ui.settings, artifacts / "settings-query-failed.png")
    ui.save_settings()
    ui.monitor.finish_query()
    ui.drain_events()
    assert not ui.settings.isVisible()
    saved = storage.load_settings()
    assert (saved.provider, saved.region) == ("bailian", "cn-beijing")
    assert saved.alert == AlertSettings(threshold_percent=25, notify_on_reset=True)
    assert storage.load_credentials("bailian") == Credentials("LTAI-preview", "bailian-secret")
    assert {name for _, name in storage._keyring.values} == {"bailian_credentials"}
    assert "bailian-secret" not in storage.config_path.read_text(encoding="utf-8")


def check_window_geometry_and_drafts(ui, storage, claude_home, artifacts):
    settings_target = claude_home / "settings.json"
    height = ui.settings.contentView().bounds().size.height
    assert 480 <= height <= SETTINGS_MAX_HEIGHT + 1, height
    assert ui.settings_body.frame().size.height > (
        ui.settings_scroll.contentView().bounds().size.height), "form must be scrollable"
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
    for path in (storage.claude_path, storage.config_path):
        assert "sk-sp-draft" not in path.read_text(encoding="utf-8")
    capture(ui.settings, artifacts / "settings-restored.png")
