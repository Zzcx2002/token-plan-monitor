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
from collections.abc import Mapping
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
    handle_account_provider_change,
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
from .settings_prefs_page import build_preferences_page
from .tk_containers import ScrollableBody, SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, RoundedPanel
from .typography import font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale, window_work_area
from .win32_effects import (
    flush_view_layout,
    freeze_widget_redraw,
    install_window_effects,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

#: Field ids raised by the shared validator map to the dialog's entry keys.
_FIELD_TO_ENTRY = {
    "ak": "access_key",
    "sk": "secret_key",
    "label": "account_label",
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


class _BannerFrame(tk.Frame):
    """1px-bordered semantic tinted banner frame that re-themes cleanly."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        wraplength: int,
        padx: int,
        pady: int,
        *,
        tone: str = "error",
    ) -> None:
        self._colors = colors
        self._tone = tone
        bg, border, fg = self._palette(colors, tone)
        super().__init__(
            master,
            background=bg,
            highlightbackground=border,
            highlightcolor=border,
            highlightthickness=1,
            borderwidth=0,
        )
        self.label = tk.Label(
            self,
            text="",
            font=font_tuple(make_font_bundle(font_family, master), "caption", dpi_scale(master)),
            background=bg,
            foreground=fg,
            wraplength=wraplength,
            justify="left",
            anchor="w",
        )
        self.label.pack(fill="x", padx=padx, pady=pady)

    @staticmethod
    def _palette(colors: Mapping[str, str], tone: str) -> tuple[str, str, str]:
        if tone == "ok":
            return (
                colors.get("status_ok_tint", colors["card"]),
                colors.get("status_ok_dot", colors["success"]),
                colors.get("status_ok_text", colors["success"]),
            )
        if tone == "warning":
            return (
                colors.get("status_warning_tint", colors["warning_surface"]),
                colors.get("status_warning_dot", colors["warning"]),
                colors.get("status_warning_text", colors["warning"]),
            )
        if tone == "neutral":
            return (
                colors.get("status_muted_tint", colors["card"]),
                colors.get("border_subtle", colors["border"]),
                colors.get("status_muted_text", colors["muted"]),
            )
        return (
            colors.get("status_error_tint", colors["warning_surface"]),
            colors.get("danger_border", colors["error"]),
            colors.get("status_error_text", colors["error"]),
        )

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self._apply()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors = colors
        self._apply()

    def _apply(self) -> None:
        bg, border, fg = self._palette(self._colors, self._tone)
        self.configure(background=bg, highlightbackground=border, highlightcolor=border)
        self.label.configure(background=bg, foreground=fg)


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
        self.settings: Settings | None = None
        self.existing: Credentials | None = None
        self._general_error_frame: _BannerFrame | None = None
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
            window.bind("<Return>", self._on_return_shortcut)
            window.bind("<Control-r>", lambda event: app._quota_action())
            parent = window

        self.tabs = ttk.Frame(parent, padding=(app.px(OUTER_PADDING), app.px(8)))
        self.tabs.pack(fill="x")
        self.page_var = tk.StringVar(window, page)
        pages = (
            ("account", "账号"),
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

        self._general_error_frame = _BannerFrame(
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
                self.app.maybe_auto_fetch(self.claude_provider)
            elif self.hookup_target == "codex":
                self.app.codex_ctrl.maybe_auto_fetch_codex(self.codex_provider)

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
        if hint:
            ttk.Label(
                frame,
                text=hint,
                style="CardCaption.TLabel",
                wraplength=self.app.px(440),
                justify="left",
            ).grid(row=row + 1, column=0, sticky="w", padx=padx, pady=(0, self.app.px(4)))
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
        self._rebuild_after = None
        page = self._rebuild_pending
        if page is None or self.window is None:
            return
        if self.app._applying_claude or getattr(self.app, "_applying_codex", False):
            self._rebuild_after = self.window.after(100, self._flush_rebuild)
            return
        self._rebuild_pending = None
        if page == "account":
            handle_account_provider_change(self)
        elif page == "codex":
            from .settings_codex_page import handle_codex_provider_change
            handle_codex_provider_change(self)
        else:
            if self.hookup_target != "claude":
                return
            provider = self._label_to_id.get(self.claude_provider_var.get())
            if not provider or provider == self.claude_provider:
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
        err_h = (
            self._general_error_frame.winfo_reqheight() + self.app.px(6)
            if self._general_error_frame is not None and self._general_error_frame.winfo_manager()
            else 0
        )
        seam_h = self._tabs_seam.winfo_reqheight() if self._tabs_seam is not None else 0
        fixed = (
            self._footer.winfo_reqheight()
            + window._chrome.header.winfo_reqheight() + self.tabs.winfo_reqheight()
            + seam_h + err_h + self.app.px(8)
        )
        height = self.body.fit(max(200, bottom - top - 70 - fixed))
        window._geometry.fit((width, height + fixed))

    def _show_validation_error(self, message: str, field: str | None = None) -> None:
        if field is None or field not in self.entries:
            self.show_form_message(message)
        else:
            widget = self.entries[field]
            widget.state(["invalid"])
            label = self.errors[field]
            label.configure(text=message)
            info = widget.grid_info()
            padx = info.get("padx")
            if padx not in (None, "", 0, "0"):
                label.grid(
                    row=int(info["row"]) + 1, column=int(info["column"]),
                    sticky="w", padx=padx, pady=(self.app.px(4), 0),
                )
            else:
                label.grid(
                    row=int(info["row"]) + 1, column=int(info["column"]),
                    sticky="w", pady=(self.app.px(4), 0),
                )
            widget.focus_set()
            widget.selection_range(0, "end")
            motion_tk.shake_widget(widget)
        self._fit()
        if field is not None and field in self.entries:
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
        text, tone = self.messages.get(self.page, ("", "neutral"))
        if self._general_error_frame is None or self._general_error is None:
            return
        self._general_error_frame.set_tone(tone)
        self._general_error.configure(text=text)
        if text:
            self._general_error_frame.pack(
                before=self.body,
                fill="x",
                padx=self.app.px(OUTER_PADDING),
                pady=(self.app.px(6), 0),
            )
        else:
            self._general_error_frame.pack_forget()
        self._fit()

    def _claude_feedback(self, text: str, tone: str = "error") -> None:
        from .settings_claude_page import show_claude_feedback
        show_claude_feedback(self, text, tone)

    def apply_claude(self):
        from .settings_claude_page import apply_claude_config
        apply_claude_config(self)

    def close(self, *, commit: bool = False, return_to_overview: bool = True) -> None:
        dismiss = getattr(self.app, "dismiss_onboarding", None)
        if callable(dismiss):
            dismiss()
        if hasattr(self.app, "claude_ctrl") and hasattr(self.app.claude_ctrl, "clear_settings_key_drafts"):
            self.app.claude_ctrl.clear_settings_key_drafts()
        original = self.original_mode
        self.original_mode = None
        self._appearance_committed = False
        app = self.app
        embedded = getattr(self, "_embedded", False)
        container = getattr(self, "container", None)
        app.settings_window = None
        app.settings_body = None
        app._settings_dialog = None
        self._plan_test_seq = getattr(self, "_plan_test_seq", 0) + 1
        self._plan_test_inflight = False
        for cache_attr in ("_metered_secret_cache", "_account_cred_cache", "_inference_key_cache"):
            cache = getattr(self, cache_attr, None)
            if isinstance(cache, dict):
                cache.clear()
        window = self.window
        if self.metered_panel is not None and hasattr(self.metered_panel, "_bump_metered_test_seq"):
            self.metered_panel._bump_metered_test_seq()
        if window is not None and window.winfo_exists():
            for attr in ("_rebuild_after", "_account_select_after", "_metered_rebuild_after", "_plan_test_after"):
                token = getattr(self, attr, None)
                if token is not None:
                    try:
                        window.after_cancel(token)
                    except tk.TclError:
                        pass
                    setattr(self, attr, None)
            if not embedded:
                motion_tk.cancel_window_fade(window)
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
        self.codex_panel = None
        self._rebuild_after = None
        self._account_select_after = None
        self._plan_test_after = None
        self._rebuild_pending = None
        if original is not None and app.theme_mode != original and not getattr(app, "_closing", False):
            app._set_theme(original)
        if embedded:
            if return_to_overview and getattr(app, "_active_view", None) == "settings":
                app._show_main_view("overview")
            return
        if app.popup is not None and app.popup.winfo_viewable():
            app.popup.focus_set()
