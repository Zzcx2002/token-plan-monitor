"""Validation, rebuild, layout-fit, and lifecycle helpers for Windows SettingsDialog."""
from __future__ import annotations

import tkinter as tk
from typing import Any

from ..core.appearance import OUTER_PADDING
from . import motion as motion_tk
from .settings_account_page import handle_account_provider_change
from .win32_display import dpi_scale, window_work_area


def flush_settings_rebuild(dialog: Any) -> None:
    dialog._rebuild_after = None
    page = dialog._rebuild_pending
    if page is None or dialog.window is None:
        return
    if dialog.app._applying_claude or getattr(dialog.app, "_applying_codex", False) or getattr(dialog.app, "_applying_hookup", False):
        dialog._rebuild_after = dialog.window.after(100, dialog._flush_rebuild)
        return
    dialog._rebuild_pending = None
    if page == "account":
        handle_account_provider_change(dialog)
    elif page == "codex":
        from .settings_codex_page import handle_codex_provider_change
        handle_codex_provider_change(dialog)
    elif page == "hookup":
        from .agent_hookup_page import handle_hookup_provider_change
        handle_hookup_provider_change(dialog)
    else:
        if dialog.hookup_target != "claude":
            return
        provider = dialog._label_to_id.get(dialog.claude_provider_var.get())
        if not provider or provider == dialog.claude_provider:
            return
        dialog.app.claude_ctrl.stash_claude_draft(dialog.claude_provider)
        dialog.claude_regions[dialog.claude_provider] = dialog.entries["claude_region"].get()
        from .hookup_source_bar import reset_hookup_source_state
        reset_hookup_source_state(dialog)
        dialog.messages.pop(page, None)
        dialog._build_claude(provider)
        if dialog.page == page:
            dialog.app.claude_ctrl.maybe_auto_fetch(provider)
    dialog._render_message()


def fit_settings_window(dialog: Any) -> None:
    if getattr(dialog, "_embedded", False):
        return
    window = dialog.window
    if window is None or not window.winfo_exists() or window._geometry.initialized:
        return
    window.update_idletasks()
    content = dialog.body.content
    width = max(round(460 * dpi_scale(window)), content.winfo_reqwidth())
    left, top, right, bottom = window_work_area(window)
    width = min(width, right - left - 40)
    err_h = (
        dialog._general_error_frame.winfo_reqheight() + dialog.app.px(6)
        if dialog._general_error_frame is not None and dialog._general_error_frame.winfo_manager()
        else 0
    )
    seam_h = dialog._tabs_seam.winfo_reqheight() if dialog._tabs_seam is not None else 0
    fixed = (
        dialog._footer.winfo_reqheight()
        + window._chrome.header.winfo_reqheight() + dialog.tabs.winfo_reqheight()
        + seam_h + err_h + dialog.app.px(8)
    )
    height = dialog.body.fit(max(200, bottom - top - 70 - fixed))
    window._geometry.fit((width, height + fixed))


def _expand_enclosing_sections(dialog: Any, field: str, widget: tk.Misc) -> None:
    sections = getattr(dialog, "_field_sections", None)
    if isinstance(sections, dict) and field in sections:
        sec = sections[field]
        if sec is not None and hasattr(sec, "expand"):
            sec.expand()
    cur: Any = getattr(widget, "master", None)
    while cur is not None:
        if hasattr(cur, "expand") and hasattr(cur, "expanded") and hasattr(cur, "body"):
            cur.expand()
        cur = getattr(cur, "master", None)


def show_settings_validation_error(dialog: Any, message: str, field: str | None = None) -> None:
    if field is None or field not in dialog.entries:
        dialog.show_form_message(message)
    else:
        widget = dialog.entries[field]
        _expand_enclosing_sections(dialog, field, widget)
        widget.state(["invalid"])
        label = dialog.errors[field]
        label.configure(text=message)
        info = widget.grid_info()
        padx = info.get("padx")
        if padx not in (None, "", 0, "0"):
            label.grid(
                row=int(info["row"]) + 1, column=int(info["column"]),
                sticky="w", padx=padx, pady=(dialog.app.px(4), 0),
            )
        else:
            label.grid(
                row=int(info["row"]) + 1, column=int(info["column"]),
                sticky="w", pady=(dialog.app.px(4), 0),
            )
        widget.focus_set()
        widget.selection_range(0, "end")
        motion_tk.shake_widget(widget)
    dialog._fit()
    if field is not None and field in dialog.entries:
        dialog.window.update_idletasks()
        target = dialog.entries[field].winfo_rooty() - dialog.body.content.winfo_rooty()
        dialog.body.canvas.yview_moveto(
            max(0, (target - 80) / max(1, dialog.body.content.winfo_height()))
        )


