"""Unified hookup source bar (Entry B) and MiMo safe reuse helpers for macOS AppKit."""
from __future__ import annotations

from typing import Any

from ..core import claude_code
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


def _current_provider(ui: Any) -> str:
    tid = getattr(ui, "hookup_target", "claude")
    if tid == "claude":
        return str(getattr(ui, "claude_provider", "") or "")
    if tid == "codex":
        return str(getattr(ui, "codex_provider", "") or "")
    return str(getattr(ui, "hookup_provider", {}).get(tid, "") or "")


def _current_url(ui: Any) -> str:
    url_k = _URL_KEYS.get(getattr(ui, "hookup_target", "claude"), "hookup_base_url")
    fields = getattr(ui, "fields", {})
    return str(fields[url_k].stringValue()).strip() if url_k in fields else ""


def active_hookup_account_id(ui: Any, provider: str, settings: Any = None) -> str | None:
    aid = getattr(ui, "_active_hookup_account_id", None)
    if not aid:
        return None
    cur = settings if settings is not None else getattr(ui, "_settings_current", None)
    if cur is None and hasattr(ui, "storage"):
        try:
            cur = ui.storage.load_settings()
        except Exception:
            cur = None
    return _hp.resolve_scoped_hookup_account_id(cur, provider, aid)


def _clear_hookup_key_drafts(ui: Any) -> None:
    for attr in ("claude_ctrl", "hookup_ctrl"):
        ctrl = getattr(ui, attr, None)
        if ctrl is not None and hasattr(ctrl, "clear_settings_key_drafts"):
            ctrl.clear_settings_key_drafts()


def bind_mimo_url_observer(ui: Any, field: Any) -> None:
    if field is not None and hasattr(field, "setDelegate_") and getattr(ui, "actions", None) is not None:
        field.setDelegate_(ui.actions)


def hookup_source_key_views(ui: Any) -> list[Any]:
    views: list[Any] = []
    if (popup := getattr(ui, "hookup_source_popup", None)) is not None:
        views.append(popup)
    if (sw := getattr(ui, "hookup_mimo_reuse_switch", None)) is not None:
        views.append(sw)
    return views


def _load_inf(ui: Any, provider: str, account_id: str | None = None) -> str | None:
    fn = getattr(_sc, "load_inference_key_scoped_cached", None)
    return fn(ui, provider, account_id) if fn else _sc.cached_cred_get(ui, ("inference_key", provider), lambda: ui.storage.load_inference_key(provider))


def clear_hookup_source_secrets(ui: Any) -> None:
    import AppKit as A
    ui._mimo_candidate_key, ui._mimo_reuse_checked = None, False
    if (sw := getattr(ui, "hookup_mimo_reuse_switch", None)) is not None and hasattr(sw, "setState_"):
        sw.setState_(A.NSControlStateValueOff)


def reset_hookup_source_state(ui: Any, *, clear_key_drafts: bool = False) -> None:
    had_scoped = getattr(ui, "_active_hookup_account_id", None) is not None
    ui._selected_hookup_source_id = "manual"
    ui._active_hookup_account_id = None
    ui._active_hookup_plan_type = ""
    clear_hookup_source_secrets(ui)
    if clear_key_drafts or had_scoped:
        _clear_hookup_key_drafts(ui)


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


