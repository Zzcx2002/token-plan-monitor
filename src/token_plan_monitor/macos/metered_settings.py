"""Pay-as-you-go (metered) settings page and actions for macOS."""
from __future__ import annotations

import logging
import queue
import threading

import AppKit as A
import Foundation as F

from ..metered_models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredProxyConfig,
    decimal_to_str,
    optional_decimal,
    parse_decimal,
)
from ..metered_pricing import ModelPriceRule
from ..metered_providers import METERED_PROVIDERS, get_metered_provider, validate_upstream_url
from ..models import Credentials, QueryError
from . import theme as T
from .layout import FieldValidationError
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
    popup_kv_row,
    rect,
    stretch_label,
)


class MeteredSettingsMixin:
    def _build_metered_page(
        self,
        selected_id: str | None = None,
        *,
        override_provider: str | None = None,
        creating_new: bool = False,
    ):
        for stale_key in [k for k in self.fields if k.startswith("m_")]:
            self.fields.pop(stale_key, None)
            self.field_wells.pop(stale_key, None)
        prefs = self.storage.load_metered_preferences()
        self._metered_prefs_draft = prefs
        accounts = list(prefs.accounts)

        current_acct = self._resolve_metered_selection(accounts, selected_id, creating_new)
        provider = override_provider or (
            current_acct.provider if current_acct is not None else METERED_PROVIDERS[0].id
        )
        self._metered_form_provider = provider
        spec = get_metered_provider(provider)

        body, width, field_width = self.settings_document("metered")
        key_views = []

        y, acct_curr_val = self._build_metered_account_card(
            body, width, field_width, prefs, accounts, current_acct, provider, spec, key_views,
        )
        y = self._build_metered_pipeline_card(body, width, field_width, y, prefs)
        y = self._build_metered_fx_and_pricing_card(
            body, width, field_width, y, prefs, acct_curr_val,
        )

        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["metered"] = [v for v in key_views if v is not None]

    def _resolve_metered_selection(self, accounts, selected_id, creating_new):
        if creating_new:
            self._metered_selected_id = None
            self._metered_creating_new = True
            return None
        self._metered_creating_new = False
        if selected_id and any(a.account_id == selected_id for a in accounts):
            self._metered_selected_id = selected_id
        elif getattr(self, "_metered_selected_id", None) and any(
            a.account_id == self._metered_selected_id for a in accounts
        ):
            pass
        else:
            self._metered_selected_id = accounts[0].account_id if accounts else None
        return next(
            (a for a in accounts if a.account_id == self._metered_selected_id),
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
            titles = [f"{a.label}（{get_metered_provider(a.provider).short_label}）" for a in accounts]
            sel_idx = (
                [a.account_id for a in accounts].index(current_acct.account_id)
                if current_acct is not None
                else 0
            )
            y, self.metered_account_popup = popup_kv_row(
                body, "已配置账号", y, field_width, titles, sel_idx, popup_width=190,
            )
            self.metered_account_popup.setTarget_(self.actions)
            self.metered_account_popup.setAction_("menuAction:")
            self.metered_account_popup.setIdentifier_("metered-account-popup")
            key_views.append(self.metered_account_popup)
            y += T.ROW_GAP
        else:
            self.metered_account_popup = None

        button(body, "新增账号", T.PAGE_INSET, y, 88, self.actions, "metered-new-account", bezel="recessed", height=26)
        btn_test = button(body, "测试连接", T.PAGE_INSET + 96, y, 88, self.actions, "metered-test-account", bezel="recessed", height=26)
        btn_test.setEnabled_(not getattr(self, "_metered_test_inflight", False))
        self.metered_test_btn = btn_test
        btn_del = button(body, "删除账号", T.PAGE_INSET + 192, y, 88, self.actions, "metered-delete-account", bezel="recessed", height=26)
        btn_del.setEnabled_(current_acct is not None)
        y += 32

        prov_ids = [s.id for s in METERED_PROVIDERS]
        prov_idx = prov_ids.index(provider)
        y, self.metered_provider_popup = popup_kv_row(
            body, "服务商", y, field_width, [s.label for s in METERED_PROVIDERS], prov_idx, popup_width=210,
        )
        self.metered_provider_popup.setTarget_(self.actions)
        self.metered_provider_popup.setAction_("menuAction:")
        self.metered_provider_popup.setIdentifier_("metered-provider-popup")
        key_views.append(self.metered_provider_popup)
        y += T.ROW_GAP

        creating_new = bool(getattr(self, "_metered_creating_new", False))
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

        self.metered_enabled_btn, y = checkbox(body, "启用此按量账号监控", acct_enabled_val, y, field_width)
        y += 4

        y, self.fields["m_id"], self.field_wells["m_id"] = form_row(
            body, "账号标识（仅小写字母/数字/-/_）", acct_id_val, False, y, field_width)
        if current_acct is not None:
            self.fields["m_id"].setEnabled_(False)
        key_views.append(self.fields["m_id"])
        y += T.ROW_GAP

        y, self.fields["m_label"], self.field_wells["m_label"] = form_row(
            body, "显示名称", acct_label_val, False, y, field_width)
        key_views.append(self.fields["m_label"])
        y += T.ROW_GAP

        self.metered_reuse_btn = None
        if spec.supports_reuse_plan_credentials:
            self.metered_reuse_btn, y = checkbox(
                body, "复用同服务商套餐监控的 AK/SK（免重复输入）", acct_reuse_val, y, field_width)
            self.metered_reuse_btn.setTarget_(self.actions)
            self.metered_reuse_btn.setAction_("menuAction:")
            self.metered_reuse_btn.setIdentifier_("metered-reuse-toggle")
            y += 4

        y = self._build_metered_auth_fields(body, y, field_width, current_acct, spec, key_views)

        y, self.fields["m_base_url"], self.field_wells["m_base_url"] = form_row(
            body, "上游 HTTPS Base URL", acct_base_val, False, y, field_width)
        key_views.append(self.fields["m_base_url"])
        y += T.ROW_GAP

        y, self.fields["m_currency"], self.field_wells["m_currency"] = form_row(
            body, "结算币种（如 CNY / USD）", acct_curr_val, False, y, field_width)
        key_views.append(self.fields["m_currency"])
        y += T.ROW_GAP

        for key, title, attr in (
            ("m_daily_budget", "日预算上限（留空不限制）", "daily_budget"),
            ("m_monthly_budget", "月预算上限（留空不限制）", "monthly_budget"),
            ("m_balance_thresh", "低余额预警阈值", "balance_alert_threshold"),
            ("m_spike_thresh", "10 分钟消费突增阈值", "spike_10m_threshold"),
        ):
            val = decimal_to_str(getattr(current_acct, attr)) or "" if current_acct else ""
            y, self.fields[key], self.field_wells[key] = kv_numeric_row(
                body, title, val, y, field_width, unit=acct_curr_val)
            y += T.ROW_GAP

        self.metered_inject_key_btn, y = checkbox(
            body, "通过本地代理自动注入该账号 API Key", acct_inject_val, y, field_width)
        if spec.auth_kind == "ak_sk":
            self.metered_inject_key_btn.setState_(A.NSControlStateValueOff)
            self.metered_inject_key_btn.setEnabled_(False)
        y += 4

        base_norm = acct_base_val.rstrip("/")
        proxy_suffix = "/v1" if base_norm.endswith("/v1") else ""
        proxy_url = f"http://127.0.0.1:{prefs.proxy.port}/p/{acct_id_val}{proxy_suffix}"
        copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 168, 26))
        copy_btn.setBezelStyle_(A.NSBezelStyleRounded)
        copy_btn.setFont_(T.sized_font(12, "medium"))
        copy_btn.configure("复制本地代理地址", proxy_url)
        body.addSubview_(copy_btn)
        self.metered_copy_proxy_btn = copy_btn
        y += 30

        return end_group(body, card_start, y, width), acct_curr_val

    def _build_metered_auth_fields(self, body, y, field_width, current_acct, spec, key_views):
        if spec.auth_kind == "ak_sk":
            existing_ak = ""
            if current_acct is not None:
                try:
                    existing_ak = self.storage.load_metered_secret(current_acct.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
            y, self.fields["m_ak"], self.field_wells["m_ak"] = form_row(
                body, "AccessKey ID", existing_ak, False, y, field_width)
            key_views.append(self.fields["m_ak"])
            y += T.ROW_GAP
            y, self.fields["m_sk"], self.field_wells["m_sk"] = form_row(
                body, "Secret AccessKey（留空保持已有值）", "", True, y, field_width)
            key_views.append(self.fields["m_sk"])
            y += T.ROW_GAP
            self.metered_reuse_toggled()
            return y

        has_key = False
        if current_acct is not None:
            try:
                has_key = bool(self.storage.load_metered_secret(current_acct.account_id, "api_key"))
            except QueryError:
                has_key = False
        key_title = "API Key（已保存，留空保持不变）" if has_key else f"API Key（{spec.key_hint}）"
        y, self.fields["m_api_key"], self.field_wells["m_api_key"] = form_row(
            body, key_title, "", True, y, field_width)
        key_views.append(self.fields["m_api_key"])
        return y + T.ROW_GAP

    def _build_metered_pipeline_card(
        self, body, width: float, field_width: float, y: float, prefs: MeteredPreferences,
    ) -> float:
        p_start = group_title(body, "实时计量通道（默认全关，仅本机）", y, field_width)
        y = p_start + T.CARD_PAD
        self.metered_proxy_enabled_btn, y = checkbox(
            body, "开启本地回环计量代理（127.0.0.1，零正文落盘）",
            prefs.proxy.enabled, y, field_width)
        y += 4
        y, self.fields["m_proxy_port"], self.field_wells["m_proxy_port"] = kv_numeric_row(
            body, "代理监听端口（1024–65535）", str(prefs.proxy.port), y, field_width)
        y += T.ROW_GAP
        self.metered_stream_usage_btn, y = checkbox(
            body, "流式请求自动附带 include_usage", prefs.proxy.inject_stream_usage, y, field_width)
        y += 4
        proxy_token = None
        if hasattr(self, "metered_monitor") and self.metered_monitor is not None:
            try:
                proxy_token = self.metered_monitor.get_proxy_token()
            except Exception:
                proxy_token = None
        tok_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, 168, 26))
        tok_btn.setBezelStyle_(A.NSBezelStyleRounded)
        tok_btn.setFont_(T.sized_font(12, "medium"))
        tok_btn.configure("复制本地代理令牌", proxy_token or "")
        tok_btn.setEnabled_(bool(proxy_token))
        body.addSubview_(tok_btn)
        self.metered_copy_token_btn = tok_btn
        tok_hint = "启用 Key 注入时，客户端需携带此本地令牌" if proxy_token else "本地代理令牌暂不可用"
        stretch_label(body, tok_hint, y + 4, field_width - 180, role="caption", color=SECONDARY)
        body.subviews()[-1].setFrameOrigin_(F.NSMakePoint(T.PAGE_INSET + 178, y + 4))
        y += 30
        y += T.ROW_GAP
        self.metered_log_enabled_btn, y = checkbox(
            body, "开启免代理本机 Agent 日志被动计量", prefs.log_reader.enabled, y, field_width,
            subtitle="只读增量解析本机 Claude Code / Codex 会话 JSONL Token 用量")
        y += 4
        self.metered_log_claude_btn, y = checkbox(body, "解析 Claude Code 日志", prefs.log_reader.claude_enabled, y, field_width)
        self.metered_log_codex_btn, y = checkbox(body, "解析 Codex 日志", prefs.log_reader.codex_enabled, y, field_width)
        self.metered_log_antigravity_btn, y = checkbox(
            body, "解析 Antigravity 日志", prefs.log_reader.antigravity_enabled, y, field_width
        )
        return end_group(body, p_start, y + 4, width)

    def _build_metered_fx_and_pricing_card(
        self,
        body,
        width: float,
        field_width: float,
        y: float,
        prefs: MeteredPreferences,
        acct_curr_val: str,
    ) -> float:
        f_start = group_title(body, "多币种参考汇率与自定义单价", y, field_width)
        y = f_start + T.CARD_PAD
        self.metered_alert_enabled_btn, y = checkbox(body, "启用按量余额 / 预算 / 突增系统通知", prefs.alert_enabled, y, field_width)
        y += 4
        self.metered_fx_enabled_btn, y = checkbox(
            body, "开启参考汇率汇总折算（结果带 ≈ 前缀）", prefs.fx.enabled, y, field_width)
        y += 4
        usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
        y, self.fields["m_fx_usd"], self.field_wells["m_fx_usd"] = kv_numeric_row(
            body, "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", y, field_width, unit="CNY")
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP

        y, self.fields["m_price_prefix"], self.field_wells["m_price_prefix"] = form_row(
            body, "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", False, y, field_width)
        y += T.ROW_GAP
        y, self.fields["m_price_in"], self.field_wells["m_price_in"] = kv_numeric_row(
            body, "输入单价（每百万 Token）", "", y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        y, self.fields["m_price_out"], self.field_wells["m_price_out"] = kv_numeric_row(
            body, "输出单价（每百万 Token）", "", y, field_width, unit=acct_curr_val)
        y += T.ROW_GAP
        button(body, "保存单价覆盖", T.PAGE_INSET, y, 118, self.actions, "metered-add-price", bezel="recessed", height=26)
        overrides = self.storage.load_pricing_overrides()
        stretch_label(body, f"已保存自定义单价：{len(overrides)} 条", y + 4, field_width - 130,
                      role="caption", color=SECONDARY)
        # align status label to the right of add_price_btn
        body.subviews()[-1].setFrameOrigin_(F.NSMakePoint(T.PAGE_INSET + 128, y + 4))
        y += 32
        return end_group(body, f_start, y, width)

    def _handle_metered_popup_rebuild(self, reason: str):
        if reason == "metered-select" and getattr(self, "metered_account_popup", None) is not None:
            prefs = self.storage.load_metered_preferences()
            idx = self.metered_account_popup.indexOfSelectedItem()
            if 0 <= idx < len(prefs.accounts):
                self._build_metered_page(selected_id=prefs.accounts[idx].account_id)
                self.show_settings_page("metered")
        elif reason == "metered-provider" and getattr(self, "metered_provider_popup", None) is not None:
            idx = self.metered_provider_popup.indexOfSelectedItem()
            if 0 <= idx < len(METERED_PROVIDERS):
                provider = METERED_PROVIDERS[idx].id
                self._build_metered_page(
                    selected_id=getattr(self, "_metered_selected_id", None),
                    override_provider=provider,
                    creating_new=bool(getattr(self, "_metered_creating_new", False)),
                )
                self.show_settings_page("metered")

    def metered_reuse_toggled(self):
        if getattr(self, "metered_reuse_btn", None) is None:
            return
        reuse = self.metered_reuse_btn.state() == A.NSControlStateValueOn
        for key in ("m_ak", "m_sk"):
            if key in self.fields:
                self.fields[key].setEnabled_(not reuse)

    def metered_new_account_action(self):
        self._build_metered_page(creating_new=True)
        self.show_settings_page("metered")
        self.focus_settings_field("m_id")

    def _confirm_delete_metered_account(self, account_id: str) -> bool:
        if getattr(self, "_confirm_override", None) is not None:
            return bool(self._confirm_override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_(f"删除按量账号「{account_id}」？")
        box.setInformativeText_("将删除该账号保存的凭据、官方账单缓存和本地事件记录。")
        box.addButtonWithTitle_("删除")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def metered_delete_account_action(self):
        sel_id = getattr(self, "_metered_selected_id", None)
        if not sel_id:
            return
        if not self._confirm_delete_metered_account(sel_id):
            return
        prefs = self.storage.load_metered_preferences()
        remaining = tuple(a for a in prefs.accounts if a.account_id != sel_id)
        if len(remaining) == len(prefs.accounts):
            return
        next_prefs = MeteredPreferences(
            accounts=remaining,
            proxy=prefs.proxy,
            log_reader=prefs.log_reader,
            fx=prefs.fx,
            alert_enabled=prefs.alert_enabled,
        )
        self.storage.save_metered_preferences(next_prefs)
        self.storage.delete_metered_secrets(sel_id)
        self.storage.delete_metered_account_data(sel_id)
        if hasattr(self, "metered_monitor"):
            self.metered_monitor.update_preferences(next_prefs)
        self._build_metered_page()
        self.show_settings_page("metered")
        self.show_form_message("已删除按量账号", "ok")

    def _collect_metered_account_from_form(self) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
        provider = getattr(self, "_metered_form_provider", METERED_PROVIDERS[0].id)
        spec = get_metered_provider(provider)
        acct_id = str(self.fields["m_id"].stringValue()).strip()
        label_txt = str(self.fields["m_label"].stringValue()).strip()
        base_url = str(self.fields["m_base_url"].stringValue()).strip()
        if base_url:
            try:
                base_url = validate_upstream_url(base_url)
            except QueryError as exc:
                raise FieldValidationError("m_base_url", exc.message) from exc
        elif provider == "openai_compatible":
            raise FieldValidationError("m_base_url", "通用兼容模式必须填写 https:// 上游 Base URL")

        currency = str(self.fields["m_currency"].stringValue()).strip().upper() or spec.default_currency

        def _opt_money(key: str):
            raw = str(self.fields[key].stringValue()).strip()
            if not raw:
                return None
            try:
                return optional_decimal(raw, field_name=key)
            except ValueError as exc:
                raise FieldValidationError(key, "请输入合法的非负金额数字") from exc

        daily_b = _opt_money("m_daily_budget")
        monthly_b = _opt_money("m_monthly_budget")
        bal_t = _opt_money("m_balance_thresh")
        spike_t = _opt_money("m_spike_thresh")

        reuse = (
            self.metered_reuse_btn.state() == A.NSControlStateValueOn
            if getattr(self, "metered_reuse_btn", None) is not None
            else False
        )
        existing_acct = next(
            (a for a in self.storage.load_metered_preferences().accounts if a.account_id == acct_id),
            None,
        )
        preserve_region = existing_acct.region if existing_acct is not None else "cn-beijing"
        preserve_refresh = existing_acct.refresh_minutes if existing_acct is not None else 15
        inject_key = (
            False
            if spec.auth_kind == "ak_sk"
            else self.metered_inject_key_btn.state() == A.NSControlStateValueOn
        )
        try:
            acct = MeteredAccountConfig(
                account_id=acct_id,
                provider=provider,
                label=label_txt,
                enabled=self.metered_enabled_btn.state() == A.NSControlStateValueOn,
                base_url=base_url,
                region=preserve_region,
                reuse_plan_credentials=reuse,
                currency=currency,
                refresh_minutes=preserve_refresh,
                daily_budget=daily_b,
                monthly_budget=monthly_b,
                balance_alert_threshold=bal_t,
                spike_10m_threshold=spike_t,
                proxy_inject_key=inject_key,
            )
        except QueryError as exc:
            target = "m_id" if "ID" in exc.message else "m_label"
            raise FieldValidationError(target, exc.message) from exc

        api_key: str | None = None
        creds: Credentials | None = None
        if spec.auth_kind == "ak_sk" and not reuse:
            ak = str(self.fields["m_ak"].stringValue()).strip()
            sk = str(self.fields["m_sk"].stringValue()).strip()
            if not sk and not getattr(self, "_metered_creating_new", False):
                sk = self.storage.load_metered_secret(acct.account_id, "secret_access_key") or ""
            if ak or sk:
                try:
                    creds = Credentials(ak, sk)
                except QueryError as exc:
                    raise FieldValidationError("m_ak" if not ak else "m_sk", exc.message) from exc
        elif spec.auth_kind != "ak_sk":
            raw_key = str(self.fields["m_api_key"].stringValue()).strip()
            if raw_key:
                api_key = raw_key
            elif not getattr(self, "_metered_creating_new", False):
                api_key = self.storage.load_metered_secret(acct.account_id, "api_key")
        return acct, api_key, creds

    def metered_test_account_action(self):
        try:
            acct, api_key, creds = self._collect_metered_account_from_form()
        except FieldValidationError as exc:
            self.show_form_message(exc.message, "error")
            self.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self.show_form_message(exc.message, "error")
            return

        self._metered_test_seq = getattr(self, "_metered_test_seq", 0) + 1
        seq = self._metered_test_seq
        self._metered_test_inflight = True
        if getattr(self, "metered_test_btn", None) is not None:
            self.metered_test_btn.setEnabled_(False)
        self.show_form_message("正在测试连接…", "neutral")

        def worker():
            try:
                msg = self.metered_monitor.test_account(acct, api_key=api_key, credentials=creds)
                self._metered_test_events.put((seq, True, msg))
            except QueryError as exc:
                self._metered_test_events.put((seq, False, exc.message))
            except Exception as exc:
                logging.getLogger(__name__).exception("Unexpected error testing metered account")
                self._metered_test_events.put((seq, False, str(exc) or "连接测试失败"))

        threading.Thread(target=worker, name="metered-test-account", daemon=True).start()

    def drain_metered_test(self):
        events = getattr(self, "_metered_test_events", None)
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
        if seq != getattr(self, "_metered_test_seq", 0):
            return
        self._metered_test_inflight = False
        if getattr(self, "metered_test_btn", None) is not None:
            self.metered_test_btn.setEnabled_(True)
        if (
            self.settings is not None
            and self.settings.isVisible()
            and getattr(self, "settings_page", None) == "metered"
        ):
            self.show_form_message(message, "ok" if ok else "error")

    def metered_add_price_action(self):
        prefix = str(self.fields["m_price_prefix"].stringValue()).strip().lower()
        in_raw = str(self.fields["m_price_in"].stringValue()).strip()
        out_raw = str(self.fields["m_price_out"].stringValue()).strip()
        if not prefix:
            self.show_form_message("请填写模型前缀", "error")
            self.focus_settings_field("m_price_prefix", shake=True)
            return
        try:
            in_p = parse_decimal(in_raw, field_name="input")
            out_p = parse_decimal(out_raw, field_name="output")
            if in_p < 0 or out_p < 0:
                raise ValueError("negative price")
        except ValueError:
            self.show_form_message("请输入非负的输入/输出单价", "error")
            self.focus_settings_field("m_price_in", shake=True)
            return
        provider = getattr(self, "_metered_form_provider", "*")
        curr = str(self.fields["m_currency"].stringValue()).strip().upper() or "CNY"
        rule = ModelPriceRule(
            rule_id=f"custom.{provider}.{prefix}",
            provider=provider,
            model_prefix=prefix,
            currency=curr,
            input_per_m=in_p,
            output_per_m=out_p,
        )
        existing = [r for r in self.storage.load_pricing_overrides() if r.rule_id != rule.rule_id]
        existing.append(rule)
        self.storage.save_pricing_overrides(tuple(existing))
        self.metered_monitor.update_preferences(
            self.storage.load_metered_preferences(),
            pricing_overrides=tuple(existing),
        )
        self._build_metered_page(selected_id=getattr(self, "_metered_selected_id", None))
        self.show_settings_page("metered")
        self.show_form_message(f"已保存 {prefix} 单价覆盖", "ok")

    def save_metered_settings(self):
        try:
            port_raw = str(self.fields["m_proxy_port"].stringValue()).strip()
            if not port_raw.isdigit():
                raise FieldValidationError("m_proxy_port", "代理端口必须是 1024–65535 整数")
            try:
                proxy_cfg = MeteredProxyConfig(
                    enabled=self.metered_proxy_enabled_btn.state() == A.NSControlStateValueOn,
                    port=int(port_raw),
                    inject_stream_usage=self.metered_stream_usage_btn.state() == A.NSControlStateValueOn,
                )
            except QueryError as exc:
                raise FieldValidationError("m_proxy_port", exc.message) from exc
            log_cfg = MeteredLogReaderConfig(
                enabled=self.metered_log_enabled_btn.state() == A.NSControlStateValueOn,
                claude_enabled=self.metered_log_claude_btn.state() == A.NSControlStateValueOn,
                codex_enabled=self.metered_log_codex_btn.state() == A.NSControlStateValueOn,
                antigravity_enabled=self.metered_log_antigravity_btn.state() == A.NSControlStateValueOn,
            )
            prefs = self.storage.load_metered_preferences()
            usd_raw = str(self.fields["m_fx_usd"].stringValue()).strip() or "7.25"
            try:
                usd_rate = parse_decimal(usd_raw, field_name="fx_usd")
                preserved_rates = [(c, r) for c, r in prefs.fx.rates if c != "USD"]
                fx_cfg = FxConversionConfig(
                    enabled=self.metered_fx_enabled_btn.state() == A.NSControlStateValueOn,
                    target_currency=prefs.fx.target_currency,
                    rates=tuple([("USD", usd_rate), *preserved_rates]),
                )
            except (ValueError, QueryError) as exc:
                raise FieldValidationError("m_fx_usd", "参考汇率必须是大于 0 的数字") from exc

            accounts = list(prefs.accounts)

            # Save account edits when an account exists, user is creating one, or entered credentials
            has_entered_secret = any(
                k in self.fields and bool(str(self.fields[k].stringValue()).strip())
                for k in ("m_api_key", "m_ak", "m_sk")
            )
            reuse_checked = (
                self.metered_reuse_btn is not None
                and self.metered_reuse_btn.state() == A.NSControlStateValueOn
            )
            should_save_acct = (
                bool(accounts)
                or bool(getattr(self, "_metered_creating_new", False))
                or has_entered_secret
                or reuse_checked
            )
            saved_id = getattr(self, "_metered_selected_id", None)
            if should_save_acct:
                acct, api_key, creds = self._collect_metered_account_from_form()
                if getattr(self, "_metered_creating_new", False):
                    if any(a.account_id == acct.account_id for a in accounts):
                        raise FieldValidationError("m_id", f"账号标识 {acct.account_id} 已存在")
                    accounts.append(acct)
                else:
                    accounts = [acct if a.account_id == acct.account_id else a for a in accounts]
                    if not any(a.account_id == acct.account_id for a in accounts):
                        accounts.append(acct)
                if api_key:
                    self.storage.save_metered_secret(acct.account_id, "api_key", api_key)
                if creds is not None:
                    self.storage.save_metered_secret(acct.account_id, "access_key_id", creds.access_key_id)
                    self.storage.save_metered_secret(acct.account_id, "secret_access_key", creds.secret_access_key)
                saved_id = acct.account_id

            next_prefs = MeteredPreferences(
                accounts=tuple(accounts),
                proxy=proxy_cfg,
                log_reader=log_cfg,
                fx=fx_cfg,
                alert_enabled=self.metered_alert_enabled_btn.state() == A.NSControlStateValueOn,
            )
            self.storage.save_metered_preferences(next_prefs)
            self.metered_monitor.update_preferences(next_prefs, force_refresh=True)
            if next_prefs.alert_enabled:
                self.notifier.request_authorization()
            self._build_metered_page(selected_id=saved_id)
            self.show_settings_page("metered")
            self.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self.show_form_message(exc.message, "error")
            self.focus_settings_field(exc.field, shake=True)
        except QueryError as exc:
            self.show_form_message(exc.message, "error")
