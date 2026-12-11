"""Agent monitoring & hook configuration settings page for macOS."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..agent.activity import (
    AGENT_CATALOG,
    AgentPreferences,
    format_custom_patterns,
    parse_custom_patterns,
)
from ..agent.hook_cli import default_hook_command
from ..agent.hook_install import (
    antigravity_hooks_path,
    apply_antigravity_hook_install,
    apply_claude_hook_install,
    claude_hooks_support_subagents,
    codex_hook_snippet,
    generic_hook_guide,
    inspect_antigravity_hooks,
    inspect_claude_hooks,
    plan_antigravity_hook_install,
    plan_claude_hook_install,
    remove_antigravity_hook_install,
    remove_claude_hook_install,
)
from ..core.models import QueryError
from . import theme as T
from .controller_base import UiController
from .metered_views import CopyPillButton
from .widgets import (
    SECONDARY,
    _stretch,
    button,
    checkbox,
    end_group,
    form_row,
    group_title,
    kv_numeric_row,
    rect,
    stretch_label,
    text_label,
)


class AgentSettingsController(UiController):
    def _build_agents_page(self):
        body, width, field_width = self.settings_document("agents")
        prefs = getattr(self, "agent_preferences", None) or self.storage.load_agent_preferences()

        y = group_title(body, "运行提示载体", T.GUTTER, field_width)
        start = y
        self.agent_enabled_btn, y = checkbox(
            body, "启用本机 AI Agent 运行状态提示", prefs.enabled, y + T.CARD_PAD, field_width)
        self.agent_card_btn, y = checkbox(
            body, "在桌面额度卡片内显示紧凑 Agent 状态条", prefs.show_on_card, y, field_width)
        self.agent_island_btn, y = checkbox(
            body, "显示独立悬浮胶囊（灵动岛样式，有活跃 Agent 时浮现）",
            prefs.show_floating_island, y, field_width)
        self.agent_island_idle_btn, y = checkbox(
            body, "待机时也保持显示悬浮胶囊", prefs.island_show_idle, y, field_width)
        y = end_group(body, start, y, width)

        y = group_title(body, "任务状态通知", y, field_width)
        start = y
        self.agent_notify_complete_btn, y = checkbox(
            body, "Agent 完成任务或结束长运行后发送通知",
            prefs.notify_on_complete, y + T.CARD_PAD, field_width)
        self.agent_notify_subagent_complete_btn, y = checkbox(
            body, "子代理完成任务时也发送通知",
            prefs.notify_on_subagent_complete, y, field_width)
        self.agent_notify_approval_btn, y = checkbox(
            body, "Agent 等待权限确认/审批时提醒",
            prefs.notify_on_approval, y, field_width)
        y += T.ROW_GAP
        y, self.fields["agent_cooldown"], self.field_wells["agent_cooldown"] = kv_numeric_row(
            body, "同类通知冷却时间（5–600）", str(prefs.notify_cooldown_seconds),
            y, field_width, unit="秒")
        y = end_group(body, start, y + T.ROW_GAP, width)

        y = group_title(body, "监控的 Agent", y, field_width)
        start = y
        y += T.CARD_PAD
        self.agent_catalog_buttons = {}
        order = []
        for entry in AGENT_CATALOG:
            btn, y = checkbox(
                body, entry.label, entry.agent_id in prefs.enabled_agents, y, field_width,
            )
            self.agent_catalog_buttons[entry.agent_id] = btn
            order.append(btn)
        y += 4
        y, self.fields["agent_custom"], self.field_wells["agent_custom"] = form_row(
            body, "自定义进程关键字（逗号分隔，例如 aider, goose）",
            format_custom_patterns(prefs.custom_agents), False, y, field_width)
        y = end_group(body, start, y + T.ROW_GAP, width)

        y = group_title(body, "Hook 精确状态接入（可选）", y, field_width)
        start = y
        y += T.CARD_PAD
        settings_path, _ = self.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        has_sub = claude_hooks_support_subagents(settings_path) if installed else False
        if installed and has_sub:
            status_text = "Claude Code Hook：已接入（含主会话与子代理实时追踪）"
            status_color = T.tone("ok")
        elif installed:
            status_text = "Claude Code Hook：已接入（建议重新写入以启用 Subagent 精确追踪）"
            status_color = T.tone("warning")
        else:
            status_text = "Claude Code Hook：未接入（当前通过本机进程活跃度兜底检测）"
            status_color = SECONDARY
        self.agent_hook_status_label = _stretch(text_label(
            body, status_text, T.PAGE_INSET, y, field_width,
            role="detail", color=status_color,
        ))
        y += self.agent_hook_status_label.frame().size.height + T.ROW_GAP

        self.agent_install_hook_btn = button(
            body, "重新写入 Hook…" if installed else "配置 Claude Code Hook…",
            T.PAGE_INSET, y, 168, self.actions, "install-claude-hook",
        )
        self.agent_remove_hook_btn = button(
            body, "移除 Hook", T.PAGE_INSET + 178, y, 92,
            self.actions, "remove-claude-hook",
        )
        self.agent_remove_hook_btn.setEnabled_(installed)
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        agent_mon = getattr(self, "agent_monitor", None)
        hook_snippet = codex_hook_snippet() + "\n\n" + generic_hook_guide(getattr(agent_mon, "state_dir", None))
        copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 216, 26))
        copy_btn.setBezelStyle_(A.NSBezelStyleRounded)
        copy_btn.setFont_(T.sized_font(12, "medium"))
        copy_btn.configure("复制 Codex / 通用接入命令", hook_snippet)
        copy_btn.setAccessibilityLabel_("复制 Codex 或通用 Hook 接入命令")
        body.addSubview_(copy_btn)
        self.agent_copy_hook_btn = copy_btn
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        y += stretch_label(
            body,
            generic_hook_guide(getattr(agent_mon, "state_dir", None)),
            y, field_width, role="caption", color=SECONDARY,
        )
        y += T.ROW_GAP
        agy_installed = inspect_antigravity_hooks(antigravity_hooks_path())
        self.agy_hook_status_label = _stretch(text_label(
            body,
            "Antigravity Hook：已接入（~/.gemini/config/hooks.json）" if agy_installed else "Antigravity Hook：未接入",
            T.PAGE_INSET, y, field_width, role="detail",
            color=T.tone("ok") if agy_installed else SECONDARY,
        ))
        y += self.agy_hook_status_label.frame().size.height + T.ROW_GAP
        self.agy_install_hook_btn = button(
            body, "重新写入 Antigravity Hook…" if agy_installed else "配置 Antigravity Hook…",
            T.PAGE_INSET, y, 188, self.actions, "install-antigravity-hook",
        )
        self.agy_remove_hook_btn = button(
            body, "移除 Antigravity Hook", T.PAGE_INSET + 196, y, 148,
            self.actions, "remove-antigravity-hook",
        )
        self.agy_remove_hook_btn.setEnabled_(agy_installed)
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        y = end_group(body, start, y + T.ROW_GAP, width)

        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["agents"] = [
            self.agent_enabled_btn, self.agent_card_btn,
            self.agent_island_btn, self.agent_island_idle_btn,
            self.agent_notify_complete_btn, self.agent_notify_subagent_complete_btn,
            self.agent_notify_approval_btn, self.fields["agent_cooldown"],
            *order, self.fields["agent_custom"],
            self.agent_install_hook_btn, self.agent_remove_hook_btn, self.agent_copy_hook_btn,
            self.agy_install_hook_btn, self.agy_remove_hook_btn,
        ]

    def save_agent_preferences(self):
        raw_cooldown = (
            str(self.fields["agent_cooldown"].stringValue()).strip()
            if "agent_cooldown" in self.fields
            else ""
        )
        cooldown: int | None = None
        if raw_cooldown:
            try:
                parsed = int(raw_cooldown)
            except ValueError:
                self.show_form_message("通知冷却时间必须是 5–600 之间的整数秒")
                self.focus_settings_field("agent_cooldown", shake=True)
                return
            if not 5 <= parsed <= 600:
                self.show_form_message("通知冷却时间必须在 5–600 秒之间")
                self.focus_settings_field("agent_cooldown", shake=True)
                return
            cooldown = parsed
        try:
            custom_specs = parse_custom_patterns(str(self.fields["agent_custom"].stringValue()))
            enabled_agents = tuple(
                entry.agent_id
                for entry in AGENT_CATALOG
                if self.agent_catalog_buttons[entry.agent_id].state() == A.NSControlStateValueOn
            )
            current = getattr(self, "agent_preferences", None) or self.storage.load_agent_preferences()
            next_prefs = AgentPreferences(
                enabled=self.agent_enabled_btn.state() == A.NSControlStateValueOn,
                show_on_card=self.agent_card_btn.state() == A.NSControlStateValueOn,
                show_floating_island=self.agent_island_btn.state() == A.NSControlStateValueOn,
                island_show_idle=self.agent_island_idle_btn.state() == A.NSControlStateValueOn,
                island_x=current.island_x,
                island_y=current.island_y,
                notify_on_complete=self.agent_notify_complete_btn.state() == A.NSControlStateValueOn,
                notify_on_subagent_complete=self.agent_notify_subagent_complete_btn.state() == A.NSControlStateValueOn,
                notify_on_approval=self.agent_notify_approval_btn.state() == A.NSControlStateValueOn,
                notify_cooldown_seconds=current.notify_cooldown_seconds if cooldown is None else cooldown,
                enabled_agents=enabled_agents,
                custom_agents=custom_specs,
            )
            self.storage.save_agent_preferences(next_prefs)
            self.agent_preferences = next_prefs
            if hasattr(self, "agent_monitor") and self.agent_monitor is not None:
                self.agent_monitor.update_preferences(next_prefs)
            if (
                next_prefs.notify_on_complete
                or next_prefs.notify_on_subagent_complete
                or next_prefs.notify_on_approval
            ) and next_prefs.enabled:
                self.notifier.request_authorization()
            self.render_agents(self.agent_snapshot)
        except ValueError as exc:
            self.show_form_message(str(exc))
            self.focus_settings_field("agent_custom", shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("Agent 监控配置已保存", "ok")

    def install_claude_hook_action(self):
        settings_path, _ = self.resolve_claude_paths()
        command = default_hook_command("claude_code")
        preview = plan_claude_hook_install(settings_path, command)
        if not self.confirm_claude_write(preview):
            return
        try:
            backup = apply_claude_hook_install(settings_path, command)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Claude Code Hook 已写入" + (f"（原文件已备份至 {backup.name}）" if backup else "")
        self.show_form_message(msg, "ok")

    def remove_claude_hook_action(self):
        settings_path, _ = self.resolve_claude_paths()
        try:
            backup = remove_claude_hook_install(settings_path)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        if backup is None:
            self.show_form_message("未发现本工具写入的 Claude Code Hook", "neutral")
        else:
            self.show_form_message(f"已移除 Claude Code Hook（备份：{backup.name}）", "ok")

    def install_antigravity_hook_action(self):
        hooks_path = antigravity_hooks_path()
        command = default_hook_command("antigravity")
        preview = plan_antigravity_hook_install(hooks_path, command)
        if not self.confirm_claude_write(preview):
            return
        try:
            backup = apply_antigravity_hook_install(hooks_path, command)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Antigravity Hook 已写入" + (f"（原文件已备份至 {backup.name}）" if backup else "")
        self.show_form_message(msg, "ok")

    def remove_antigravity_hook_action(self):
        hooks_path = antigravity_hooks_path()
        try:
            backup = remove_antigravity_hook_install(hooks_path)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        if backup is None:
            self.show_form_message("未发现本工具写入的 Antigravity Hook", "neutral")
        else:
            self.show_form_message(f"已移除 Antigravity Hook（备份：{backup.name}）", "ok")

    def _refresh_agent_hook_status(self):
        if not hasattr(self, "agent_hook_status_label"):
            return
        if getattr(self, "settings_page", None) == "agents":
            draft_custom = str(self.fields["agent_custom"].stringValue()) if "agent_custom" in self.fields else None
            draft_cooldown = (
                str(self.fields["agent_cooldown"].stringValue()) if "agent_cooldown" in self.fields else None
            )
            draft_checks = {
                attr: getattr(self, attr).state()
                for attr in (
                    "agent_enabled_btn", "agent_card_btn", "agent_island_btn",
                    "agent_island_idle_btn", "agent_notify_complete_btn",
                    "agent_notify_subagent_complete_btn", "agent_notify_approval_btn",
                )
                if hasattr(self, attr)
            }
            draft_catalog = {
                aid: btn.state()
                for aid, btn in getattr(self, "agent_catalog_buttons", {}).items()
            }
            self._build_agents_page()
            if draft_custom is not None and "agent_custom" in self.fields:
                self.fields["agent_custom"].setStringValue_(draft_custom)
            if draft_cooldown is not None and "agent_cooldown" in self.fields:
                self.fields["agent_cooldown"].setStringValue_(draft_cooldown)
            for attr, state in draft_checks.items():
                if hasattr(self, attr):
                    getattr(self, attr).setState_(state)
            for aid, state in draft_catalog.items():
                if aid in getattr(self, "agent_catalog_buttons", {}):
                    self.agent_catalog_buttons[aid].setState_(state)
            self.show_settings_page("agents")
            return
        settings_path, _ = self.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        has_sub = claude_hooks_support_subagents(settings_path) if installed else False
        if installed and has_sub:
            self.agent_hook_status_label.setStringValue_(
                "Claude Code Hook：已接入（含主会话与子代理实时追踪）"
            )
            self.agent_hook_status_label.setTextColor_(T.tone("ok"))
        elif installed:
            self.agent_hook_status_label.setStringValue_(
                "Claude Code Hook：已接入（建议重新写入以启用 Subagent 精确追踪）"
            )
            self.agent_hook_status_label.setTextColor_(T.tone("warning"))
        else:
            self.agent_hook_status_label.setStringValue_(
                "Claude Code Hook：未接入（当前通过本机进程活跃度兜底检测）"
            )
            self.agent_hook_status_label.setTextColor_(SECONDARY)
        self.agent_install_hook_btn.setTitle_("重新写入 Hook…" if installed else "配置 Claude Code Hook…")
        self.agent_remove_hook_btn.setEnabled_(installed)
        if hasattr(self, "agy_hook_status_label"):
            agy_installed = inspect_antigravity_hooks(antigravity_hooks_path())
            self.agy_hook_status_label.setStringValue_(
                "Antigravity Hook：已接入（~/.gemini/config/hooks.json）" if agy_installed else "Antigravity Hook：未接入"
            )
            self.agy_hook_status_label.setTextColor_(T.tone("ok") if agy_installed else SECONDARY)
            self.agy_install_hook_btn.setTitle_(
                "重新写入 Antigravity Hook…" if agy_installed else "配置 Antigravity Hook…"
            )
            self.agy_remove_hook_btn.setEnabled_(agy_installed)
