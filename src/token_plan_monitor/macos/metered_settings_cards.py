"""Pipeline, FX, and custom-pricing card builders for macOS MeteredSettingsController."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import AppKit as A
import Foundation as F

from ..core.brand_icons import metered_account_brand_icon, model_brand_icon, provider_brand_icon
from ..core.models import QueryError
from ..metered.log_sources import LOG_SOURCES
from ..metered.models import MeteredAccountConfig, MeteredPreferences, decimal_to_str, parse_decimal
from ..metered.presentation import build_metered_proxy_url
from ..metered.providers import METERED_PROVIDERS, get_metered_provider
from . import brand_icons as _brand_icons
from . import theme as T
from . import widgets as _widgets
from .brand_icons import add_brand_icon, set_popup_brand_icons
from .collapsible import CollapsibleSection, register_section
from .controller_base import resolve_running_proxy_token
from .controls import FocusButton
from .metered_views import CopyPillButton
from .widgets import (
    SECONDARY,
    _stretch,
    button,
    checkbox,
    end_group,
    form_row,
    group_title,
    kv_numeric_row,
    rect,
    text_label,
)


def metered_account_popup_items(
    accounts,
    titles: list[str],
    creating_new: bool,
    selected_id: str | None,
) -> tuple[list[str], list[str | None], int]:
    """Build popup titles, IDs, and selected index, appending a sentinel when creating new."""
    account_ids: list[str | None] = [a.account_id for a in accounts]
    out_titles = list(titles)
    if creating_new:
        out_titles.append("（新增账号）")
        account_ids.append(None)
        sel_idx = len(out_titles) - 1
    elif selected_id in account_ids:
        sel_idx = account_ids.index(selected_id)
    else:
        sel_idx = 0
    return out_titles, account_ids, sel_idx


def build_metered_auth_fields(ctrl, body, y, field_width, current_acct, spec, key_views):
    ui = ctrl._ui
    if spec.auth_kind == "ak_sk":
        existing_ak = ""
        if current_acct is not None:
            try:
                existing_ak = ctrl._load_metered_secret_cached(current_acct.account_id, "access_key_id") or ""
            except QueryError:
                existing_ak = ""
        y, ui.fields["m_ak"], ui.field_wells["m_ak"] = form_row(
            body, "AccessKey ID", existing_ak, False, y, field_width)
        if hasattr(ui.fields["m_ak"], "setFont_"):
            ui.fields["m_ak"].setFont_(T.mono_font(12.0))
        key_views.append(ui.fields["m_ak"])
        y += T.ROW_GAP
        y, ui.fields["m_sk"], ui.field_wells["m_sk"] = form_row(
            body, "Secret AccessKey（留空保持已有值）", "", True, y, field_width)
        if hasattr(ui.fields["m_sk"], "setFont_"):
            ui.fields["m_sk"].setFont_(T.mono_font(12.0))
        key_views.append(ui.fields["m_sk"])
        y += T.ROW_GAP
        ctrl.metered_reuse_toggled()
        return y

    has_key = False
    if current_acct is not None:
        try:
            has_key = bool(ctrl._load_metered_secret_cached(current_acct.account_id, "api_key"))
        except QueryError:
            has_key = False
    key_title = "API Key（已保存，留空保持不变）" if has_key else f"API Key（{spec.key_hint}）"
    y, ui.fields["m_api_key"], ui.field_wells["m_api_key"] = form_row(
        body, key_title, "", True, y, field_width)
    if hasattr(ui.fields["m_api_key"], "setFont_"):
        ui.fields["m_api_key"].setFont_(T.mono_font(12.0))
    key_views.append(ui.fields["m_api_key"])
    return y + T.ROW_GAP


def _budget_summary(prefs: MeteredPreferences, current_acct: MeteredAccountConfig | None, currency: str) -> tuple[str, str]:
    vals = (
        ("日", getattr(current_acct, "daily_budget", None) if current_acct else None),
        ("月", getattr(current_acct, "monthly_budget", None) if current_acct else None),
        ("低余额", getattr(current_acct, "balance_alert_threshold", None) if current_acct else None),
        ("突增", getattr(current_acct, "spike_10m_threshold", None) if current_acct else None),
    )
    items = [(lbl, decimal_to_str(v)) for lbl, v in vals if v is not None]
    if not items and not prefs.alert_enabled:
        return "已关闭", "default"
    sym = "¥" if currency.upper() == "CNY" else ("$" if currency.upper() == "USD" else f"{currency} ")
    if items:
        return f"{len(items)} 项已配置 · {items[0][0]} {sym}{items[0][1]}", "info"
    return "告警通知已开启", "info"


def build_metered_account_card(
    ctrl,
    body,
    width: float,
    field_width: float,
    prefs: MeteredPreferences,
    accounts: list[MeteredAccountConfig],
    current_acct: MeteredAccountConfig | None,
    provider: str,
    spec,
    key_views: list,
    *,
    top_y: float = T.GUTTER,
):
    ui = ctrl._ui
    card_start = group_title(body, "按量 API 账号", top_y, field_width)
    y = card_start + T.CARD_PAD
    if accounts:
        raw_titles = _widgets.disambiguate_titles(
            [
                f"{a.label}（{get_metered_provider(a.provider).short_label}）"
                + ("" if a.enabled else " (已停用)")
                for a in accounts
            ],
            [a.account_id for a in accounts],
        )
        titles, account_ids, sel_idx = metered_account_popup_items(
            accounts,
            raw_titles,
            bool(getattr(ui, "_metered_creating_new", False)),
            current_acct.account_id if current_acct is not None else None,
        )
        ui._metered_account_ids = account_ids
        acct_icons = [metered_account_brand_icon(a.provider, a.account_id) for a in accounts]
        if getattr(ui, "_metered_creating_new", False):
            acct_icons.append(None)
        y, ui.metered_account_popup = _widgets.popup_kv_row(
            body, "已配置账号", y, field_width, titles, sel_idx, popup_width=190,
        )
        set_popup_brand_icons(
            ui.metered_account_popup,
            acct_icons,
            size=14.0,
            dark=_brand_icons.is_appearance_dark(ui.metered_account_popup),
            fallback_symbols="network",
        )
        ui.metered_account_popup.setTarget_(ui.actions)
        ui.metered_account_popup.setAction_("menuAction:")
        ui.metered_account_popup.setIdentifier_("metered-account-popup")
        key_views.append(ui.metered_account_popup)
        y += T.ROW_GAP
    else:
        ui.metered_account_popup = None
        ui._metered_account_ids = []

    test_busy = bool(getattr(ui, "_metered_test_inflight", False))
    new_btn = button(body, "新增账号", T.PAGE_INSET, y, 88, ui.actions, "metered-new-account", bezel="recessed", height=26)
    btn_test = button(
        body, "测试中…" if test_busy else "测试连接",
        T.PAGE_INSET + 96, y, 88, ui.actions, "metered-test-account", bezel="recessed", height=26,
    )
    btn_test.setEnabled_(not test_busy)
    ui.metered_test_btn = btn_test
    btn_del = button(body, "删除账号", T.PAGE_INSET + 192, y, 88, ui.actions, "metered-delete-account", bezel="recessed", height=26)
    btn_del.setEnabled_(current_acct is not None)
    key_views.extend((new_btn, btn_test, btn_del))
    y += 32

    prov_ids = [s.id for s in METERED_PROVIDERS]
    prov_idx = prov_ids.index(provider)
    y, ui.metered_provider_popup = _widgets.popup_kv_row(
        body, "服务商", y, field_width, [s.label for s in METERED_PROVIDERS], prov_idx, popup_width=210,
    )
    set_popup_brand_icons(
        ui.metered_provider_popup,
        [provider_brand_icon(s.id) for s in METERED_PROVIDERS],
        size=14.0,
        dark=_brand_icons.is_appearance_dark(ui.metered_provider_popup),
        fallback_symbols="network",
    )
    ui.metered_provider_popup.setTarget_(ui.actions)
    ui.metered_provider_popup.setAction_("menuAction:")
    ui.metered_provider_popup.setIdentifier_("metered-provider-popup")
    key_views.append(ui.metered_provider_popup)
    y += T.ROW_GAP

    creating_new = bool(getattr(ui, "_metered_creating_new", False))
    provider_changed = current_acct is not None and provider != current_acct.provider
    acct_id_val = current_acct.account_id if current_acct else f"{provider.split('_')[0]}-main"
    acct_label_val = spec.short_label if provider_changed else (current_acct.label if current_acct else spec.short_label)
    acct_curr_val = spec.default_currency if provider_changed else (current_acct.currency if current_acct else spec.default_currency)
    acct_base_val = spec.default_upstream_url if provider_changed else (current_acct.base_url if current_acct else spec.default_upstream_url)
    acct_enabled_val = current_acct.enabled if current_acct else True
    if provider_changed:
        acct_reuse_val = spec.supports_reuse_plan_credentials
    elif current_acct is not None:
        acct_reuse_val = current_acct.reuse_plan_credentials
    else:
        acct_reuse_val = spec.supports_reuse_plan_credentials if creating_new else False
    acct_inject_val = (
        False if spec.auth_kind == "ak_sk" or provider_changed
        else (current_acct.proxy_inject_key if current_acct else False)
    )

    ui._metered_acct_meta = {
        "acct_id_val": acct_id_val,
        "acct_curr_val": acct_curr_val,
        "acct_base_val": acct_base_val,
        "acct_inject_val": acct_inject_val,
        "acct_passthrough_val": current_acct.allow_unauthenticated_passthrough if current_acct else False,
        "current_acct": current_acct,
        "provider": provider,
        "spec": spec,
    }

    ui.metered_enabled_btn, y = checkbox(body, "启用此按量账号监控", acct_enabled_val, y, field_width)
    key_views.append(ui.metered_enabled_btn)
    y += 4

    y, ui.fields["m_label"], ui.field_wells["m_label"] = form_row(
        body, "显示名称", acct_label_val, False, y, field_width)
    key_views.append(ui.fields["m_label"])
    y += T.ROW_GAP

    ui.metered_reuse_btn = None
    if spec.supports_reuse_plan_credentials:
        ui.metered_reuse_btn, y = checkbox(
            body, "复用同服务商套餐监控的 AK/SK（免重复输入）", acct_reuse_val, y, field_width)
        ui.metered_reuse_btn.setTarget_(ui.actions)
        ui.metered_reuse_btn.setAction_("menuAction:")
        ui.metered_reuse_btn.setIdentifier_("metered-reuse-toggle")
        key_views.append(ui.metered_reuse_btn)
        y += 4

    y = ctrl._build_metered_auth_fields(body, y, field_width, current_acct, spec, key_views)

    if provider == "openai_compatible":
        y, ui.fields["m_base_url"], ui.field_wells["m_base_url"] = form_row(
            body, "上游 HTTPS Base URL（必填）", acct_base_val, False, y, field_width)
        if hasattr(ui.fields["m_base_url"], "setFont_"):
            ui.fields["m_base_url"].setFont_(T.mono_font(12.0))
        key_views.append(ui.fields["m_base_url"])
        y += T.ROW_GAP

    _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
    y += T.SEAM_HEIGHT + T.ROW_GAP
    ui.metered_log_enabled_btn, y = checkbox(
        body, "开启免代理本机 Agent 日志被动计量", prefs.log_reader.enabled, y, field_width,
        subtitle="只读增量解析本机日志（默认开启，均仅本机）",
    )
    key_views.append(ui.metered_log_enabled_btn)
    y += T.ROW_GAP
    y = end_group(body, card_start, y, width)

    b_summary, b_tone = _budget_summary(prefs, current_acct, acct_curr_val)
    budget_sec = CollapsibleSection(
        body, y, width, "预算与低余额告警",
        summary=b_summary, summary_tone=b_tone,
        section_key="metered:budget",
        state_store=getattr(ui, "_section_expanded_state", None),
        page="metered", ctrl=ui.settings_ctrl,
    )
    by, bcw = T.ROW_GAP, budget_sec.content_width
    ui.metered_alert_enabled_btn, by = checkbox(
        budget_sec.body_view, "启用按量余额 / 预算 / 突增系统通知", prefs.alert_enabled, by, bcw,
    )
    by += 4
    b_keys = [ui.metered_alert_enabled_btn]
    for key, title, attr in (
        ("m_daily_budget", "日预算上限（留空不限制）", "daily_budget"),
        ("m_monthly_budget", "月预算上限（留空不限制）", "monthly_budget"),
        ("m_balance_thresh", "低余额预警阈值", "balance_alert_threshold"),
        ("m_spike_thresh", "10 分钟消费突增阈值", "spike_10m_threshold"),
    ):
        val = decimal_to_str(getattr(current_acct, attr)) or "" if current_acct else ""
        by, ui.fields[key], ui.field_wells[key] = kv_numeric_row(
            budget_sec.body_view, title, val, by, bcw, unit=acct_curr_val)
        b_keys.append(ui.fields[key])
        by += T.ROW_GAP
    budget_sec.key_views = b_keys
    y = budget_sec.finish_body(by) + T.ROW_GAP
    register_section(
        body, budget_sec, ui=ui,
        fields=("m_daily_budget", "m_monthly_budget", "m_balance_thresh", "m_spike_thresh"),
    )
    ui.metered_budget_section = budget_sec
    key_views.append(budget_sec.header_button)
    return y, acct_curr_val


class _MeteredPriceDeleteTarget(F.NSObject):
    """Objective-C action target for deleting a saved custom pricing override."""

    def initWithCallback_ruleId_prefix_(self, callback, rule_id: str, prefix: str):
        self = self.init()
        if self is None:
            return None
        self._callback = callback
        self._rule_id = rule_id
        self._prefix = prefix
        return self

    def deletePrice_(self, sender):
        if self._callback is not None:
            self._callback(self._rule_id, self._prefix)


def delete_custom_price_rule(storage: Any, rule_id: str) -> tuple[Any, ...]:
    """Delete a custom price rule by ``rule_id`` and return the updated tuple."""
    existing = [r for r in storage.load_pricing_overrides() if r.rule_id != rule_id]
    updated = tuple(existing)
    storage.save_pricing_overrides(updated)
    return updated


def build_metered_pipeline_card(
    ctrl: Any,
    body: Any,
    width: float,
    field_width: float,
    y: float,
    prefs: MeteredPreferences,
    key_views: list | None = None,
    *,
    proxy_error: str = "",
) -> float:
    """Build the collapsible local proxy, advanced account fields, and 7+1 log-source section."""
    meta = getattr(ctrl, "_metered_acct_meta", {})
    acct_id_val = str(meta.get("acct_id_val", ""))
    acct_curr_val = str(meta.get("acct_curr_val", "CNY"))
    acct_base_val = str(meta.get("acct_base_val", ""))
    acct_inject_val = bool(meta.get("acct_inject_val", False))
    acct_passthrough_val = bool(meta.get("acct_passthrough_val", False))
    current_acct = meta.get("current_acct")
    provider = str(meta.get("provider", ""))
    spec = meta.get("spec")

    enabled_logs = sum(1 for src in LOG_SOURCES if bool(getattr(prefs.log_reader, src.config_flag, True)))
    if proxy_error:
        p_summary, p_tone = "代理启动失败", "warning"
    elif prefs.proxy.enabled:
        p_summary, p_tone = f"运行中 :{prefs.proxy.port}", "info"
    elif enabled_logs < len(LOG_SOURCES):
        p_summary, p_tone = f"{enabled_logs}/{len(LOG_SOURCES)} 日志源", "info"
    else:
        p_summary, p_tone = "代理已关闭", "default"

    sec = CollapsibleSection(
        body, y, width, "本地代理与 7+1 本机日志明细",
        summary=p_summary, summary_tone=p_tone, expanded=bool(proxy_error),
        section_key="metered:pipeline",
        state_store=getattr(ctrl, "_section_expanded_state", None),
        page="metered", ctrl=ctrl.settings_ctrl,
    )
    if proxy_error and not sec.expanded:
        sec.expanded = True
        sec._apply_header_state()
    sb, cw = sec.body_view, sec.content_width
    sy = T.ROW_GAP
    ctrl.metered_proxy_enabled_btn, sy = checkbox(
        sb, "开启本地回环计量代理（127.0.0.1，零正文落盘）", prefs.proxy.enabled, sy, cw,
    )
    sy += 4
    sy, ctrl.fields["m_proxy_port"], ctrl.field_wells["m_proxy_port"] = kv_numeric_row(
        sb, "代理监听端口（1024–65535）", str(prefs.proxy.port), sy, cw,
    )
    sy += T.ROW_GAP
    ctrl.metered_stream_usage_btn, sy = checkbox(
        sb, "流式请求自动附带 include_usage", prefs.proxy.inject_stream_usage, sy, cw,
    )
    sy += 4
    ctrl.metered_proxy_respect_env_btn, sy = checkbox(
        sb, "遵守系统 HTTPS_PROXY（尊重环境变量代理）", prefs.proxy_respect_env_proxy, sy, cw,
    )
    sy += 4
    ctrl.metered_inject_key_btn, sy = checkbox(
        sb, "通过本地代理自动注入该账号 API Key", acct_inject_val, sy, cw,
    )
    if spec is not None and spec.auth_kind == "ak_sk":
        ctrl.metered_inject_key_btn.setState_(A.NSControlStateValueOff)
        ctrl.metered_inject_key_btn.setEnabled_(False)
    sy += 4
    ctrl.metered_passthrough_btn, sy = checkbox(
        sb, "允许本机免令牌透传（兼容无法附带 X-TPM-Proxy-Token 的客户端）",
        acct_passthrough_val, sy, cw,
    )
    sy += 6
    proxy_url = build_metered_proxy_url(
        prefs.proxy.port, SimpleNamespace(account_id=acct_id_val, base_url=acct_base_val),
    )
    copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, sy, 156, 26))
    copy_btn.setBezelStyle_(A.NSBezelStyleRecessed)
    copy_btn.setFont_(T.sized_font(12, "medium"))
    copy_btn.configure("复制本地代理地址", proxy_url)
    sb.addSubview_(copy_btn)
    ctrl.metered_copy_proxy_btn = copy_btn

    proxy_token = resolve_running_proxy_token(ctrl) or None
    tok_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET + 164, sy, 156, 26))
    tok_btn.setBezelStyle_(A.NSBezelStyleRecessed)
    tok_btn.setFont_(T.sized_font(12, "medium"))
    tok_btn.configure("复制本地代理令牌", proxy_token or "")
    tok_btn.setEnabled_(bool(proxy_token))
    sb.addSubview_(tok_btn)
    ctrl.metered_copy_token_btn = tok_btn
    sy += 34

    _stretch(T.surface(sb, T.PAGE_INSET, sy, cw, T.SEAM_HEIGHT, fill="seam"))
    sy += T.SEAM_HEIGHT + T.ROW_GAP
    sy, ctrl.fields["m_id"], ctrl.field_wells["m_id"] = form_row(
        sb, "账号标识（仅小写字母/数字/-/_）", acct_id_val, False, sy, cw)
    if hasattr(ctrl.fields["m_id"], "setFont_"):
        ctrl.fields["m_id"].setFont_(T.mono_font(12.0))
    if current_acct is not None:
        ctrl.fields["m_id"].setEnabled_(False)
    sy += T.ROW_GAP
    reg_fields = ["m_proxy_port", "m_id", "m_currency"]
    sec_keys = [
        ctrl.metered_proxy_enabled_btn, ctrl.fields["m_proxy_port"],
        ctrl.metered_stream_usage_btn, ctrl.metered_proxy_respect_env_btn,
        ctrl.metered_inject_key_btn, ctrl.metered_passthrough_btn,
        copy_btn, tok_btn, ctrl.fields["m_id"],
    ]
    if provider != "openai_compatible":
        sy, ctrl.fields["m_base_url"], ctrl.field_wells["m_base_url"] = form_row(
            sb, "上游 HTTPS Base URL", acct_base_val, False, sy, cw)
        if hasattr(ctrl.fields["m_base_url"], "setFont_"):
            ctrl.fields["m_base_url"].setFont_(T.mono_font(12.0))
        reg_fields.append("m_base_url")
        sec_keys.append(ctrl.fields["m_base_url"])
        sy += T.ROW_GAP
    sy, ctrl.fields["m_currency"], ctrl.field_wells["m_currency"] = form_row(
        sb, "结算币种（如 CNY / USD）", acct_curr_val, False, sy, cw)
    sec_keys.append(ctrl.fields["m_currency"])
    sy += T.ROW_GAP

    _stretch(T.surface(sb, T.PAGE_INSET, sy, cw, T.SEAM_HEIGHT, fill="seam"))
    sy += T.SEAM_HEIGHT + T.ROW_GAP
    col_gap = 12
    col_w = max(120, (cw - col_gap) // 2)
    log_btns: list[Any] = []
    for row_start in range(0, len(LOG_SOURCES), 2):
        row_y = sy
        row_bottom = row_y
        for col_idx in range(2):
            item_idx = row_start + col_idx
            if item_idx >= len(LOG_SOURCES):
                break
            src = LOG_SOURCES[item_idx]
            col_x = T.PAGE_INSET + col_idx * (col_w + col_gap)
            b_icon = add_brand_icon(sb, src.brand_icon, col_x, row_y + 2, 16)
            if b_icon is not None and hasattr(b_icon, "setAutoresizingMask_"):
                b_icon.setAutoresizingMask_(A.NSViewMaxXMargin)
            cb_x = col_x + 22 if b_icon is not None else col_x
            cb_w = max(90, col_w - 22) if b_icon is not None else col_w
            btn, next_y = checkbox(
                sb, src.label, bool(getattr(prefs.log_reader, src.config_flag, True)),
                row_y, cb_w, x=cb_x, stretch=False,
            )
            hint_lbl = text_label(
                sb, src.short_source_hint, cb_x + 18, next_y - 1, max(72, cb_w - 18), 10.0,
                color=SECONDARY,
            )
            if hasattr(hint_lbl, "setMaximumNumberOfLines_"):
                hint_lbl.setMaximumNumberOfLines_(1)
            if hasattr(hint_lbl, "setLineBreakMode_"):
                hint_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            setattr(ctrl, src.macos_btn_attr, btn)
            log_btns.append(btn)
            row_bottom = max(row_bottom, next_y + 15)
        sy = row_bottom + 4

    sy += 2
    _stretch(T.surface(sb, T.PAGE_INSET, sy, cw, T.SEAM_HEIGHT, fill="seam"))
    sy += T.SEAM_HEIGHT + T.ROW_GAP
    orca_icon = add_brand_icon(sb, "orca", T.PAGE_INSET, sy + 2, 16)
    orca_x = T.PAGE_INSET + 22 if orca_icon is not None else T.PAGE_INSET
    orca_w = cw - 22 if orca_icon is not None else cw
    ctrl.metered_log_orca_btn, sy = checkbox(
        sb, "包含 Orca 调用会话（agy-sessions、托管账号与来源标记）",
        prefs.log_reader.orca_enabled, sy, orca_w, x=orca_x,
    )
    sy += 4
    dedup_lbl = _stretch(text_label(
        sb, "本地代理与本机日志同时开启时，自动按请求 ID 1:1 去重，不重复计费。",
        T.PAGE_INSET, sy, cw, role="caption", color=SECONDARY,
    ))
    sy += dedup_lbl.frame().size.height + T.ROW_GAP
    sec.key_views = [*sec_keys, *log_btns, ctrl.metered_log_orca_btn]
    next_y = sec.finish_body(sy) + T.ROW_GAP
    register_section(body, sec, ui=ctrl, fields=reg_fields)
    ctrl.metered_pipeline_section = sec
    if key_views is not None:
        key_views.append(sec.header_button)
    return next_y


LOG_READER_SWITCH_ATTRS: tuple[str, ...] = (
    "metered_log_enabled_btn",
    *(spec.macos_btn_attr for spec in LOG_SOURCES),
    "metered_log_orca_btn",
)


def read_log_reader_form_flags(ui: Any) -> dict[str, bool]:
    """Read passive log-reader toggle states from the macOS metered settings UI."""
    import AppKit as A

    def _on(attr: str) -> bool:
        btn = getattr(ui, attr, None)
        return btn is not None and btn.state() == A.NSControlStateValueOn

    flags: dict[str, bool] = {"log_enabled": _on("metered_log_enabled_btn")}
    for spec in LOG_SOURCES:
        flags[spec.form_field] = _on(spec.macos_btn_attr)
    flags["log_orca"] = _on("metered_log_orca_btn")
    return flags


def build_metered_fx_and_pricing_card(
    ctrl: Any,
    body: Any,
    width: float,
    field_width: float,
    y: float,
    prefs: MeteredPreferences,
    acct_curr_val: str,
    key_views: list | None = None,
) -> float:
    """Build the collapsible FX reference rate and custom model-pricing section."""
    overrides = ctrl.storage.load_pricing_overrides()
    fx_parts: list[str] = []
    if prefs.fx.enabled:
        fx_parts.append("汇率折算已开")
    if overrides:
        fx_parts.append(f"已保存 {len(overrides)} 条")
    sec = CollapsibleSection(
        body, y, width, "汇率与自定义单价",
        summary=" · ".join(fx_parts) if fx_parts else "默认",
        summary_tone="info" if fx_parts else "default",
        section_key="metered:fx",
        state_store=getattr(ctrl, "_section_expanded_state", None),
        page="metered", ctrl=ctrl.settings_ctrl,
    )
    sb, cw = sec.body_view, sec.content_width
    sy = T.ROW_GAP
    ctrl.metered_fx_enabled_btn, sy = checkbox(
        sb, "开启参考汇率汇总折算（结果带 ≈ 前缀）", prefs.fx.enabled, sy, cw,
    )
    sy += 4
    usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
    sy, ctrl.fields["m_fx_usd"], ctrl.field_wells["m_fx_usd"] = kv_numeric_row(
        sb, "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", sy, cw, unit="CNY",
    )
    sy += T.ROW_GAP
    _stretch(T.surface(sb, T.PAGE_INSET, sy, cw, T.SEAM_HEIGHT, fill="seam"))
    sy += T.SEAM_HEIGHT + T.ROW_GAP

    sy, ctrl.fields["m_price_prefix"], ctrl.field_wells["m_price_prefix"] = form_row(
        sb, "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", False, sy, cw,
    )
    if hasattr(ctrl.fields["m_price_prefix"], "setFont_"):
        ctrl.fields["m_price_prefix"].setFont_(T.mono_font(12.0))
    sy += T.ROW_GAP
    sy, ctrl.fields["m_price_in"], ctrl.field_wells["m_price_in"] = kv_numeric_row(
        sb, "输入单价（每百万 Token）", "", sy, cw, unit=acct_curr_val,
    )
    sy += T.ROW_GAP
    sy, ctrl.fields["m_price_out"], ctrl.field_wells["m_price_out"] = kv_numeric_row(
        sb, "输出单价（每百万 Token）", "", sy, cw, unit=acct_curr_val,
    )
    sy += T.ROW_GAP
    add_price_btn = button(
        sb, "保存单价覆盖", T.PAGE_INSET, sy, 118, ctrl.actions, "metered-add-price",
        bezel="recessed", height=26,
    )
    sec_keys = [
        ctrl.metered_fx_enabled_btn,
        ctrl.fields["m_fx_usd"],
        ctrl.fields["m_price_prefix"],
        ctrl.fields["m_price_in"],
        ctrl.fields["m_price_out"],
        add_price_btn,
    ]
    ctrl.metered_price_count_label = _stretch(text_label(
        sb, f"已保存自定义单价：{len(overrides)} 条", T.PAGE_INSET + 128, sy + 4,
        cw - 130, role="caption", color=SECONDARY,
    ))
    sy += 32

    ctrl._metered_price_delete_targets = []
    if overrides:
        row_h = 44.0
        list_h = len(overrides) * row_h
        inset = _stretch(T.surface(
            sb, T.PAGE_INSET, sy, cw, list_h,
            fill="well-inset", corner=8, behind=False, border="hairline", border_width=1.0,
        ))
        ry = 0.0
        for idx, rule in enumerate(overrides):
            if idx > 0:
                _stretch(T.surface(inset, 10, ry, max(1.0, cw - 20), T.SEAM_HEIGHT, fill="seam"))
            in_str = decimal_to_str(rule.input_per_m) or "0"
            out_str = decimal_to_str(rule.output_per_m) or "0"
            rate_text = f"{rule.provider} · {rule.currency} 入 {in_str} / 出 {out_str} /M"
            tooltip = f"{rule.provider} · {rule.model_prefix}（{rule.currency} 入 {in_str} / 出 {out_str} /M）"
            icon_x = 10.0
            p_icon_id = provider_brand_icon(rule.provider)
            m_icon_id = model_brand_icon(rule.model_prefix)
            if p_icon_id and add_brand_icon(inset, p_icon_id, icon_x, ry + 14, 15) is not None:
                icon_x += 20.0
            if m_icon_id and add_brand_icon(inset, m_icon_id, icon_x, ry + 14, 15) is not None:
                icon_x += 20.0
            text_w = max(80.0, cw - icon_x - 66.0)
            model_lbl = _stretch(text_label(inset, rule.model_prefix, icon_x, ry + 6, text_w, 11.5))
            model_lbl.setFont_(T.mono_font(11.5))
            model_lbl.setMaximumNumberOfLines_(1)
            model_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            model_lbl.setToolTip_(tooltip)
            rate_lbl = _stretch(text_label(inset, rate_text, icon_x, ry + 23, text_w, 11.0, color=SECONDARY, numeric=True))
            rate_lbl.setMaximumNumberOfLines_(1)
            rate_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            rate_lbl.setToolTip_(tooltip)
            target = _MeteredPriceDeleteTarget.alloc().initWithCallback_ruleId_prefix_(
                ctrl.metered_delete_price_action, rule.rule_id, rule.model_prefix,
            )
            ctrl._metered_price_delete_targets.append(target)
            del_btn = FocusButton.alloc().initWithFrame_(rect(cw - 58, ry + 11, 50, 22))
            del_btn.setAutoresizingMask_(A.NSViewMinXMargin)
            del_btn.setTitle_("删除")
            del_btn.setBezelStyle_(A.NSBezelStyleRecessed)
            del_btn.setButtonType_(A.NSButtonTypeMomentaryPushIn)
            del_btn.setFont_(T.sized_font(11.5, "medium"))
            del_btn.setTarget_(target)
            del_btn.setAction_("deletePrice:")
            del_btn.setAccessibilityLabel_(f"删除 {rule.model_prefix} 单价覆盖")
            inset.addSubview_(del_btn)
            sec_keys.append(del_btn)
            ry += row_h
        sy += list_h + T.ROW_GAP
    sec.key_views = sec_keys
    next_y = sec.finish_body(sy) + T.GROUP_GAP
    register_section(body, sec, ui=ctrl, fields=("m_fx_usd", "m_price_prefix", "m_price_in", "m_price_out"))
    ctrl.metered_fx_section = sec
    if key_views is not None:
        key_views.append(sec.header_button)
    return next_y
