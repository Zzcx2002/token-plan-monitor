"""Unified hookup source bar (Entry B) and MiMo safe reuse helpers for macOS AppKit."""
from __future__ import annotations

from typing import Any

from ..core import hookup_presets as _hp
from ..core.hookup_targets import GENERIC_HOOKUP_TARGET_IDS
from ..core.models import PROVIDER_XIAOMI_MIMO
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from . import settings_cache as _sc
from . import theme as T
from .controller_base import resolve_running_proxy_token

_URL_KEYS, _KEY_KEYS = {"claude": "base_url", "codex": "codex_base_url"}, {"claude": "api_key", "codex": "codex_api_key"}


def plan_states_from_ui(ui: Any) -> tuple[Any, ...]:
    return _hp.collect_plan_states(getattr(ui, "state", None), getattr(ui, "multi_state", None))


def _load_inf(ui: Any, provider: str, account_id: str | None = None) -> str | None:
    fn = getattr(_sc, "load_inference_key_scoped_cached", None)
    return fn(ui, provider, account_id) if fn else _sc.cached_cred_get(ui, ("inference_key", provider), lambda: ui.storage.load_inference_key(provider))


def clear_hookup_source_secrets(ui: Any) -> None:
    import AppKit as A
    ui._mimo_candidate_key, ui._mimo_reuse_checked = None, False
    if (sw := getattr(ui, "hookup_mimo_reuse_switch", None)) is not None and hasattr(sw, "setState_"):
        sw.setState_(A.NSControlStateValueOff)


def _bind_action(ctrl: Any, target: Any, ident: str) -> None:
    ctrl.setTarget_(target)
    ctrl.setAction_("menuAction:")
    ctrl.setIdentifier_(ident)


def build_hookup_source_bar(ui: Any, body: Any, field_width: float, y: float, current: Any, target_id: str) -> float:
    import AppKit as A

    from .widgets import SECONDARY, _stretch, checkbox, rect, set_popup_titles, text_label
    m = getattr(ui, "metered_state", None)
    opts = _hp.build_hookup_sources(current, plan_states=plan_states_from_ui(ui), metered_accounts=_hp.metered_source_infos_from_state(m, excluded_ids=LOCAL_LOG_ACCOUNT_IDS), proxy_running=bool(getattr(m, "proxy_running", False)))
    ui._hookup_source_options, ui.hookup_source_popup, ui.hookup_mimo_reuse_switch = opts, None, None
    if len(opts) <= 1:
        return y
    sel = next((i for i, o in enumerate(opts) if o.source_id == getattr(ui, "_selected_hookup_source_id", "manual")), 0)
    opt = opts[sel]
    text_label(body, "配置来源", T.PAGE_INSET, y + 5, 98.0, role="body")
    popup = _stretch(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(T.PAGE_INSET + 104.0, y, max(140.0, field_width - 104.0), T.FIELD_HEIGHT), False))
    set_popup_titles(popup, [o.label for o in opts], selected_index=sel, icon_ids=[o.icon_id for o in opts], icon_size=14.0)
    popup.setFont_(T.font("body"))
    popup.setAccessibilityLabel_("配置来源")
    _bind_action(popup, ui.actions, "hookup-source")
    body.addSubview_(popup)
    ui.hookup_source_popup, y = popup, y + T.FIELD_HEIGHT + 6.0
    if opt.kind == "plan" and opt.provider == PROVIDER_XIAOMI_MIMO:
        if _hp.is_mimo_official_token_plan_url(_hp.derive_hookup_preset(target_id, opt, settings=current, plan_states=plan_states_from_ui(ui)).base_url) and _hp.load_reusable_mimo_key(ui.storage, opt.account_id):
            sw, y = checkbox(body, _hp.MIMO_REUSE_CHECKBOX_LABEL, bool(getattr(ui, "_mimo_reuse_checked", False)), y, field_width)
            _bind_action(sw, ui.actions, "hookup-mimo-reuse")
            ui.hookup_mimo_reuse_switch, ui._mimo_account_label, y = sw, opt.account_label or get_provider(opt.provider).label, y + 4.0
    elif opt.kind == "plan":
        y += _stretch(text_label(body, _hp.AK_SK_INFERENCE_KEY_HINT, T.PAGE_INSET, y, field_width, role="caption", color=SECONDARY)).frame().size.height + 4.0
    return y