def render_settings_message(dialog: Any) -> None:
    text, tone = dialog.messages.get(dialog.page, ("", "neutral"))
    if dialog._general_error_frame is None or dialog._general_error is None:
        return
    dialog._general_error_frame.set_tone(tone)
    dialog._general_error.configure(text=text)
    if text:
        dialog._general_error_frame.pack(
            before=dialog.body,
            fill="x",
            padx=dialog.app.px(OUTER_PADDING),
            pady=(dialog.app.px(6), 0),
        )
    else:
        dialog._general_error_frame.pack_forget()
    dialog._fit()


def close_settings_dialog(dialog: Any, *, commit: bool = False, return_to_overview: bool = True) -> None:
    dismiss = getattr(dialog.app, "dismiss_onboarding", None)
    if callable(dismiss):
        dismiss()
    if hasattr(dialog.app, "claude_ctrl") and hasattr(dialog.app.claude_ctrl, "clear_settings_key_drafts"):
        dialog.app.claude_ctrl.clear_settings_key_drafts()
    if hasattr(dialog.app, "hookup_ctrl") and hasattr(dialog.app.hookup_ctrl, "clear_settings_key_drafts"):
        dialog.app.hookup_ctrl.clear_settings_key_drafts()
    from .hookup_source_bar import reset_hookup_source_state
    reset_hookup_source_state(dialog)
    original = dialog.original_mode
    dialog.original_mode = None
    dialog._appearance_committed = False
    app = dialog.app
    embedded = getattr(dialog, "_embedded", False)
    container = getattr(dialog, "container", None)
    app.settings_window = None
    app.settings_body = None
    app._settings_dialog = None
    dialog._plan_test_seq = getattr(dialog, "_plan_test_seq", 0) + 1
    dialog._plan_test_inflight = False
    for cache_attr in ("_metered_secret_cache", "_account_cred_cache", "_inference_key_cache"):
        cache = getattr(dialog, cache_attr, None)
        if isinstance(cache, dict):
            cache.clear()
    window = dialog.window
    if dialog.metered_panel is not None and hasattr(dialog.metered_panel, "_bump_metered_test_seq"):
        dialog.metered_panel._bump_metered_test_seq()
    if window is not None and window.winfo_exists():
        for attr in ("_rebuild_after", "_account_select_after", "_metered_rebuild_after", "_plan_test_after"):
            token = getattr(dialog, attr, None)
            if token is not None:
                try:
                    window.after_cancel(token)
                except tk.TclError:
                    pass
                setattr(dialog, attr, None)
        if not embedded:
            motion_tk.cancel_window_fade(window)
            window._geometry.flush()
            window.destroy()
    if embedded and container is not None and container.winfo_exists():
        for child in list(container.winfo_children()):
            child.destroy()
    dialog.window = None
    dialog.container = None
    dialog._embedded = False
    dialog.body = None
    dialog.pages = {}
    dialog._built_pages.clear()
    dialog.metered_panel = None
    dialog.claude_panel = None
    dialog.codex_panel = None
    dialog._rebuild_after = None
    dialog._account_select_after = None
    dialog._plan_test_after = None
    dialog._rebuild_pending = None
    if original is not None and app.theme_mode != original and not getattr(app, "_closing", False):
        app.theme_ctrl._set_theme(original)
    if embedded:
        if return_to_overview and getattr(app, "_active_view", None) == "settings":
            app.popup_ctrl._show_main_view("overview")
        return
    if app.popup is not None and app.popup.winfo_viewable():
        app.popup.focus_set()
