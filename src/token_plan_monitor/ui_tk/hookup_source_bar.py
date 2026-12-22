"""Unified hookup source bar (Entry B) and plan push menu (Entry A) for Windows Tk."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from ..core import hookup_presets as _hp
from ..core.hookup_targets import HOOKUP_TARGET_ORDER, HOOKUP_TARGETS
from ..core.models import PROVIDER_XIAOMI_MIMO
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from .popup_menu import FloatingMenu, MenuAction
from .tk_select import FluentSelect


def plan_states_from_app(app: Any) -> tuple[Any, ...]:
    return _hp.collect_plan_states(getattr(app, "_state", None), getattr(app, "_multi_state", None))


def active_hookup_account_id(dialog: Any, provider: str, settings: Any = None) -> str | None:
    if dialog is None:
        return None
    aid = getattr(dialog, "_active_hookup_account_id", None)
    if not aid:
        return None
    cur = settings if settings is not None else getattr(dialog, "settings", None)
    if cur is None and hasattr(getattr(dialog, "app", None), "storage"):
        try:
            cur = dialog.app.storage.load_settings()
        except Exception:
            cur = None
    return _hp.resolve_scoped_hookup_account_id(cur, provider, aid)


def _clear_hookup_key_drafts(app: Any) -> None:
    for attr in ("claude_ctrl", "hookup_ctrl"):
        ctrl = getattr(app, attr, None)
        if ctrl is not None and hasattr(ctrl, "clear_settings_key_drafts"):
            ctrl.clear_settings_key_drafts()


def reset_hookup_source_state(dialog: Any, *, clear_key_drafts: bool = False) -> None:
    if dialog is None:
        return
    had_scoped = getattr(dialog, "_active_hookup_account_id", None) is not None
    dialog._selected_hookup_source_id = "manual"
    dialog._active_hookup_account_id = None
    dialog._active_hookup_plan_type = ""
    if (bar := getattr(dialog, "hookup_source_bar", None)) is not None:
        bar.clear_secrets()
    if clear_key_drafts or had_scoped:
        _clear_hookup_key_drafts(getattr(dialog, "app", None))


def open_hookup_target_menu(app: Any, anchor: tk.Misc, on_pick: Callable[[str], None]) -> FloatingMenu | None:
    if (root := getattr(app, "root", None)) is None:
        return None

    def _make_cmd(tid: str) -> Callable[[], None]:
        return lambda: on_pick(tid)

    items = [MenuAction(HOOKUP_TARGETS[t].display_name, _make_cmd(t), brand_icon=HOOKUP_TARGETS[t].brand_icon) for t in HOOKUP_TARGET_ORDER]
    menu = FloatingMenu(root, colors=app.colors, font_family=app.font_family, items=items, min_width=176, max_width=220)
    try:
        x, y = anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height()
    except tk.TclError:
        x, y = root.winfo_pointerx(), root.winfo_pointery()
    menu.popup(x, y, align_x="left", align_y="below")
    return menu


def apply_plan_to_hookup(app: Any, account: Any, target_id: str, *, snapshot: Any = None) -> None:
    if (res := _hp.resolve_plan_push(account, target_id, plan_states_from_app(app), snapshot=snapshot)) is None:
        return
    prov, aid, pt, sid = res
    app.open_settings("claude")
    if (dialog := getattr(app, "_settings_dialog", None)) is None:
        return
    dialog.hookup_target, dialog._selected_hookup_source_id, dialog._active_hookup_account_id, dialog._active_hookup_plan_type = target_id, sid, aid or None, pt
    dialog._build_claude(prov)
    if (bar := getattr(dialog, "hookup_source_bar", None)) is not None:
        bar.select_source_id(sid, apply_now=True)


class HookupSourceBar:
    """Compact Row 2 source selector + inline key hint + MiMo safe monitor-key reuse."""

    def __init__(self, dialog: Any, parent: tk.Misc, target_id: str, *, label_minsize: int, on_apply: Callable[[_hp.HookupSourceOption, _hp.HookupPreset], None]) -> None:
        self.dialog, self.app, self.target_id, self._on_apply = dialog, dialog.app, target_id, on_apply
        self._mimo_candidate_key: str | None = None
        self._mimo_account_label = ""
        m = getattr(self.app, "_metered_state", None)
        self.options = _hp.build_hookup_sources(dialog.settings, plan_states=plan_states_from_app(self.app), metered_accounts=_hp.metered_source_infos_from_state(m, excluded_ids=LOCAL_LOG_ACCOUNT_IDS), proxy_running=bool(getattr(m, "proxy_running", False)))
        self.visible, px = len(self.options) > 1, self.app.px
        self.row_frame = ttk.Frame(parent, style="Card.TFrame")
        self.row_frame.columnconfigure(0, minsize=label_minsize)
        self.row_frame.columnconfigure(1, weight=1)
        ttk.Label(self.row_frame, text="配置来源", style="CardFieldLabel.TLabel").grid(row=0, column=0, sticky="w", padx=(0, px(8)))
        sel = next((i for i, o in enumerate(self.options) if o.source_id == getattr(dialog, "_selected_hookup_source_id", "manual")), 0)
        self.active_option = self.options[sel]
        self.source_var = tk.StringVar(dialog.window, self.active_option.label)
        self.select = FluentSelect(self.row_frame, self.app.colors, self.app.font_family, textvariable=self.source_var, state="readonly", values=[o.label for o in self.options], icons=[o.icon_id for o in self.options], icon_size=14, bg_key="card")
        self.select.current(sel)
        self.select.bind("<<ComboboxSelected>>", lambda _e: self.select_source_id(self.options[self.select.current()].source_id, apply_now=True) if 0 <= self.select.current() < len(self.options) else None)
        self.select.grid(row=0, column=1, sticky="ew")
        self.hint_label = ttk.Label(parent, text="", style="CardCaption.TLabel", wraplength=px(440), justify="left")
        self.mimo_reuse_var = tk.BooleanVar(dialog.window, False)
        self.mimo_reuse_check = ttk.Checkbutton(parent, text=_hp.MIMO_REUSE_CHECKBOX_LABEL, variable=self.mimo_reuse_var, style="Card.TCheckbutton", command=self._on_mimo_toggle)
        if self.visible:
            self.row_frame.grid(row=1, column=0, sticky="ew", pady=(px(6), px(2)))
        self._refresh_inline_guidance(self.active_option, "")

    def _current_provider(self) -> str:
        tid = getattr(self.dialog, "hookup_target", self.target_id)
        if tid == "claude":
            return str(getattr(self.dialog, "claude_provider", "") or "")
        if tid == "codex":
            return str(getattr(self.dialog, "codex_provider", "") or "")
        return str(getattr(self.dialog, "hookup_provider", {}).get(tid, "") or "")

    def _current_url(self) -> str:
        tid = getattr(self.dialog, "hookup_target", self.target_id)
        url_k = "base_url" if tid == "claude" else ("codex_base_url" if tid == "codex" else "hookup_base_url")
        ent = getattr(self.dialog, "entries", {}).get(url_k)
        return ent.get().strip() if ent is not None and ent.winfo_exists() else ""

    def select_source_id(self, source_id: str, *, apply_now: bool = False) -> None:
        idx = next((i for i, o in enumerate(self.options) if o.source_id == source_id), 0)
        opt = self.active_option = self.options[idx]
        prev_aid = getattr(self.dialog, "_active_hookup_account_id", None)
        self.dialog._selected_hookup_source_id, self.dialog._active_hookup_account_id, self.dialog._active_hookup_plan_type = opt.source_id, (opt.account_id if opt.kind == "plan" else None), (opt.plan_type if opt.kind == "plan" else "")
        if self.select.winfo_exists():
            self.select.current(idx)
        self.clear_secrets()
        if prev_aid != self.dialog._active_hookup_account_id or opt.kind == "plan":
            _clear_hookup_key_drafts(self.app)
        m, panel = getattr(self.app, "_metered_state", None), getattr(self.dialog, "hookup_panel", None)
        tok = getattr(m, "proxy_token", None) or (self.app.metered_monitor.get_proxy_token() if getattr(self.app, "metered_monitor", None) else "")
        mode = panel.selected_api_mode() if panel is not None and hasattr(panel, "selected_api_mode") else ""
        preset = _hp.derive_hookup_preset(self.target_id, opt, settings=self.dialog.settings, plan_states=plan_states_from_app(self.app), api_mode=mode, proxy_running=bool(getattr(m, "proxy_running", False)), proxy_port=getattr(m, "proxy_port", None), proxy_token=str(tok or ""))
        self._refresh_inline_guidance(opt, preset.base_url, key_hint=preset.key_hint)
        if apply_now and (opt.kind != "manual" or prev_aid is not None):
            self._on_apply(opt, preset)

    def _refresh_inline_guidance(self, opt: _hp.HookupSourceOption, base_url: str, *, key_hint: str | None = None) -> None:
        self.hint_label.grid_remove()
        self.mimo_reuse_check.grid_remove()
        if opt.kind != "plan":
            return
        if opt.provider == PROVIDER_XIAOMI_MIMO:
            self._mimo_account_label = opt.account_label or get_provider(opt.provider).label
            if _hp.is_mimo_official_token_plan_url(base_url) and _hp.load_reusable_mimo_key(self.app.storage, opt.account_id):
                self.mimo_reuse_check.grid(row=2, column=0, sticky="w", pady=(self.app.px(4), 0))
            else:
                self.clear_secrets()
        elif hint := (key_hint if key_hint is not None else _hp.derive_hookup_preset(self.target_id, opt, settings=self.dialog.settings).key_hint):
            self.hint_label.configure(text=hint)
            self.hint_label.grid(row=2, column=0, sticky="w", pady=(self.app.px(4), 0))

    def _on_mimo_toggle(self) -> None:
        if (
            self.mimo_reuse_var.get()
            and self.active_option.kind == "plan"
            and self.active_option.provider == PROVIDER_XIAOMI_MIMO
            and self._current_provider() == PROVIDER_XIAOMI_MIMO
            and _hp.is_mimo_official_token_plan_url(self._current_url())
        ):
            self._mimo_candidate_key = _hp.load_reusable_mimo_key(self.app.storage, active_hookup_account_id(self.dialog, PROVIDER_XIAOMI_MIMO) or "")
        else:
            self._mimo_candidate_key = None
        if self.mimo_reuse_var.get() and not self._mimo_candidate_key:
            self.mimo_reuse_var.set(False)

    def sync_base_url(self, base_url: str) -> None:
        if self.active_option.kind == "plan" and self.active_option.provider == PROVIDER_XIAOMI_MIMO:
            self._refresh_inline_guidance(self.active_option, base_url)

    def resolve_mimo_reuse(self, base_url: str, *, provider: str | None = None) -> tuple[str | None, str]:
        cur_prov = provider if provider is not None else self._current_provider()
        if (
            cur_prov != PROVIDER_XIAOMI_MIMO
            or self.active_option.kind != "plan"
            or self.active_option.provider != PROVIDER_XIAOMI_MIMO
            or not self.mimo_reuse_var.get()
            or not _hp.is_mimo_official_token_plan_url(base_url)
        ):
            return None, ""
        key = self._mimo_candidate_key or _hp.load_reusable_mimo_key(self.app.storage, active_hookup_account_id(self.dialog, PROVIDER_XIAOMI_MIMO) or "")
        return (key, _hp.mimo_reuse_confirm_line(self._mimo_account_label, base_url)) if _hp.is_reusable_mimo_monitor_key(key) else (None, "")

    def clear_secrets(self) -> None:
        self._mimo_candidate_key = None
        if getattr(self, "mimo_reuse_var", None) is not None:
            self.mimo_reuse_var.set(False)
