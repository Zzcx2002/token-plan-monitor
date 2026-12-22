"""Theme styling, polling, and quota-style switching mixin for the Windows Tk UI."""
from __future__ import annotations

import logging
import tkinter as tk
from contextlib import suppress
from tkinter import messagebox, ttk

from ..core.appearance import (
    THEME_LABELS,
    AppearancePreferences,
    resolve_theme,
)
from ..core.controller_base import UiController
from ..core.models import QueryError
from ..core.paths import resource_path
from . import motion as motion_tk
from .popup_menu import FloatingMenu, MenuAction
from .tk_select import FluentSelect
from .tk_ttk_styles import (
    configure_checkbuttons,
    configure_rounded_buttons,
    configure_scrollbars,
)
from .typography import FontBundle, apply_default_tk_fonts, font_tuple, make_font_bundle
from .win32_display import dpi_scale, window_work_area
from .win32_effects import (
    apply_window_effects,
    flush_view_layout,
    freeze_widget_redraw,
    invalidate_transparency_cache,
)

logger = logging.getLogger(__name__)
APP_ICON_PATH = resource_path("assets/app.ico")
_THEME_FALLBACK_POLL_MS = 30_000


class ThemeController(UiController):
    def _configure_style(self) -> None:
        style = ttk.Style(self._ui.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self._configure_base_styles(style)
        self._configure_button_styles(style)
        scale = getattr(self._ui, "_popup_scale", None)
        configure_rounded_buttons(style, self._ui.theme, scale=scale)
        configure_checkbuttons(style, self._ui.theme, scale=scale)
        configure_scrollbars(style, self._ui.theme, scale=scale)
        self._configure_ring_styles(style)
        self._configure_input_styles(style)

    def _font_context(self) -> tuple[FontBundle, float]:
        raw_scale = getattr(self._ui, "_popup_scale", None)
        scale = float(raw_scale) if isinstance(raw_scale, (int, float)) and raw_scale > 0 else dpi_scale(self._ui.root)
        return make_font_bundle(self._ui, self._ui.root), scale

    def _configure_base_styles(self, style: ttk.Style) -> None:
        bundle, scale = self._font_context()
        apply_default_tk_fonts(self._ui.root, bundle, scale)
        body_font = font_tuple(bundle, "body", scale)
        caption_font = font_tuple(bundle, "caption", scale)
        section_font = font_tuple(bundle, "section", scale)
        mono_font = font_tuple(bundle, "mono", scale)
        kpi_card_font = font_tuple(bundle, "kpi_card", scale)
        metric_inline_font = font_tuple(bundle, "metric_inline", scale)
        kpi_hero_font = font_tuple(bundle, "kpi_hero", scale)
        style.configure(
            ".",
            font=body_font,
            background=self._ui.colors["surface"],
            foreground=self._ui.colors["text"],
        )
        style.configure("TFrame", background=self._ui.colors["surface"])
        style.configure(
            "Card.TFrame",
            background=self._ui.colors["card"],
            bordercolor=self._ui.colors["border"],
            borderwidth=0,
            relief="flat",
        )
        style.configure("TLabel", background=self._ui.colors["surface"], foreground=self._ui.colors["text"])
        style.configure("Card.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["text"])
        style.configure("Mono.TLabel", font=mono_font, background=self._ui.colors["surface"], foreground=self._ui.colors["text"])
        style.configure("CardMono.TLabel", font=mono_font, background=self._ui.colors["card"], foreground=self._ui.colors["text"])
        style.configure("Title.TLabel", font=font_tuple(bundle, "page_title", scale), foreground=self._ui.colors["text"])
        style.configure(
            "Group.TLabel",
            font=section_font,
            background=self._ui.colors["surface"],
            foreground=self._ui.colors["text"],
        )
        style.configure(
            "Section.TLabel",
            font=section_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors["text"],
        )
        style.configure(
            "CardSubhead.TLabel",
            font=font_tuple(bundle, "subhead", scale),
            background=self._ui.colors["card"],
            foreground=self._ui.colors["text"],
        )
        style.configure(
            "CardSecondaryText.TLabel",
            font=body_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors.get("text_secondary", self._ui.colors["muted"]),
        )
        style.configure(
            "CardFieldLabel.TLabel",
            font=body_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors.get("text_secondary", self._ui.colors["muted"]),
        )
        style.configure(
            "CardMicro.TLabel",
            font=font_tuple(bundle, "micro", scale),
            background=self._ui.colors["card"],
            foreground=self._ui.colors["muted"],
        )
        style.configure("Muted.TLabel", font=caption_font, foreground=self._ui.colors["muted"])
        style.configure("Caption.TLabel", font=caption_font, foreground=self._ui.colors["muted"])
        style.configure("Plan.TLabel", font=font_tuple(bundle, "subhead_latin", scale), foreground=self._ui.colors["muted"])
        style.configure("CardMuted.TLabel", font=caption_font, background=self._ui.colors["card"], foreground=self._ui.colors["muted"])
        style.configure("CardCaption.TLabel", font=caption_font, background=self._ui.colors["card"], foreground=self._ui.colors["muted"])
        style.configure("CardCaptionOk.TLabel", font=caption_font, background=self._ui.colors["card"], foreground=self._ui.colors["success"])
        style.configure("CardCaptionWarning.TLabel", font=caption_font, background=self._ui.colors["card"], foreground=self._ui.colors["warning"])
        style.configure("CardCaptionError.TLabel", font=caption_font, background=self._ui.colors["card"], foreground=self._ui.colors["error"])
        style.configure("Well.TFrame", background=self._ui.colors.get("well_inset", self._ui.colors["surface"]), borderwidth=0, relief="flat")
        style.configure("Well.TLabel", background=self._ui.colors.get("well_inset", self._ui.colors["surface"]), foreground=self._ui.colors["text"])
        style.configure("WellSubhead.TLabel", font=font_tuple(bundle, "subhead", scale), background=self._ui.colors.get("well_inset", self._ui.colors["surface"]), foreground=self._ui.colors["text"])
        style.configure("WellMuted.TLabel", font=caption_font, background=self._ui.colors.get("well_inset", self._ui.colors["surface"]), foreground=self._ui.colors["muted"])
        style.configure("WellNumeric.TLabel", font=font_tuple(bundle, "caption_num_bold", scale), background=self._ui.colors.get("well_inset", self._ui.colors["surface"]), foreground=self._ui.colors["text"])
        style.configure("WellMono.TLabel", font=mono_font, background=self._ui.colors.get("well_inset", self._ui.colors["surface"]), foreground=self._ui.colors["text"])
        style.configure("MetricKPI.TLabel", font=kpi_card_font, background=self._ui.colors["card"], foreground=self._ui.colors["text"])
        style.configure("MetricKPIOk.TLabel", font=kpi_card_font, background=self._ui.colors["card"], foreground=self._ui.colors["success"])
        style.configure("MetricKPIWarning.TLabel", font=kpi_card_font, background=self._ui.colors["card"], foreground=self._ui.colors["warning"])
        style.configure("MetricKPIError.TLabel", font=kpi_card_font, background=self._ui.colors["card"], foreground=self._ui.colors["error"])
        style.configure("CardNumeric.TLabel", font=metric_inline_font, background=self._ui.colors["card"], foreground=self._ui.colors["text"])
        style.configure("CardNumericOk.TLabel", font=metric_inline_font, background=self._ui.colors["card"], foreground=self._ui.colors["success"])
        style.configure("CardNumericWarning.TLabel", font=metric_inline_font, background=self._ui.colors["card"], foreground=self._ui.colors["warning"])
        style.configure("CardNumericError.TLabel", font=metric_inline_font, background=self._ui.colors["card"], foreground=self._ui.colors["error"])
        style.configure("CardWarning.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["warning"])
        style.configure("CardSuccess.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["success"])
        style.configure("CardSubagent.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["subagent"])
        style.configure("MeteredOfficial.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["metered_official"])
        style.configure("MeteredEstimate.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["metered_estimate"])
        style.configure("MeteredCache.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["metered_cache"])
        style.configure("MeteredPoints.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["metered_points"])
        style.configure("Success.TLabel", foreground=self._ui.colors["success"])
        style.configure("Error.TLabel", foreground=self._ui.colors["error"])
        style.configure("Warning.TLabel", foreground=self._ui.colors["warning"])
        style.configure(
            "Remaining.TLabel",
            font=kpi_hero_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors["text"],
        )
        style.configure(
            "WarningRemaining.TLabel",
            font=kpi_hero_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors["warning"],
        )
        style.configure(
            "ErrorRemaining.TLabel",
            font=kpi_hero_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors["error"],
        )
        style.configure("CardError.TLabel", background=self._ui.colors["card"], foreground=self._ui.colors["error"])
        style.configure(
            "EmptyTitle.TLabel",
            font=section_font,
            background=self._ui.colors["card"],
            foreground=self._ui.colors["text"],
        )
        style.configure(
            "WarningBanner.TLabel",
            background=self._ui.colors["warning_surface"],
            foreground=self._ui.colors["warning"],
            padding=(12, 8),
        )
        style.configure(
            "InfoBanner.TLabel",
            background=self._ui.colors["info_surface"],
            foreground=self._ui.colors.get("status_info_text", self._ui.colors["accent_active"]),
            padding=(12, 8),
        )

    def _configure_button_styles(self, style: ttk.Style) -> None:
        colors = self._ui.colors
        disabled_fg = colors.get("sec_btn_disabled_fg", colors["muted"])
        text_sec = colors.get("text_secondary", colors["muted"])
        px = self._ui.px
        bundle, scale = self._font_context()
        body_font = font_tuple(bundle, "body", scale)
        body_bold_font = font_tuple(bundle, "body_bold", scale)
        caption_font = font_tuple(bundle, "caption", scale)
        caption_bold_font = font_tuple(bundle, "caption_bold", scale)
        style.configure("TButton", padding=(px(12), px(8)), borderwidth=0, focusthickness=2)
        for primary_name in ("Primary.TButton", "CardPrimary.TButton"):
            style.configure(
                primary_name,
                font=body_bold_font,
                foreground=colors["button_text"],
                background=colors["accent"],
                focuscolor=colors["accent"],
                padding=(px(12), px(7)),
            )
            style.map(
                primary_name,
                background=[
                    ("disabled", colors["button_disabled"]),
                    ("pressed", colors["accent_active"]),
                    ("active", colors["accent_active"]),
                ],
                foreground=[("disabled", colors["muted"])],
            )
        for secondary_name in ("Secondary.TButton", "CardSecondary.TButton"):
            is_card = secondary_name.startswith("Card")
            style.configure(
                secondary_name,
                font=body_font,
                background=colors.get("card_sec_btn_bg" if is_card else "sec_btn_bg", colors["card"]),
                foreground=colors["text"],
                bordercolor=colors.get("sec_btn_border", colors["border"]),
                borderwidth=0,
                padding=(px(12), px(7)),
            )
            style.map(
                secondary_name,
                background=[
                    ("disabled", colors.get("card_sec_btn_disabled_bg" if is_card else "sec_btn_disabled_bg", colors["surface"])),
                    ("pressed", colors.get("card_sec_btn_pressed" if is_card else "sec_btn_pressed", colors["pressed"])),
                    ("active", colors.get("card_sec_btn_hover" if is_card else "sec_btn_hover", colors["hover"])),
                ],
                foreground=[("disabled", disabled_fg)],
            )
        for danger_name in ("Danger.TButton", "CardDanger.TButton"):
            style.configure(
                danger_name,
                font=body_font,
                background=colors.get("danger_bg", colors["card"]),
                foreground=colors.get("danger_text", colors["error"]),
                borderwidth=0,
                padding=(px(12), px(7)),
            )
            style.map(
                danger_name,
                background=[
                    ("pressed", colors.get("danger_pressed", colors["pressed"])),
                    ("active", colors.get("danger_hover", colors["hover"])),
                ],
                foreground=[("disabled", disabled_fg)],
            )
        for ghost_name in ("Ghost.TButton", "CardGhost.TButton"):
            bg_key = "card" if ghost_name.startswith("Card") else "surface"
            style.configure(
                ghost_name,
                font=body_font,
                background=colors[bg_key],
                foreground=text_sec,
                borderwidth=0,
                padding=(px(10), px(7)),
            )
            style.map(
                ghost_name,
                background=[
                    ("pressed", colors.get("ghost_pressed", colors["pressed"])),
                    ("active", colors.get("ghost_hover", colors["hover"])),
                ],
                foreground=[
                    ("disabled", disabled_fg),
                    ("pressed", colors["text"]),
                    ("active", colors["text"]),
                ],
            )
        for compact_primary in ("CompactPrimary.TButton", "CompactCardPrimary.TButton"):
            style.configure(
                compact_primary,
                font=caption_bold_font,
                foreground=colors["button_text"],
                background=colors["accent"],
                focuscolor=colors["accent"],
                padding=(px(10), px(4)),
            )
            style.map(
                compact_primary,
                background=[
                    ("disabled", colors["button_disabled"]),
                    ("pressed", colors["accent_active"]),
                    ("active", colors["accent_active"]),
                ],
                foreground=[("disabled", colors["muted"])],
            )
        for compact_sec in ("CompactSecondary.TButton", "CompactCardSecondary.TButton", "ToggleSecondary.TButton"):
            is_card = "Card" in compact_sec
            style.configure(
                compact_sec,
                font=caption_font,
                background=colors.get("card_sec_btn_bg" if is_card else "sec_btn_bg", colors["card"]),
                foreground=colors["text"],
                borderwidth=0,
                padding=(px(10), px(4)),
            )
            style.map(
                compact_sec,
                background=[
                    ("disabled", colors.get("card_sec_btn_disabled_bg" if is_card else "sec_btn_disabled_bg", colors["surface"])),
                    ("pressed", colors.get("card_sec_btn_pressed" if is_card else "sec_btn_pressed", colors["pressed"])),
                    ("active", colors.get("card_sec_btn_hover" if is_card else "sec_btn_hover", colors["hover"])),
                ],
                foreground=[("disabled", disabled_fg)],
            )
        for compact_danger in ("CompactDanger.TButton", "CompactCardDanger.TButton", "CompactWellDanger.TButton"):
            style.configure(
                compact_danger,
                font=caption_font,
                background=colors.get("danger_bg", colors["card"]),
                foreground=colors.get("danger_text", colors["error"]),
                borderwidth=0,
                padding=(px(10), px(4)),
            )
            style.map(
                compact_danger,
                background=[
                    ("pressed", colors.get("danger_pressed", colors["pressed"])),
                    ("active", colors.get("danger_hover", colors["hover"])),
                ],
                foreground=[("disabled", disabled_fg)],
            )
        for compact_ghost in ("CompactGhost.TButton", "CompactCardGhost.TButton"):
            bg_key = "card" if "Card" in compact_ghost else "surface"
            style.configure(
                compact_ghost,
                font=caption_font,
                background=colors[bg_key],
                foreground=text_sec,
                borderwidth=0,
                padding=(px(8), px(4)),
            )
            style.map(
                compact_ghost,
                background=[
                    ("pressed", colors.get("ghost_pressed", colors["pressed"])),
                    ("active", colors.get("ghost_hover", colors["hover"])),
                ],
                foreground=[
                    ("disabled", disabled_fg),
                    ("pressed", colors["text"]),
                    ("active", colors["text"]),
                ],
            )
        style.configure(
            "ToggleActive.TButton",
            font=caption_bold_font,
            background=colors.get("status_info_tint", colors["info_surface"]),
            foreground=colors.get("status_info_text", colors["accent"]),
            borderwidth=0,
            padding=(px(10), px(4)),
        )
        style.map(
            "ToggleActive.TButton",
            foreground=[("disabled", disabled_fg)],
        )

    def _configure_input_styles(self, style: ttk.Style) -> None:
        field_bg = self._ui.colors.get("field", self._ui.colors["card"])
        field_outline = self._ui.colors.get("field_outline", self._ui.colors["muted"])
        bundle, scale = self._font_context()
        for entry_style, entry_font in (
            ("TEntry", font_tuple(bundle, "body", scale)),
            ("Mono.TEntry", font_tuple(bundle, "mono", scale)),
        ):
            style.configure(
                entry_style,
                font=entry_font,
                fieldbackground=field_bg,
                padding=self._ui.px(9),
                bordercolor=field_outline,
                lightcolor=field_outline,
                darkcolor=field_outline,
                foreground=self._ui.colors["text"],
                insertcolor=self._ui.colors["text"],
            )
            style.map(
                entry_style,
                bordercolor=[("focus", self._ui.colors["accent"])],
                lightcolor=[("focus", self._ui.colors["accent"])],
                darkcolor=[("focus", self._ui.colors["accent"])],
            )
        style.configure(
            "FieldError.TLabel",
            font=font_tuple(bundle, "caption", scale),
            background=self._ui.colors["card"],
            foreground=self._ui.colors["error"],
        )
        style.configure(
            "TCheckbutton",
            background=self._ui.colors["surface"],
            foreground=self._ui.colors["text"],
            padding=(self._ui.px(2), self._ui.px(4)),
        )
        style.map(
            "TCheckbutton",
            background=[("active", self._ui.colors["surface"]), ("pressed", self._ui.colors["surface"])],
            foreground=[("disabled", self._ui.colors["muted"])],
        )
        style.configure(
            "Card.TCheckbutton",
            background=self._ui.colors["card"],
            foreground=self._ui.colors["text"],
            padding=(self._ui.px(2), self._ui.px(4)),
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", self._ui.colors["card"]), ("pressed", self._ui.colors["card"])],
            foreground=[("disabled", self._ui.colors["muted"])],
        )

    def _configure_ring_styles(self, style: ttk.Style) -> None:
        bundle, scale = self._font_context()
        caption_font = font_tuple(bundle, "caption", scale)
        kpi_hero_font = font_tuple(bundle, "kpi_hero", scale)
        style.configure("RingDetail.Title.TLabel", font=font_tuple(bundle, "page_title", scale))
        style.configure("RingDetail.Section.TLabel", font=font_tuple(bundle, "section", scale))
        for label in ("Muted", "Error", "Warning", "CardMuted", "CardWarning", "CardError"):
            style.configure(f"RingDetail.{label}.TLabel", font=caption_font)
        for label in ("Remaining", "WarningRemaining", "ErrorRemaining"):
            style.configure(f"RingDetail.{label}.TLabel", font=kpi_hero_font)
        style.configure(
            "RingDetail.Primary.TButton",
            font=font_tuple(bundle, "body_bold", scale),
            padding=(self._ui.px(12), self._ui.px(6)),
        )
        style.configure(
            "RingDetail.Secondary.TButton",
            font=font_tuple(bundle, "body", scale),
            foreground=self._ui.colors["text"],
            padding=(self._ui.px(12), self._ui.px(6)),
        )
        style.map(
            "RingDetail.Secondary.TButton",
            foreground=[("disabled", self._ui.colors.get("sec_btn_disabled_fg", self._ui.colors["muted"]))],
        )
        style.configure(
            "RingCard.Primary.TButton",
            font=font_tuple(bundle, "caption_bold", scale),
            padding=(self._ui.px(10), self._ui.px(4)),
        )

    def _set_theme(self, mode: str, *, persist: bool = False) -> None:
        preferences = AppearancePreferences(
            mode,
            self._ui.quota_style,
            getattr(self._ui, "card_plan_mode", "single"),
            getattr(self._ui, "card_metered_mode", "stacked"),
        )
        if persist:
            self._ui.storage.save_appearance(preferences)
            if self._ui._settings_dialog is not None:
                self._ui._settings_dialog.original_mode = mode
        selected = resolve_theme(mode)
        motion_tk.invalidate_reduced_motion_cache()
        invalidate_transparency_cache()
        self._ui.theme_mode = mode
        if self._ui._settings_dialog is not None and self._ui._settings_dialog.theme_var is not None:
            self._ui._settings_dialog.theme_var.set(mode)
        if selected.name == self._ui.theme.name:
            if getattr(self._ui, "theme_button", None) is not None and hasattr(self._ui.theme_button, "set_mode"):
                self._ui.theme_button.set_mode(self._ui.theme_mode)
            return
        self._ui.theme = selected
        self._ui.colors = dict(selected.colors)
        view_stack = getattr(self._ui, "_view_stack", None)
        popup = getattr(self._ui, "popup", None)
        freeze_target = view_stack if (popup is not None and popup.winfo_exists() and popup.winfo_viewable()) else None
        with motion_tk.suppress_transitions(), freeze_widget_redraw(freeze_target):
            if getattr(self._ui, "theme_button", None) is not None and hasattr(self._ui.theme_button, "mode"):
                self._ui.theme_button.mode = self._ui.theme_mode
            self._configure_style()

            # Update themed custom widgets explicitly by role instead of remapping
            # hex strings (different semantic keys can share a hex color).
            def visit(widget: tk.Misc) -> None:
                for child in widget.winfo_children():
                    visit(child)
                if hasattr(widget, "set_theme"):
                    widget.set_theme(self._ui.colors)

            visit(self._ui.root)
            for tip in self._ui._tooltips:
                tip.hide()
            FloatingMenu.close_active()
            FluentSelect.close_active(animate=False)
            history_window = self._ui.history.window if self._ui.history is not None else None
            if self._ui.history is not None and history_window is not None and history_window.winfo_exists():
                for chart in self._ui.history.charts.values():
                    chart.set_theme(self._ui.colors)
                self._ui.history._configure_treeview_style()
            seen_windows: set[int] = set()
            for window in (self._ui.popup, self._ui.settings_window, history_window):
                if window is not None and window.winfo_exists() and id(window) not in seen_windows:
                    seen_windows.add(id(window))
                    window.configure(background=self._ui.colors["surface"])
                    window._shadow_opacity = self._ui.theme.shadow_opacity
                    apply_window_effects(
                        window,
                        self._ui.colors["surface"],
                        glass=False,
                        border_color=self._ui.colors["border"],
                    )
                    window._chrome.set_theme(self._ui.colors)
            if self._ui.desktop_widget is not None:
                self._ui.desktop_widget.set_theme(self._ui.colors, self._ui.theme.shadow_opacity)
            if getattr(self._ui, "agent_island", None) is not None:
                self._ui.agent_island.set_theme(self._ui.colors)
            multi_state = getattr(self._ui, "_multi_state", None)
            if multi_state is not None:
                self._ui._render_state(self._ui._state, multi_state=multi_state)
            else:
                self._ui._render_state(self._ui._state)
            if getattr(self._ui, "view_mode", "plan") == "metered":
                self._ui._render_popup()
            self._ui._agents_render_sig = None
            if getattr(self._ui, "popup_ctrl", None) is not None:
                self._ui._render_popup_agents()
            if freeze_target is not None:
                flush_view_layout(freeze_target)

    def _set_quota_style(self, style: str) -> None:
        if style == self._ui.quota_style:
            return
        self._ui.quota_style = style
        if self._ui.desktop_widget is not None:
            self._ui.desktop_widget.set_quota_style(style)
        if self._ui.popup is not None:
            self._ui._visible_quota_kinds = None
            self._ui.popup_ctrl._style_popup()
            self._ui._render_popup()

    def _on_system_theme_change(self) -> None:
        """Event-driven system theme refresh triggered by Win32 WM_SETTINGCHANGE."""
        if getattr(self._ui, "_closing", False):
            return
        try:
            if self._ui.theme_mode == "system" and resolve_theme("system").name != self._ui.theme.name:
                self._set_theme("system")
        except Exception:
            logger.exception("System theme change handler failed")

    def _poll_theme(self) -> None:
        self._ui._theme_poll_after = None
        if self._ui._closing:
            return
        try:
            if self._ui.theme_mode == "system" and resolve_theme("system").name != self._ui.theme.name:
                self._set_theme("system")
        except Exception:
            logger.exception("Theme poll failed")
        finally:
            if not self._ui._closing:
                with suppress(tk.TclError):
                    self._ui._theme_poll_after = self._ui.root.after(_THEME_FALLBACK_POLL_MS, self._poll_theme)

    def _show_theme_menu(self) -> None:
        prev = getattr(self._ui, "_theme_menu", None)
        if prev is not None:
            try:
                prev.close()
            except tk.TclError:
                pass

        def choose(mode: str) -> None:
            try:
                self._set_theme(mode, persist=True)
            except QueryError as exc:
                messagebox.showerror("无法保存外观", exc.message, parent=self._ui.popup)

        items = [
            MenuAction(
                label,
                lambda value=mode: choose(value),
                icon=mode,
                radio_selected=(mode == self._ui.theme_mode),
            )
            for mode, label in THEME_LABELS.items()
        ]
        menu = FloatingMenu(
            self._ui.root,
            colors=self._ui.colors,
            font_family=self._ui.font_family,
            items=items,
            min_width=156,
            max_width=192,
        )
        self._ui._theme_menu = menu
        menu.popup(
            self._ui.theme_button.winfo_rootx() + self._ui.theme_button.winfo_width(),
            self._ui.theme_button.winfo_rooty() + self._ui.theme_button.winfo_height(),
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
        if self._ui.desktop_widget is not None:
            self._ui.desktop_widget.reclamp()
        if getattr(self._ui, "agent_island", None) is not None:
            self._ui.agent_island.reclamp()
        if (self._ui.popup is not None and self._ui.popup.winfo_exists() and self._ui.popup.winfo_viewable()):
            self._clamp_toplevel_to_work_area(self._ui.popup)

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
