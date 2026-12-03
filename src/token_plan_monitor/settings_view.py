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

from . import claude_code, motion_tk
from .agent_activity import (
    AGENT_CATALOG,
    AgentPreferences,
    format_custom_patterns,
    parse_custom_patterns,
)
from .agent_hook_install import (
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
from .metered_settings_tk import MeteredSettingsPanel
from .agent_hooks import default_hook_command
from .appearance import (
    OUTER_PADDING,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    SECTION_GAP,
    THEME_LABELS,
    AppearancePreferences,
)
from .claude_code import ClaudeConfigError
from .claude_panel import AUTO_UNSET, CUSTOM_MARKER, SUBAGENT_DEFAULT, ClaudePanel
from .models import (
    MonitorViewState,
    Credentials,
    QueryError,
    Settings,
)
from .providers import CLAUDE_PROVIDERS, PROVIDERS, get_provider
from .settings_rules import (
    FieldValidationError,
    account_query_result,
    validate_claude_configuration,
    validate_configuration,
    validate_preferences,
)
from .ui_graphics import (
    HairlineSeam,
    RoundedPanel,
    ScrollableBody,
    SegmentedBar,
    dpi_scale,
    flush_view_layout,
    freeze_widget_redraw,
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

#: The Claude panel's full-width hint labels need ~480 logical pixels and the
#: whole form requests ~560; a smaller window would clip them, so the geometry
#: floor matches the form's natural width instead of an arbitrary 400px.
SETTINGS_MINIMUM_SIZE = (600, 260)


class SettingsDialog:
    """Modal ``Toplevel`` carrying the provider, credentials and preferences form."""

    _PAGE_ATTR_OWNERS = {
        "provider_combo": "account",
        "agent_install_hook_btn": "agents",
        "agent_remove_hook_btn": "agents",
        "agent_hook_status": "agents",
        "agent_enabled_var": "agents",
        "agent_card_var": "agents",
        "agent_island_var": "agents",
        "agent_island_idle_var": "agents",
        "agent_notify_complete_var": "agents",
        "agent_notify_subagent_complete_var": "agents",
        "agent_notify_approval_var": "agents",
        "agent_catalog_vars": "agents",
    }

    def __init__(self, app):
        self.app = app
        self.window: tk.Toplevel | None = None
        self.container: tk.Misc | None = None
        self._embedded: bool = False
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
        self.metered_panel: MeteredSettingsPanel | None = None
        self.claude_provider = ""
        self.page = "account"
        self.pages: dict[str, ttk.Frame] = {}
        self._built_pages: set[str] = set()
        self.account_query: tuple[int, int] | None = None
        self.messages: dict[str, tuple[str, str]] = {}
        self.account_drafts: dict[str, tuple[str, str, str]] = {}
        self.claude_regions: dict[str, str] = {}

    def __getattr__(self, name: str):
        owner = self._PAGE_ATTR_OWNERS.get(name)
        if (
            owner is not None
            and self.window is not None
            and owner in self.pages
            and owner not in self._built_pages
        ):
            self._ensure_page_built(owner)
            if name in self.__dict__:
                return self.__dict__[name]
        raise AttributeError(name)

    def open(
        self,
        page: str = "account",
        *,
        container: tk.Misc | None = None,
        host_window: tk.Toplevel | None = None,
    ) -> tk.Toplevel:
        app = self.app
        self.settings = app.storage.load_settings()
        self.original_mode = app.theme_mode
        embedded = container is not None and host_window is not None
        self._embedded = embedded
        self.container = container if embedded else None
        if embedded:
            window = host_window
            parent: tk.Misc = container
            self.window = window
        else:
            window = tk.Toplevel(app.root)
            window.withdraw()
            window.configure(background=app.colors["surface"])
            window.resizable(True, True)
            window.title("设置")
            app._apply_icon(window)
            install_window_effects(window, app.colors["surface"], glass=False)
            self.window = window
            window._geometry = WindowGeometry(
                window, app.storage, "settings", SETTINGS_MINIMUM_SIZE, cap_height=True)
            window._chrome = WindowChrome(
                window, "设置", app.colors, app.font_family, self.close)
            window.protocol("WM_DELETE_WINDOW", self.close)
            window.bind("<Escape>", lambda event: self.close())
            parent = window

        self.tabs = ttk.Frame(parent, padding=(app.px(OUTER_PADDING), app.px(8)))
        self.tabs.pack(fill="x")
        self.page_var = tk.StringVar(window, page)
        pages = (
            ("account", "账号"),
            ("metered", "按量"),
            ("preferences", "偏好"),
            ("agents", "Agent 监控"),
            ("claude", "Claude Code"),
        )
        self.page_segment = SegmentedBar(
            self.tabs,
            app.colors,
            app.font_family,
            pages,
            selected_key=page,
            on_select=self.show_page,
            variant="compact",
            bg_key="surface",
            variable=self.page_var,
        )
        self.page_segment.pack(anchor="w")
        HairlineSeam(parent, app.colors).pack(fill="x")

        self._general_error = ttk.Label(parent, style="Error.TLabel", wraplength=app.px(486), justify="left")
        self.body = ScrollableBody(parent, app.colors)
        self.body.pack(fill="both", expand=True)
        self.body.content.grid_columnconfigure(0, weight=1)
        self.pages = {key: ttk.Frame(self.body.content) for key, _ in pages}
        HairlineSeam(parent, app.colors).pack(fill="x")
        self._footer = ttk.Frame(parent, padding=(app.px(OUTER_PADDING), app.px(8), app.px(OUTER_PADDING), app.px(10)))
        self._footer.pack(fill="x")
        self.save_button = ttk.Button(self._footer, style="Primary.TButton", command=self._save)
        self.cancel_button = ttk.Button(self._footer, style="Secondary.TButton", command=self.close)
        self.cancel_button.pack(side="right", padx=(0, app.px(8)))

        self.theme_var = tk.StringVar(window, app.theme_mode)
        self.quota_style_var = tk.StringVar(window, app.quota_style)
        self.provider_var = tk.StringVar(window)
        self.claude_provider_var = tk.StringVar(window)
        self._built_pages = set()
        self.show_page(page)
        if not embedded:
            self._fit()
            window.deiconify()
            window.lift()
        if page == "account":
            window.after_idle(self.focus_account)
        return window

    def _ensure_page_built(self, page: str) -> None:
        if page in self._built_pages or page not in self.pages:
            return
        if page == "account":
            self._build_account(self.settings.provider)
        elif page == "metered":
            self.metered_panel = MeteredSettingsPanel(self, self.pages["metered"])
        elif page == "preferences":
            self._build_preferences()
        elif page == "agents":
            self._build_agents()
        elif page == "claude":
            claude_provider = self.settings.provider
            if not get_provider(claude_provider).supports_claude_hookup:
                claude_provider = CLAUDE_PROVIDERS[0].id
            self._build_claude(claude_provider)
        self._built_pages.add(page)

    def show_page(self, page: str) -> None:
        self.page = page
        self.page_var.set(page)
        with freeze_widget_redraw(self.body):
            self._ensure_page_built(page)
            target = self.pages[page]
            if target.winfo_manager() != "grid":
                target.grid(row=0, column=0, sticky="nsew")
            target.tkraise()
            for key, frame in self.pages.items():
                if key != page and frame.winfo_manager():
                    frame.grid_remove()
            want_save = page != "claude"
            has_save = bool(self.save_button.winfo_manager())
            if want_save and not has_save:
                self.save_button.pack(side="right", before=self.cancel_button)
            elif not want_save and has_save:
                self.save_button.pack_forget()
            self.cancel_button.configure(text="关闭" if page == "claude" else "取消")
            self._update_save_button()
            self._render_message()
            self.body.canvas.yview_moveto(0)
            if not self._embedded or (self.container is not None and bool(self.container.winfo_manager())):
                flush_view_layout(target)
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

    def _provider_selector(self, frame, var, page, *, providers=PROVIDERS):
        combo = ttk.Combobox(frame, textvariable=var, state="readonly",
                             values=[option.label for option in providers])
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
        if spec.auth_mode == "local_ls":
            for k in ("access_key", "secret_key", "region"):
                self.entries.pop(k, None)
                self.errors.pop(k, None)
            local_card = self._panel("account", "本地探测（实验性）")
            ttk.Label(
                local_card,
                text=spec.credential_note,
                style="CardMuted.TLabel",
                wraplength=app.px(430),
                justify="left",
            ).grid(row=1, column=0, sticky="w")
            guidance = ttk.Label(
                local_card,
                text=spec.help_text,
                style="CardMuted.TLabel",
                wraplength=app.px(430),
                justify="left",
            )

            def toggle_local_help():
                if guidance.winfo_manager():
                    guidance.grid_remove()
                    help_button.configure(text="查看工作原理与边界")
                else:
                    guidance.grid(row=3, column=0, sticky="w", pady=(4, 0))
                    help_button.configure(text="收起说明")

            help_button = ttk.Button(
                local_card,
                text="查看工作原理与边界",
                style="Secondary.TButton",
                command=toggle_local_help,
            )
            help_button.grid(row=2, column=0, sticky="w", pady=(6, 0))
            return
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
        ttk.Label(appearance, text="主题模式", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", pady=(0, app.px(4)))
        SegmentedBar(
            appearance,
            app.colors,
            app.font_family,
            tuple(THEME_LABELS.items()),
            selected_key=self.theme_var.get(),
            on_select=app._set_theme,
            variant="compact",
            bg_key="card",
            variable=self.theme_var,
        ).grid(row=2, column=0, sticky="w")
        HairlineSeam(appearance, app.colors).grid(row=3, column=0, sticky="ew", pady=(app.px(10), app.px(8)))
        ttk.Label(appearance, text=QUOTA_STYLE_LABEL, style="Card.TLabel").grid(
            row=4, column=0, sticky="w", pady=(0, app.px(4)))
        SegmentedBar(
            appearance,
            app.colors,
            app.font_family,
            tuple(QUOTA_STYLE_LABELS.items()),
            selected_key=self.quota_style_var.get(),
            variant="compact",
            bg_key="card",
            variable=self.quota_style_var,
        ).grid(row=5, column=0, sticky="w")
        self._entry(self._panel("preferences", "自动刷新"), "refresh", "刷新间隔（分钟，5–1440）",
                    str(current.refresh_minutes), 1)
        alerts = self._panel("preferences", "低额度告警")
        self.alert_enabled = tk.BooleanVar(self.window, current.alert.enabled)
        self.alert_reset = tk.BooleanVar(self.window, current.alert.notify_on_reset)
        ttk.Checkbutton(alerts, text="启用系统通知（托盘提示）", variable=self.alert_enabled,
                        style="Card.TCheckbutton").grid(row=1, column=0, sticky="w")
        HairlineSeam(alerts, app.colors).grid(row=2, column=0, sticky="ew", pady=(app.px(6), app.px(6)))
        self._entry(alerts, "alert_threshold", "低额度阈值（%，1–99）", str(current.alert.threshold_percent), 3)
        HairlineSeam(alerts, app.colors).grid(row=6, column=0, sticky="ew", pady=(app.px(8), app.px(6)))
        ttk.Checkbutton(alerts, text="窗口重置时提醒", variable=self.alert_reset,
                        style="Card.TCheckbutton").grid(row=7, column=0, sticky="w")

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
        self.agent_notify_subagent_complete_var = tk.BooleanVar(
            self.window, prefs.notify_on_subagent_complete
        )
        self.agent_notify_approval_var = tk.BooleanVar(self.window, prefs.notify_on_approval)
        ttk.Checkbutton(notif, text="Agent 完成任务或结束长运行后发送通知",
                        variable=self.agent_notify_complete_var, style="Card.TCheckbutton").grid(
                            row=1, column=0, sticky="w", pady=(2, 2))
        ttk.Checkbutton(notif, text="子代理完成任务时也发送通知",
                        variable=self.agent_notify_subagent_complete_var, style="Card.TCheckbutton").grid(
                            row=2, column=0, sticky="w", pady=(2, 2))
        ttk.Checkbutton(notif, text="Agent 等待权限确认/审批时提醒",
                        variable=self.agent_notify_approval_var, style="Card.TCheckbutton").grid(
                            row=3, column=0, sticky="w", pady=(2, 2))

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
        self.agent_hook_status = ttk.Label(
            hooks,
            text="",
            style="CardMuted.TLabel",
            wraplength=app.px(440), justify="left",
        )
        self.agent_hook_status.grid(row=1, column=0, sticky="w", pady=(2, 6))
        btn_row = ttk.Frame(hooks, style="Card.TFrame")
        btn_row.grid(row=2, column=0, sticky="ew")
        self.agent_install_hook_btn = ttk.Button(
            btn_row,
            text="",
            command=self._install_claude_hook,
        )
        self.agent_install_hook_btn.pack(side="left")
        self.agent_remove_hook_btn = ttk.Button(
            btn_row, text="移除 Hook", command=self._remove_claude_hook,
        )
        self.agent_remove_hook_btn.pack(side="left", padx=(app.px(6), 0))
        ttk.Button(btn_row, text="复制 Codex / 通用命令",
                   command=self._copy_agent_hook).pack(side="left", padx=(app.px(6), 0))

        self.agy_hook_status = ttk.Label(
            hooks,
            text="",
            style="CardMuted.TLabel",
            wraplength=app.px(440), justify="left",
        )
        self.agy_hook_status.grid(row=3, column=0, sticky="w", pady=(app.px(10), 6))
        agy_row = ttk.Frame(hooks, style="Card.TFrame")
        agy_row.grid(row=4, column=0, sticky="ew")
        self.agy_install_hook_btn = ttk.Button(
            agy_row, text="", command=self._install_antigravity_hook,
        )
        self.agy_install_hook_btn.pack(side="left")
        self.agy_remove_hook_btn = ttk.Button(
            agy_row, text="移除 Antigravity Hook", command=self._remove_antigravity_hook,
        )
        self.agy_remove_hook_btn.pack(side="left", padx=(app.px(6), 0))
        self._refresh_agent_hook_status()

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
        self._provider_selector(panel, self.claude_provider_var, "claude", providers=CLAUDE_PROVIDERS)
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
            if get_provider(self.provider).auth_mode != "local_ls" and all(
                k in self.entries for k in ("access_key", "secret_key", "region")
            ):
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
        if getattr(self, "_embedded", False) and hasattr(self.app, "_show_main_view"):
            self.app._show_main_view("settings", show_window=True)
            return
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()

    def _fit(self) -> None:
        if getattr(self, "_embedded", False):
            return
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
            motion_tk.shake_widget(widget)
        self._fit()
        if field is not None:
            self.window.update_idletasks()
            target = self.entries[field].winfo_rooty() - self.body.content.winfo_rooty()
            self.body.canvas.yview_moveto(
                max(0, (target - 80) / max(1, self.body.content.winfo_height()))
            )

    def focus_account(self) -> None:
        if (
            self.account_query is not None
            or self.page != "account"
            or self.window is None
            or not self.window.winfo_exists()
        ):
            return
        entry = self.entries.get("secret_key" if self.existing else "access_key")
        if entry is None or not entry.winfo_exists():
            return
        try:
            entry.focus_set()
        except tk.TclError:
            pass

    def _update_save_button(self) -> None:
        busy = self.page == "account" and self.account_query is not None
        if busy:
            title = "正在查询…"
        elif self.page == "account":
            title = "保存并查询"
        elif self.page == "metered":
            title = "保存按量配置"
        else:
            title = "保存偏好"
        self.save_button.configure(text=title, state="disabled" if busy else "normal")

    def _save(self) -> None:
        if self.page == "preferences":
            self._save_preferences()
        elif self.page == "metered" and self.metered_panel is not None:
            self.metered_panel.save()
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
        spec = get_provider(self.provider)
        keys = ("access_key", "secret_key", "region") if spec.auth_mode != "local_ls" else ()
        if keys:
            self._clear_errors(keys)
        current = app.storage.load_settings()
        alerts = current.alert
        try:
            raw_vals = tuple(self.entries[key].get() for key in ("access_key", "secret_key", "region")) if keys else ("", "", spec.default_region)
            settings, credentials = validate_configuration(
                self.provider, *raw_vals,
                str(current.refresh_minutes), self.existing,
                alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset,
            )
            if credentials is not None and credentials != self.existing:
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
            entry = self.entries.get(key)
            if entry is not None and entry.winfo_exists():
                entry.configure(state="normal" if editable else "disabled")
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
            if "secret_key" in self.entries and self.entries["secret_key"].winfo_exists():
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
            if state.error_category in ("authentication", "configuration") and "access_key" in self.entries:
                self.entries["access_key"].focus_set()
            elif state.error_category == "no_active_plan" and "region" in self.entries:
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
                notify_on_subagent_complete=self.agent_notify_subagent_complete_var.get(),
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
        has_sub = claude_hooks_support_subagents(settings_path) if installed else False
        if installed and not has_sub:
            status_text = "Claude Code Hook：已接入（旧版，建议升级以追踪子代理）"
            status_style = "CardWarning.TLabel"
            btn_text = "升级 Hook…"
        elif installed:
            status_text = "Claude Code Hook：已接入（含子代理追踪）"
            status_style = "Card.TLabel"
            btn_text = "重新写入 Hook…"
        else:
            status_text = "Claude Code Hook：未接入（使用进程活跃度兜底）"
            status_style = "CardMuted.TLabel"
            btn_text = "配置 Claude Code Hook…"
        self.agent_hook_status.configure(text=status_text, style=status_style)
        self.agent_install_hook_btn.configure(text=btn_text)
        self.agent_remove_hook_btn.configure(state="normal" if installed else "disabled")

        agy_path = antigravity_hooks_path()
        agy_installed = inspect_antigravity_hooks(agy_path)
        if agy_installed:
            self.agy_hook_status.configure(
                text="Antigravity Hook：已接入（~/.gemini/config/hooks.json）",
                style="Card.TLabel",
            )
            self.agy_install_hook_btn.configure(text="重新写入 Antigravity Hook…")
        else:
            self.agy_hook_status.configure(
                text="Antigravity Hook：未接入（当前使用本地日志与进程轮询）",
                style="CardMuted.TLabel",
            )
            self.agy_install_hook_btn.configure(text="配置 Antigravity Hook…")
        self.agy_remove_hook_btn.configure(state="normal" if agy_installed else "disabled")

    def _install_antigravity_hook(self) -> None:
        hooks_path = antigravity_hooks_path()
        command = default_hook_command("antigravity")
        if not self.app.confirm_claude_write(plan_antigravity_hook_install(hooks_path, command)):
            return
        try:
            backup = apply_antigravity_hook_install(hooks_path, command)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        msg = "Antigravity Hook 已写入" + (f"（备份：{backup.name}）" if backup else "")
        self.show_form_message(msg, "ok")

    def _remove_antigravity_hook(self) -> None:
        hooks_path = antigravity_hooks_path()
        try:
            backup = remove_antigravity_hook_install(hooks_path)
        except Exception as exc:
            self.show_form_message(getattr(exc, "message", str(exc)))
            return
        self._refresh_agent_hook_status()
        self.show_form_message(
            f"已移除 Antigravity Hook（备份：{backup.name}）" if backup else "未发现本工具写入的 Antigravity Hook",
            "ok" if backup else "neutral",
        )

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

    def close(self, *, commit: bool = False, return_to_overview: bool = True) -> None:
        original = self.original_mode
        self.original_mode = None
        app = self.app
        embedded = getattr(self, "_embedded", False)
        container = getattr(self, "container", None)
        app.settings_window = None
        app.settings_body = None
        app._settings_dialog = None
        window = self.window
        if window is not None and window.winfo_exists():
            if self._rebuild_after is not None:
                window.after_cancel(self._rebuild_after)
            if not embedded:
                window._geometry.flush()
                window.destroy()
        if embedded and container is not None and container.winfo_exists():
            for child in list(container.winfo_children()):
                child.destroy()
        self.window = None
        self.container = None
        self._embedded = False
        self.body = None
        self.pages = {}
        self._built_pages.clear()
        self.metered_panel = None
        self.claude_panel = None
        self._rebuild_after = None
        self._rebuild_pending = None
        if not commit and original is not None:
            app._set_theme(original)
        if embedded:
            if return_to_overview and getattr(app, "_active_view", None) == "settings":
                app._show_main_view("overview")
            return
        if app.popup is not None and app.popup.winfo_viewable():
            app.popup.focus_set()
