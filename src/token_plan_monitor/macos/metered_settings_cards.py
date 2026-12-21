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
):
    ui = ctrl._ui
    card_start = group_title(body, "按量 API 账号", T.GUTTER, field_width)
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

    ui.metered_enabled_btn, y = checkbox(body, "启用此按量账号监控", acct_enabled_val, y, field_width)
    key_views.append(ui.metered_enabled_btn)
    y += 4

    y, ui.fields["m_id"], ui.field_wells["m_id"] = form_row(
        body, "账号标识（仅小写字母/数字/-/_）", acct_id_val, False, y, field_width)
    if hasattr(ui.fields["m_id"], "setFont_"):
        ui.fields["m_id"].setFont_(T.mono_font(12.0))
    if current_acct is not None:
        ui.fields["m_id"].setEnabled_(False)
    key_views.append(ui.fields["m_id"])
    y += T.ROW_GAP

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

    y, ui.fields["m_base_url"], ui.field_wells["m_base_url"] = form_row(
        body, "上游 HTTPS Base URL", acct_base_val, False, y, field_width)
    if hasattr(ui.fields["m_base_url"], "setFont_"):
        ui.fields["m_base_url"].setFont_(T.mono_font(12.0))
    key_views.append(ui.fields["m_base_url"])
    y += T.ROW_GAP

    y, ui.fields["m_currency"], ui.field_wells["m_currency"] = form_row(
        body, "结算币种（如 CNY / USD）", acct_curr_val, False, y, field_width)
    key_views.append(ui.fields["m_currency"])
    y += T.ROW_GAP

    for key, title, attr in (
        ("m_daily_budget", "日预算上限（留空不限制）", "daily_budget"),
        ("m_monthly_budget", "月预算上限（留空不限制）", "monthly_budget"),
        ("m_balance_thresh", "低余额预警阈值", "balance_alert_threshold"),
        ("m_spike_thresh", "10 分钟消费突增阈值", "spike_10m_threshold"),
    ):
        val = decimal_to_str(getattr(current_acct, attr)) or "" if current_acct else ""
        y, ui.fields[key], ui.field_wells[key] = kv_numeric_row(
            body, title, val, y, field_width, unit=acct_curr_val)
        key_views.append(ui.fields[key])
        y += T.ROW_GAP

    ui.metered_inject_key_btn, y = checkbox(
        body, "通过本地代理自动注入该账号 API Key", acct_inject_val, y, field_width)
    if spec.auth_kind == "ak_sk":
        ui.metered_inject_key_btn.setState_(A.NSControlStateValueOff)
        ui.metered_inject_key_btn.setEnabled_(False)
    key_views.append(ui.metered_inject_key_btn)
    y += 4

    acct_passthrough_val = current_acct.allow_unauthenticated_passthrough if current_acct else False
    ui.metered_passthrough_btn, y = checkbox(
        body, "允许本机免令牌透传（兼容无法附带 X-TPM-Proxy-Token 的客户端）",
        acct_passthrough_val, y, field_width)
    key_views.append(ui.metered_passthrough_btn)
    y += 4

    proxy_url = build_metered_proxy_url(
        prefs.proxy.port,
        SimpleNamespace(account_id=acct_id_val, base_url=acct_base_val),
    )
    copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 168, 26))
    copy_btn.setBezelStyle_(A.NSBezelStyleRecessed)
    copy_btn.setFont_(T.sized_font(12, "medium"))
    copy_btn.configure("复制本地代理地址", proxy_url)
    body.addSubview_(copy_btn)
    ui.metered_copy_proxy_btn = copy_btn
    key_views.append(copy_btn)
    y += 30

    return end_group(body, card_start, y, width), acct_curr_val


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
) -> float:
    """Build the local proxy and passive log-reader pipeline settings card."""
    p_start = group_title(body, "实时计量通道（本地日志默认开启，代理默认关闭，均仅本机）", y, field_width)
    y = p_start + T.CARD_PAD
    ctrl.metered_proxy_enabled_btn, y = checkbox(
        body,
        "开启本地回环计量代理（127.0.0.1，零正文落盘）",
        prefs.proxy.enabled,
        y,
        field_width,
    )
    y += 4
    y, ctrl.fields["m_proxy_port"], ctrl.field_wells["m_proxy_port"] = kv_numeric_row(
        body, "代理监听端口（1024–65535）", str(prefs.proxy.port), y, field_width,
    )
    y += T.ROW_GAP
    ctrl.metered_stream_usage_btn, y = checkbox(
        body, "流式请求自动附带 include_usage", prefs.proxy.inject_stream_usage, y, field_width,
    )
    y += 4
    ctrl.metered_proxy_respect_env_btn, y = checkbox(
        body, "遵守系统 HTTPS_PROXY（尊重环境变量代理）", prefs.proxy_respect_env_proxy, y, field_width,
    )
    y += 4
    proxy_token = resolve_running_proxy_token(ctrl) or None
    tok_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 168, 26))
    tok_btn.setBezelStyle_(A.NSBezelStyleRecessed)
    tok_btn.setFont_(T.sized_font(12, "medium"))
    tok_btn.configure("复制本地代理令牌", proxy_token or "")
    tok_btn.setEnabled_(bool(proxy_token))
    body.addSubview_(tok_btn)
    ctrl.metered_copy_token_btn = tok_btn
    tok_hint = "启用 Key 注入时，客户端需携带此本地令牌" if proxy_token else "本地代理令牌暂不可用"
    _stretch(text_label(
        body, tok_hint, T.PAGE_INSET + 178, y + 4, field_width - 180,
        role="caption", color=SECONDARY,
    ))
    y += 30
    y += T.ROW_GAP
    ctrl.metered_log_enabled_btn, y = checkbox(
        body, "开启免代理本机 Agent 日志被动计量", prefs.log_reader.enabled, y, field_width,
        subtitle="只读增量解析本机日志（默认开启，均仅本机）",
    )
    y += 6
    col_gap = 16
    col_w = max(120, (field_width - col_gap) // 2)
    log_btns: list[Any] = []
    for row_start in range(0, len(LOG_SOURCES), 2):
        row_y = y
        row_bottom = row_y
        for col_idx in range(2):
            item_idx = row_start + col_idx
            if item_idx >= len(LOG_SOURCES):
                break
            src = LOG_SOURCES[item_idx]
            col_x = T.PAGE_INSET + col_idx * (col_w + col_gap)
            b_icon = add_brand_icon(body, src.brand_icon, col_x, row_y + 2, 16)
            if b_icon is not None and hasattr(b_icon, "setAutoresizingMask_"):
                b_icon.setAutoresizingMask_(A.NSViewMaxXMargin)
            cb_x = col_x + 22 if b_icon is not None else col_x
            cb_w = max(90, col_w - 22) if b_icon is not None else col_w
            btn, next_y = checkbox(
                body, src.label, bool(getattr(prefs.log_reader, src.config_flag, True)),
                row_y, cb_w, x=cb_x, stretch=False,
            )
            hint_lbl = text_label(
                body, src.short_source_hint, cb_x + 18, next_y - 1, max(72, cb_w - 18), 10.0,
                color=SECONDARY,
            )
            if hasattr(hint_lbl, "setMaximumNumberOfLines_"):
                hint_lbl.setMaximumNumberOfLines_(1)
            if hasattr(hint_lbl, "setLineBreakMode_"):
                hint_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            setattr(ctrl, src.macos_btn_attr, btn)
            log_btns.append(btn)
            row_bottom = max(row_bottom, next_y + 15)
        y = row_bottom + 4

    y += 2
    _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
    y += T.SEAM_HEIGHT + T.ROW_GAP
    orca_icon = add_brand_icon(body, "orca", T.PAGE_INSET, y + 2, 16)
    orca_x = T.PAGE_INSET + 22 if orca_icon is not None else T.PAGE_INSET
    orca_w = field_width - 22 if orca_icon is not None else field_width
    ctrl.metered_log_orca_btn, y = checkbox(
        body, "包含 Orca 调用会话（agy-sessions、托管账号与来源标记）",
        prefs.log_reader.orca_enabled, y, orca_w, x=orca_x,
    )
    y += 4
    dedup_lbl = _stretch(text_label(
        body, "本地代理与本机日志同时开启时，自动按请求 ID 1:1 去重，不重复计费。",
        T.PAGE_INSET, y, field_width, role="caption", color=SECONDARY,
    ))
    y += dedup_lbl.frame().size.height + 4
    if key_views is not None:
        key_views.extend((
            ctrl.metered_proxy_enabled_btn,
            ctrl.fields["m_proxy_port"],
            ctrl.metered_stream_usage_btn,
            ctrl.metered_proxy_respect_env_btn,
            ctrl.metered_copy_token_btn,
            ctrl.metered_log_enabled_btn,
            *log_btns,
            ctrl.metered_log_orca_btn,
        ))
    return end_group(body, p_start, y + 4, width)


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
    """Build the FX reference rate and custom model-pricing card with override CRUD."""
    f_start = group_title(body, "多币种参考汇率与自定义单价", y, field_width)
    y = f_start + T.CARD_PAD
    ctrl.metered_alert_enabled_btn, y = checkbox(
        body, "启用按量余额 / 预算 / 突增系统通知", prefs.alert_enabled, y, field_width,
    )
    y += 4
    ctrl.metered_fx_enabled_btn, y = checkbox(
        body, "开启参考汇率汇总折算（结果带 ≈ 前缀）", prefs.fx.enabled, y, field_width,
    )
    y += 4
    usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
    y, ctrl.fields["m_fx_usd"], ctrl.field_wells["m_fx_usd"] = kv_numeric_row(
        body, "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", y, field_width, unit="CNY",
    )
    y += T.ROW_GAP
    _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
    y += T.SEAM_HEIGHT + T.ROW_GAP

    y, ctrl.fields["m_price_prefix"], ctrl.field_wells["m_price_prefix"] = form_row(
        body, "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", False, y, field_width,
    )
    if hasattr(ctrl.fields["m_price_prefix"], "setFont_"):
        ctrl.fields["m_price_prefix"].setFont_(T.mono_font(12.0))
    y += T.ROW_GAP
    y, ctrl.fields["m_price_in"], ctrl.field_wells["m_price_in"] = kv_numeric_row(
        body, "输入单价（每百万 Token）", "", y, field_width, unit=acct_curr_val,
    )
    y += T.ROW_GAP
    y, ctrl.fields["m_price_out"], ctrl.field_wells["m_price_out"] = kv_numeric_row(
        body, "输出单价（每百万 Token）", "", y, field_width, unit=acct_curr_val,
    )
    y += T.ROW_GAP
    add_price_btn = button(
        body, "保存单价覆盖", T.PAGE_INSET, y, 118, ctrl.actions, "metered-add-price",
        bezel="recessed", height=26,
    )
    if key_views is not None:
        key_views.extend((
            ctrl.metered_alert_enabled_btn,
            ctrl.metered_fx_enabled_btn,
            ctrl.fields["m_fx_usd"],
            ctrl.fields["m_price_prefix"],
            ctrl.fields["m_price_in"],
            ctrl.fields["m_price_out"],
            add_price_btn,
        ))
    overrides = ctrl.storage.load_pricing_overrides()
    ctrl.metered_price_count_label = _stretch(text_label(
        body, f"已保存自定义单价：{len(overrides)} 条", T.PAGE_INSET + 128, y + 4,
        field_width - 130, role="caption", color=SECONDARY,
    ))
    y += 32

    ctrl._metered_price_delete_targets = []
    if overrides:
        row_h = 44.0
        list_h = len(overrides) * row_h
        inset = _stretch(T.surface(
            body, T.PAGE_INSET, y, field_width, list_h,
            fill="well-inset", corner=8, behind=False, border="hairline", border_width=1.0,
        ))
        ry = 0.0
        for idx, rule in enumerate(overrides):
            if idx > 0:
                _stretch(T.surface(inset, 10, ry, max(1.0, field_width - 20), T.SEAM_HEIGHT, fill="seam"))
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
            text_w = max(80.0, field_width - icon_x - 66.0)
            model_lbl = _stretch(text_label(
                inset, rule.model_prefix, icon_x, ry + 6, text_w, 11.5,
            ))
            model_lbl.setFont_(T.mono_font(11.5))
            model_lbl.setMaximumNumberOfLines_(1)
            model_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            model_lbl.setToolTip_(tooltip)
            rate_lbl = _stretch(text_label(
                inset, rate_text, icon_x, ry + 23, text_w, 11.0,
                color=SECONDARY, numeric=True,
            ))
            rate_lbl.setMaximumNumberOfLines_(1)
            rate_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            rate_lbl.setToolTip_(tooltip)
            target = _MeteredPriceDeleteTarget.alloc().initWithCallback_ruleId_prefix_(
                ctrl.metered_delete_price_action, rule.rule_id, rule.model_prefix,
            )
            ctrl._metered_price_delete_targets.append(target)
            del_btn = FocusButton.alloc().initWithFrame_(rect(field_width - 58, ry + 11, 50, 22))
            del_btn.setAutoresizingMask_(A.NSViewMinXMargin)
            del_btn.setTitle_("删除")
            del_btn.setBezelStyle_(A.NSBezelStyleRecessed)
            del_btn.setButtonType_(A.NSButtonTypeMomentaryPushIn)
            del_btn.setFont_(T.sized_font(11.5, "medium"))
            del_btn.setTarget_(target)
            del_btn.setAction_("deletePrice:")
            del_btn.setAccessibilityLabel_(f"删除 {rule.model_prefix} 单价覆盖")
            inset.addSubview_(del_btn)
            if key_views is not None:
                key_views.append(del_btn)
            ry += row_h
        y += list_h + T.ROW_GAP
    return end_group(body, f_start, y, width)
