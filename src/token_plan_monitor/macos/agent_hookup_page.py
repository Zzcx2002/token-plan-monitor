"""Declarative multi-CLI target switcher and generic hookup page for macOS SettingsWindow."""
from __future__ import annotations

from typing import Any

import AppKit as A
import Foundation as F
import objc

from ..core.brand_icons import model_brand_icon, provider_brand_icon
from ..core.hookup_presets import PLAN_ENDPOINT_PRESETS as HOOKUP_PLAN_PRESETS
from ..core.hookup_presets import collect_plan_states, resolve_account_region, resolve_active_plan_type
from ..core.hookup_targets import (
    GENERIC_HOOKUP_TARGET_IDS,
    HOOKUP_TARGET_ORDER,
    HOOKUP_TARGETS,
    get_hookup_target,
)
from ..core.model_display import format_model_option_label
from ..core.models import QueryError
from ..providers import HOOKUP_PROVIDERS, get_provider
from . import theme as T
from .controls import KeyboardSegments, StatusPill
from .hookup_source_bar import active_hookup_account_id, bind_mimo_url_observer, hookup_source_key_views
from .settings_cache import cached_cred_get
from .widgets import (
    SECONDARY,
    _pin_right,
    _stretch,
    button,
    end_group,
    form_row,
    group_title,
    popup_kv_row,
    rect,
    set_popup_titles,
    text_label,
)

HOOKUP_EFFORTS: tuple[str, ...] = ("", "low", "medium", "high")
HOOKUP_EFFORT_LABELS: tuple[str, ...] = ("默认", "low", "medium", "high")


class HookupTargetPopUp(A.NSPopUpButton):
    """NSPopUpButton with NSSegmentedControl compatibility shim for existing preview checks."""

    @objc.python_method
    def selectedSegment(self):
        return self.indexOfSelectedItem()

    @objc.python_method
    def setSelectedSegment_(self, index):
        self.selectItemAtIndex_(int(index))


def confirm_hookup_alert(
    ui: Any,
    lines: list[str] | tuple[str, ...],
    *,
    title: str,
    confirm_title: str = "确认写入",
) -> bool:
    override = getattr(ui, "_confirm_override", None)
    if override is not None:
        return bool(override(list(lines))) if callable(override) else bool(override)
    box = A.NSAlert.alloc().init()
    box.setMessageText_(title)
    box.setInformativeText_("\n".join(lines))
    box.addButtonWithTitle_(confirm_title)
    box.addButtonWithTitle_("取消")
    box.setAlertStyle_(A.NSAlertStyleWarning)
    return box.runModal() == A.NSAlertFirstButtonReturn


def hookup_save_button_meta(ui: Any) -> tuple[str, str]:
    target = getattr(ui, "hookup_target", "claude")
    if target == "codex":
        return ("写入 Codex 配置", "apply-codex")
    if target in GENERIC_HOOKUP_TARGET_IDS:
        spec = get_hookup_target(target)
        return (spec.apply_button_title, "apply-hookup")
    return ("写入 Claude 配置", "apply-claude")


def build_hookup_target_switcher(ui: Any, body: Any, field_width: float, target: str) -> tuple[Any, float]:
    """Build compact Row 1: 104pt '目标 CLI' label + 16px brand-icon popup + right StatusPill (0=claude..3=openclaw)."""
    specs = [HOOKUP_TARGETS[tid] for tid in HOOKUP_TARGET_ORDER]
    titles = [spec.display_name for spec in specs]
    icons = [spec.brand_icon for spec in specs]
    sel_idx = HOOKUP_TARGET_ORDER.index(target) if target in HOOKUP_TARGET_ORDER else 0

    lbl_w = 104.0
    text_label(body, "目标 CLI", T.PAGE_INSET, 17, lbl_w - 6.0, role="body")
    pill = StatusPill.alloc().initWithFrame_(rect(T.PAGE_INSET, 16, 80, 20))
    badge_text, badge_tone = (
        ui.hookup_ctrl.target_status_badge(target)
        if hasattr(ui, "hookup_ctrl")
        else ("本地配置", "neutral")
    )
    pill_w = float(pill.set_status(badge_text, badge_tone))
    pill.setFrame_(rect(T.PAGE_INSET + field_width - pill_w, 16, pill_w, 20))
    _pin_right(pill)
    body.addSubview_(pill)

    popup_w = max(140.0, field_width - lbl_w - pill_w - 10.0)
    popup = HookupTargetPopUp.alloc().initWithFrame_pullsDown_(rect(T.PAGE_INSET + lbl_w, 12, popup_w, 28), False)
    set_popup_titles(popup, titles, selected_index=sel_idx, icon_ids=icons, icon_size=16.0)
    popup.setFont_(T.font("body"))
    popup.setAccessibilityLabel_("目标 CLI")
    popup.setTarget_(ui.actions)
    popup.setAction_("menuAction:")
    popup.setIdentifier_("hookup-target")
    _stretch(popup)
    body.addSubview_(popup)

    ui.hookup_target_segments = popup
    ui.hookup_target_popup = popup
    ui.hookup_target_pill = pill
    return popup, 46.0