def _sync_plan_popup_and_catalog(ui: Any, tid: str, preset: _hp.HookupPreset) -> None:
    spec = get_provider(preset.provider)
    url = preset.base_url
    if tid == "claude":
        if (ap := getattr(ui, "ark_plan_popup", None)) is not None and preset.provider == "volcengine":
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            ap.selectItemAtIndex_(urls.index(url) if url in urls else 0)
        opts_m = ui.claude_ctrl._effective_claude_options(preset.provider, base_url=url)
        ui.claude_ctrl._apply_catalog_options(opts_m)
        txt, tone = ui.claude_ctrl._catalog_status_for(preset.provider, base_url=url)
        ui.claude_ctrl._set_catalog_status(preset.provider, txt, tone, base_url=url)
    elif tid == "codex":
        if (cp := getattr(ui, "codex_plan_popup", None)) is not None and (presets := _hp.PLAN_ENDPOINT_PRESETS.get(preset.provider)):
            sel = next((i for i, (_, pk) in enumerate(presets) if pk and ((preset.plan_type and pk == preset.plan_type) or (url and url == spec.default_codex_base_url(preset.region, pk)))), 0)
            cp.selectItemAtIndex_(sel)
        cctrl = ui.codex_ctrl._codex_ctrl()
        ui.codex_ctrl._apply_codex_popup_options(cctrl.effective_codex_options(preset.provider, base_url=url))
        txt, tone = cctrl.catalog_status_for(preset.provider, base_url=url)
        ui.codex_ctrl._set_codex_catalog_status(preset.provider, txt, tone, base_url=url)
    elif tid in GENERIC_HOOKUP_TARGET_IDS:
        mode = ui.hookup_ctrl._selected_api_mode(tid)
        if (hp := getattr(ui, "hookup_plan_popup", None)) is not None and (presets := _hp.PLAN_ENDPOINT_PRESETS.get(preset.provider)):
            sel = next((i for i, (_, pk) in enumerate(presets) if pk and ((preset.plan_type and pk == preset.plan_type) or (url and url == spec.default_hookup_base_url(preset.region, api_mode=mode, plan_type=pk)))), 0)
            hp.selectItemAtIndex_(sel)
        opts_m = ui.hookup_ctrl._state_for(tid).effective_options(preset.provider, base_url=url, api_mode=mode, target_id=tid)
        ui.hookup_ctrl._apply_catalog_options(opts_m)
        txt, tone = ui.hookup_ctrl.catalog_status_for(tid, preset.provider, base_url=url, api_mode=mode)
        ui.hookup_ctrl._set_status(txt, tone)


def handle_hookup_source_change(ui: Any) -> None:
    popup, opts = getattr(ui, "hookup_source_popup", None), getattr(ui, "_hookup_source_options", ())
    if popup is None or not opts or not 0 <= int(popup.indexOfSelectedItem()) < len(opts):
        return
    opt, tid = opts[int(popup.indexOfSelectedItem())], getattr(ui, "hookup_target", "claude")
    prev_aid = getattr(ui, "_active_hookup_account_id", None)
    ui._selected_hookup_source_id, ui._active_hookup_account_id, ui._active_hookup_plan_type = opt.source_id, (opt.account_id if opt.kind == "plan" else None), (opt.plan_type if opt.kind == "plan" else "")
    clear_hookup_source_secrets(ui)
    if prev_aid != ui._active_hookup_account_id or opt.kind == "plan":
        _clear_hookup_key_drafts(ui)
    if opt.kind == "metered_proxy":
        (ui.claude_ctrl.fill_claude_metered_proxy if tid == "claude" else (ui.codex_ctrl.fill_codex_metered_proxy if tid == "codex" else ui.hookup_ctrl.fill_metered_proxy))(preferred_account_id=opt.account_id)
        return
    current = ui.storage.load_settings()
    if opt.kind != "plan" or not opt.provider:
        if prev_aid is not None and (cur_p := _current_provider(ui)):
            ui.claude_ctrl._build_claude_page(cur_p, current)
            if ui.settings_page == "claude":
                ui.settings_ctrl.show_settings_page("claude")
        return
    mode = ui.hookup_ctrl._selected_api_mode(tid) if tid in GENERIC_HOOKUP_TARGET_IDS else ""
    preset = _hp.derive_hookup_preset(tid, opt, settings=current, plan_states=plan_states_from_ui(ui), api_mode=mode, proxy_token=resolve_running_proxy_token(ui))
    (ui.claude_regions if tid == "claude" else (ui.codex_regions if tid == "codex" else ui.hookup_regions))[preset.provider if tid in ("claude", "codex") else (tid, preset.provider)] = preset.region
    ui.claude_ctrl._build_claude_page(preset.provider, current)
    if ui.settings_page == "claude":
        ui.settings_ctrl.show_settings_page("claude")
    url_k, key_k = _URL_KEYS.get(tid, "hookup_base_url"), _KEY_KEYS.get(tid, "hookup_api_key")
    if preset.base_url and url_k in ui.fields:
        ui.fields[url_k].setStringValue_(preset.base_url)
    if tid == "codex" and preset.wire_api and getattr(ui, "codex_wire_popup", None) is not None:
        ui.codex_wire_popup.selectItemAtIndex_(1 if preset.wire_api == "chat" else 0)
    if preset.base_url:
        _sync_plan_popup_and_catalog(ui, tid, preset)
    sync_mimo_reuse_for_current_url(ui)
    scoped_aid = active_hookup_account_id(ui, preset.provider, current)
    if preset.key_hint and not _load_inf(ui, preset.provider, scoped_aid):
        ui.settings_ctrl.focus_settings_field(key_k)


