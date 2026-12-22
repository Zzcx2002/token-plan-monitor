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
from tkinter import ttk
from typing import Any

from ..core.appearance import (
    OUTER_PADDING,
    SECTION_GAP,
)
from ..core.models import (
    Credentials,
    MonitorViewState,
    Settings,
)
from ..core.plan_profiles import MultiPlanViewState
from ..providers import CLAUDE_PROVIDERS, PROVIDERS, get_provider
from . import motion as motion_tk
from .claude_panel import CUSTOM_MARKER as CUSTOM_MARKER
from .claude_panel import ClaudePanel
from .metered_settings import MeteredSettingsPanel
from .settings_account_page import (
    build_account_page,
    save_account_page,
    set_account_editable,
)
from .settings_account_page import (
    update_account_query as _update_account_query,
)
from .settings_agents_page import (
    build_agents_page,
    copy_agent_hook,
    install_antigravity_hook,
    install_claude_hook,
    refresh_agent_hook_status,
    remove_antigravity_hook,
    remove_claude_hook,
)
from .settings_form_helpers import (
    close_settings_dialog,
    fit_settings_window,
    flush_settings_rebuild,
    render_settings_message,
    show_settings_validation_error,
)
from .settings_prefs_page import build_preferences_page
from .tk_containers import ScrollableBody, SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import FeedbackBanner, HairlineSeam, RoundedPanel
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale
from .win32_effects import (
    flush_view_layout,
    freeze_widget_redraw,
    install_window_effects,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

#: The Claude panel's full-width hint labels need ~480 logical pixels and the
#: whole form requests ~560; a smaller window would clip them, so the geometry
#: floor matches the form's natural width instead of an arbitrary 400px.
SETTINGS_MINIMUM_SIZE = (600, 260)


class SettingsDialog:
    """Modal ``Toplevel`` carrying the provider, credentials and preferences form."""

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
        self.card_plan_mode_var: tk.StringVar | None = None
        self.card_metered_mode_var: tk.StringVar | None = None
        self.provider_var: tk.StringVar | None = None
        self.alert_enabled: tk.BooleanVar | None = None
        self.alert_reset: tk.BooleanVar | None = None
        self.original_mode: str | None = None
        self._appearance_committed: bool = False
        self.provider: str = ""
        self.hookup_target: str = "claude"
        self.codex_provider: str = ""
        self.codex_provider_var: tk.StringVar | None = None
        self.codex_regions: dict[str, str] = {}
        self.codex_panel: Any = None
        self.hookup_provider: dict[str, str] = {}
        self.hookup_provider_var: tk.StringVar | None = None
        self.hookup_regions: dict[tuple[str, str], str] = {}
        self.hookup_panel: Any = None
        self.hookup_target_select: Any = None
        self.hookup_target_pill: Any = None
        self.settings: Settings | None = None
        self.existing: Credentials | None = None
        self._general_error_frame: FeedbackBanner | None = None
        self._general_error: tk.Label | None = None
        self._tabs_seam: HairlineSeam | None = None
        self._footer: ttk.Frame | None = None
        self._rebuild_pending = None
        self._rebuild_after: str | None = None
        self._account_select_after: str | None = None
        self._plan_test_seq: int = 0
        self._plan_test_inflight: bool = False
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
        self._provider_combo = None
        self._metered_secret_cache: dict[tuple[str, str], str | None] = {}
        self._account_cred_cache: dict[tuple[str, Any], Any] = {}
        self._inference_key_cache: dict[str, str | None] = {}
        self._field_sections: dict[str, Any] = {}
        self._section_expanded_state: dict[str, bool] = {}
        self._selected_hookup_source_id: str = "manual"
        self._active_hookup_account_id: str | None = None
        self._active_hookup_plan_type: str = ""

    def ensure_page(self, page: str) -> None:
        self._ensure_page_built(page)

    @property
    def provider_combo(self):
        self._ensure_page_built("account")
        return self._provider_combo

    @provider_combo.setter
    def provider_combo(self, value) -> None:
        self._provider_combo = value

    @property
    def agent_install_hook_btn(self):
        self._ensure_page_built("agents")
        return self._agent_install_hook_btn

    @property
    def agent_remove_hook_btn(self):
        self._ensure_page_built("agents")
        return self._agent_remove_hook_btn

    @property
    def agent_hook_status(self):
        self._ensure_page_built("agents")
        return self._agent_hook_status

    @property
    def agent_enabled_var(self):
        self._ensure_page_built("agents")
        return self._agent_enabled_var

    @property
    def agent_card_var(self):
        self._ensure_page_built("agents")
        return self._agent_card_var

    @property
    def agent_island_var(self):
        self._ensure_page_built("agents")
        return self._agent_island_var

    @property
    def agent_island_idle_var(self):
        self._ensure_page_built("agents")
        return self._agent_island_idle_var

    @property
    def agent_notify_complete_var(self):
        self._ensure_page_built("agents")
        return self._agent_notify_complete_var

    @property
    def agent_notify_subagent_complete_var(self):
        self._ensure_page_built("agents")
        return self._agent_notify_subagent_complete_var

    @property
    def agent_notify_approval_var(self):
        self._ensure_page_built("agents")
        return self._agent_notify_approval_var

    @property
    def agent_catalog_vars(self):
        self._ensure_page_built("agents")
        return self._agent_catalog_vars

    @property
    def agent_orca_var(self):
        self._ensure_page_built("agents")
        return self._agent_orca_var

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
        self._appearance_committed = False
        self._field_sections = {}
        self._section_expanded_state = {}
        self._selected_hookup_source_id = "manual"
        self._active_hookup_account_id = None
        self._active_hookup_plan_type = ""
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
            app.theme_ctrl._apply_icon(window)
            install_window_effects(window, app.colors["surface"], glass=False)
            self.window = window
            window._geometry = WindowGeometry(
                window, app.storage, "settings", SETTINGS_MINIMUM_SIZE, cap_height=True)
            wake_cb = getattr(getattr(app, "events_ctrl", None), "mark_wake_requested", None)
            window._chrome = WindowChrome(
                window, "设置", app.colors, app.font_family, self.close,
                on_app_wake=wake_cb)
            window.protocol("WM_DELETE_WINDOW", self.close)
            window.bind("<Escape>", lambda event: self.close())
            window.bind("<Return>", self._on_return_shortcut)
            window.bind("<Control-r>", lambda event: app.popup_ctrl._quota_action())
            parent = window

        self.tabs = ttk.Frame(parent, padding=(app.px(OUTER_PADDING), app.px(8)))
        self.tabs.pack(fill="x")
        self.page_var = tk.StringVar(window, page)
        pages = (
            ("account", "套餐"),
            ("metered", "按量"),
            ("preferences", "偏好"),
            ("agents", "Agent 监控"),
            ("claude", "Agent 接入"),
        )
        self.page_segment = SegmentedBar(
            self.tabs,
            app.colors,
            app.font_family,
            pages,
            selected_key=page,
            on_select=self.show_page,
            variant="nav",
            bg_key="surface",
            variable=self.page_var,
            proportional=True,
        )
        self.page_segment.pack(fill="x")
        self._tabs_seam = HairlineSeam(parent, app.colors)
        self._tabs_seam.pack(fill="x")

        self._general_error_frame = FeedbackBanner(
            parent,
            app.colors,
            app.font_family,
            app.px(420),
            app.px(10),
            app.px(6),
        )
        self._general_error = self._general_error_frame.label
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
        self.card_plan_mode_var = tk.StringVar(window, getattr(app, "card_plan_mode", "single"))
        self.card_metered_mode_var = tk.StringVar(window, getattr(app, "card_metered_mode", "stacked"))
        self.provider_var = tk.StringVar(window)
        self.claude_provider_var = tk.StringVar(window)
        self.codex_provider_var = tk.StringVar(window)
        self.hookup_provider_var = tk.StringVar(window)
        self._built_pages = set()
        self.show_page(page)
        if not embedded:
            self._fit()
            hid_alpha = False
            if not motion_tk.prefers_reduced_motion():
                try:
                    window.attributes("-alpha", 0.0)
                    hid_alpha = True
                except tk.TclError:
                    pass
            try:
                window.deiconify()
                window.lift()
                motion_tk.fade_in_window(window, duration_ms=motion_tk.DUR_FAST)
                hid_alpha = False
            except Exception:
                if hid_alpha and window.winfo_exists():
                    try:
                        window.attributes("-alpha", 1.0)
                    except tk.TclError:
                        pass
                raise
        if page == "account":
            window.after_idle(self.focus_account)
        return window

    def _ensure_page_built(self, page: str) -> None:
        if page in self._built_pages or page not in self.pages:
            return
        if page == "account":
            self._build_account(None)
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
            if want_save:
                self.cancel_button.pack_configure(padx=(0, self.app.px(8)))
                if not has_save:
                    self.save_button.pack(side="right", before=self.cancel_button)
            else:
                if has_save:
                    self.save_button.pack_forget()
                self.cancel_button.pack_configure(padx=0)
            self.cancel_button.configure(text="关闭" if page == "claude" else "取消")
            self._update_save_button()
            self._render_message()
            self.body.canvas.yview_moveto(0)
            if not self._embedded or (self.container is not None and bool(self.container.winfo_manager())):
                flush_view_layout(target)
        if page == "claude":
            if self.hookup_target == "claude":
                self.app.claude_ctrl.maybe_auto_fetch(self.claude_provider)
            elif self.hookup_target == "codex":
                self.app.codex_ctrl.maybe_auto_fetch_codex(self.codex_provider)
            elif hasattr(self.app, "hookup_ctrl"):
                self.app.hookup_ctrl.maybe_auto_fetch(
                    self.hookup_target, self.hookup_provider.get(self.hookup_target, "")
                )

    def _panel(self, page: str, title: str, *, subtitle: str | None = None) -> tk.Frame:
        app = self.app
        outer = RoundedPanel(
            self.pages[page],
            radius=14,
            fill=app.colors["card"],
            outline=app.colors["border"],
            outline_key="border",
            background=app.colors["surface"],
            padding=(14, 12),
        )
        outer.pack(fill="x", pady=(0, app.px(SECTION_GAP)))
        frame = outer.content
        frame.columnconfigure(0, weight=1)
        if title:
            header = ttk.Frame(frame, style="Card.TFrame")
            header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, app.px(10)))
            ttk.Label(header, text=title, style="Section.TLabel").pack(anchor="w")
            if subtitle:
                ttk.Label(
                    header,
                    text=subtitle,
                    style="CardCaption.TLabel",
                    wraplength=app.px(440),
                    justify="left",
                ).pack(anchor="w", pady=(app.px(2), 0))
            HairlineSeam(header, app.colors).pack(fill="x", pady=(app.px(8), 0))
        return frame

    def _entry(
        self,
        frame,
        key,
        title,
        value,
        row,
        *,
        secret=False,
        style="TEntry",
        hint: str | None = None,
        padx: int | tuple[int, int] = 0,
    ):
        ttk.Label(frame, text=title, style="CardFieldLabel.TLabel").grid(
            row=row, column=0, sticky="w", padx=padx, pady=(self.app.px(6), self.app.px(2 if hint else 5))
        )
        entry_row = row + 1
        hints = getattr(self, "entry_hints", None)
        if not isinstance(hints, dict):
            hints = {}
            self.entry_hints = hints
        hints.pop(key, None)
        if hint:
            hint_lbl = ttk.Label(
                frame,
                text=hint,
                style="CardCaption.TLabel",
                wraplength=self.app.px(440),
                justify="left",
            )
            hint_lbl.grid(row=row + 1, column=0, sticky="w", padx=padx, pady=(0, self.app.px(4)))
            hints[key] = hint_lbl
            entry_row = row + 2
        entry_kw: dict[str, Any] = {"width": 28, "show": "•" if secret else "", "style": style}
        if style == "Mono.TEntry":
            scale = getattr(self.app, "_popup_scale", None)
            s_val = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(frame)
            bundle = make_font_bundle(self.app, frame)
            entry_kw["font"] = role_font(frame, bundle, "mono", s_val)
        field = ttk.Entry(frame, **entry_kw)
        field.insert(0, value)
        field.grid(row=entry_row, column=0, sticky="ew", padx=padx)
        self.entries[key] = field
        self.errors[key] = ttk.Label(frame, style="FieldError.TLabel", wraplength=self.app.px(440))
        return field

    def _provider_selector(self, frame, var, page, *, providers=PROVIDERS):
        combo = FluentSelect(
            frame, self.app.colors, self.app.font_family,
            textvariable=var, state="readonly", values=[option.label for option in providers],
            icons=[option.brand_icon or None for option in providers], bg_key="card",
        )
        combo.grid(row=1, column=0, sticky="ew")
        combo.bind("<<ComboboxSelected>>", lambda event: self._schedule_rebuild(page))
        return combo

    def _build_account(self, provider):
        build_account_page(self, provider)

    def _build_preferences(self):
        build_preferences_page(self)

    def _build_agents(self) -> None:
        build_agents_page(self)

    def _build_claude(self, provider):
        from .settings_claude_page import build_claude_page
        build_claude_page(self, provider)

    def _schedule_rebuild(self, page: str = "account") -> None:
        self._rebuild_pending = page
        if self._rebuild_after is None and self.window is not None:
            self._rebuild_after = self.window.after_idle(self._flush_rebuild)

    def _flush_rebuild(self) -> None:
        flush_settings_rebuild(self)

    # ----------------------------------------------------------------- helpers
    def focus(self) -> None:
        if getattr(self, "_embedded", False) and hasattr(self.app, "popup_ctrl"):
            self.app.popup_ctrl._show_main_view("settings", show_window=True)
            return
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()

    def _fit(self) -> None:
        fit_settings_window(self)

    def _show_validation_error(self, message: str, field: str | None = None) -> None:
        show_settings_validation_error(self, message, field)

    def focus_account(self) -> None:
        if (
            self.account_query is not None
            or self.page != "account"
            or self.window is None
            or not self.window.winfo_exists()
        ):
            return
        entry = (
            self.entries.get("secret_key" if self.existing else "access_key")
            or self.entries.get("secret_key")
        )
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
        elif self.page == "agents":
            title = "保存 Agent 配置"
        else:
            title = "保存偏好"
        self.save_button.configure(text=title, state="disabled" if busy else "normal")

    def _on_return_shortcut(self, event: Any = None) -> str | None:
        if getattr(self, "page", "") == "claude":
            return None
        if isinstance(getattr(event, "widget", None), tk.Text):
            return None
        self._save()
        return "break"

    def _save(self) -> None:
        dismiss = getattr(self.app, "dismiss_onboarding", None)
        if callable(dismiss):
            dismiss()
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
        save_account_page(self, self.app)

    def _set_account_editable(self, editable: bool) -> None:
        set_account_editable(self, editable)

    def update_account_query(self, state: MonitorViewState | MultiPlanViewState) -> None:
        _update_account_query(self, state)

    def _save_preferences(self) -> None:
        from .settings_prefs_page import save_preferences_page
        save_preferences_page(self)

    def _save_agents(self) -> None:
        from .settings_agents_page import save_agents_page
        save_agents_page(self)
    def _install_claude_hook(self) -> None:
        install_claude_hook(self)

    def _remove_claude_hook(self) -> None:
        remove_claude_hook(self)

    def _copy_agent_hook(self) -> None:
        copy_agent_hook(self)

    def _refresh_agent_hook_status(self) -> None:
        refresh_agent_hook_status(self)

    def _install_antigravity_hook(self) -> None:
        install_antigravity_hook(self)

    def _remove_antigravity_hook(self) -> None:
        remove_antigravity_hook(self)

    def claude_form_values(self):
        return self.claude_panel.form_values()

    def show_form_message(self, text: str, tone: str = "error") -> None:
        self.messages[self.page] = (text, tone)
        self._render_message()

    def _render_message(self) -> None:
        render_settings_message(self)

    def _claude_feedback(self, text: str, tone: str = "error") -> None:
        from .settings_claude_page import show_claude_feedback
        show_claude_feedback(self, text, tone)

    def apply_claude(self):
        from .settings_claude_page import apply_claude_config
        apply_claude_config(self)

    def close(self, *, commit: bool = False, return_to_overview: bool = True) -> None:
        close_settings_dialog(self, commit=commit, return_to_overview=return_to_overview)