def build_generic_hookup_page(
    ctrl: Any,
    target_id: str,
    provider: str,
    current: Any,
    body: Any,
    width: float,
    field_width: float,
    top_y: float,
) -> None:
    """Render fixed 4-section declarative hookup form for Hermes or OpenClaw on macOS."""
    ui = ctrl.ui
    target = get_hookup_target(target_id)
    if provider not in target.supported_providers:
        provider = target.supported_providers[0]
    spec = get_provider(provider)
    ui.hookup_provider = getattr(ui, "hookup_provider", {})
    ui.hookup_regions = getattr(ui, "hookup_regions", {})
    ui.hookup_provider[target_id] = provider
    state = ctrl._state_for(target_id)
    active_aid = active_hookup_account_id(ui, provider, current)
    try:
        def _load_key() -> str | None:
            if active_aid:
                try:
                    return ui.storage.load_inference_key(provider, account_id=active_aid)
                except TypeError:
                    return ui.storage.load_inference_key(provider)
            return ui.storage.load_inference_key(provider)

        ckey = ("inference_key", provider, active_aid) if active_aid else ("inference_key", provider)
        ui.hookup_inference_key = cached_cred_get(ui, ckey, _load_key)
    except QueryError as exc:
        ui.hookup_inference_key = None
        ui.settings_messages["claude"] = (exc.message, "error")

    region = ui.hookup_regions.get(
        (target_id, provider), resolve_account_region(current, provider, account_id=active_aid)
    )
    seed = state.seed(provider, target_id=target_id)
    if not seed["base_url"]:
        pt = resolve_active_plan_type(
            provider, collect_plan_states(getattr(ui, "state", None), getattr(ui, "multi_state", None)),
            account_id=active_aid, explicit_plan_type=getattr(ui, "_active_hookup_plan_type", ""),
        )
        seed["base_url"] = spec.default_hookup_base_url(region, api_mode=seed["api_mode"], plan_type=pt)
    options = state.effective_options(provider, base_url=seed["base_url"], api_mode=seed["api_mode"], target_id=target_id)
    ui._hookup_options = options
    key_views: list[Any] = []
    if getattr(ui, "hookup_target_segments", None) is not None:
        key_views.append(ui.hookup_target_segments)
    key_views.extend(hookup_source_key_views(ui))

    # Section 2: L1 Core (Provider, Plan Preset, Model, Base URL, API Key, Restore)
    card_start = group_title(body, f"{target.display_name} 服务商与模型", top_y, field_width)
    y = card_start + T.CARD_PAD
    prov_idx = next((i for i, p in enumerate(HOOKUP_PROVIDERS) if p.id == provider), 0)
    y, prov_popup = popup_kv_row(
        body, "服务商", y, field_width,
        [p.label for p in HOOKUP_PROVIDERS], prov_idx,
        accessibility=f"{target.display_name} 服务商",
        icon_ids=[p.brand_icon for p in HOOKUP_PROVIDERS],
    )
    prov_popup.setTarget_(ui.actions)
    prov_popup.setAction_("menuAction:")
    prov_popup.setIdentifier_("hookup-provider")
    ui.hookup_provider_popup = prov_popup
    key_views.append(prov_popup)
    y += T.ROW_GAP

    presets = HOOKUP_PLAN_PRESETS.get(provider)
    ui.hookup_plan_popup = None
    if presets:
        prov_icon = provider_brand_icon(provider)
        sel_preset = next((i for i, (_t, pk) in enumerate(presets) if pk and seed["base_url"] and seed["base_url"] == spec.default_hookup_base_url(region, api_mode=seed["api_mode"], plan_type=pk)), 0)
        y, plan_popup = popup_kv_row(
            body, "套餐端点预设", y, field_width,
            [t for t, _ in presets], sel_preset,
            icon_ids=[prov_icon if k else None for _, k in presets],
        )
        plan_popup.setTarget_(ui.actions)
        plan_popup.setAction_("menuAction:")
        plan_popup.setIdentifier_("hookup-plan")
        ui.hookup_plan_popup = plan_popup
        key_views.append(plan_popup)
        y += T.ROW_GAP

    model_titles = [format_model_option_label(o.id, o.label) for o in options]
    model_icons = [model_brand_icon(o.id) for o in options]
    sel_m = next((i for i, o in enumerate(options) if o.id == seed["model"]), 0) if options else 0
    refresh_w = 88.0
    m_popup = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
        rect(T.PAGE_INSET, y, field_width - refresh_w - 8.0, T.FIELD_HEIGHT), False
    )
    set_popup_titles(m_popup, model_titles or ["（无内置模型）"], selected_index=sel_m, icon_ids=model_icons or [None])
    m_popup.setFont_(T.font("body"))
    m_popup.setAccessibilityLabel_("目标模型")
    _stretch(m_popup)
    body.addSubview_(m_popup)
    ui.hookup_model_popup = m_popup
    refresh_btn = button(
        body, "刷新模型", T.PAGE_INSET + field_width - refresh_w, y, refresh_w,
        ui.actions, "refresh-hookup-models", bezel="recessed",
    )
    _pin_right(refresh_btn)
    ui.hookup_refresh_btn = refresh_btn
    key_views.extend((m_popup, refresh_btn))
    y += T.FIELD_HEIGHT + 6

    st_text, st_tone = ctrl.catalog_status_for(target_id, provider, base_url=seed["base_url"], api_mode=seed["api_mode"])
    st_lbl = _stretch(text_label(
        body, st_text, T.PAGE_INSET, y, field_width, role="detail",
        color=SECONDARY if st_tone == "neutral" else T.tone(st_tone),
    ))
    ui.hookup_status_label = st_lbl
    y += st_lbl.frame().size.height + T.ROW_GAP

    y, url_field, url_well = form_row(body, "接口 Base URL", seed["base_url"], False, y, field_width)
    bind_mimo_url_observer(ui, url_field)
    ui.fields["hookup_base_url"], ui.field_wells["hookup_base_url"] = url_field, url_well
    key_views.append(url_field)
    y += T.ROW_GAP

    key_title = "推理 API Key（已保存，留空保持不变）" if ctrl.stored_inference_key(target_id, provider) else "推理 API Key"
    y, key_field, key_well = form_row(body, key_title, "", True, y, field_width)
    ui.fields["hookup_api_key"], ui.field_wells["hookup_api_key"] = key_field, key_well
    key_views.append(key_field)
    y += T.ROW_GAP

    restore_btn = button(
        body, target.restore_button_title, T.PAGE_INSET, y, 152,
        ui.actions, "restore-hookup-default", bezel="recessed",
    )
    ui.hookup_restore_btn = restore_btn
    key_views.append(restore_btn)
    y = end_group(body, card_start, y + T.BUTTON_HEIGHT + T.ROW_GAP, width)

    # Section 3: L2 Collapsible Advanced Options
    adv_tags: list[str] = []
    if seed["custom_model"]:
        adv_tags.append("自定义模型")
    if seed["api_mode"] and seed["api_mode"] != target.default_api_mode:
        adv_tags.append(seed["api_mode"])
    if seed["reasoning_effort"]:
        adv_tags.append(seed["reasoning_effort"])
    if seed["auth_style"] != target.default_auth_style:
        adv_tags.append(seed["auth_style"])
    from .collapsible import CollapsibleSection, register_section

    adv_sec = CollapsibleSection(
        body, y, width, "高级选项",
        summary=" · ".join(adv_tags) if adv_tags else "默认",
        summary_tone="info" if adv_tags else "default",
        section_key=f"hookup:{target_id}:advanced",
        state_store=getattr(ui, "_section_expanded_state", None),
        page="claude", ctrl=ui.settings_ctrl,
    )
    ab, cw, ay = adv_sec.body_view, adv_sec.content_width, T.ROW_GAP
    adv_keys: list[Any] = []
    ay, cm_field, cm_well = form_row(ab, "自定义模型 ID（填写后优先）", seed["custom_model"], False, ay, cw)
    ui.fields["hookup_model"], ui.field_wells["hookup_model"] = cm_field, cm_well
    adv_keys.append(cm_field)
    ay += T.ROW_GAP

    ay, reg_field, reg_well = form_row(ab, "地域覆盖（Region）", region, False, ay, cw)
    ui.fields["hookup_region"], ui.field_wells["hookup_region"] = reg_field, reg_well
    adv_keys.append(reg_field)
    ay += T.ROW_GAP

    mode_ids = [m for m, _ in target.api_modes]
    mode_labels = [lbl for _, lbl in target.api_modes]
    mode_idx = mode_ids.index(seed["api_mode"]) if seed["api_mode"] in mode_ids else 0
    ay, mode_popup = popup_kv_row(ab, "API 协议模式", ay, cw, mode_labels, mode_idx)
    mode_popup.setTarget_(ui.actions)
    mode_popup.setAction_("menuAction:")
    mode_popup.setIdentifier_("hookup-api-mode")
    ui.hookup_api_mode_popup = mode_popup
    adv_keys.append(mode_popup)
    ay += T.ROW_GAP

    ui.hookup_effort_popup = None
    if target.supports_reasoning_effort:
        eff_idx = HOOKUP_EFFORTS.index(seed["reasoning_effort"]) if seed["reasoning_effort"] in HOOKUP_EFFORTS else 0
        ay, eff_popup = popup_kv_row(ab, "推理强度", ay, cw, list(HOOKUP_EFFORT_LABELS), eff_idx)
        ui.hookup_effort_popup = eff_popup
        adv_keys.append(eff_popup)
        ay += T.ROW_GAP

    auth_seg = KeyboardSegments.alloc().initWithFrame_(rect(T.PAGE_INSET, ay, cw, 26))
    auth_seg.setSegmentCount_(len(target.auth_styles))
    seg_w = round(cw / max(1, len(target.auth_styles)))
    for idx, (_ak, albl) in enumerate(target.auth_styles):
        auth_seg.setLabel_forSegment_(albl, idx)
        auth_seg.setWidth_forSegment_(seg_w if idx == 0 else cw - seg_w, idx)
    auth_seg.setSelectedSegment_(1 if seed["auth_style"] == "env_key" else 0)
    auth_seg.setTarget_(ui.actions)
    auth_seg.setAction_("menuAction:")
    auth_seg.setIdentifier_("hookup-auth-style")
    _stretch(auth_seg)
    ab.addSubview_(auth_seg)
    ui.hookup_auth_segments = auth_seg
    adv_keys.append(auth_seg)
    ay += 26 + T.ROW_GAP

    ay, env_field, env_well = form_row(ab, "环境变量名", seed["env_key"], False, ay, cw)
    ui.fields["hookup_env_key"], ui.field_wells["hookup_env_key"] = env_field, env_well
    adv_keys.append(env_field)
    ay += T.ROW_GAP

    if target.supports_local_proxy:
        proxy_btn = button(
            ab, "通过本地计量代理路由", T.PAGE_INSET, ay, 168,
            ui.actions, "use-metered-proxy-hookup", bezel="recessed",
        )
        ui.hookup_proxy_btn = proxy_btn
        adv_keys.append(proxy_btn)
        ay += T.BUTTON_HEIGHT + T.ROW_GAP

    path_lbl = _stretch(text_label(
        ab, f"目标路径：{ctrl.display_path(target_id)}", T.PAGE_INSET, ay, cw, role="detail", color=SECONDARY
    ))
    ay += path_lbl.frame().size.height + 4
    if target.reload_hint:
        hint_lbl = _stretch(text_label(ab, target.reload_hint, T.PAGE_INSET, ay, cw, role="detail", color=SECONDARY))
        ay += hint_lbl.frame().size.height + T.ROW_GAP
    adv_sec.key_views = adv_keys
    y = adv_sec.finish_body(ay) + T.GROUP_GAP
    register_section(body, adv_sec, ui=ui, fields=("hookup_model", "hookup_region", "hookup_env_key"))
    ui.hookup_advanced_section = adv_sec
    key_views.append(adv_sec.header_button)

    body.setFrameSize_(F.NSMakeSize(width, y))
    ui.settings_key_order["claude"] = key_views
    ctrl.sync_auth_style()