def toggle_mimo_reuse(ui: Any) -> None:
    import AppKit as A
    sw = getattr(ui, "hookup_mimo_reuse_switch", None)
    checked = bool(sw is not None and sw.state() == A.NSControlStateValueOn)
    if not checked:
        clear_hookup_source_secrets(ui)
        return
    if _current_provider(ui) != PROVIDER_XIAOMI_MIMO or not _hp.is_mimo_official_token_plan_url(_current_url(ui)):
        sync_mimo_reuse_for_current_url(ui)
        return
    key = _hp.load_reusable_mimo_key(ui.storage, active_hookup_account_id(ui, PROVIDER_XIAOMI_MIMO) or "")
    if not key:
        clear_hookup_source_secrets(ui)
        return
    ui._mimo_reuse_checked = True
    ui._mimo_candidate_key = key


def sync_mimo_reuse_for_current_url(ui: Any) -> None:
    sw = getattr(ui, "hookup_mimo_reuse_switch", None)
    if sw is None:
        return
    allowed = _current_provider(ui) == PROVIDER_XIAOMI_MIMO and _hp.is_mimo_official_token_plan_url(_current_url(ui))
    if hasattr(sw, "setEnabled_"):
        sw.setEnabled_(allowed)
    if hasattr(sw, "setHidden_"):
        sw.setHidden_(not allowed)
    if not allowed:
        clear_hookup_source_secrets(ui)


def resolve_mimo_reuse(ui: Any, base_url: str, *, provider: str | None = None) -> tuple[str | None, str]:
    cur_prov = provider if provider is not None else _current_provider(ui)
    if cur_prov != PROVIDER_XIAOMI_MIMO or not getattr(ui, "_mimo_reuse_checked", False) or not _hp.is_mimo_official_token_plan_url(base_url):
        return None, ""
    key = getattr(ui, "_mimo_candidate_key", None) or _hp.load_reusable_mimo_key(ui.storage, active_hookup_account_id(ui, PROVIDER_XIAOMI_MIMO) or "")
    return (key, _hp.mimo_reuse_confirm_line(getattr(ui, "_mimo_account_label", ""), base_url)) if _hp.is_reusable_mimo_monitor_key(key) else (None, "")


def apply_plan_to_hookup(ui: Any, account: Any, target_id: str, *, snapshot: Any = None) -> None:
    if (res := _hp.resolve_plan_push(account, target_id, plan_states_from_ui(ui), snapshot=snapshot)) is None:
        return
    prov, aid, pt, sid = res
    ui.settings_ctrl.open_settings("claude")
    ui.hookup_target, ui._selected_hookup_source_id, ui._active_hookup_account_id, ui._active_hookup_plan_type = target_id, sid, aid or None, pt
    setattr(ui, "hookup_provider", {**getattr(ui, "hookup_provider", {}), target_id: prov}) if target_id in GENERIC_HOOKUP_TARGET_IDS else setattr(ui, "claude_provider" if target_id == "claude" else "codex_provider", prov)
    ui.claude_ctrl._build_claude_page(prov, ui.storage.load_settings())
    ui.settings_ctrl.show_settings_page("claude")
    if (popup := getattr(ui, "hookup_source_popup", None)) is not None and (opts := getattr(ui, "_hookup_source_options", ())):
        popup.selectItemAtIndex_(next((i for i, o in enumerate(opts) if o.source_id == sid), 0))
        handle_hookup_source_change(ui)
