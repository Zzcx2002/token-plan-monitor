"""Theme styling, polling, and quota-style switching mixin for the Windows Tk UI."""
from __future__ import annotations

import logging
import tkinter as tk
from tkinter import messagebox, ttk

from ..core.appearance import (
    RING_CARD_FONTS,
    THEME_LABELS,
    AppearancePreferences,
    resolve_theme,
)
from ..core.models import QueryError
from ..core.paths import resource_path
from . import motion as motion_tk
from .controller_base import UiController
from .popup_menu import FloatingMenu, MenuAction
from .tk_select import FluentSelect
from .tk_ttk_styles import (
    combobox_palette,
    configure_checkbuttons,
    configure_combobox,
    configure_rounded_buttons,
    configure_scrollbars,
    recolor_combobox_popdown,
)
from .win32_display import window_work_area
from .win32_effects import (
    apply_window_effects,
    flush_view_layout,
    freeze_widget_redraw,
    invalidate_transparency_cache,
)

logger = logging.getLogger(__name__)
APP_ICON_PATH = resource_path("assets/app.ico")


class ThemeController(UiController):
    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self._configure_base_styles(style)
        self._configure_button_styles(style)
        configure_rounded_buttons(style, self.theme)
        configure_checkbuttons(style, self.theme)
        configure_scrollbars(style, self.theme)
        self._configure_ring_styles(style)
        self._configure_input_styles(style)

    def _configure_base_styles(self, style: ttk.Style) -> None:
        numeric_font = getattr(self, "numeric_font", self.latin_font)
        mono_font = getattr(self, "mono_font", "Consolas")
        style.configure(
            ".",
            font=(self.font_family, 10),
            background=self.colors["surface"],
            foreground=self.colors["text"],
        )
        style.configure("TFrame", background=self.colors["surface"])
        style.configure(
            "Card.TFrame",
            background=self.colors["card"],
            bordercolor=self.colors["border"],
            borderwidth=0,
            relief="flat",
        )
        style.configure("TLabel", background=self.colors["surface"], foreground=self.colors["text"])
        style.configure("Card.TLabel", background=self.colors["card"], foreground=self.colors["text"])
        style.configure("Mono.TLabel", font=(mono_font, 9), background=self.colors["surface"], foreground=self.colors["text"])
        style.configure("CardMono.TLabel", font=(mono_font, 9), background=self.colors["card"], foreground=self.colors["text"])
        style.configure("Title.TLabel", font=(self.font_family, 14, "bold"), foreground=self.colors["text"])
        style.configure(
            "Group.TLabel",
            font=(self.font_family, 11, "bold"),
            background=self.colors["surface"],
            foreground=self.colors["text"],
        )
        style.configure(
            "Section.TLabel",
            font=(self.font_family, 10, "bold"),
            background=self.colors["card"],
            foreground=self.colors["text"],
        )
        style.configure("Muted.TLabel", foreground=self.colors["muted"])
        style.configure("Caption.TLabel", font=(self.font_family, 9), foreground=self.colors["muted"])
        style.configure("Plan.TLabel", font=(self.latin_font, 10), foreground=self.colors["muted"])
        style.configure("CardMuted.TLabel", background=self.colors["card"], foreground=self.colors["muted"])
        style.configure("CardCaption.TLabel", font=(self.font_family, 9), background=self.colors["card"], foreground=self.colors["muted"])
        style.configure("Well.TFrame", background=self.colors.get("well_inset", self.colors["surface"]), borderwidth=0, relief="flat")
        style.configure("Well.TLabel", background=self.colors.get("well_inset", self.colors["surface"]), foreground=self.colors["text"])
        style.configure("WellMuted.TLabel", font=(self.font_family, 9), background=self.colors.get("well_inset", self.colors["surface"]), foreground=self.colors["muted"])
        style.configure("MetricKPI.TLabel", font=(numeric_font, 15, "bold"), background=self.colors["card"], foreground=self.colors["text"])
        style.configure("MetricKPIOk.TLabel", font=(numeric_font, 15, "bold"), background=self.colors["card"], foreground=self.colors["success"])
        style.configure("MetricKPIWarning.TLabel", font=(numeric_font, 15, "bold"), background=self.colors["card"], foreground=self.colors["warning"])
        style.configure("MetricKPIError.TLabel", font=(numeric_font, 15, "bold"), background=self.colors["card"], foreground=self.colors["error"])
        style.configure("CardNumeric.TLabel", font=(numeric_font, 11, "bold"), background=self.colors["card"], foreground=self.colors["text"])
        style.configure("CardWarning.TLabel", background=self.colors["card"], foreground=self.colors["warning"])
        style.configure("CardSuccess.TLabel", background=self.colors["card"], foreground=self.colors["success"])
        style.configure("CardSubagent.TLabel", background=self.colors["card"], foreground=self.colors["subagent"])
        style.configure("MeteredOfficial.TLabel", background=self.colors["card"], foreground=self.colors["metered_official"])
        style.configure("MeteredEstimate.TLabel", background=self.colors["card"], foreground=self.colors["metered_estimate"])
        style.configure("MeteredCache.TLabel", background=self.colors["card"], foreground=self.colors["metered_cache"])
        style.configure("MeteredPoints.TLabel", background=self.colors["card"], foreground=self.colors["metered_points"])
        style.configure("Success.TLabel", foreground=self.colors["success"])
        style.configure("Error.TLabel", foreground=self.colors["error"])
        style.configure("Warning.TLabel", foreground=self.colors["warning"])
        style.configure(
            "Remaining.TLabel",
            font=(numeric_font, 18, "bold"),
            background=self.colors["card"],
            foreground=self.colors["text"],
        )
        style.configure(
            "WarningRemaining.TLabel",
            font=(numeric_font, 18, "bold"),
            background=self.colors["card"],
            foreground=self.colors["warning"],
        )
        style.configure(
            "ErrorRemaining.TLabel",
            font=(numeric_font, 18, "bold"),
            background=self.colors["card"],
            foreground=self.colors["error"],
        )
        style.configure("CardError.TLabel", background=self.colors["card"], foreground=self.colors["error"])
        style.configure(
            "EmptyTitle.TLabel",
            font=(self.font_family, 12, "bold"),
            background=self.colors["card"],
            foreground=self.colors["text"],
        )
        style.configure(
            "WarningBanner.TLabel",
            background=self.colors["warning_surface"],
            foreground=self.colors["warning"],
            padding=(12, 8),
        )
        style.configure(
            "InfoBanner.TLabel",
            background=self.colors["info_surface"],
            foreground=self.colors["accent_active"],
            padding=(12, 8),
        )

    def _configure_button_styles(self, style: ttk.Style) -> None:
        style.configure("TButton", padding=(self.px(12), self.px(8)), borderwidth=0, focusthickness=2)
        style.configure(
            "Toolbar.TButton",
            padding=(self.px(6), self.px(4)),
            font=("Segoe UI Symbol", 12),
            background=self.colors["surface"],
            foreground=self.colors["text"],
        )
        for primary_name in ("Primary.TButton", "CardPrimary.TButton"):
            style.configure(
                primary_name,
                font=(self.font_family, 10, "bold"),
                foreground=self.colors["button_text"],
                background=self.colors["accent"],
                focuscolor=self.colors["accent"],
            )
            style.map(
                primary_name,
                background=[
                    ("disabled", self.colors["button_disabled"]),
                    ("pressed", self.colors["accent_active"]),
                    ("active", self.colors["accent_active"]),
                ],
                foreground=[("disabled", self.colors["muted"])],
            )
        for secondary_name in ("Secondary.TButton", "CardSecondary.TButton"):
            style.configure(
                secondary_name,
                font=(self.font_family, 10),
                background=self.colors["card"],
                foreground=self.colors["text"],
                bordercolor=self.colors["border"],
                borderwidth=0,
            )
            style.map(
                secondary_name,
                background=[("pressed", self.colors["pressed"]), ("active", self.colors["hover"])],
            )

    def _configure_input_styles(self, style: ttk.Style) -> None:
        field_bg = self.colors.get("field", self.colors["card"])
        field_outline = self.colors.get("field_outline", self.colors["muted"])
        mono_font = getattr(self, "mono_font", "Consolas")
        for entry_style, entry_font in (("TEntry", (self.font_family, 10)), ("Mono.TEntry", (mono_font, 10))):
            style.configure(
                entry_style,
                font=entry_font,
                fieldbackground=field_bg,
                padding=self.px(9),
                bordercolor=field_outline,
                lightcolor=field_outline,
                darkcolor=field_outline,
                foreground=self.colors["text"],
                insertcolor=self.colors["text"],
            )
            style.map(
                entry_style,
                bordercolor=[("focus", self.colors["accent"])],
                lightcolor=[("focus", self.colors["accent"])],
                darkcolor=[("focus", self.colors["accent"])],
            )
        style.configure("TCombobox", padding=(self.px(6), self.px(7)))
        configure_combobox(style, self.theme)

        style.configure("FieldError.TLabel", background=self.colors["card"], foreground=self.colors["error"])
        style.configure(
            "Theme.TRadiobutton",
            background=self.colors["card"],
            foreground=self.colors["text"],
            padding=(self.px(10), self.px(8)),
            indicatorcolor=self.colors["card"],
            indicatorbackground=self.colors["card"],
            indicatorforeground=self.colors["accent"],
            focuscolor=self.colors["focus"],
        )
        style.map(
            "Theme.TRadiobutton",
            background=[("selected", self.colors["info_surface"]), ("active", self.colors["hover"])],
            foreground=[("selected", self.colors["accent"])],
        )
        style.configure(
            "TCheckbutton",
            background=self.colors["surface"],
            foreground=self.colors["text"],
            padding=(self.px(2), self.px(4)),
        )
        style.map(
            "TCheckbutton",
            background=[("active", self.colors["surface"]), ("pressed", self.colors["surface"])],
            foreground=[("disabled", self.colors["muted"])],
        )
        style.configure(
            "Card.TCheckbutton",
            background=self.colors["card"],
            foreground=self.colors["text"],
            padding=(self.px(2), self.px(4)),
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", self.colors["card"]), ("pressed", self.colors["card"])],
            foreground=[("disabled", self.colors["muted"])],
        )

    def _configure_ring_styles(self, style: ttk.Style) -> None:
        numeric_font = getattr(self, "numeric_font", self.latin_font)
        style.configure("RingDetail.Title.TLabel", font=(self.font_family, 14, "bold"))
        style.configure("RingDetail.Section.TLabel", font=(self.font_family, 10, "bold"))
        for label in ("Muted", "Error", "Warning", "CardMuted", "CardWarning", "CardError"):
            style.configure(f"RingDetail.{label}.TLabel", font=(self.font_family, 9))
        for label in ("Remaining", "WarningRemaining", "ErrorRemaining"):
            style.configure(f"RingDetail.{label}.TLabel", font=(numeric_font, 18, "bold"))
        style.configure(
            "RingDetail.Primary.TButton",
            font=(self.font_family, 10, "bold"),
            padding=(self.px(12), self.px(6)),
        )
        style.configure(
            "RingDetail.Secondary.TButton",
            font=(self.font_family, 10),
            padding=(self.px(12), self.px(6)),
        )
        style.configure(
            "RingCard.Primary.TButton",
            font=(self.font_family, -self.px(RING_CARD_FONTS.action)),
            padding=(self.px(10), self.px(4)),
        )

    def _set_theme(self, mode: str, *, persist: bool = False) -> None:
        preferences = AppearancePreferences(mode, self.quota_style, getattr(self, "card_plan_mode", "single"))
        if persist:
            self.storage.save_appearance(preferences)
            if self._settings_dialog is not None:
                self._settings_dialog.original_mode = mode
        selected = resolve_theme(mode)
        motion_tk.invalidate_reduced_motion_cache()
        invalidate_transparency_cache()
        self.theme_mode = mode
        if self._settings_dialog is not None and self._settings_dialog.theme_var is not None:
            self._settings_dialog.theme_var.set(mode)
        if selected.name == self.theme.name:
            if getattr(self, "theme_button", None) is not None and hasattr(self.theme_button, "set_mode"):
                self.theme_button.set_mode(self.theme_mode)
            return
        self.theme = selected
        self.colors = dict(selected.colors)
        view_stack = getattr(self, "_view_stack", None)
        popup = getattr(self, "popup", None)
        freeze_target = view_stack if (popup is not None and popup.winfo_exists() and popup.winfo_viewable()) else None
        with motion_tk.suppress_transitions(), freeze_widget_redraw(freeze_target):
            if getattr(self, "theme_button", None) is not None and hasattr(self.theme_button, "mode"):
                self.theme_button.mode = self.theme_mode
            self._configure_style()

            # Update themed custom widgets explicitly by role instead of remapping
            # hex strings (different semantic keys can share a hex color).
            palette = combobox_palette(self.theme)

            def visit(widget: tk.Misc) -> None:
                for child in widget.winfo_children():
                    visit(child)
                if isinstance(widget, ttk.Combobox):
                    recolor_combobox_popdown(widget, palette)
                elif hasattr(widget, "set_theme"):
                    widget.set_theme(self.colors)

            visit(self.root)
            for tip in self._tooltips:
                tip.hide()
            FloatingMenu.close_active()
            FluentSelect.close_active(animate=False)
            history_window = self.history.window if self.history is not None else None
            if self.history is not None and history_window is not None and history_window.winfo_exists():
                for chart in self.history.charts.values():
                    chart.set_theme(self.colors)
                self.history._configure_treeview_style()
            seen_windows: set[int] = set()
            for window in (self.popup, self.settings_window, history_window):
                if window is not None and window.winfo_exists() and id(window) not in seen_windows:
                    seen_windows.add(id(window))
                    window.configure(background=self.colors["surface"])
                    window._shadow_opacity = self.theme.shadow_opacity
                    apply_window_effects(
                        window,
                        self.colors["surface"],
                        glass=getattr(window, "_material_glass", True),
                    )
                    window._chrome.set_theme(self.colors)
            if self.desktop_widget is not None:
                self.desktop_widget.set_theme(self.colors, self.theme.shadow_opacity)
            if getattr(self, "agent_island", None) is not None:
                self.agent_island.set_theme(self.colors)
            multi_state = getattr(self, "_multi_state", None)
            if multi_state is not None:
                self._render_state(self._state, multi_state=multi_state)
            else:
                self._render_state(self._state)
            if getattr(self, "view_mode", "plan") == "metered":
                self._render_popup()
            self._agents_render_sig = None
            if getattr(self, "popup_ctrl", None) is not None:
                self._render_popup_agents()
            if freeze_target is not None:
                flush_view_layout(freeze_target)

    def _set_quota_style(self, style: str) -> None:
        if style == self.quota_style:
            return
        self.quota_style = style
        if self.desktop_widget is not None:
            self.desktop_widget.set_quota_style(style)
        if self.popup is not None:
            self._visible_quota_kinds = None
            self._style_popup()
            self._render_popup()

    def _poll_theme(self) -> None:
        self._theme_poll_after = None
        if self._closing:
            return
        try:
            if self.theme_mode == "system" and resolve_theme("system").name != self.theme.name:
                self._set_theme("system")
        except Exception:
            logger.exception("Theme poll failed")
        finally:
            if not self._closing:
                self._theme_poll_after = self.root.after(2000, self._poll_theme)

    def _show_theme_menu(self) -> None:
        prev = getattr(self, "_theme_menu", None)
        if prev is not None:
            try:
                prev.close()
            except tk.TclError:
                pass

        def choose(mode: str) -> None:
            try:
                self._set_theme(mode, persist=True)
            except QueryError as exc:
                messagebox.showerror("无法保存外观", exc.message, parent=self.popup)

        items = [
            MenuAction(
                label,
                lambda value=mode: choose(value),
                icon=mode,
                radio_selected=(mode == self.theme_mode),
            )
            for mode, label in THEME_LABELS.items()
        ]
        menu = FloatingMenu(
            self.root,
            colors=self.colors,
            font_family=self.font_family,
            items=items,
            min_width=156,
            max_width=192,
        )
        self._theme_menu = menu
        menu.popup(
            self.theme_button.winfo_rootx() + self.theme_button.winfo_width(),
            self.theme_button.winfo_rooty() + self.theme_button.winfo_height(),
            align_x="right",
            align_y="below",
        )

    @staticmethod
    def _apply_icon(window: tk.Tk | tk.Toplevel, default: bool = False) -> None:
        if not APP_ICON_PATH.exists():
            return
        try:
            if default:
                window.iconbitmap(default=str(APP_ICON_PATH))
            else:
                window.iconbitmap(str(APP_ICON_PATH))
        except tk.TclError:
            pass

    def _reclamp_visible_windows(self) -> None:
        if self.desktop_widget is not None:
            self.desktop_widget.reclamp()
        if getattr(self, "agent_island", None) is not None:
            self.agent_island.reclamp()
        if (self.popup is not None and self.popup.winfo_exists() and self.popup.winfo_viewable()):
            self._clamp_toplevel_to_work_area(self.popup)

    @staticmethod
    def _clamp_toplevel_to_work_area(window: tk.Toplevel) -> None:
        left, top, right, bottom = window_work_area(window)
        width, height = window.winfo_width(), window.winfo_height()
        if min(width, height) <= 1:
            return
        x, y = window.winfo_x(), window.winfo_y()
        new_x = min(max(x, left), max(left, right - width))
        new_y = min(max(y, top), max(top, bottom - height))
        if (new_x, new_y) != (x, y):
            window.geometry(f"+{new_x}+{new_y}")