def handle_hookup_source_change(ui: Any) -> None:
    popup, opts = getattr(ui, "hookup_source_popup", None), getattr(ui, "_hookup_source_options", ())
    if popup is None or not opts or not 0 <= int(popup.indexOfSelectedItem()) < len(opts):
        return
    opt, tid = opts[int(popup.indexOfSelectedItem())], getattr(ui, "hookup_target", "claude")
    ui._selected_hookup_source_id, ui._active_hookup_account_id, ui._active_hookup_plan_type = opt.source_id, (opt.account_id if opt.kind == "plan" else None), (opt.plan_type if opt.kind == "plan" else "")
    clear_hookup_source_secrets(ui)
    if opt.kind == "metered_proxy":
        (ui.claude_ctrl.fill_claude_metered_proxy if tid == "claude" else (ui.codex_ctrl.fill_codex_metered_proxy if tid == "codex" else ui.hookup_ctrl.fill_metered_proxy))(preferred_account_id=opt.account_id)
        return
    if opt.kind != "plan" or not opt.provider:
        return
    current = ui.storage.load_settings()
    preset = _hp.derive_hookup_preset(tid, opt, settings=current, plan_states=plan_states_from_ui(ui), proxy_token=resolve_running_proxy_token(ui))
    (ui.claude_regions if tid == "claude" else (ui.codex_regions if tid == "codex" else ui.hookup_regions))[preset.provider if tid in ("claude", "codex") else (tid, preset.provider)] = preset.region
    ui.claude_ctrl._build_claude_page(preset.provider, current)
    if ui.settings_page == "claude":
        ui.settings_ctrl.show_settings_page("claude")
    url_k, key_k = _URL_KEYS.get(tid, "hookup_base_url"), _KEY_KEYS.get(tid, "hookup_api_key")
    if preset.base_url and url_k in ui.fields:
        ui.fields[url_k].setStringValue_(preset.base_url)
    if tid == "codex" and preset.wire_api and getattr(ui, "codex_wire_popup", None) is not None:
        ui.codex_wire_popup.selectItemAtIndex_(1 if preset.wire_api == "chat" else 0)
    if preset.key_hint and not _load_inf(ui, preset.provider, preset.account_id or None):
        ui.settings_ctrl.focus_settings_field(key_k)


def toggle_mimo_reuse(ui: Any) -> None:
    import AppKit as A
    sw = getattr(ui, "hookup_mimo_reuse_switch", None)
    ui._mimo_reuse_checked = bool(sw is not None and sw.state() == A.NSControlStateValueOn)
    ui._mimo_candidate_key = _hp.load_reusable_mimo_key(ui.storage, getattr(ui, "_active_hookup_account_id", "") or "") if ui._mimo_reuse_checked else None
    if ui._mimo_reuse_checked and not ui._mimo_candidate_key:
        clear_hookup_source_secrets(ui)


def sync_mimo_reuse_for_current_url(ui: Any) -> None:
    url_k = _URL_KEYS.get(getattr(ui, "hookup_target", "claude"), "hookup_base_url")
    if getattr(ui, "hookup_mimo_reuse_switch", None) is not None and not _hp.is_mimo_official_token_plan_url(str(ui.fields[url_k].stringValue()).strip() if url_k in getattr(ui, "fields", {}) else ""):
        clear_hookup_source_secrets(ui)


def resolve_mimo_reuse(ui: Any, base_url: str) -> tuple[str | None, str]:
    if not getattr(ui, "_mimo_reuse_checked", False) or not _hp.is_mimo_official_token_plan_url(base_url):
        return None, ""
    key = getattr(ui, "_mimo_candidate_key", None) or _hp.load_reusable_mimo_key(ui.storage, getattr(ui, "_active_hookup_account_id", "") or "")
    return (key, _hp.mimo_reuse_confirm_line(getattr(ui, "_mimo_account_label", ""), base_url)) if _hp.is_reusable_mimo_monitor_key(key) else (None, "")


def apply_plan_to_hookup(ui: Any, account: Any, target_id: str, *, snapshot: Any = None) -> None:
    if (res := _hp.resolve_plan_push(account, target_id, plan_states_from_ui(ui), snapshot=snapshot)) is None:
        return
    prov, aid, pt, sid = res
    ui.hookup_target, ui._selected_hookup_source_id, ui._active_hookup_account_id, ui._active_hookup_plan_type = target_id, sid, aid or None, pt
    setattr(ui, "hookup_provider", {**getattr(ui, "hookup_provider", {}), target_id: prov}) if target_id in GENERIC_HOOKUP_TARGET_IDS else setattr(ui, "claude_provider" if target_id == "claude" else "codex_provider", prov)
    ui.settings_ctrl.open_settings("claude")
    ui.claude_ctrl._build_claude_page(prov, ui.storage.load_settings())
    ui.settings_ctrl.show_settings_page("claude")
    if (popup := getattr(ui, "hookup_source_popup", None)) is not None and (opts := getattr(ui, "_hookup_source_options", ())):
        popup.selectItemAtIndex_(next((i for i, o in enumerate(opts) if o.source_id == sid), 0))
        handle_hookup_source_change(ui)
