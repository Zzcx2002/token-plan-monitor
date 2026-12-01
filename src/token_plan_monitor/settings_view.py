"""Settings dialog for the Windows Tk shell.

The dialog owns every piece of form state (entries, validation labels, Tk
variables) and the save/cancel lifecycle. Account storage, theme control and
monitor updates stay on the owning :class:`MonitorUI`, passed in as ``app``;
this keeps the dialog a view layer with no background threads of its own.

Provider switches follow the macOS shell's rules: the combobox only raises a
dirty flag and the actual form rebuild runs on a later ``after`` tick, so a
widget is never destroyed while its own event is still being dispatched.
"""
from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from tkinter import ttk

from . import claude_code
from .agent_activity import (
    AGENT_CATALOG,
    AgentPreferences,
    format_custom_patterns,
    parse_custom_patterns,
)
from .agent_hooks import (
    apply_claude_hook_install,
    codex_hook_snippet,
    default_hook_command,
    generic_hook_guide,
    inspect_claude_hooks,
    plan_claude_hook_install,
    remove_claude_hook_install,
)
from .appearance import (
    OUTER_PADDING,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    SECTION_GAP,
    THEME_LABELS,
    AppearancePreferences,
)
from .claude_code import ClaudeConfigError
from .models import (
    MonitorViewState,
    ClaudeProviderPrefs,
    Credentials,
    QueryError,
    Settings,
)
from .providers import PROVIDERS, get_provider
from .settings_rules import (
    FieldValidationError,
    account_query_result,
    validate_claude_configuration,
    validate_configuration,
    validate_preferences,
)
from .ui_graphics import (
    RoundedPanel,
    ScrollableBody,
    dpi_scale,
    install_window_effects,
    window_work_area,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

#: Field ids raised by the shared validator map to the dialog's entry keys.
_FIELD_TO_ENTRY = {
    "ak": "access_key",
    "sk": "secret_key",
    "interval": "refresh",
    "region": "region",
    "alert_threshold": "alert_threshold",
    "model": "claude_model",
    "auto_model": "claude_auto_model",
    "subagent_model": "claude_subagent_model",
    "base_url": "base_url",
    "api_key": "api_key",
}

#: Combobox sentinel rows; the free-form Entry next to each combobox wins when
#: its row is selected.
CUSTOM_MARKER = "自定义模型 ID…"
AUTO_UNSET = "不设置（保持现状）"
SUBAGENT_DEFAULT = "默认（保持现有值；为空时填入主模型）"

#: The Claude panel's full-width hint labels need ~480 logical pixels and the
#: whole form requests ~560; a smaller window would clip them, so the geometry
#: floor matches the form's natural width instead of an arbitrary 400px.
SETTINGS_MINIMUM_SIZE = (560, 260)

#: Status-label tones map to card-scoped ttk styles so they sit on the panel.
_STATUS_STYLE = {
    "neutral": "CardMuted.TLabel",
    "warning": "CardWarning.TLabel",
    "ok": "CardSuccess.TLabel",
}


class SettingsDialog:
    """Modal ``Toplevel`` carrying the provider, credentials and preferences form."""

    def __init__(self, app):
        self.app = app
        self.window: tk.Toplevel | None = None
        self.body: ScrollableBody | None = None
        self.entries: dict[str, ttk.Entry] = {}
        self.errors: dict[str, ttk.Label] = {}
        self.theme_var: tk.StringVar | None = None
        self.quota_style_var: tk.StringVar | None = None
        self.provider_var: tk.StringVar | None = None
        self.alert_enabled: tk.BooleanVar | None = None
        self.alert_reset: tk.BooleanVar | None = None
        self.original_mode: str | None = None
        self.provider: str = ""
        self.settings: Settings | None = None
        self.existing: Credentials | None = None
        self._general_error: ttk.Label | None = None
        self._footer: ttk.Frame | None = None
        self._rebuild_pending = None
        self._rebuild_after: str | None = None
        self._label_to_id = {spec.label: spec.id for spec in PROVIDERS}
        self.claude_panel: ClaudePanel | None = None
        self.claude_provider = ""
        self.page = "account"
        self.account_query: tuple[int, int] | None = None
        self.messages: dict[str, tuple[str, str]] = {}
        self.account_drafts: dict[str, tuple[str, str, str]] = {}
        self.claude_regions: dict[str, str] = {}

    def open(self, page: str = "account") -> tk.Toplevel:
        app = self.app
        self.settings = app.storage.load_settings()
        self.original_mode = app.theme_mode
        window = tk.Toplevel(app.root)
        window.configure(background=app.colors["surface"])
        window.resizable(True, True)
        window.title("设置")
        app._apply_icon(window)
        install_window_effects(window, app.colors["surface"])
        self.window = window
        window._geometry = WindowGeometry(
            window, app.storage, "settings", SETTINGS_MINIMUM_SIZE)
        window._chrome = WindowChrome(
            window, "设置", app.colors, app.font_family, self.close)
        window.protocol("WM_DELETE_WINDOW", self.close)

        self.tabs = ttk.Frame(window, padding=(app.px(OUTER_PADDING), app.px(8)))
        self.tabs.pack(fill="x")
        self.page_var = tk.StringVar(window, page)
        pages = (("account", "账号"), ("preferences", "偏好"), ("agents", "Agent 监控"), ("claude", "Claude Code"))
        buttons = []
        for key, label in pages:
            tab = ttk.Radiobutton(self.tabs, text=label, value=key, variable=self.page_var,
                                  style="Theme.TRadiobutton",
                                  command=lambda chosen=key: self.show_page(chosen))
            tab.pack(side="left", padx=(0, app.px(5)))
            buttons.append(tab)
        for index, tab in enumerate(buttons):
            for arrow, step in (("Left", -1), ("Right", 1)):
                target = buttons[max(0, min(len(buttons) - 1, index + step))]
                tab.bind(f"<{arrow}>", lambda event, item=target: self._focus_tab(item))

        self._general_error = ttk.Label(window, style="Error.TLabel", wraplength=app.px(486), justify="left")
        self.body = ScrollableBody(window, app.colors)
        self.body.pack(fill="both", expand=True)
        self.pages = {key: ttk.Frame(self.body.content) for key, _ in pages}
        self._footer = ttk.Frame(window, padding=(app.px(OUTER_PADDING), 0, app.px(OUTER_PADDING), app.px(12)))
        self._footer.pack(fill="x")
        self.save_button = ttk.Button(self._footer, style="Primary.TButton", command=self._save)
        self.cancel_button = ttk.Button(self._footer, style="Secondary.TButton", command=self.close)
        self.cancel_button.pack(side="right", padx=(0, app.px(8)))
        window.bind("<Escape>", lambda event: self.close())

        self.theme_var = tk.StringVar(window, app.theme_mode)
        self.quota_style_var = tk.StringVar(window, app.quota_style)
        self.provider_var = tk.StringVar(window)
        self.claude_provider_var = tk.StringVar(window)
        self._build_account(self.settings.provider)
        self._build_preferences()
        self._build_agents()
        self._build_claude(self.settings.provider)
        self.show_page(page)
        window.after_idle(self._fit)
        if page == "account":
            window.after_idle(self.focus_account)
        return window

    def _focus_tab(self, tab) -> str:
        tab.invoke()
        tab.focus_set()
        return "break"

    def show_page(self, page: str) -> None:
        self.page = page
        self.page_var.set(page)
        for key, frame in self.pages.items():
            if key == page:
                frame.pack(fill="x")
            else:
                frame.pack_forget()
        self.save_button.pack_forget()
        if page != "claude":
            self.save_button.pack(side="right", before=self.cancel_button)
        self.cancel_button.configure(text="关闭" if page == "claude" else "取消")
        self._update_save_button()
        self._render_message()
        self.body.canvas.yview_moveto(0)
        if page == "claude":
            self.app.maybe_auto_fetch(self.claude_provider)

    def _panel(self, page: str, title: str) -> tk.Frame:
        app = self.app
        outer = RoundedPanel(self.pages[page], radius=14, fill=app.colors["card"],
                             outline=app.colors["border"], background=app.colors["surface"],
                             padding=(12, 10))
        outer.pack(fill="x", pady=(0, SECTION_GAP))
        frame = outer.content
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=title, style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        return frame

    def _entry(self, frame, key, title, value, row, *, secret=False):
        ttk.Label(frame, text=title, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=(6, 5))
        field = ttk.Entry(frame, width=28, show="•" if secret else "")
        field.insert(0, value)
        field.grid(row=row + 1, column=0, sticky="ew")
        self.entries[key] = field
        self.errors[key] = ttk.Label(frame, style="FieldError.TLabel", wraplength=self.app.px(420))
        return field

    def _provider_selector(self, frame, var, page):
        combo = ttk.Combobox(frame, textvariable=var, state="readonly",
                             values=[option.label for option in PROVIDERS])
        combo.grid(row=1, column=0, sticky="ew")
        combo.bind("<<ComboboxSelected>>", lambda event: self._schedule_rebuild(page))
        return combo

    def _build_account(self, provider):
        for child in self.pages["account"].winfo_children():
            child.destroy()
        app = self.app
        self.provider = provider
        spec = get_provider(provider)
        self.provider_var.set(spec.label)
        try:
            self.existing = app.storage.load_credentials(provider)
        except QueryError as exc:
            self.existing = None
            self.messages["account"] = (exc.message, "error")
        panel = self._panel("account", "监控服务商")
        self.provider_combo = self._provider_selector(panel, self.provider_var, "account")
        credentials = self._panel("account", "账号凭据")
        ttk.Label(credentials, text=spec.credential_note.format(store=app.storage.credential_store_name),
                  style="CardMuted.TLabel", wraplength=app.px(430)).grid(row=1, column=0, sticky="w")
        guidance = ttk.Label(credentials, text=spec.help_text, style="CardMuted.TLabel",
                             wraplength=app.px(430), justify="left")

        def toggle_help():
            if guidance.winfo_manager():
                guidance.grid_remove()
                help_button.configure(text="如何获取 AK/SK")
            else:
                guidance.grid(row=3, column=0, sticky="w", pady=(4, 0))
                help_button.configure(text="收起获取说明")

        help_button = ttk.Button(credentials, text="如何获取 AK/SK", style="Secondary.TButton", command=toggle_help)
        help_button.grid(row=2, column=0, sticky="w", pady=(6, 0))
        ak = self.existing.access_key_id if self.existing else ""
        region = self.settings.region if self.settings.provider == provider else spec.default_region
        ak, secret, region = self.account_drafts.get(provider, (ak, "", region))
        self._entry(credentials, "access_key", spec.access_key_label, ak, 4)
        hint = "沿用原 AK 时可留空" if self.existing else "必填"
        self._entry(credentials, "secret_key", f"{spec.secret_key_label}（{hint}）", secret, 7, secret=True)
        self._entry(credentials, "region", "地域（Region）", region, 10)

    def _build_preferences(self):
        app = self.app
        current = self.settings
        appearance = self._panel("preferences", "外观")
        selector = ttk.Frame(appearance, style="Card.TFrame")
        selector.grid(row=1, column=0, sticky="ew")
        for column, (mode, label) in enumerate(THEME_LABELS.items()):
            selector.columnconfigure(column, weight=1)
            ttk.Radiobutton(selector, text=label, value=mode, variable=self.theme_var,
                            style="Theme.TRadiobutton",
                            command=lambda: app._set_theme(self.theme_var.get())).grid(
                                row=0, column=column, sticky="ew", padx=2)
        ttk.Label(appearance, text=QUOTA_STYLE_LABEL, style="Card.TLabel").grid(
            row=2, column=0, sticky="w", pady=(app.px(10), app.px(4)))
        quota_selector = ttk.Frame(appearance, style="Card.TFrame")
        quota_selector.grid(row=3, column=0, sticky="ew")
        for column, (style, label) in enumerate(QUOTA_STYLE_LABELS.items()):
            quota_selector.columnconfigure(column, weight=1)
            ttk.Radiobutton(quota_selector, text=label, value=style, variable=self.quota_style_var,
                            style="Theme.TRadiobutton").grid(row=0, column=column, sticky="ew", padx=2)
        self._entry(self._panel("preferences", "自动刷新"), "refresh", "刷新间隔（分钟，5–1440）",
                    str(current.refresh_minutes), 1)
        alerts = self._panel("preferences", "低额度告警")
        self.alert_enabled = tk.BooleanVar(self.window, current.alert.enabled)
        self.alert_reset = tk.BooleanVar(self.window, current.alert.notify_on_reset)
        ttk.Checkbutton(alerts, text="启用系统通知（托盘提示）", variable=self.alert_enabled,
                        style="Card.TCheckbutton").grid(row=1, column=0, sticky="w")
        self._entry(alerts, "alert_threshold", "低额度阈值（%，1–99）", str(current.alert.threshold_percent), 2)
        ttk.Checkbutton(alerts, text="窗口重置时提醒", variable=self.alert_reset,
                        style="Card.TCheckbutton").grid(row=5, column=0, sticky="w", pady=(6, 0))

    def _build_agents(self) -> None:
        app = self.app
        prefs = getattr(app, "agent_preferences", None) or app.storage.load_agent_preferences()

        carriers = self._panel("agents", "运行提示载体")
        self.agent_enabled_var = tk.BooleanVar(self.window, prefs.enabled)
        self.agent_card_var = tk.BooleanVar(self.window, prefs.show_on_card)
        self.agent_island_var = tk.BooleanVar(self.window, prefs.show_floating_island)
        self.agent_island_idle_var = tk.BooleanVar(self.window, prefs.island_show_idle)
        for row_idx, (text, var) in enumerate((
            ("启用本机 AI Agent 运行状态提示", self.agent_enabled_var),
            ("在桌面额度卡片内显示紧凑 Agent 状态条", self.agent_card_var),
            ("显示独立悬浮胶囊（有活跃 Agent 时浮现）", self.agent_island_var),
            ("待机时也保持显示悬浮胶囊", self.agent_island_idle_var),
        ), start=1):
            ttk.Checkbutton(carriers, text=text, variable=var, style="Card.TCheckbutton").grid(
                row=row_idx, column=0, sticky="w", pady=(2, 2))

        notif = self._panel("agents", "任务状态通知")
        self.agent_notify_complete_var = tk.BooleanVar(self.window, prefs.notify_on_complete)
        self.agent_notify_approval_var = tk.BooleanVar(self.window, prefs.notify_on_approval)
        ttk.Checkbutton(notif, text="Agent 完成任务或结束长运行后发送通知",
                        variable=self.agent_notify_complete_var, style="Card.TCheckbutton").grid(
                            row=1, column=0, sticky="w", pady=(2, 2))
        ttk.Checkbutton(notif, text="Agent 等待权限确认/审批时提醒",
                        variable=self.agent_notify_approval_var, style="Card.TCheckbutton").grid(
                            row=2, column=0, sticky="w", pady=(2, 2))

        monitored = self._panel("agents", "监控的 Agent")
        grid_frame = ttk.Frame(monitored, style="Card.TFrame")
        grid_frame.grid(row=1, column=0, sticky="ew")
        self.agent_catalog_vars: dict[str, tk.BooleanVar] = {}
        for idx, entry in enumerate(AGENT_CATALOG):
            var = tk.BooleanVar(self.window, entry.agent_id in prefs.enabled_agents)
            self.agent_catalog_vars[entry.agent_id] = var
            ttk.Checkbutton(grid_frame, text=entry.label, variable=var,
                            style="Card.TCheckbutton").grid(
                                row=idx // 2, column=idx % 2, sticky="w", padx=(0, app.px(16)), pady=2)
        self._entry(monitored, "agent_custom", "自定义进程关键字（逗号分隔，例如 aider, goose）",
                    format_custom_patterns(prefs.custom_agents), 2)

        hooks = self._panel("agents", "Hook 精确状态接入（可选）")
        settings_path, _ = app.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        self.agent_hook_status = ttk.Label(
            hooks,
            text=("Claude Code Hook：已接入" if installed else "Claude Code Hook：未接入（使用进程活跃度兜底）"),
            style="Card.TLabel" if installed else "CardMuted.TLabel",
            wraplength=app.px(440), justify="left",
        )
        self.agent_hook_status.grid(row=1, column=0, sticky="w", pady=(2, 6))
        btn_row = ttk.Frame(hooks, style="Card.TFrame")
        btn_row.grid(row=2, column=0, sticky="ew")
        self.agent_install_hook_btn = ttk.Button(
            btn_row,
            text="重新写入 Hook…" if installed else "配置 Claude Code Hook…",
            command=self._install_claude_hook,
        )
        self.agent_install_hook_btn.pack(side="left")
        self.agent_remove_hook_btn = ttk.Button(
            btn_row, text="移除 Hook", command=self._remove_claude_hook,
            state="normal" if installed else "disabled",
        )
        self.agent_remove_hook_btn.pack(side="left", padx=(app.px(6), 0))
        ttk.Button(btn_row, text="复制 Codex / 通用命令",
                   command=self._copy_agent_hook).pack(side="left", padx=(app.px(6), 0))

    def _build_claude(self, provider):
        app = self.app
        for child in self.pages["claude"].winfo_children():
            child.destroy()
        spec = get_provider(provider)
        self.claude_provider = provider
        self.claude_provider_var.set(spec.label)
        try:
            app.inference_key = app.storage.load_inference_key(provider)
        except QueryError as exc:
            app.inference_key = None
            self.messages["claude"] = (exc.message, "error")
        panel = self._panel("claude", "Claude Code 服务商")
        self._provider_selector(panel, self.claude_provider_var, "claude")
        region = self.settings.region if provider == self.settings.provider else spec.default_region
        self._entry(panel, "claude_region", "地域（Region）", self.claude_regions.get(provider, region), 2)
        seed = app.claude_seed(provider)
        state = app._state
        if provider == "volcengine" and not seed["claude_base_url"] and state.provider == provider and state.snapshot:
            seed["claude_base_url"] = spec.default_claude_base_url(region, state.snapshot.plan_type)
        self.claude_panel = ClaudePanel(self, self._panel("claude", "Claude Code 接入"), seed)

    def _schedule_rebuild(self, page: str = "account") -> None:
        self._rebuild_pending = page
        if self._rebuild_after is None and self.window is not None:
            self._rebuild_after = self.window.after_idle(self._flush_rebuild)

    def _flush_rebuild(self) -> None:
        self._rebuild_after = None
        page = self._rebuild_pending
        if page is None or self.window is None:
            return
        if self.app._applying_claude:
            self._rebuild_after = self.window.after(100, self._flush_rebuild)
            return
        self._rebuild_pending = None
        if page == "account":
            provider = self._label_to_id[self.provider_var.get()]
            if provider == self.provider or self.account_query is not None:
                return
            self.account_drafts[self.provider] = tuple(
                self.entries[key].get() for key in ("access_key", "secret_key", "region"))
            self.messages.pop(page, None)
            self._build_account(provider)
            if self.page == page:
                self.focus_account()
        else:
            provider = self._label_to_id[self.claude_provider_var.get()]
            if provider == self.claude_provider:
                return
            self.app.stash_claude_draft(self.claude_provider)
            self.claude_regions[self.claude_provider] = self.entries["claude_region"].get()
            self.messages.pop(page, None)
            self._build_claude(provider)
            if self.page == page:
                self.app.maybe_auto_fetch(provider)
        self._render_message()

    # ----------------------------------------------------------------- helpers
    def focus(self) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()

    def _fit(self) -> None:
        window = self.window
        if window is None or not window.winfo_exists() or window._geometry.initialized:
            return
        window.update_idletasks()
        content = self.body.content
        width = max(round(460 * dpi_scale(window)), content.winfo_reqwidth())
        left, top, right, bottom = window_work_area(window)
        width = min(width, right - left - 40)
        fixed = (
            self._footer.winfo_reqheight()
            + window._chrome.header.winfo_reqheight() + self.tabs.winfo_reqheight()
            + (self._general_error.winfo_reqheight() if self._general_error.winfo_manager() else 0)
            + self.app.px(8)
        )
        height = self.body.fit(max(200, bottom - top - 70 - fixed))
        window._geometry.fit((width, height + fixed))

    def _show_validation_error(self, message: str, field: str | None = None) -> None:
        if field is None:
            self.show_form_message(message)
        else:
            widget = self.entries[field]
            widget.state(["invalid"])
            label = self.errors[field]
            label.configure(text=message)
            info = widget.grid_info()
            label.grid(
                row=int(info["row"]) + 1, column=int(info["column"]),
                sticky="w", pady=(4, 0),
            )
            widget.focus_set()
            widget.selection_range(0, "end")
        self._fit()
        if field is not None:
            self.window.update_idletasks()
            target = self.entries[field].winfo_rooty() - self.body.content.winfo_rooty()
            self.body.canvas.yview_moveto(
                max(0, (target - 80) / max(1, self.body.content.winfo_height()))
            )

    def focus_account(self) -> None:
        if self.account_query is None and self.page == "account":
            self.entries["secret_key" if self.existing else "access_key"].focus_set()

    def _update_save_button(self) -> None:
        busy = self.page == "account" and self.account_query is not None
        title = "正在查询…" if busy else "保存并查询" if self.page == "account" else "保存偏好"
        self.save_button.configure(text=title, state="disabled" if busy else "normal")

    def _save(self) -> None:
        if self.page == "preferences":
            self._save_preferences()
        elif self.page == "agents":
            self._save_agents()
        elif self.page == "account" and self.account_query is None:
            self._save_account()

    def _clear_errors(self, keys) -> None:
        for key in keys:
            self.entries[key].state(["!invalid"])
            self.errors[key].grid_remove()
        self.show_form_message("", "neutral")

    def _save_account(self) -> None:
        app = self.app
        keys = ("access_key", "secret_key", "region")
        self._clear_errors(keys)
        current = app.storage.load_settings()
        alerts = current.alert
        try:
            settings, credentials = validate_configuration(
                self.provider, *(self.entries[key].get() for key in keys),
                str(current.refresh_minutes), self.existing,
                alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset,
            )
            if credentials != self.existing:
                app.storage.save_credentials(credentials, self.provider)
                self.existing = credentials
            if settings != current:
                app.storage.save_settings(settings)
        except FieldValidationError as exc:
            self._show_validation_error(exc.message, _FIELD_TO_ENTRY[exc.field])
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.settings = settings
        self.account_query = app.monitor.update_configuration(settings, credentials, query=True)
        self._set_account_editable(False)
        self.show_form_message("已保存，正在查询套餐余量…", "neutral")

    def _set_account_editable(self, editable: bool) -> None:
        self.provider_combo.configure(state="readonly" if editable else "disabled")
        for key in ("access_key", "secret_key", "region"):
            self.entries[key].configure(state="normal" if editable else "disabled")
        self._update_save_button()

    def update_account_query(self, state: MonitorViewState) -> None:
        if self.account_query is None or self.window is None:
            return
        result = account_query_result(state, self.account_query)
        if result is None:
            return
        self.account_query = None
        self._set_account_editable(True)
        if result == "success":
            self.entries["secret_key"].delete(0, "end")
            self.messages["account"] = ("连接成功", "ok")
            if self.page == "account":
                self.close()
                self.app.show_popup()
            return
        text = "查询来源已切换，请再次查询。" if result == "superseded" else (
            f"已保存，查询失败。{state.error or '请稍后重试。'}")
        self.messages["account"] = (text, "error")
        if self.page == "account":
            self._render_message()
            if state.error_category in ("authentication", "configuration"):
                self.entries["access_key"].focus_set()
            elif state.error_category == "no_active_plan":
                self.entries["region"].focus_set()
            else:
                self.save_button.focus_set()

    def _save_preferences(self) -> None:
        app = self.app
        self._clear_errors(("refresh", "alert_threshold"))
        try:
            interval, alerts = validate_preferences(
                self.entries["refresh"].get(), self.alert_enabled.get(),
                self.entries["alert_threshold"].get(), self.alert_reset.get())
            current = app.storage.load_settings()
            self.settings = replace(current, refresh_minutes=interval, alert=alerts)
            if self.settings != current:
                app.storage.save_settings(self.settings)
                app.monitor.update_preferences(self.settings)
            appearance = AppearancePreferences(app.theme_mode, self.quota_style_var.get())
            if (appearance.theme, appearance.quota_style) != (self.original_mode, app.quota_style):
                app.storage.save_appearance(appearance)
            self.original_mode = app.theme_mode
            app._set_quota_style(appearance.quota_style)
        except FieldValidationError as exc:
            self._show_validation_error(exc.message, _FIELD_TO_ENTRY[exc.field])
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("偏好已保存", "ok")

    def _save_agents(self) -> None:
        app = self.app
        self._clear_errors(("agent_custom",))
        try:
            custom_specs = parse_custom_patterns(self.entries["agent_custom"].get())
            enabled_agents = tuple(
                entry.agent_id for entry in AGENT_CATALOG
                if self.agent_catalog_vars[entry.agent_id].get()
            )
            current = getattr(app, "agent_preferences", None) or app.storage.load_agent_preferences()
            prefs = AgentPreferences(
                enabled=self.agent_enabled_var.get(),
                show_on_card=self.agent_card_var.get(),
                show_floating_island=self.agent_island_var.get(),
                island_show_idle=self.agent_island_idle_var.get(),
                island_x=current.island_x,
                island_y=current.island_y,
                notify_on_complete=self.agent_notify_complete_var.get(),
                notify_on_approval=self.agent_notify_approval_var.get(),
                notify_cooldown_seconds=current.notify_cooldown_seconds,
                enabled_agents=enabled_agents,
                custom_agents=custom_specs,
            )
            app.storage.save_agent_preferences(prefs)
            app.agent_preferences = prefs
            app.agent_monitor.update_preferences(prefs)
            app._render_agents(app._agent_snapshot)
        except ValueError as exc:
            self._show_validation_error(str(exc), "agent_custom")
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("Agent 监控配置已保存", "ok")

    def _install_claude_hook(self) -> None:
        app = self.app
        settings_path, _ = app.resolve_claude_paths()
        command = default_hook_command("claude_code")
        if not app.confirm_claude_write(plan_claude_hook_install(settings_path, command)):
            return
        try:
            backup = apply_claude_hook_install(settings_path, command)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Claude Code Hook 已写入" + (f"（备份：{backup.name}）" if backup else "")
        self.show_form_message(msg, "ok")

    def _remove_claude_hook(self) -> None:
        settings_path, _ = self.app.resolve_claude_paths()
        try:
            backup = remove_claude_hook_install(settings_path)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        self.show_form_message(
            f"已移除 Claude Code Hook（备份：{backup.name}）" if backup else "未发现本工具写入的 Hook",
            "ok" if backup else "neutral",
        )

    def _copy_agent_hook(self) -> None:
        if self.window is None:
            return
        state_dir = getattr(getattr(self.app, "agent_monitor", None), "state_dir", None)
        text = codex_hook_snippet() + "\n\n" + generic_hook_guide(state_dir)
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.show_form_message("已复制 Codex / 通用 Hook 命令到剪贴板", "ok")

    def _refresh_agent_hook_status(self) -> None:
        settings_path, _ = self.app.resolve_claude_paths()
        installed = inspect_claude_hooks(settings_path)
        self.agent_hook_status.configure(
            text=("Claude Code Hook：已接入" if installed else "Claude Code Hook：未接入（使用进程活跃度兜底）"),
            style="Card.TLabel" if installed else "CardMuted.TLabel",
        )
        self.agent_install_hook_btn.configure(text="重新写入 Hook…" if installed else "配置 Claude Code Hook…")
        self.agent_remove_hook_btn.configure(state="normal" if installed else "disabled")

    # ------------------------------------------------------------ Claude panel
    def claude_form_values(self):
        """Snapshot the Claude section, or None when no panel is built."""
        if self.claude_panel is None:
            return None
        return self.claude_panel.form_values()

    def show_form_message(self, text: str, tone: str = "error") -> None:
        self.messages[self.page] = (text, tone)
        self._render_message()

    def _render_message(self) -> None:
        text, tone = self.messages.get(self.page, ("", "neutral"))
        style = {"error": "Error.TLabel", "ok": "Success.TLabel",
                 "warning": "Warning.TLabel", "neutral": "Muted.TLabel"}
        self._general_error.configure(text=text, style=style[tone])
        if text:
            self._general_error.pack(before=self.body, fill="x", padx=self.app.px(OUTER_PADDING))
        else:
            self._general_error.pack_forget()
        self._fit()

    def _claude_feedback(self, text, tone="error") -> None:
        if self.window is None or not self.window.winfo_exists():
            return
        panel = self.claude_panel
        if panel is None:
            return
        label = panel.feedback
        styles = {"error": "CardError.TLabel", "ok": "CardSuccess.TLabel",
                  "warning": "CardWarning.TLabel", "neutral": "CardMuted.TLabel"}
        label.configure(text=text, style=styles[tone])
        if text:
            label.grid()
            self.window.update_idletasks()
            offset = label.winfo_rooty() - self.body.content.winfo_rooty()
            self.body.canvas.yview_moveto(max(0, offset / max(1, self.body.content.winfo_height())))
        else:
            label.grid_remove()

    def apply_claude(self) -> None:
        """Validate, confirm, then write provider + model into Claude Code."""
        app = self.app
        panel = self.claude_panel
        if app._applying_claude or panel is None:
            return
        app._applying_claude = True
        try:
            self._claude_feedback("")
            self._clear_errors((*panel.entries, "claude_region"))
            provider = self.claude_provider
            popup, custom, base_url, key_text, prefs = panel.form_values()
            existing_key = app.stored_inference_key(provider)
            settings_path, onboarding_path = app.resolve_claude_paths()
            try:
                request = validate_claude_configuration(
                    provider, self.entries["claude_region"].get(),
                    popup, custom, base_url, key_text, existing_key,
                    prefs.auto_mode_model, prefs.auto_mode_custom_model,
                    prefs.subagent_model, prefs.subagent_custom_model,
                )
            except FieldValidationError as exc:
                self._show_validation_error(
                    exc.message, "claude_region" if exc.field == "region" else _FIELD_TO_ENTRY[exc.field]
                )
                return
            except QueryError as exc:
                # ConfigurationError (vault failures) is a subclass.
                self._claude_feedback(exc.message, "error")
                return
            try:
                document, had_comments, digest = claude_code.read_document_version(settings_path)
            except ClaudeConfigError as exc:
                self._claude_feedback(
                    f"{exc.message}；原始文件未被修改，请先修复后重试。", "error"
                )
                return
            pending = app._pending_claude_writes.get(provider)
            if (
                pending
                and pending[0] == request
                and pending[1].settings_path == settings_path
                and pending[1].written_digest == digest
            ):
                result = pending[1]
            else:
                patch = claude_code.compute_env_patch(request, document)
                changes = claude_code.describe_changes(
                    request, patch, document, settings_path, had_comments
                )
                confirmed = app.confirm_claude_write(changes)
                if self.window is None or not self.window.winfo_exists():
                    return
                if not confirmed:
                    self._claude_feedback("已取消，未改动 Claude 配置。", "neutral")
                    return
                try:
                    result = claude_code.apply_request(
                        request, settings_path, expected_version=digest
                    )
                except QueryError as exc:
                    self._claude_feedback(f"配置文件写入失败。{exc.message}", "error")
                    return
                app._pending_claude_writes[provider] = (request, result)

            notes = ["已新建配置" if result.created else "已更新配置"]
            if result.backup_path is not None:
                notes.append(f"原文件已备份为 {result.backup_path.name}")
            failures = []
            try:
                if app.storage.load_inference_key(provider) != request.api_key:
                    app.storage.save_inference_key(request.api_key, provider)
                app.inference_key = request.api_key
                app._claude_key_drafts.pop(provider, None)
                panel.entries["api_key"].delete(0, "end")
            except QueryError as exc:
                failures.append(f"{app.storage.credential_store_name}保存失败：{exc.message}")
            try:
                applied = replace(prefs, base_url=request.base_url)
                if app.storage.load_claude_prefs(provider) != applied:
                    app.storage.save_claude_prefs(applied, provider)
            except QueryError as exc:
                failures.append(f"本地偏好保存失败：{exc.message}")
            if not claude_code.mark_onboarding_completed(onboarding_path):
                failures.append("未能合并 .claude.json 的引导标记（已跳过）")
            if failures:
                self._claude_feedback(
                    "；".join(notes + failures + ["再次点击写入可重试未完成的步骤。"]),
                    "warning",
                )
            else:
                app._pending_claude_writes.pop(provider, None)
                app._claude_drafts.pop(provider, None)
                notes.append("请重开 Claude Code 会话以确认生效")
                self._claude_feedback("；".join(notes), "ok")
        finally:
            app._applying_claude = False

    def close(self, *, commit: bool = False) -> None:
        original = self.original_mode
        self.original_mode = None
        app = self.app
        app.settings_window = None
        app.settings_body = None
        app._settings_dialog = None
        window = self.window
        if window is not None and window.winfo_exists():
            if self._rebuild_after is not None:
                window.after_cancel(self._rebuild_after)
            window._geometry.flush()
            window.destroy()
        self.window = None
        self.body = None
        self._rebuild_after = None
        self._rebuild_pending = None
        if not commit and original is not None:
            app._set_theme(original)
        if app.popup is not None and app.popup.winfo_viewable():
            app.popup.focus_set()


class ClaudePanel:
    """The Claude Code hookup card inside the settings dialog.

    Holds only view state (comboboxes, entries, status label); per-provider
    drafts, the catalogue queue and the background thread all stay on the
    owning :class:`MonitorUI`. The three model pairs share one rule: a typed
    custom ID always outranks the combobox selection, and the leading
    "unset/default" rows mean "do not touch that env key".
    """

    def __init__(self, dialog: SettingsDialog, frame: ttk.Frame, seed: dict[str, str]):
        self.dialog = dialog
        self.app = dialog.app
        self.frame = frame
        # Mirrored into dialog.entries so the shared field-tagged validation
        # can focus a Claude entry exactly like a credential entry.
        self.entries: dict[str, ttk.Entry] = {}
        self.options = self.app.effective_claude_options(dialog.claude_provider)
        spec = get_provider(dialog.claude_provider)
        scale = dpi_scale(dialog.window)
        known = [option.id for option in self.options]
        labels = [option.label for option in self.options]

        ttk.Label(
            frame,
            text="选择模型后点击下方按钮，把服务商接入信息写入 Claude Code 本地配置。",
            style="CardMuted.TLabel",
            wraplength=round(340 * scale),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        refresh = ttk.Button(
            frame, text="刷新模型列表", style="Secondary.TButton",
            command=lambda: self.app.refresh_models(dialog.claude_provider),
        )
        refresh.grid(row=2, column=0, sticky="w")
        status_text, status_tone = self.app.catalog_status_for(dialog.claude_provider)
        self.status_label = ttk.Label(
            frame, text=status_text, style=_STATUS_STYLE.get(status_tone, "CardMuted.TLabel"),
            wraplength=round(250 * scale),
        )
        self.status_label.grid(row=2, column=1, sticky="w", padx=(10, 0))
        frame.columnconfigure(1, weight=1)

        # --- Main model -----------------------------------------------------
        ttk.Label(frame, text="模型", style="Card.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(6, 5))
        model_values = labels + [CUSTOM_MARKER]
        self.model_combo = ttk.Combobox(
            frame, state="readonly", values=model_values,
        )
        model_index = (
            known.index(seed["claude_model"])
            if seed["claude_model"] in known else len(known)
        )
        self.model_combo.current(model_index)
        self.model_combo.grid(row=4, column=0, columnspan=2, sticky="ew")
        self._entry(
            5, "claude_model",
            "自定义模型 ID（在此填写时优先于上方选择）",
            seed["claude_custom"],
        )

        # --- Auto mode classifier (optional) --------------------------------
        ttk.Label(
            frame, text="Auto mode 分类模型（可选）", style="Card.TLabel",
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(6, 5))
        auto_values = [AUTO_UNSET] + labels + [CUSTOM_MARKER]
        self.auto_combo = ttk.Combobox(
            frame, state="readonly", values=auto_values,
        )
        if seed["claude_auto_custom"]:
            auto_index = len(auto_values) - 1
        elif seed["claude_auto_model"] in known:
            auto_index = 1 + known.index(seed["claude_auto_model"])
        else:
            auto_index = 0
        self.auto_combo.current(auto_index)
        self.auto_combo.grid(row=9, column=0, columnspan=2, sticky="ew")
        ttk.Label(
            frame,
            text=("Auto mode 用该模型判断每条命令是否安全。建议选轻量模型："
                  "分类模型偏重时判断可能超时，工具调用会被拦下重试。"),
            style="CardMuted.TLabel", wraplength=round(340 * scale),
        ).grid(row=10, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._entry(
            11, "claude_auto_model",
            "Auto mode 自定义模型 ID（优先于上方选择；留空且选「不设置」时不写入）",
            seed["claude_auto_custom"],
        )

        # --- Explicit subagent model (optional) -----------------------------
        ttk.Label(
            frame, text="Subagent 模型（可选）", style="Card.TLabel",
        ).grid(row=14, column=0, columnspan=2, sticky="w", pady=(6, 5))
        subagent_values = [SUBAGENT_DEFAULT] + labels + [CUSTOM_MARKER]
        self.subagent_combo = ttk.Combobox(
            frame, state="readonly", values=subagent_values,
        )
        if seed["claude_subagent_custom"]:
            subagent_index = len(subagent_values) - 1
        elif seed["claude_subagent_model"] in known:
            subagent_index = 1 + known.index(seed["claude_subagent_model"])
        else:
            subagent_index = 0
        self.subagent_combo.current(subagent_index)
        self.subagent_combo.grid(row=15, column=0, columnspan=2, sticky="ew")
        self._entry(
            16, "claude_subagent_model",
            "Subagent 自定义模型 ID（优先于上方选择；留空且选「默认」时沿用现有规则）",
            seed["claude_subagent_custom"],
        )

        # --- Endpoint + inference key ---------------------------------------
        base_row = 19
        if dialog.claude_provider == "volcengine":
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            ttk.Label(frame, text="方舟套餐地址", style="Card.TLabel").grid(
                row=base_row, column=0, columnspan=2, sticky="w", pady=(6, 5))
            plan = ttk.Combobox(frame, state="readonly", values=("自定义或选择套餐…", "Agent Plan", "Coding Plan"))
            url = seed["claude_base_url"]
            plan.current(urls.index(url) if url in urls else 0)
            plan.grid(row=base_row + 1, column=0, columnspan=2, sticky="ew")

            def select_plan(event):
                field = self.entries["base_url"]
                field.delete(0, "end")
                field.insert(0, urls[plan.current()])

            plan.bind("<<ComboboxSelected>>", select_plan)
            base_row += 2
        self._entry(
            base_row, "base_url",
            "Anthropic Base URL（留空使用服务商默认地址）",
            seed["claude_base_url"],
        )
        key_title = (
            "推理 API Key（已保存，留空保持不变）"
            if self.app.stored_inference_key(dialog.claude_provider)
            else f"推理 API Key（必填{spec.inference_key_hint}）"
        )
        self._entry(base_row + 3, "api_key", key_title, "", secret=True)

        if not spec.claude_base_url_verified:
            ttk.Label(
                frame,
                text="⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。",
                style="CardWarning.TLabel", wraplength=round(340 * scale),
            ).grid(row=base_row + 6, column=0, columnspan=2, sticky="w", pady=(6, 0))
            apply_row = base_row + 7
        else:
            apply_row = base_row + 6
        # No key equivalent: an accidental Enter must never trigger an
        # external config change, so the write button is click-only.
        ttk.Button(
            frame, text="写入 Claude 配置", style="Primary.TButton",
            command=dialog.apply_claude,
        ).grid(row=apply_row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self.feedback = ttk.Label(frame, style="CardMuted.TLabel",
                                  wraplength=round(390 * scale), justify="left")
        self.feedback.grid(row=apply_row + 1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.feedback.grid_remove()

    def _entry(self, row: int, key: str, label: str, value: str,
               *, secret: bool = False) -> ttk.Entry:
        ttk.Label(self.frame, text=label, style="Card.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(6, 5))
        field = ttk.Entry(self.frame, width=28, show="•" if secret else "")
        field.insert(0, value)
        field.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        # The error label stays ungridded until the shared validator tags
        # this field; the row below each entry is reserved for it.
        error = ttk.Label(
            self.frame, text="", style="FieldError.TLabel",
            wraplength=round(315 * dpi_scale(self.dialog.window)),
        )
        self.entries[key] = field
        self.dialog.entries[key] = field
        self.dialog.errors[key] = error
        return field

    def form_values(self):
        """Snapshot the section: (popup id, custom, base url, key, prefs)."""
        known = [option.id for option in self.options]
        index = self.model_combo.current()
        popup = known[index] if 0 <= index < len(known) else ""
        custom = self.entries["claude_model"].get().strip()
        # Leading "unset/default" row shifts the catalogue by one; the last
        # row is the custom marker, whose value lives in the text field.
        auto_index = self.auto_combo.current()
        auto_popup = known[auto_index - 1] if 1 <= auto_index <= len(known) else ""
        auto_custom = self.entries["claude_auto_model"].get().strip()
        subagent_index = self.subagent_combo.current()
        subagent_popup = (
            known[subagent_index - 1] if 1 <= subagent_index <= len(known) else ""
        )
        subagent_custom = self.entries["claude_subagent_model"].get().strip()
        base_url = self.entries["base_url"].get().strip()
        key = self.entries["api_key"].get()
        prefs = ClaudeProviderPrefs(
            model="" if custom else popup,
            custom_model=custom,
            base_url=base_url,
            auto_mode_model="" if auto_custom else auto_popup,
            auto_mode_custom_model=auto_custom,
            subagent_model="" if subagent_custom else subagent_popup,
            subagent_custom_model=subagent_custom,
        )
        return popup, custom, base_url, key, prefs

    def apply_catalog_options(self, options) -> None:
        """Rebuild just the comboboxes in place, preserving the selection.

        A full form rebuild would discard typing in the credential fields and
        bounce focus; a selected model the plan no longer offers is demoted
        into its custom field rather than lost.
        """
        popup, custom, _base, _key, prefs = self.form_values()
        current_auto = prefs.auto_mode_custom_model or prefs.auto_mode_model
        current_subagent = prefs.subagent_custom_model or prefs.subagent_model
        self.options = options
        known = [option.id for option in options]
        labels = [option.label for option in options]

        self.model_combo.configure(values=labels + [CUSTOM_MARKER])
        if custom:
            self.model_combo.current(len(known))
        elif popup in known:
            self.model_combo.current(known.index(popup))
        elif popup:
            self.entries["claude_model"].delete(0, "end")
            self.entries["claude_model"].insert(0, popup)
            self.model_combo.current(len(known))
        else:
            self.model_combo.current(0)

        self.auto_combo.configure(values=[AUTO_UNSET] + labels + [CUSTOM_MARKER])
        if prefs.auto_mode_custom_model:
            self.auto_combo.current(len(known) + 1)
        elif current_auto in known:
            self.auto_combo.current(1 + known.index(current_auto))
        elif current_auto:
            self.entries["claude_auto_model"].delete(0, "end")
            self.entries["claude_auto_model"].insert(0, current_auto)
            self.auto_combo.current(len(known) + 1)
        else:
            self.auto_combo.current(0)

        self.subagent_combo.configure(
            values=[SUBAGENT_DEFAULT] + labels + [CUSTOM_MARKER])
        if prefs.subagent_custom_model:
            self.subagent_combo.current(len(known) + 1)
        elif current_subagent in known:
            self.subagent_combo.current(1 + known.index(current_subagent))
        elif current_subagent:
            self.entries["claude_subagent_model"].delete(0, "end")
            self.entries["claude_subagent_model"].insert(0, current_subagent)
            self.subagent_combo.current(len(known) + 1)
        else:
            self.subagent_combo.current(0)

    def set_status(self, text: str, tone: str) -> None:
        self.status_label.configure(
            text=text, style=_STATUS_STYLE.get(tone, "CardMuted.TLabel"))
