"""Agent monitoring & hook configuration settings page for macOS."""
from __future__ import annotations

import AppKit as A
import Foundation as F
from objc import python_method, super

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
from ..core.agent_discovery_probe import AgentProbeStatus, probe_local_agents
from ..core.brand_icons import agent_brand_icon
from ..core.models import QueryError
from . import theme as T
from .brand_icons import add_brand_icon
from .collapsible import CollapsibleSection, register_section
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


class _CopySnippetButton(CopyPillButton):
    """CopyPillButton variant that triggers a confirmation callback on copy."""

    @python_method
    def set_on_copied(self, callback) -> None:
        self._on_copied = callback

    def copyPressed_(self, sender):
        super().copyPressed_(sender)
        cb = getattr(self, "_on_copied", None)
        if callable(cb):
            cb()


class AgentSettingsController(UiController):
    def _build_agents_page(self):
        body, width, field_width = self._ui.settings_ctrl.settings_document("agents")
        prefs = getattr(self._ui, "agent_preferences", None) or self._ui.storage.load_agent_preferences()

        y = group_title(body, "运行提示载体", T.GUTTER, field_width)
        start = y
        self._ui.agent_enabled_btn, y = checkbox(
            body, "启用本机 AI Agent 运行状态提示", prefs.enabled, y + T.CARD_PAD, field_width)
        y += T.ROW_GAP
        self._ui.agent_card_btn, y = checkbox(
            body, "在桌面额度卡片内显示紧凑 Agent 状态条", prefs.show_on_card, y, field_width)
        y += T.ROW_GAP
        self._ui.agent_island_btn, y = checkbox(
            body, "在屏幕顶部显示灵动岛（有活跃 Agent 时从刘海展开，闲时悬停可唤醒）",
            prefs.show_floating_island, y, field_width)
        y = end_group(body, start, y + T.ROW_GAP, width)

        notif_count = sum(
            bool(v)
            for v in (
                prefs.notify_on_complete,
                prefs.notify_on_subagent_complete,
                prefs.notify_on_approval,
                prefs.island_show_idle,
                prefs.island_follow_active_space,
                prefs.island_hide_in_fullscreen,
            )
        )
        notif_summary = f"{notif_count} 项已开启 · 冷却 {prefs.notify_cooldown_seconds}s" if notif_count else "已关闭"
        notif_sec = CollapsibleSection(
            body, y, width, "任务通知与载体进阶",
            summary=notif_summary, summary_tone="info" if notif_count else "default",
            section_key="agents:notif",
            state_store=getattr(self._ui, "_section_expanded_state", None),
            page="agents", ctrl=self._ui.settings_ctrl,
        )
        ny, ncw = T.ROW_GAP, notif_sec.content_width
        self._ui.agent_notify_complete_btn, ny = checkbox(
            notif_sec.body_view, "Agent 完成任务或结束长运行后发送通知",
            prefs.notify_on_complete, ny, ncw)
        ny += T.ROW_GAP
        self._ui.agent_notify_subagent_complete_btn, ny = checkbox(
            notif_sec.body_view, "子代理完成任务时也发送通知",
            prefs.notify_on_subagent_complete, ny, ncw)
        ny += T.ROW_GAP
        self._ui.agent_notify_approval_btn, ny = checkbox(
            notif_sec.body_view, "Agent 等待权限确认/审批时提醒",
            prefs.notify_on_approval, ny, ncw)
        ny += T.ROW_GAP
        ny, self._ui.fields["agent_cooldown"], self._ui.field_wells["agent_cooldown"] = kv_numeric_row(
            notif_sec.body_view, "同类通知冷却时间（5–600）", str(prefs.notify_cooldown_seconds),
            ny, ncw, unit="秒")
        ny += T.ROW_GAP
        self._ui.agent_island_idle_btn, ny = checkbox(
            notif_sec.body_view, "待机时也保持显示紧凑灵动岛", prefs.island_show_idle, ny, ncw)
        ny += T.ROW_GAP
        self._ui.agent_island_follow_space_btn, ny = checkbox(
            notif_sec.body_view, "切换桌面空间时跟随显示灵动岛",
            prefs.island_follow_active_space, ny, ncw)
        ny += T.ROW_GAP
        self._ui.agent_island_fullscreen_btn, ny = checkbox(
            notif_sec.body_view, "全屏应用或全屏视频时自动隐藏灵动岛",
            prefs.island_hide_in_fullscreen, ny, ncw)
        notif_sec.key_views = [
            self._ui.agent_notify_complete_btn, self._ui.agent_notify_subagent_complete_btn,
            self._ui.agent_notify_approval_btn, self._ui.fields["agent_cooldown"],
            self._ui.agent_island_idle_btn, self._ui.agent_island_follow_space_btn,
            self._ui.agent_island_fullscreen_btn,
        ]
        y = notif_sec.finish_body(ny + T.ROW_GAP) + T.ROW_GAP
        register_section(body, notif_sec, ui=self._ui, fields=("agent_cooldown",))
        self._ui.agents_notif_section = notif_sec

        y = group_title(body, "监控的 Agent", y, field_width)
        start = y
        y += T.CARD_PAD
        settings_path, _ = self._ui.claude_ctrl.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        agy_path = antigravity_hooks_path()
        agy_installed = inspect_antigravity_hooks(agy_path)
        snap = getattr(self._ui, "agent_snapshot", None)
        active_ids = {
            s.agent_id
            for s in getattr(snap, "sessions", ())
            if getattr(s, "phase", "") in ("running", "waiting_approval")
        }
        extra_detected: set[str] = set()
        if installed:
            extra_detected.add("claude_code")
        if agy_installed:
            extra_detected.add("antigravity")
        probe_map = probe_local_agents(active_ids, extra_detected_ids=extra_detected)
        self._ui._agent_probe_cache = probe_map

        self._ui.agent_catalog_buttons = {}
        l1_order: list = []
        l2_order: list = []

        def _render_agent_grid(host, items, start_y: float, avail_w: float, out_order: list) -> float:
            col_gap = 12
            col_w = max(190, (avail_w - col_gap) // 2)
            cur_y = start_y
            for row_start in range(0, len(items), 2):
                row_y = cur_y
                row_bottom = row_y
                for col_idx in range(2):
                    item_idx = row_start + col_idx
                    if item_idx >= len(items):
                        break
                    entry = items[item_idx]
                    status = probe_map.get(entry.agent_id, AgentProbeStatus(False, "进程", "未发现"))
                    col_x = T.PAGE_INSET + col_idx * (col_w + col_gap)
                    T.surface(
                        host, col_x, row_y + 7, 6, 6,
                        fill="ok-dot" if status.detected else "muted-dot",
                        corner="pill", behind=False,
                    )
                    b_icon = add_brand_icon(host, agent_brand_icon(entry.agent_id), col_x + 10, row_y + 2, 16)
                    if b_icon is not None and hasattr(b_icon, "setAutoresizingMask_"):
                        b_icon.setAutoresizingMask_(A.NSViewMaxXMargin)
                    cb_w = max(90, col_w - 88)
                    btn, next_y = checkbox(
                        host, entry.label, entry.agent_id in prefs.enabled_agents, row_y, cb_w,
                        x=col_x + 30, stretch=False,
                    )
                    pill = T.surface(
                        host, col_x + col_w - 54, row_y + 2, 54, 16,
                        fill="well-inset", corner="pill", behind=False,
                        border="hairline", border_width=0.5,
                    )
                    badge_lbl = text_label(
                        pill, status.badge, 0, 1.5, 54, 9.5,
                        color=T.tone("ok") if status.detected else SECONDARY,
                    )
                    if hasattr(badge_lbl, "setAlignment_"):
                        badge_lbl.setAlignment_(A.NSTextAlignmentCenter)
                    self._ui.agent_catalog_buttons[entry.agent_id] = btn
                    out_order.append(btn)
                    row_bottom = max(row_bottom, next_y)
                cur_y = row_bottom + T.ROW_GAP
            return cur_y

        l1_entries = [
            e for e in AGENT_CATALOG
            if e.agent_id in prefs.enabled_agents
            or probe_map.get(e.agent_id, AgentProbeStatus(False, "进程", "未发现")).detected
        ]
        l1_ids = {e.agent_id for e in l1_entries}
        l2_entries = [e for e in AGENT_CATALOG if e.agent_id not in l1_ids]

        if l1_entries:
            y = _render_agent_grid(body, l1_entries, y, field_width, l1_order)
        else:
            y += stretch_label(
                body, "暂未启用或探测到本机 Agent，可展开下方扩展列表选择。",
                y, field_width, role="caption", color=SECONDARY,
            ) + T.ROW_GAP
        y = end_group(body, start, y + T.ROW_GAP, width)

        ext_parts: list[str] = []
        if prefs.custom_agents:
            ext_parts.append(f"自定义 {len(prefs.custom_agents)} 项")
        if prefs.monitor_orca_sessions:
            ext_parts.append("Orca 已开启")
        ext_summary = " · ".join(ext_parts) if ext_parts else (f"其余 {len(l2_entries)} 项未启用" if l2_entries else "默认")
        ext_sec = CollapsibleSection(
            body, y, width, "扩展 Agent、自定义进程与通用 Hook",
            summary=ext_summary, summary_tone="info" if ext_parts else "default",
            section_key="agents:extended",
            state_store=getattr(self._ui, "_section_expanded_state", None),
            page="agents", ctrl=self._ui.settings_ctrl,
        )
        ey, ecw = T.ROW_GAP, ext_sec.content_width
        if l2_entries:
            ey = _render_agent_grid(ext_sec.body_view, l2_entries, ey, ecw, l2_order)
            _stretch(T.surface(ext_sec.body_view, T.PAGE_INSET, ey, ecw, T.SEAM_HEIGHT, fill="seam"))
            ey += T.SEAM_HEIGHT + T.ROW_GAP
        orca_icon = add_brand_icon(ext_sec.body_view, "orca", T.PAGE_INSET, ey + 2, 16)
        orca_x = T.PAGE_INSET + 22 if orca_icon is not None else T.PAGE_INSET
        orca_w = ecw - 22 if orca_icon is not None else ecw
        self._ui.agent_orca_btn, ey = checkbox(
            ext_sec.body_view, "监控 Orca 托管会话（工作区/Bot 识别与审批提醒）",
            prefs.monitor_orca_sessions, ey, orca_w, x=orca_x,
        )
        l2_order.append(self._ui.agent_orca_btn)
        ey += T.ROW_GAP + 4
        ey, self._ui.fields["agent_custom"], self._ui.field_wells["agent_custom"] = form_row(
            ext_sec.body_view, "自定义进程关键字（逗号分隔，例如 aider, goose）",
            format_custom_patterns(prefs.custom_agents), False, ey, ecw)
        ey += T.ROW_GAP
        agent_mon = getattr(self._ui, "agent_monitor", None)
        state_dir = getattr(agent_mon, "state_dir", None)
        hook_snippet = codex_hook_snippet() + "\n\n# 通用 CLI 接入指南:\n" + generic_hook_guide(state_dir)
        copy_btn = _CopySnippetButton.alloc().initWithFrame_(rect(T.PAGE_INSET, ey, 216, 26))
        copy_btn.setBezelStyle_(A.NSBezelStyleRecessed)
        copy_btn.setFont_(T.sized_font(12, "medium"))
        copy_btn.configure("复制 Codex / 通用接入命令", hook_snippet)
        copy_btn.set_on_copied(
            lambda: self._ui.settings_ctrl.show_form_message("已复制 Codex / 通用 Hook 接入命令", "ok")
        )
        copy_btn.setAccessibilityLabel_("复制 Codex 或通用 Hook 接入命令")
        ext_sec.body_view.addSubview_(copy_btn)
        self._ui.agent_copy_hook_btn = copy_btn
        ey += T.BUTTON_HEIGHT + T.ROW_GAP
        ey += stretch_label(ext_sec.body_view, generic_hook_guide(state_dir), ey, ecw, role="caption", color=SECONDARY)
        ext_sec.key_views = [*l2_order, self._ui.fields["agent_custom"], self._ui.agent_copy_hook_btn]
        y = ext_sec.finish_body(ey + T.ROW_GAP) + T.ROW_GAP
        register_section(body, ext_sec, ui=self._ui, fields=("agent_custom",))
        self._ui.agents_extended_section = ext_sec

        y = group_title(body, "Hook 精确状态接入（可选）", y, field_width)
        start = y
        y += T.CARD_PAD
        has_sub = claude_hooks_support_subagents(settings_path) if installed else False
        outdated = installed and not has_sub
        if installed and has_sub:
            status_text = f"Claude Code Hook：已接入（含主会话与子代理实时追踪 · {settings_path}）"
            status_color = T.tone("ok")
            install_title = "重装 Hook"
        elif outdated:
            status_text = f"Claude Code Hook：已接入（建议升级以启用 Subagent 精确追踪 · {settings_path}）"
            status_color = T.tone("warning")
            install_title = "升级 Hook"
        else:
            status_text = f"Claude Code Hook：未接入（当前通过本机进程活跃度兜底检测 · {settings_path}）"
            status_color = SECONDARY
            install_title = "安装 Claude Code Hook"
        c_icon = add_brand_icon(body, agent_brand_icon("claude_code"), T.PAGE_INSET, y + 1, 16)
        c_x = T.PAGE_INSET + 22 if c_icon is not None else T.PAGE_INSET
        c_w = field_width - 22 if c_icon is not None else field_width
        self._ui.agent_hook_status_label = _stretch(text_label(
            body, status_text, c_x, y, c_w,
            role="detail", color=status_color,
        ))
        y += self._ui.agent_hook_status_label.frame().size.height + T.ROW_GAP

        self._ui.agent_install_hook_btn = button(
            body, install_title,
            T.PAGE_INSET, y, 168, self._ui.actions, "install-claude-hook",
            accent=outdated,
            bezel="rounded" if outdated else "recessed",
        )
        self._ui.agent_remove_hook_btn = button(
            body, "移除 Hook", T.PAGE_INSET + 178, y, 92,
            self._ui.actions, "remove-claude-hook", bezel="recessed",
        )
        self._ui.agent_remove_hook_btn.setEnabled_(installed)
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        a_icon = add_brand_icon(body, agent_brand_icon("antigravity"), T.PAGE_INSET, y + 1, 16)
        a_x = T.PAGE_INSET + 22 if a_icon is not None else T.PAGE_INSET
        a_w = field_width - 22 if a_icon is not None else field_width
        self._ui.agy_hook_status_label = _stretch(text_label(
            body,
            f"Antigravity Hook：已接入（{agy_path}）" if agy_installed else f"Antigravity Hook：未接入（{agy_path}）",
            a_x, y, a_w, role="detail",
            color=T.tone("ok") if agy_installed else SECONDARY,
        ))
        y += self._ui.agy_hook_status_label.frame().size.height + T.ROW_GAP
        self._ui.agy_install_hook_btn = button(
            body, "重装 Antigravity Hook" if agy_installed else "安装 Antigravity Hook",
            T.PAGE_INSET, y, 188, self._ui.actions, "install-antigravity-hook", bezel="recessed",
        )
        self._ui.agy_remove_hook_btn = button(
            body, "移除 Antigravity Hook", T.PAGE_INSET + 196, y, 148,
            self._ui.actions, "remove-antigravity-hook", bezel="recessed",
        )
        self._ui.agy_remove_hook_btn.setEnabled_(agy_installed)
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        y += stretch_label(
            body,
            "注：Codex、MiMo Code、OpenCode、Hermes、Trae、Qoder、OpenClaw 等通过本地日志或数据库免 Hook 自动识别，无需额外配置。",
            y, field_width, role="caption", color=SECONDARY,
        )
        y = end_group(body, start, y + T.ROW_GAP, width)

        body.setFrameSize_(F.NSMakeSize(width, y))
        self._ui.settings_key_order["agents"] = [
            self._ui.agent_enabled_btn, self._ui.agent_card_btn,
            self._ui.agent_island_btn,
            notif_sec.header_button,
            *l1_order,
            ext_sec.header_button,
            self._ui.agent_install_hook_btn, self._ui.agent_remove_hook_btn,
            self._ui.agy_install_hook_btn, self._ui.agy_remove_hook_btn,
        ]

    def save_agent_preferences(self):
        if hasattr(self._ui, "clear_field_errors"):
            self._ui.clear_field_errors()
        raw_cooldown = (
            str(self._ui.fields["agent_cooldown"].stringValue()).strip()
            if "agent_cooldown" in self._ui.fields
            else ""
        )
        cooldown: int | None = None
        if raw_cooldown:
            try:
                parsed = int(raw_cooldown)
            except ValueError:
                msg = "通知冷却时间必须是 5–600 之间的整数秒"
                self._ui.settings_ctrl.show_form_message(msg)
                if hasattr(self._ui, "show_field_error"):
                    self._ui.show_field_error("agent_cooldown", msg)
                self._ui.settings_ctrl.focus_settings_field("agent_cooldown", shake=True)
                return
            if not 5 <= parsed <= 600:
                msg = "通知冷却时间必须在 5–600 秒之间"
                self._ui.settings_ctrl.show_form_message(msg)
                if hasattr(self._ui, "show_field_error"):
                    self._ui.show_field_error("agent_cooldown", msg)
                self._ui.settings_ctrl.focus_settings_field("agent_cooldown", shake=True)
                return
            cooldown = parsed
        try:
            custom_specs = parse_custom_patterns(str(self._ui.fields["agent_custom"].stringValue()))
            enabled_agents = tuple(
                entry.agent_id
                for entry in AGENT_CATALOG
                if self._ui.agent_catalog_buttons[entry.agent_id].state() == A.NSControlStateValueOn
            )
            current = getattr(self._ui, "agent_preferences", None) or self._ui.storage.load_agent_preferences()
            next_prefs = AgentPreferences(
                enabled=self._ui.agent_enabled_btn.state() == A.NSControlStateValueOn,
                show_on_card=self._ui.agent_card_btn.state() == A.NSControlStateValueOn,
                show_floating_island=self._ui.agent_island_btn.state() == A.NSControlStateValueOn,
                island_show_idle=self._ui.agent_island_idle_btn.state() == A.NSControlStateValueOn,
                island_display=current.island_display,
                island_follow_active_space=(
                    self._ui.agent_island_follow_space_btn.state() == A.NSControlStateValueOn
                    if hasattr(self._ui, "agent_island_follow_space_btn")
                    and self._ui.agent_island_follow_space_btn is not None
                    else current.island_follow_active_space
                ),
                island_hide_in_fullscreen=(
                    self._ui.agent_island_fullscreen_btn.state() == A.NSControlStateValueOn
                    if hasattr(self._ui, "agent_island_fullscreen_btn")
                    and self._ui.agent_island_fullscreen_btn is not None
                    else current.island_hide_in_fullscreen
                ),
                island_x=current.island_x,
                island_y=current.island_y,
                notify_on_complete=self._ui.agent_notify_complete_btn.state() == A.NSControlStateValueOn,
                notify_on_subagent_complete=self._ui.agent_notify_subagent_complete_btn.state() == A.NSControlStateValueOn,
                notify_on_approval=self._ui.agent_notify_approval_btn.state() == A.NSControlStateValueOn,
                notify_cooldown_seconds=current.notify_cooldown_seconds if cooldown is None else cooldown,
                enabled_agents=enabled_agents,
                custom_agents=custom_specs,
                monitor_orca_sessions=(
                    self._ui.agent_orca_btn.state() == A.NSControlStateValueOn
                    if getattr(self._ui, "agent_orca_btn", None) is not None
                    else current.monitor_orca_sessions
                ),
            )
            self._ui.storage.save_agent_preferences(next_prefs)
            self._ui.agent_preferences = next_prefs
            if hasattr(self._ui, "agent_monitor") and self._ui.agent_monitor is not None:
                self._ui.agent_monitor.update_preferences(next_prefs)
            if (
                next_prefs.notify_on_complete
                or next_prefs.notify_on_subagent_complete
                or next_prefs.notify_on_approval
            ) and next_prefs.enabled:
                self._ui.notifier.request_authorization()
            self._ui.render_agents(self._ui.agent_snapshot)
        except ValueError as exc:
            self._ui.settings_ctrl.show_form_message(str(exc))
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error("agent_custom", str(exc))
            self._ui.settings_ctrl.focus_settings_field("agent_custom", shake=True)
            return
        except QueryError as exc:
            self._ui.settings_ctrl.show_form_message(exc.message)
            return
        self._ui.settings_ctrl.show_form_message("Agent 监控配置已保存", "ok")

    def install_claude_hook_action(self):
        settings_path, _ = self._ui.claude_ctrl.resolve_claude_paths()
        command = default_hook_command("claude_code")
        preview = plan_claude_hook_install(settings_path, command)
        if not self._ui.claude_ctrl.confirm_claude_write(preview):
            return
        try:
            backup = apply_claude_hook_install(settings_path, command)
        except Exception as exc:
            self._ui.settings_ctrl.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Claude Code Hook 已写入" + (f"（原文件已备份至 {backup.name}）" if backup else "")
        self._ui.settings_ctrl.show_form_message(msg, "ok")

    def remove_claude_hook_action(self):
        settings_path, _ = self._ui.claude_ctrl.resolve_claude_paths()
        try:
            backup = remove_claude_hook_install(settings_path)
        except Exception as exc:
            self._ui.settings_ctrl.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        if backup is None:
            self._ui.settings_ctrl.show_form_message("未发现本工具写入的 Claude Code Hook", "neutral")
        else:
            self._ui.settings_ctrl.show_form_message(f"已移除 Claude Code Hook（备份：{backup.name}）", "ok")

    def install_antigravity_hook_action(self):
        hooks_path = antigravity_hooks_path()
        command = default_hook_command("antigravity")
        preview = plan_antigravity_hook_install(hooks_path, command)
        try:
            confirmed = self._ui.claude_ctrl.confirm_claude_write(preview, title="写入 Antigravity Hook 配置？")
        except TypeError:
            confirmed = self._ui.claude_ctrl.confirm_claude_write(preview)
        if not confirmed:
            return
        try:
            backup = apply_antigravity_hook_install(hooks_path, command)
        except Exception as exc:
            self._ui.settings_ctrl.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Antigravity Hook 已写入" + (f"（原文件已备份至 {backup.name}）" if backup else "")
        self._ui.settings_ctrl.show_form_message(msg, "ok")

    def remove_antigravity_hook_action(self):
        hooks_path = antigravity_hooks_path()
        try:
            backup = remove_antigravity_hook_install(hooks_path)
        except Exception as exc:
            self._ui.settings_ctrl.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        if backup is None:
            self._ui.settings_ctrl.show_form_message("未发现本工具写入的 Antigravity Hook", "neutral")
        else:
            self._ui.settings_ctrl.show_form_message(f"已移除 Antigravity Hook（备份：{backup.name}）", "ok")

    def _refresh_agent_hook_status(self):
        if not hasattr(self._ui, "agent_hook_status_label"):
            return
        if getattr(self._ui, "settings_page", None) == "agents":
            draft_custom = str(self._ui.fields["agent_custom"].stringValue()) if "agent_custom" in self._ui.fields else None
            draft_cooldown = (
                str(self._ui.fields["agent_cooldown"].stringValue()) if "agent_cooldown" in self._ui.fields else None
            )
            draft_checks = {
                attr: getattr(self._ui, attr).state()
                for attr in (
                    "agent_enabled_btn", "agent_card_btn", "agent_island_btn",
                    "agent_island_idle_btn", "agent_island_follow_space_btn",
                    "agent_island_fullscreen_btn", "agent_notify_complete_btn",
                    "agent_notify_subagent_complete_btn", "agent_notify_approval_btn",
                    "agent_orca_btn",
                )
                if hasattr(self._ui, attr)
            }
            draft_catalog = {
                aid: btn.state()
                for aid, btn in getattr(self._ui, "agent_catalog_buttons", {}).items()
            }
            self._build_agents_page()
            if draft_custom is not None and "agent_custom" in self._ui.fields:
                self._ui.fields["agent_custom"].setStringValue_(draft_custom)
            if draft_cooldown is not None and "agent_cooldown" in self._ui.fields:
                self._ui.fields["agent_cooldown"].setStringValue_(draft_cooldown)
            for attr, state in draft_checks.items():
                if hasattr(self._ui, attr):
                    getattr(self._ui, attr).setState_(state)
            for aid, state in draft_catalog.items():
                if aid in getattr(self._ui, "agent_catalog_buttons", {}):
                    self._ui.agent_catalog_buttons[aid].setState_(state)
            self._ui.settings_ctrl.show_settings_page("agents")
            return
        settings_path, _ = self._ui.claude_ctrl.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        has_sub = claude_hooks_support_subagents(settings_path) if installed else False
        outdated = installed and not has_sub
        if installed and has_sub:
            self._ui.agent_hook_status_label.setStringValue_(
                f"Claude Code Hook：已接入（含主会话与子代理实时追踪 · {settings_path}）"
            )
            self._ui.agent_hook_status_label.setTextColor_(T.tone("ok"))
            install_title = "重装 Hook"
        elif outdated:
            self._ui.agent_hook_status_label.setStringValue_(
                f"Claude Code Hook：已接入（建议升级以启用 Subagent 精确追踪 · {settings_path}）"
            )
            self._ui.agent_hook_status_label.setTextColor_(T.tone("warning"))
            install_title = "升级 Hook"
        else:
            self._ui.agent_hook_status_label.setStringValue_(
                f"Claude Code Hook：未接入（当前通过本机进程活跃度兜底检测 · {settings_path}）"
            )
            self._ui.agent_hook_status_label.setTextColor_(SECONDARY)
            install_title = "安装 Claude Code Hook"
        self._ui.agent_install_hook_btn.setTitle_(install_title)
        if hasattr(self._ui.agent_install_hook_btn, "setBezelStyle_"):
            self._ui.agent_install_hook_btn.setBezelStyle_(
                A.NSBezelStyleRounded if outdated else A.NSBezelStyleRecessed
            )
        if hasattr(self._ui.agent_install_hook_btn, "setContentTintColor_"):
            self._ui.agent_install_hook_btn.setContentTintColor_(T.ACCENT if outdated else None)
        self._ui.agent_remove_hook_btn.setEnabled_(installed)
        if hasattr(self._ui, "agy_hook_status_label"):
            agy_path = antigravity_hooks_path()
            agy_installed = inspect_antigravity_hooks(agy_path)
            self._ui.agy_hook_status_label.setStringValue_(
                f"Antigravity Hook：已接入（{agy_path}）" if agy_installed else f"Antigravity Hook：未接入（{agy_path}）"
            )
            self._ui.agy_hook_status_label.setTextColor_(T.tone("ok") if agy_installed else SECONDARY)
            self._ui.agy_install_hook_btn.setTitle_(
                "重装 Antigravity Hook" if agy_installed else "安装 Antigravity Hook"
            )
            self._ui.agy_remove_hook_btn.setEnabled_(agy_installed)
