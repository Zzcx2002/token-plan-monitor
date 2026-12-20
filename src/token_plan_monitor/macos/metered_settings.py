"""Pay-as-you-go (metered) settings page and actions for macOS."""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import replace
from types import SimpleNamespace

import AppKit as A
import Foundation as F

from ..core.brand_icons import metered_account_brand_icon, provider_brand_icon
from ..core.models import Credentials, QueryError
from ..metered.models import (
    MeteredAccountConfig,
    MeteredPreferences,
    decimal_to_str,
)
from ..metered.presentation import build_metered_proxy_url
from ..metered.providers import METERED_PROVIDERS, get_metered_provider
from ..metered.settings_rules import (
    MeteredAccountFormInput,
    MeteredSettingsFormInput,
    build_custom_price_rule,
    save_custom_price_rule,
    save_metered_settings_form,
    validate_metered_account_form,
)
from . import theme as T
from .brand_icons import is_appearance_dark, set_popup_brand_icons
from .controller_base import UiController
from .layout import FieldValidationError
from .metered_settings_cards import (
    LOG_READER_SWITCH_ATTRS,
    build_metered_fx_and_pricing_card,
    build_metered_pipeline_card,
    delete_custom_price_rule,
    read_log_reader_form_flags,
)
from .metered_views import CopyPillButton
from .settings_cache import cached_cred_get, cached_cred_invalidate
from .widgets import (
    button,
    checkbox,
    disambiguate_titles,
    end_group,
    form_row,
    group_title,
    kv_numeric_row,
    popup_kv_row,
    rect,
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


class MeteredSettingsController(UiController):
    def invalidate_metered_test(self) -> None:
        """Invalidate any in-flight metered account connection test."""
        self._ui._metered_test_seq = getattr(self._ui, "_metered_test_seq", 0) + 1
        self._ui._metered_test_inflight = False
        btn = getattr(self._ui, "metered_test_btn", None)
        if btn is not None:
            btn.setTitle_("测试连接")
            btn.setEnabled_(True)

    def _build_metered_page(
        self,
        selected_id: str | None = None,
        *,
        override_provider: str | None = None,
        creating_new: bool = False,
    ):
        for stale_key in [k for k in self._ui.fields if k.startswith("m_")]:
            self._ui.fields.pop(stale_key, None)
            self._ui.field_wells.pop(stale_key, None)
        prefs = self._ui.storage.load_metered_preferences()
        self._ui._metered_prefs_draft = prefs
        accounts = list(prefs.accounts)

        current_acct = self._resolve_metered_selection(accounts, selected_id, creating_new)
        provider = override_provider or (
            current_acct.provider if current_acct is not None else METERED_PROVIDERS[0].id
        )
        self._ui._metered_form_provider = provider
        spec = get_metered_provider(provider)

        body, width, field_width = self._ui.settings_document("metered")
        key_views = []

        y, acct_curr_val = self._build_metered_account_card(
            body, width, field_width, prefs, accounts, current_acct, provider, spec, key_views,
        )
        y = build_metered_pipeline_card(self._ui, body, width, field_width, y, prefs, key_views)
        y = build_metered_fx_and_pricing_card(
            self._ui, body, width, field_width, y, prefs, acct_curr_val, key_views,
        )

        body.setFrameSize_(F.NSMakeSize(width, y))
        self._ui.settings_key_order["metered"] = [v for v in key_views if v is not None]

    def _resolve_metered_selection(self, accounts, selected_id, creating_new):
        if creating_new:
            self._ui._metered_selected_id = None
            self._ui._metered_creating_new = True
            return None
        self._ui._metered_creating_new = False
        if selected_id and any(a.account_id == selected_id for a in accounts):
            self._ui._metered_selected_id = selected_id
        elif getattr(self._ui, "_metered_selected_id", None) and any(
            a.account_id == self._ui._metered_selected_id for a in accounts
        ):
            pass
        else:
            self._ui._metered_selected_id = accounts[0].account_id if accounts else None
        return next(
            (a for a in accounts if a.account_id == self._ui._metered_selected_id),
            None,
        )

    def _build_metered_account_card(
        self,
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
        card_start = group_title(body, "按量 API 账号", T.GUTTER, field_width)
        y = card_start + T.CARD_PAD
        if accounts:
            raw_titles = disambiguate_titles(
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
                bool(getattr(self._ui, "_metered_creating_new", False)),
                current_acct.account_id if current_acct is not None else None,
            )
            self._ui._metered_account_ids = account_ids
            acct_icons = [metered_account_brand_icon(a.provider, a.account_id) for a in accounts]
            if getattr(self._ui, "_metered_creating_new", False):
                acct_icons.append(None)
            y, self._ui.metered_account_popup = popup_kv_row(
                body, "已配置账号", y, field_width, titles, sel_idx, popup_width=190,
            )
            set_popup_brand_icons(
                self._ui.metered_account_popup,
                acct_icons,
                size=14.0,
                dark=is_appearance_dark(self._ui.metered_account_popup),
                fallback_symbols="network",
            )
            self._ui.metered_account_popup.setTarget_(self._ui.actions)
            self._ui.metered_account_popup.setAction_("menuAction:")
            self._ui.metered_account_popup.setIdentifier_("metered-account-popup")
            key_views.append(self._ui.metered_account_popup)
            y += T.ROW_GAP
        else:
            self._ui.metered_account_popup = None
            self._ui._metered_account_ids = []

        test_busy = bool(getattr(self._ui, "_metered_test_inflight", False))
        new_btn = button(body, "新增账号", T.PAGE_INSET, y, 88, self._ui.actions, "metered-new-account", bezel="recessed", height=26)
        btn_test = button(
            body, "测试中…" if test_busy else "测试连接",
            T.PAGE_INSET + 96, y, 88, self._ui.actions, "metered-test-account", bezel="recessed", height=26,
        )
        btn_test.setEnabled_(not test_busy)
        self._ui.metered_test_btn = btn_test
        btn_del = button(body, "删除账号", T.PAGE_INSET + 192, y, 88, self._ui.actions, "metered-delete-account", bezel="recessed", height=26)
        btn_del.setEnabled_(current_acct is not None)
        key_views.extend((new_btn, btn_test, btn_del))
        y += 32

        prov_ids = [s.id for s in METERED_PROVIDERS]
        prov_idx = prov_ids.index(provider)
        y, self._ui.metered_provider_popup = popup_kv_row(
            body, "服务商", y, field_width, [s.label for s in METERED_PROVIDERS], prov_idx, popup_width=210,
        )
        set_popup_brand_icons(
            self._ui.metered_provider_popup,
            [provider_brand_icon(s.id) for s in METERED_PROVIDERS],
            size=14.0,
            dark=is_appearance_dark(self._ui.metered_provider_popup),
            fallback_symbols="network",
        )
        self._ui.metered_provider_popup.setTarget_(self._ui.actions)
        self._ui.metered_provider_popup.setAction_("menuAction:")
        self._ui.metered_provider_popup.setIdentifier_("metered-provider-popup")
        key_views.append(self._ui.metered_provider_popup)
        y += T.ROW_GAP

        creating_new = bool(getattr(self._ui, "_metered_creating_new", False))
        provider_changed = (
            current_acct is not None
            and provider != current_acct.provider
        )
        acct_id_val = current_acct.account_id if current_acct else f"{provider.split('_')[0]}-main"
        acct_label_val = (
            spec.short_label if provider_changed
            else (current_acct.label if current_acct else spec.short_label)
        )
        acct_curr_val = (
            spec.default_currency if provider_changed
            else (current_acct.currency if current_acct else spec.default_currency)
        )
        acct_base_val = (
            spec.default_upstream_url if provider_changed
            else (current_acct.base_url if current_acct else spec.default_upstream_url)
        )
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

        self._ui.metered_enabled_btn, y = checkbox(body, "启用此按量账号监控", acct_enabled_val, y, field_width)
        key_views.append(self._ui.metered_enabled_btn)
        y += 4

        y, self._ui.fields["m_id"], self._ui.field_wells["m_id"] = form_row(
            body, "账号标识（仅小写字母/数字/-/_）", acct_id_val, False, y, field_width)
        if hasattr(self._ui.fields["m_id"], "setFont_"):
            self._ui.fields["m_id"].setFont_(T.mono_font(12.0))
        if current_acct is not None:
            self._ui.fields["m_id"].setEnabled_(False)
        key_views.append(self._ui.fields["m_id"])
        y += T.ROW_GAP

        y, self._ui.fields["m_label"], self._ui.field_wells["m_label"] = form_row(
            body, "显示名称", acct_label_val, False, y, field_width)
        key_views.append(self._ui.fields["m_label"])
        y += T.ROW_GAP

        self._ui.metered_reuse_btn = None
        if spec.supports_reuse_plan_credentials:
            self._ui.metered_reuse_btn, y = checkbox(
                body, "复用同服务商套餐监控的 AK/SK（免重复输入）", acct_reuse_val, y, field_width)
            self._ui.metered_reuse_btn.setTarget_(self._ui.actions)
            self._ui.metered_reuse_btn.setAction_("menuAction:")
            self._ui.metered_reuse_btn.setIdentifier_("metered-reuse-toggle")
            key_views.append(self._ui.metered_reuse_btn)
            y += 4

        y = self._build_metered_auth_fields(body, y, field_width, current_acct, spec, key_views)

        y, self._ui.fields["m_base_url"], self._ui.field_wells["m_base_url"] = form_row(
            body, "上游 HTTPS Base URL", acct_base_val, False, y, field_width)
        if hasattr(self._ui.fields["m_base_url"], "setFont_"):
            self._ui.fields["m_base_url"].setFont_(T.mono_font(12.0))
        key_views.append(self._ui.fields["m_base_url"])
        y += T.ROW_GAP

        y, self._ui.fields["m_currency"], self._ui.field_wells["m_currency"] = form_row(
            body, "结算币种（如 CNY / USD）", acct_curr_val, False, y, field_width)
        key_views.append(self._ui.fields["m_currency"])
        y += T.ROW_GAP

        for key, title, attr in (
            ("m_daily_budget", "日预算上限（留空不限制）", "daily_budget"),
            ("m_monthly_budget", "月预算上限（留空不限制）", "monthly_budget"),
            ("m_balance_thresh", "低余额预警阈值", "balance_alert_threshold"),
            ("m_spike_thresh", "10 分钟消费突增阈值", "spike_10m_threshold"),
        ):
            val = decimal_to_str(getattr(current_acct, attr)) or "" if current_acct else ""
            y, self._ui.fields[key], self._ui.field_wells[key] = kv_numeric_row(
                body, title, val, y, field_width, unit=acct_curr_val)
            key_views.append(self._ui.fields[key])
            y += T.ROW_GAP

        self._ui.metered_inject_key_btn, y = checkbox(
            body, "通过本地代理自动注入该账号 API Key", acct_inject_val, y, field_width)
        if spec.auth_kind == "ak_sk":
            self._ui.metered_inject_key_btn.setState_(A.NSControlStateValueOff)
            self._ui.metered_inject_key_btn.setEnabled_(False)
        key_views.append(self._ui.metered_inject_key_btn)
        y += 4

        acct_passthrough_val = current_acct.allow_unauthenticated_passthrough if current_acct else False
        self._ui.metered_passthrough_btn, y = checkbox(
            body, "允许本机免令牌透传（兼容无法附带 X-TPM-Proxy-Token 的客户端）",
            acct_passthrough_val, y, field_width)
        key_views.append(self._ui.metered_passthrough_btn)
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
        self._ui.metered_copy_proxy_btn = copy_btn
        key_views.append(copy_btn)
        y += 30

        return end_group(body, card_start, y, width), acct_curr_val

    def _load_metered_secret_cached(self, account_id: str, key_name: str):
        return cached_cred_get(
            self._ui,
            ("metered_secret", account_id, key_name),
            lambda: self._ui.storage.load_metered_secret(account_id, key_name),
        )

    def _build_metered_auth_fields(self, body, y, field_width, current_acct, spec, key_views):
        if spec.auth_kind == "ak_sk":
            existing_ak = ""
            if current_acct is not None:
                try:
                    existing_ak = self._load_metered_secret_cached(current_acct.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
            y, self._ui.fields["m_ak"], self._ui.field_wells["m_ak"] = form_row(
                body, "AccessKey ID", existing_ak, False, y, field_width)
            if hasattr(self._ui.fields["m_ak"], "setFont_"):
                self._ui.fields["m_ak"].setFont_(T.mono_font(12.0))
            key_views.append(self._ui.fields["m_ak"])
            y += T.ROW_GAP
            y, self._ui.fields["m_sk"], self._ui.field_wells["m_sk"] = form_row(
                body, "Secret AccessKey（留空保持已有值）", "", True, y, field_width)
            if hasattr(self._ui.fields["m_sk"], "setFont_"):
                self._ui.fields["m_sk"].setFont_(T.mono_font(12.0))
            key_views.append(self._ui.fields["m_sk"])
            y += T.ROW_GAP
            self.metered_reuse_toggled()
            return y

        has_key = False
        if current_acct is not None:
            try:
                has_key = bool(self._load_metered_secret_cached(current_acct.account_id, "api_key"))
            except QueryError:
                has_key = False
        key_title = "API Key（已保存，留空保持不变）" if has_key else f"API Key（{spec.key_hint}）"
        y, self._ui.fields["m_api_key"], self._ui.field_wells["m_api_key"] = form_row(
            body, key_title, "", True, y, field_width)
        if hasattr(self._ui.fields["m_api_key"], "setFont_"):
            self._ui.fields["m_api_key"].setFont_(T.mono_font(12.0))
        key_views.append(self._ui.fields["m_api_key"])
        return y + T.ROW_GAP

    def _snapshot_metered_draft(
        self,
        *,
        include_account: bool,
        include_price_inputs: bool = False,
    ) -> tuple[dict[str, str], dict[str, int]]:
        field_keys: list[str] = ["m_proxy_port", "m_fx_usd"]
        switch_attrs: list[str] = [
            "metered_proxy_enabled_btn",
            "metered_stream_usage_btn",
            "metered_proxy_respect_env_btn",
            *LOG_READER_SWITCH_ATTRS,
            "metered_alert_enabled_btn",
            "metered_fx_enabled_btn",
        ]
        if include_account:
            field_keys.extend((
                "m_id", "m_label", "m_ak", "m_sk", "m_api_key", "m_base_url", "m_currency",
                "m_daily_budget", "m_monthly_budget", "m_balance_thresh", "m_spike_thresh",
            ))
            switch_attrs.extend((
                "metered_enabled_btn", "metered_reuse_btn",
                "metered_inject_key_btn", "metered_passthrough_btn",
            ))
        if include_price_inputs:
            field_keys.extend(("m_price_prefix", "m_price_in", "m_price_out"))
        field_vals: dict[str, str] = {}
        for key in field_keys:
            field = self._ui.fields.get(key)
            if field is not None and (key != "m_id" or not hasattr(field, "isEnabled") or field.isEnabled()):
                field_vals[key] = str(field.stringValue())
        switch_vals: dict[str, int] = {}
        for attr in switch_attrs:
            btn = getattr(self._ui, attr, None)
            if btn is not None:
                switch_vals[attr] = btn.state()
        return field_vals, switch_vals

    def _restore_metered_draft(self, draft: tuple[dict[str, str], dict[str, int]]) -> None:
        field_vals, switch_vals = draft
        for key, val in field_vals.items():
            field = self._ui.fields.get(key)
            if field is not None and (key != "m_id" or not hasattr(field, "isEnabled") or field.isEnabled()):
                field.setStringValue_(val)
        for attr, state in switch_vals.items():
            btn = getattr(self._ui, attr, None)
            if btn is not None and (attr != "metered_inject_key_btn" or not hasattr(btn, "isEnabled") or btn.isEnabled()):
                btn.setState_(state)
        if "metered_reuse_btn" in switch_vals and getattr(self._ui, "metered_reuse_btn", None) is not None:
            self.metered_reuse_toggled()

    def _handle_metered_popup_rebuild(self, reason: str):
        self.invalidate_metered_test()
        if reason == "metered-select" and getattr(self._ui, "metered_account_popup", None) is not None:
            prefs = self._ui.storage.load_metered_preferences()
            acct_ids = getattr(self._ui, "_metered_account_ids", None)
            if acct_ids is None:
                acct_ids = [a.account_id for a in prefs.accounts]
            idx = self._ui.metered_account_popup.indexOfSelectedItem()
            if 0 <= idx < len(acct_ids):
                draft = self._snapshot_metered_draft(include_account=False, include_price_inputs=True)
                sel_id = acct_ids[idx]
                if sel_id is None:
                    self._build_metered_page(creating_new=True)
                else:
                    self._build_metered_page(selected_id=sel_id)
                self._restore_metered_draft(draft)
                self._ui.show_settings_page("metered")
        elif reason == "metered-provider" and getattr(self._ui, "metered_provider_popup", None) is not None:
            idx = self._ui.metered_provider_popup.indexOfSelectedItem()
            if 0 <= idx < len(METERED_PROVIDERS):
                draft = self._snapshot_metered_draft(include_account=False, include_price_inputs=True)
                provider = METERED_PROVIDERS[idx].id
                self._build_metered_page(
                    selected_id=getattr(self._ui, "_metered_selected_id", None),
                    override_provider=provider,
                    creating_new=bool(getattr(self._ui, "_metered_creating_new", False)),
                )
                self._restore_metered_draft(draft)
                self._ui.show_settings_page("metered")

    def metered_reuse_toggled(self):
        if getattr(self._ui, "metered_reuse_btn", None) is None:
            return
        reuse = self._ui.metered_reuse_btn.state() == A.NSControlStateValueOn
        for key in ("m_ak", "m_sk"):
            if key in self._ui.fields:
                self._ui.fields[key].setEnabled_(not reuse)
        if getattr(self._ui, "settings", None) is not None and getattr(self._ui, "settings_body", None) is not None:
            invalidate = getattr(self._ui.settings, "invalidateCursorRectsForView_", None)
            if callable(invalidate):
                invalidate(self._ui.settings_body)

    def metered_new_account_action(self):
        self.invalidate_metered_test()
        self._build_metered_page(creating_new=True)
        self._ui.show_settings_page("metered")
        self._ui.focus_settings_field("m_id")

    def _confirm_delete_metered_account(self, account_id: str) -> bool:
        override = getattr(self._ui, "_confirm_override", None)
        if override is not None:
            return bool(override([account_id])) if callable(override) else bool(override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_(f"删除按量账号「{account_id}」？")
        box.setInformativeText_("将删除该账号保存的凭据、官方账单缓存和本地事件记录。")
        box.addButtonWithTitle_("删除")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def metered_delete_account_action(self):
        sel_id = getattr(self._ui, "_metered_selected_id", None)
        if not sel_id:
            return
        if not getattr(self._ui, "_confirm_delete_metered_account", self._confirm_delete_metered_account)(sel_id):
            return
        self.invalidate_metered_test()
        try:
            prefs = self._ui.storage.load_metered_preferences()
            remaining = tuple(a for a in prefs.accounts if a.account_id != sel_id)
            if len(remaining) == len(prefs.accounts):
                return
            next_prefs = replace(prefs, accounts=remaining)
            self._ui.storage.save_metered_preferences(next_prefs)
            self._ui.storage.delete_metered_secrets(sel_id)
            cached_cred_invalidate(self._ui, prefix=("metered_secret", sel_id))
            self._ui.storage.delete_metered_account_data(sel_id)
        except QueryError as exc:
            self._ui.show_form_message(f"删除按量账号失败：{exc}", "error")
            return
        if getattr(self._ui, "metered_monitor", None) is not None:
            self._ui.metered_monitor.update_preferences(next_prefs)
        self._build_metered_page()
        self._ui.show_settings_page("metered")
        self._ui.show_form_message("已删除按量账号", "ok")

    def _metered_account_form_input(self) -> MeteredAccountFormInput:
        provider = getattr(self._ui, "_metered_form_provider", METERED_PROVIDERS[0].id)
        spec = get_metered_provider(provider)
        reuse = (
            self._ui.metered_reuse_btn.state() == A.NSControlStateValueOn
            if getattr(self._ui, "metered_reuse_btn", None) is not None
            else False
        )
        inject_key = (
            False
            if spec.auth_kind == "ak_sk"
            else self._ui.metered_inject_key_btn.state() == A.NSControlStateValueOn
        )
        return MeteredAccountFormInput(
            provider=provider,
            account_id=str(self._ui.fields["m_id"].stringValue()),
            label=str(self._ui.fields["m_label"].stringValue()),
            base_url=str(self._ui.fields["m_base_url"].stringValue()),
            currency=str(self._ui.fields["m_currency"].stringValue()),
            daily_budget=str(self._ui.fields["m_daily_budget"].stringValue()),
            monthly_budget=str(self._ui.fields["m_monthly_budget"].stringValue()),
            balance_threshold=str(self._ui.fields["m_balance_thresh"].stringValue()),
            spike_threshold=str(self._ui.fields["m_spike_thresh"].stringValue()),
            enabled=self._ui.metered_enabled_btn.state() == A.NSControlStateValueOn,
            reuse_plan_credentials=reuse,
            proxy_inject_key=inject_key,
            allow_unauthenticated_passthrough=(
                self._ui.metered_passthrough_btn.state() == A.NSControlStateValueOn
                if getattr(self._ui, "metered_passthrough_btn", None) is not None
                else False
            ),
            api_key=str(self._ui.fields["m_api_key"].stringValue()) if "m_api_key" in self._ui.fields else "",
            ak=str(self._ui.fields["m_ak"].stringValue()) if "m_ak" in self._ui.fields else "",
            sk=str(self._ui.fields["m_sk"].stringValue()) if "m_sk" in self._ui.fields else "",
        )

    def _collect_metered_account_from_form(self) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
        existing = self._ui.storage.load_metered_preferences().accounts
        return validate_metered_account_form(
            self._metered_account_form_input(),
            existing_accounts=existing,
            creating_new=bool(getattr(self._ui, "_metered_creating_new", False)),
            selected_id=getattr(self._ui, "_metered_selected_id", None),
            load_secret=self._load_metered_secret_cached,
        )

    def metered_test_account_action(self):
        if getattr(self._ui, "_metered_test_inflight", False):
            return
        if hasattr(self._ui, "clear_field_errors"):
            self._ui.clear_field_errors()
        try:
            acct, api_key, creds = self._collect_metered_account_from_form()
        except FieldValidationError as exc:
            self._ui.show_form_message(exc.message, "error")
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error(exc.field, exc.message)
            self._ui.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self._ui.show_form_message(exc.message, "error")
            return

        monitor = getattr(self._ui, "metered_monitor", None)
        if monitor is None:
            self._ui.show_form_message("按量监控未初始化", "error")
            return
        self._ui._metered_test_seq = getattr(self._ui, "_metered_test_seq", 0) + 1
        seq = self._ui._metered_test_seq
        self._ui._metered_test_inflight = True
        if getattr(self._ui, "metered_test_btn", None) is not None:
            self._ui.metered_test_btn.setTitle_("测试中…")
            self._ui.metered_test_btn.setEnabled_(False)
        self._ui.settings_messages["metered"] = ("正在测试连接…", "neutral")
        if getattr(self._ui, "settings_page", None) == "metered":
            self._ui.render_settings_message()

        def worker():
            try:
                msg = monitor.test_account(acct, api_key=api_key, credentials=creds)
                self._ui._metered_test_events.put((seq, True, msg))
            except QueryError as exc:
                self._ui._metered_test_events.put((seq, False, exc.message))
            except Exception as exc:
                logging.getLogger(__name__).exception("Unexpected error testing metered account")
                self._ui._metered_test_events.put((seq, False, str(exc) or "连接测试失败"))

        threading.Thread(target=worker, name="metered-test-account", daemon=True).start()

    def drain_metered_test(self):
        events = getattr(self._ui, "_metered_test_events", None)
        if events is None:
            return
        latest = None
        while True:
            try:
                latest = events.get_nowait()
            except queue.Empty:
                break
        if latest is None:
            return
        seq, ok, message = latest
        if seq != getattr(self._ui, "_metered_test_seq", 0):
            return
        self._ui._metered_test_inflight = False
        btn = getattr(self._ui, "metered_test_btn", None)
        if btn is not None:
            btn.setTitle_("测试连接")
            btn.setEnabled_(True)
        self._ui.settings_messages["metered"] = (message, "ok" if ok else "error")
        if (
            self._ui.settings is not None
            and self._ui.settings.isVisible()
            and getattr(self._ui, "settings_page", None) == "metered"
        ):
            self._ui.render_settings_message()

    def metered_add_price_action(self):
        if hasattr(self._ui, "clear_field_errors"):
            self._ui.clear_field_errors()
        try:
            rule = build_custom_price_rule(
                getattr(self._ui, "_metered_form_provider", "*"),
                str(self._ui.fields["m_price_prefix"].stringValue()),
                str(self._ui.fields["m_price_in"].stringValue()),
                str(self._ui.fields["m_price_out"].stringValue()),
                str(self._ui.fields["m_currency"].stringValue()),
            )
        except FieldValidationError as exc:
            self._ui.show_form_message(exc.message, "error")
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error(exc.field, exc.message)
            self._ui.focus_settings_field(exc.field, shake=True)
            return
        try:
            updated = save_custom_price_rule(self._ui.storage, rule)
            prefs = self._ui.storage.load_metered_preferences()
        except QueryError as exc:
            self._ui.show_form_message(f"保存自定义单价失败：{exc}", "error")
            return
        if getattr(self._ui, "metered_monitor", None) is not None:
            self._ui.metered_monitor.update_preferences(prefs, pricing_overrides=updated)
        draft = self._snapshot_metered_draft(include_account=True, include_price_inputs=False)
        self._build_metered_page(
            selected_id=getattr(self._ui, "_metered_selected_id", None),
            creating_new=bool(getattr(self._ui, "_metered_creating_new", False)),
            override_provider=getattr(self._ui, "_metered_form_provider", None),
        )
        self._restore_metered_draft(draft)
        self._ui.show_settings_page("metered")
        self._ui.show_form_message(f"已保存 {rule.model_prefix} 单价覆盖", "ok")

    def metered_delete_price_action(self, rule_id: str, prefix: str = ""):
        try:
            updated = delete_custom_price_rule(self._ui.storage, rule_id)
            prefs = self._ui.storage.load_metered_preferences()
        except QueryError as exc:
            self._ui.show_form_message(f"删除自定义单价失败：{exc}", "error")
            return
        if getattr(self._ui, "metered_monitor", None) is not None:
            self._ui.metered_monitor.update_preferences(prefs, pricing_overrides=updated)
        draft = self._snapshot_metered_draft(include_account=True, include_price_inputs=True)
        self._build_metered_page(
            selected_id=getattr(self._ui, "_metered_selected_id", None),
            creating_new=bool(getattr(self._ui, "_metered_creating_new", False)),
            override_provider=getattr(self._ui, "_metered_form_provider", None),
        )
        self._restore_metered_draft(draft)
        self._ui.show_settings_page("metered")
        label = f" {prefix}" if prefix else ""
        self._ui.show_form_message(f"已删除{label}单价覆盖", "ok")

    def save_metered_settings(self):
        if hasattr(self._ui, "clear_field_errors"):
            self._ui.clear_field_errors()
        try:
            has_entered_secret = any(
                k in self._ui.fields and bool(str(self._ui.fields[k].stringValue()).strip())
                for k in ("m_api_key", "m_ak", "m_sk")
            )
            reuse_checked = (
                self._ui.metered_reuse_btn is not None
                and self._ui.metered_reuse_btn.state() == A.NSControlStateValueOn
            )
            form = MeteredSettingsFormInput(
                proxy_enabled=self._ui.metered_proxy_enabled_btn.state() == A.NSControlStateValueOn,
                proxy_port=str(self._ui.fields["m_proxy_port"].stringValue()),
                inject_stream_usage=self._ui.metered_stream_usage_btn.state() == A.NSControlStateValueOn,
                proxy_respect_env_proxy=(
                    self._ui.metered_proxy_respect_env_btn.state() == A.NSControlStateValueOn
                ),
                **read_log_reader_form_flags(self._ui),
                fx_enabled=self._ui.metered_fx_enabled_btn.state() == A.NSControlStateValueOn,
                fx_usd=str(self._ui.fields["m_fx_usd"].stringValue()),
                alert_enabled=self._ui.metered_alert_enabled_btn.state() == A.NSControlStateValueOn,
                account_form=self._metered_account_form_input(),
                creating_new=bool(getattr(self._ui, "_metered_creating_new", False)),
                selected_id=getattr(self._ui, "_metered_selected_id", None),
                has_entered_secret=has_entered_secret,
                reuse_checked=reuse_checked,
            )
            next_prefs, saved_id = save_metered_settings_form(form, storage=self._ui.storage)
            cached_cred_invalidate(self._ui, prefix=("metered_secret",))
            self.invalidate_metered_test()
            if getattr(self._ui, "metered_monitor", None) is not None:
                self._ui.metered_monitor.update_preferences(next_prefs, force_refresh=True)
            if next_prefs.alert_enabled:
                self._ui.notifier.request_authorization()
            self._build_metered_page(selected_id=saved_id)
            self._ui.show_settings_page("metered")
            self._ui.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self._ui.show_form_message(exc.message, "error")
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error(exc.field, exc.message)
            self._ui.focus_settings_field(exc.field, shake=True)
        except QueryError as exc:
            self._ui.show_form_message(exc.message, "error")
