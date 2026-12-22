"""Pay-as-you-go (metered) settings page and actions for macOS."""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import replace

import AppKit as A
import Foundation as F

from ..core.models import Credentials, QueryError
from ..metered.models import (
    MeteredAccountConfig,
    MeteredPreferences,
)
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
from .controller_base import UiController
from .layout import FieldValidationError
from .metered_settings_cards import (
    LOG_READER_SWITCH_ATTRS,
    build_metered_account_card,
    build_metered_auth_fields,
    build_metered_fx_and_pricing_card,
    build_metered_pipeline_card,
    delete_custom_price_rule,
    metered_account_popup_items,
    read_log_reader_form_flags,
)
from .settings_cache import cached_cred_get, cached_cred_invalidate
from .widgets import _stretch, text_label

__all__ = ["MeteredSettingsController", "metered_account_popup_items"]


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
        field_secs = getattr(self._ui, "_field_sections", None)
        for stale_key in [k for k in self._ui.fields if k.startswith("m_")]:
            self._ui.fields.pop(stale_key, None)
            self._ui.field_wells.pop(stale_key, None)
            if isinstance(field_secs, dict):
                field_secs.pop(stale_key, None)
        prefs = self._ui.storage.load_metered_preferences()
        self._ui._metered_prefs_draft = prefs
        accounts = list(prefs.accounts)

        current_acct = self._resolve_metered_selection(accounts, selected_id, creating_new)
        provider = override_provider or (
            current_acct.provider if current_acct is not None else METERED_PROVIDERS[0].id
        )
        self._ui._metered_form_provider = provider
        spec = get_metered_provider(provider)

        body, width, field_width = self._ui.settings_ctrl.settings_document("metered")
        key_views = []
        proxy_error = getattr(getattr(self._ui, "metered_state", None), "proxy_error", None) or ""
        top_y = T.GUTTER
        self._ui.metered_proxy_error_banner = None
        if proxy_error:
            err_box = _stretch(T.surface(
                body, T.PAGE_INSET, top_y, field_width, 32,
                fill="error-tint", corner=8, behind=False, border="error", border_width=1.0,
            ))
            err_lbl = _stretch(text_label(
                err_box, f"本地代理启动失败：{proxy_error}", 10, 7, max(1, field_width - 20),
                role="detail", color=T.tone("error"),
            ))
            bh = max(32.0, float(err_lbl.frame().size.height) + 14.0)
            err_box.setFrameSize_(F.NSMakeSize(field_width, bh))
            self._ui.metered_proxy_error_banner = err_box
            top_y += bh + T.ROW_GAP

        y, acct_curr_val = self._build_metered_account_card(
            body, width, field_width, prefs, accounts, current_acct, provider, spec, key_views, top_y=top_y,
        )
        y = build_metered_pipeline_card(
            self._ui, body, width, field_width, y, prefs, key_views, proxy_error=proxy_error,
        )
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
        *,
        top_y: float = T.GUTTER,
    ):
        return build_metered_account_card(
            self, body, width, field_width, prefs, accounts, current_acct, provider, spec, key_views,
            top_y=top_y,
        )

    def _load_metered_secret_cached(self, account_id: str, key_name: str):
        return cached_cred_get(
            self._ui,
            ("metered_secret", account_id, key_name),
            lambda: self._ui.storage.load_metered_secret(account_id, key_name),
        )

    def _build_metered_auth_fields(self, body, y, field_width, current_acct, spec, key_views):
        return build_metered_auth_fields(self, body, y, field_width, current_acct, spec, key_views)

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
                self._ui.settings_ctrl.show_settings_page("metered")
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
                self._ui.settings_ctrl.show_settings_page("metered")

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
        self._ui.settings_ctrl.show_settings_page("metered")
        self._ui.settings_ctrl.focus_settings_field("m_id")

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
        confirm_fn = self._ui.__dict__.get("_confirm_delete_metered_account") or self._confirm_delete_metered_account
        if not confirm_fn(sel_id):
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
            self._ui.settings_ctrl.show_form_message(f"删除按量账号失败：{exc}", "error")
            return
        if getattr(self._ui, "metered_monitor", None) is not None:
            self._ui.metered_monitor.update_preferences(next_prefs)
        self._build_metered_page()
        self._ui.settings_ctrl.show_settings_page("metered")
        self._ui.settings_ctrl.show_form_message("已删除按量账号", "ok")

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
            self._ui.settings_ctrl.show_form_message(exc.message, "error")
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error(exc.field, exc.message)
            self._ui.settings_ctrl.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            self._ui.settings_ctrl.show_form_message(exc.message, "error")
            return

        monitor = getattr(self._ui, "metered_monitor", None)
        if monitor is None:
            self._ui.settings_ctrl.show_form_message("按量监控未初始化", "error")
            return
        self._ui._metered_test_seq = getattr(self._ui, "_metered_test_seq", 0) + 1
        seq = self._ui._metered_test_seq
        self._ui._metered_test_inflight = True
        if getattr(self._ui, "metered_test_btn", None) is not None:
            self._ui.metered_test_btn.setTitle_("测试中…")
            self._ui.metered_test_btn.setEnabled_(False)
        self._ui.settings_messages["metered"] = ("正在测试连接…", "neutral")
        if getattr(self._ui, "settings_page", None) == "metered":
            self._ui.settings_ctrl.render_settings_message()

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
            self._ui.settings_ctrl.render_settings_message()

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
            self._ui.settings_ctrl.show_form_message(exc.message, "error")
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error(exc.field, exc.message)
            self._ui.settings_ctrl.focus_settings_field(exc.field, shake=True)
            return
        try:
            updated = save_custom_price_rule(self._ui.storage, rule)
            prefs = self._ui.storage.load_metered_preferences()
        except QueryError as exc:
            self._ui.settings_ctrl.show_form_message(f"保存自定义单价失败：{exc}", "error")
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
        self._ui.settings_ctrl.show_settings_page("metered")
        self._ui.settings_ctrl.show_form_message(f"已保存 {rule.model_prefix} 单价覆盖", "ok")

    def metered_delete_price_action(self, rule_id: str, prefix: str = ""):
        try:
            updated = delete_custom_price_rule(self._ui.storage, rule_id)
            prefs = self._ui.storage.load_metered_preferences()
        except QueryError as exc:
            self._ui.settings_ctrl.show_form_message(f"删除自定义单价失败：{exc}", "error")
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
        self._ui.settings_ctrl.show_settings_page("metered")
        label = f" {prefix}" if prefix else ""
        self._ui.settings_ctrl.show_form_message(f"已删除{label}单价覆盖", "ok")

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
            self._ui.settings_ctrl.show_settings_page("metered")
            self._ui.settings_ctrl.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self._ui.settings_ctrl.show_form_message(exc.message, "error")
            if hasattr(self._ui, "show_field_error"):
                self._ui.show_field_error(exc.field, exc.message)
            self._ui.settings_ctrl.focus_settings_field(exc.field, shake=True)
        except QueryError as exc:
            self._ui.settings_ctrl.show_form_message(exc.message, "error")
