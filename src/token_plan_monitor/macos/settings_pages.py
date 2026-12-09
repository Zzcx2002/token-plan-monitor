"""Account and preferences tab builders for macOS SettingsWindow."""
from __future__ import annotations

from dataclasses import replace
import logging
import queue
import threading

import AppKit as A
import Foundation as F

from ..core.appearance import (
        CARD_PLAN_MODE_LABEL,
        CARD_PLAN_MODE_LABELS,
        CARD_PLAN_MODES,
        QUOTA_STYLE_LABEL,
        QUOTA_STYLE_LABELS,
        QUOTA_STYLES,
        THEME_LABELS,
        THEME_MODES,
)
from ..core.models import QueryError, QuotaWindow
from ..core.plan_profiles import (
        PLAN_SCOPE_LABELS,
        default_account_id,
        provider_plan_scopes,
        target_id_for,
)
from ..core.presentation import PLAN_LABELS, QuotaReading
from ..core.settings_rules import validate_plan_account_form
from ..providers import get_provider
from . import theme as T
from .layout import FieldValidationError, validate_configuration
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
        SECONDARY,
        KeyboardSegments,
        _pin_right,
        _stretch,
        button,
        card_surface,
        checkbox,
        disambiguate_titles,
        disclosure_image,
        end_group,
        form_row,
        group_title,
        kv_numeric_row,
        popup_kv_row,
        rect,
        set_popup_titles,
        stretch_label,
        text_label,
)


def build_alert_group(shell, body, y, field_width, width, enabled, threshold, reset):
        y = group_title(body, "通知", y, field_width)
        card_start = y
        y += T.CARD_PAD
        shell.alert_enabled_button, y = checkbox(
            body, "启用系统通知", enabled, y, field_width,
            subtitle="任一周期低于阈值时提醒一次，额度恢复或重置后可再次提醒")
        y += T.ROW_GAP + 2
        y, shell.fields["alert_threshold"], shell.field_wells["alert_threshold"] = kv_numeric_row(
            body, "低额度提醒阈值（1–99）", threshold, y, field_width, unit="%")
        y += T.ROW_GAP + 2
        shell.alert_reset_button, y = checkbox(body, "窗口重置时提醒", reset, y, field_width)
        y += T.ROW_GAP
        text, color = shell._alert_status_copy()
        shell.alert_status_box = _stretch(T.surface(
            body, T.PAGE_INSET, y, field_width, 28,
            fill="well-inset", corner=6, behind=False))
        shell.alert_status_label = _stretch(text_label(
            body, text, T.PAGE_INSET + 10, y + 6, max(1, field_width - 20), 12, color=color))
        shell.alert_status_label.setAccessibilityLabel_("系统通知状态")
        box_h = max(28, shell.alert_status_label.frame().size.height + 10)
        shell.alert_status_box.setFrameSize_(F.NSMakeSize(field_width, box_h))
        y += box_h + T.ROW_GAP
        return end_group(body, card_start, y, width)


def _plan_account_title(acct) -> str:
        prov_label = get_provider(acct.provider).label
        base = f"{acct.label}（{prov_label}）" if acct.label else prov_label
        return base if acct.enabled else f"{base} [已停用]"


def invalidate_plan_test(shell) -> None:
        shell._plan_test_seq = getattr(shell, "_plan_test_seq", 0) + 1
        shell._plan_test_inflight = False
        btn = getattr(shell, "plan_test_btn", None)
        if btn is not None and getattr(shell, "_account_query", None) is None:
                btn.setEnabled_(True)


def refresh_plan_account_popup(shell, current=None, accounts=None) -> None:
        loaded = current if current is not None else shell.storage.load_settings()
        accts = list(accounts) if accounts is not None else list(loaded.effective_accounts())
        creating_new = bool(getattr(shell, "_plan_creating_new", False))
        selected_id = getattr(shell, "_plan_selected_id", None)
        popup = getattr(shell, "plan_account_popup", None)
        if popup is None:
                if accts and getattr(shell, "settings", None) is not None:
                        saved_msg = shell.settings_messages.get("account")
                        sk_val = str(shell.fields["sk"].stringValue()) if "sk" in shell.fields else ""
                        target_cfg = replace(loaded, accounts=tuple(accts)) if hasattr(loaded, "accounts") else loaded
                        shell._build_account_page(
                                shell.settings_provider, target_cfg,
                                selected_id=selected_id, creating_new=creating_new,
                        )
                        if sk_val and "sk" in shell.fields:
                                shell.fields["sk"].setStringValue_(sk_val)
                        if saved_msg is not None:
                                shell.settings_messages["account"] = saved_msg
                        if getattr(shell, "settings_page", None) == "account":
                                shell.show_settings_page("account")
                        if getattr(shell, "_account_query", None) is not None:
                                shell.set_account_editable(False)
                return
        if not accts:
                shell._plan_account_ids = []
                set_popup_titles(popup, [])
                if getattr(shell, "plan_delete_btn", None) is not None:
                        shell.plan_delete_btn.setEnabled_(False)
                return
        titles = disambiguate_titles([_plan_account_title(a) for a in accts], [a.account_id for a in accts])
        account_ids: list[str | None] = [a.account_id for a in accts]
        if creating_new:
                titles.append("（新增账号）")
                account_ids.append(None)
                sel_idx = len(titles) - 1
        elif selected_id in account_ids:
                sel_idx = account_ids.index(selected_id)
        else:
                sel_idx = 0
                shell._plan_selected_id = accts[0].account_id
        shell._plan_account_ids = account_ids
        set_popup_titles(popup, titles)
        popup.selectItemAtIndex_(sel_idx)
        if getattr(shell, "plan_delete_btn", None) is not None and getattr(shell, "_account_query", None) is None:
                shell.plan_delete_btn.setEnabled_(not creating_new and shell._plan_selected_id is not None)


def _resolve_plan_selection(shell, accounts, selected_id, creating_new):
        if creating_new:
            shell._plan_selected_id = None
            shell._plan_creating_new = True
            return None
        shell._plan_creating_new = False
        if selected_id and any(a.account_id == selected_id for a in accounts):
            shell._plan_selected_id = selected_id
        elif getattr(shell, "_plan_selected_id", None) and any(
            a.account_id == shell._plan_selected_id for a in accounts
        ):
            pass
        else:
            active_acct_id = getattr(getattr(shell, "state", None), "account_id", "")
            if active_acct_id and any(a.account_id == active_acct_id for a in accounts):
                shell._plan_selected_id = active_acct_id
            else:
                shell._plan_selected_id = accounts[0].account_id if accounts else None
        return next(
            (a for a in accounts if a.account_id == shell._plan_selected_id),
            None,
        )


def build_account_page(
        shell,
        provider=None,
        current=None,
        *,
        selected_id: str | None = None,
        override_provider: str | None = None,
        creating_new: bool = False,
        label_override: str | None = None,
        enabled_override: bool | None = None,
):
        current = current if current is not None else shell.storage.load_settings()
        accounts = list(current.effective_accounts())
        current_acct = _resolve_plan_selection(shell, accounts, selected_id, creating_new)
        resolved_provider = (
            override_provider
            or (current_acct.provider if (current_acct is not None and provider is None) else None)
            or provider
            or (current_acct.provider if current_acct is not None else current.provider)
        )
        shell.settings_provider = resolved_provider
        spec = get_provider(resolved_provider)
        if spec.auth_mode == "local_ls" or creating_new:
            shell.existing = None
        else:
            try:
                if current_acct is not None and resolved_provider == current_acct.provider:
                    shell.existing = shell.storage.load_credentials(
                        resolved_provider, account_id=current_acct.account_id,
                    )
                elif not creating_new and len(accounts) <= 1:
                    shell.existing = shell.storage.load_credentials(resolved_provider)
                else:
                    shell.existing = None
            except QueryError as exc:
                shell.existing = None
                shell.settings_messages["account"] = (exc.message, "error")

        for stale_key in ("ak", "sk", "region", "plan_label"):
            shell.fields.pop(stale_key, None)
            shell.field_wells.pop(stale_key, None)

        body, width, field_width = shell.settings_document("account")
        key_views = []
        card_start = group_title(body, "账号连接", T.GUTTER, field_width)
        y = card_start + T.CARD_PAD

        if accounts:
            titles = disambiguate_titles(
                [_plan_account_title(a) for a in accounts],
                [a.account_id for a in accounts],
            )
            account_ids: list[str | None] = [a.account_id for a in accounts]
            if creating_new:
                titles.append("（新增账号）")
                account_ids.append(None)
                sel_idx = len(titles) - 1
            elif current_acct is not None:
                sel_idx = account_ids.index(current_acct.account_id)
            else:
                sel_idx = 0
            shell._plan_account_ids = account_ids
            y, shell.plan_account_popup = popup_kv_row(
                body, "已配置账号", y, field_width, titles, sel_idx, popup_width=210,
            )
            shell.plan_account_popup.setTarget_(shell.actions)
            shell.plan_account_popup.setAction_("menuAction:")
            shell.plan_account_popup.setIdentifier_("plan-account-popup")
            shell.plan_account_popup.setAccessibilityLabel_("已配置套餐账号")
            key_views.append(shell.plan_account_popup)
            y += T.ROW_GAP
        else:
            shell.plan_account_popup = None
            shell._plan_account_ids = []

        shell.plan_new_btn = button(
            body, "新增账号", T.PAGE_INSET, y, 88,
            shell.actions, "plan-new-account", bezel="recessed", height=26,
        )
        shell.plan_test_btn = button(
            body, "测试连接", T.PAGE_INSET + 96, y, 88,
            shell.actions, "plan-test-account", bezel="recessed", height=26,
        )
        shell.plan_test_btn.setEnabled_(
            not getattr(shell, "_plan_test_inflight", False) and getattr(shell, "_account_query", None) is None
        )
        shell.plan_delete_btn = button(
            body, "删除账号", T.PAGE_INSET + 192, y, 88,
            shell.actions, "plan-delete-account", bezel="recessed", height=26,
        )
        shell.plan_delete_btn.setEnabled_(current_acct is not None)
        y += 32

        y, shell.provider_popup = shell.settings_provider_popup(
            body, field_width, resolved_provider, "监控服务商", "provider", y, inline=True,
        )
        key_views.append(shell.provider_popup)
        y += T.ROW_GAP

        same_acct_provider = current_acct is not None and resolved_provider == current_acct.provider
        draft = shell.account_drafts.get(resolved_provider)
        label_val = (
            label_override if label_override is not None
            else draft[3] if (draft is not None and len(draft) > 3)
            else ("" if (creating_new or not same_acct_provider) else current_acct.label)
        )
        y, shell.fields["plan_label"], shell.field_wells["plan_label"] = form_row(
            body, "账号别名（可选）", label_val, False, y, field_width,
        )
        key_views.append(shell.fields["plan_label"])
        y += T.ROW_GAP

        enabled_val = (
            enabled_override if enabled_override is not None
            else (True if creating_new else (current_acct.enabled if current_acct else True))
        )
        shell.plan_enabled_btn, y = checkbox(body, "启用此账号", enabled_val, y, field_width)
        key_views.append(shell.plan_enabled_btn)
        y += 4

        scopes = provider_plan_scopes(resolved_provider)
        shell._plan_scope_choices = scopes
        cur_scope = (
            current_acct.plan_scope
            if (same_acct_provider and not creating_new and current_acct.plan_scope in scopes)
            else scopes[0]
        )
        y, shell.plan_scope_popup = popup_kv_row(
            body, "监控套餐范围", y, field_width,
            [PLAN_SCOPE_LABELS[s] for s in scopes], scopes.index(cur_scope), popup_width=190,
        )
        shell.plan_scope_popup.setAccessibilityLabel_("监控套餐范围")
        key_views.append(shell.plan_scope_popup)
        y += T.ROW_GAP

        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP

        if spec.auth_mode == "local_ls":
            y += stretch_label(body, spec.credential_note, y, field_width, role="detail", color=SECONDARY) + 2
            shell.help_expanded = False
            shell.help_button = button(body, "查看工作原理与边界", T.PAGE_INSET, y, 168,
                                      shell.actions, "credential-help", bezel="recessed")
            shell.help_button.setImage_(disclosure_image(False))
            shell.help_button.setImagePosition_(A.NSImageLeft)
            shell.help_button.setButtonType_(A.NSButtonTypeOnOff)
            shell.help_button.setAccessibilityLabel_("展开说明")
            shell.help_button.setAccessibilityExpanded_(False)
            y += T.BUTTON_HEIGHT
            shell.help_text = _stretch(text_label(body, spec.help_text, T.PAGE_INSET, y + T.LABEL_GAP,
                                                 field_width, role="detail", color=SECONDARY))
            shell.help_text.setHidden_(True)
            shell.credential_card = _stretch(card_surface(
                body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.CARD_PAD))
            body.setFrameSize_(F.NSMakeSize(width, y + T.CARD_PAD + T.GROUP_GAP))
            key_views.append(shell.help_button)
            shell.settings_key_order["account"] = key_views
            return

        ak = shell.existing.access_key_id if shell.existing else ""
        region = (
            current_acct.region
            if (same_acct_provider and not creating_new)
            else (current.region if (resolved_provider == current.provider and not creating_new) else spec.default_region)
        )
        if draft is not None:
            ak, secret, region = draft[0], draft[1], draft[2]
        else:
            secret = ""
        sk_hint = "沿用原 AK 时可留空" if shell.existing else "必填"
        for key, title, value, secure in (
            ("ak", spec.access_key_label, ak, False),
            ("sk", f"{spec.secret_key_label}（{sk_hint}）", secret, True),
            ("region", "地域（Region）", region, False),
        ):
            y, shell.fields[key], shell.field_wells[key] = form_row(body, title, value, secure, y, field_width)
            key_views.append(shell.fields[key])
            y += T.ROW_GAP
        y += stretch_label(body, spec.credential_note.format(store=shell.storage.credential_store_name),
                           y, field_width, role="detail", color=SECONDARY) + 2
        shell.help_expanded = False
        shell.help_button = button(body, "如何获取 AK/SK", T.PAGE_INSET, y, 144,
                                  shell.actions, "credential-help", bezel="recessed")
        shell.help_button.setImage_(disclosure_image(False))
        shell.help_button.setImagePosition_(A.NSImageLeft)
        shell.help_button.setButtonType_(A.NSButtonTypeOnOff)
        shell.help_button.setAccessibilityLabel_("展开凭据说明")
        shell.help_button.setAccessibilityExpanded_(False)
        y += T.BUTTON_HEIGHT
        shell.help_text = _stretch(text_label(body, spec.help_text, T.PAGE_INSET, y + T.LABEL_GAP,
                                             field_width, role="detail", color=SECONDARY))
        shell.help_text.setHidden_(True)
        shell.credential_card = _stretch(card_surface(
            body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.CARD_PAD))
        body.setFrameSize_(F.NSMakeSize(width, y + T.CARD_PAD + T.GROUP_GAP))
        key_views.append(shell.help_button)
        shell.settings_key_order["account"] = key_views


def collect_plan_account_from_form(
        shell,
        *,
        account_id: str | None = None,
        existing_account_ids=(),
):
        provider = shell.settings_provider
        spec = get_provider(provider)
        ak = str(shell.fields["ak"].stringValue()) if (spec.auth_mode != "local_ls" and "ak" in shell.fields) else ""
        sk = str(shell.fields["sk"].stringValue()) if (spec.auth_mode != "local_ls" and "sk" in shell.fields) else ""
        region = (
            str(shell.fields["region"].stringValue())
            if (spec.auth_mode != "local_ls" and "region" in shell.fields)
            else spec.default_region
        )
        label_val = str(shell.fields["plan_label"].stringValue()) if "plan_label" in shell.fields else ""
        enabled_val = (
            shell.plan_enabled_btn.state() == A.NSControlStateValueOn
            if getattr(shell, "plan_enabled_btn", None) is not None
            else True
        )
        scopes = getattr(shell, "_plan_scope_choices", provider_plan_scopes(provider))
        scope_popup = getattr(shell, "plan_scope_popup", None)
        scope_idx = scope_popup.indexOfSelectedItem() if scope_popup is not None else 0
        plan_scope = scopes[scope_idx] if 0 <= scope_idx < len(scopes) else "all"
        try:
            return validate_plan_account_form(
                provider,
                ak,
                sk,
                region,
                label_val,
                plan_scope,
                enabled_val,
                account_id=account_id,
                existing_credentials=shell.existing,
                existing_account_ids=existing_account_ids,
            )
        except FieldValidationError as exc:
            if exc.field == "label" and "plan_label" in shell.fields:
                raise FieldValidationError("plan_label", exc.message) from exc
            raise


def save_plan_account_settings(shell) -> None:
        current = shell.storage.load_settings()
        save_accounts_fn = getattr(shell.monitor, "save_accounts", None)
        if not callable(save_accounts_fn):
            alerts = current.alert
            spec = get_provider(shell.settings_provider)
            raw_vals = (
                tuple(str(shell.fields[key].stringValue()) for key in ("ak", "sk", "region"))
                if spec.auth_mode != "local_ls"
                else ("", "", spec.default_region)
            )
            settings, credentials = validate_configuration(
                shell.settings_provider,
                *raw_vals,
                str(current.refresh_minutes),
                shell.existing,
                alerts.enabled,
                str(alerts.threshold_percent),
                alerts.notify_on_reset,
            )
            if credentials is not None and credentials != shell.existing:
                shell.storage.save_credentials(credentials, settings.provider)
                shell.existing = credentials
            if settings != current:
                shell.storage.save_settings(settings)
            shell._account_query = shell.monitor.update_configuration(settings, credentials, query=True)
            shell._account_query_id = None
            shell.account_drafts.clear()
            shell.set_account_editable(False)
            shell.show_form_message("已保存，正在查询套餐余量…", "neutral")
            return

        existing_accounts = list(current.effective_accounts())
        existing_ids = {a.account_id for a in existing_accounts}
        creating_new = bool(getattr(shell, "_plan_creating_new", False))
        selected_id = getattr(shell, "_plan_selected_id", None)
        target_acct_id: str | None = None
        if not creating_new and selected_id:
            old_acct = next((a for a in existing_accounts if a.account_id == selected_id), None)
            if (
                old_acct is not None
                and old_acct.provider != shell.settings_provider
                and old_acct.account_id == default_account_id(old_acct.provider)
            ):
                candidate = default_account_id(shell.settings_provider)
                target_acct_id = candidate if candidate not in existing_ids else None
            else:
                target_acct_id = selected_id

        acct, creds = collect_plan_account_from_form(
            shell, account_id=target_acct_id, existing_account_ids=existing_ids,
        )
        if creating_new or not selected_id or all(item.account_id != selected_id for item in existing_accounts):
            updated_accounts = [*existing_accounts, acct]
        else:
            updated_accounts = [acct if item.account_id == selected_id else item for item in existing_accounts]

        cred_updates = {acct.account_id: creds} if creds is not None else {}
        active_tid = target_id_for(
            acct.account_id, None if acct.plan_scope == "all" else acct.plan_scope,
        )
        receipt = save_accounts_fn(
            updated_accounts,
            credentials_updates=cred_updates,
            active_target_id=active_tid if acct.enabled else None,
            query_account_id=acct.account_id if acct.enabled else None,
        )
        shell.account_drafts.clear()
        shell._plan_selected_id = acct.account_id
        shell._plan_creating_new = False
        if creds is not None:
            shell.existing = creds
        if acct.enabled:
            shell._account_query = receipt
            shell._account_query_id = acct.account_id
            refresh_plan_account_popup(shell, current=current, accounts=updated_accounts)
            shell.set_account_editable(False)
            shell.show_form_message("已保存，正在查询套餐余量…", "neutral")
        else:
            shell._build_account_page(selected_id=acct.account_id)
            shell.show_settings_page("account")
            shell.show_form_message("账号已保存（未启用）", "ok")


def format_plan_test_result(snapshots) -> str:
        if not snapshots:
            return "连接成功"
        names = [PLAN_LABELS.get(s.plan_type, s.plan_name or s.plan_type) for s in snapshots]
        return f"连接成功：检测到 {'、'.join(names)}"


def delete_plan_account_action(shell) -> None:
        sel_id = getattr(shell, "_plan_selected_id", None)
        if not sel_id:
            return
        current = shell.storage.load_settings()
        accounts = list(current.effective_accounts())
        target = next((a for a in accounts if a.account_id == sel_id), None)
        if target is None:
            return
        title = target.label or get_provider(target.provider).label
        if not shell._confirm_delete_plan_account(title):
            return
        invalidate_plan_test(shell)
        remaining = [a for a in accounts if a.account_id != sel_id]
        save_accounts_fn = getattr(shell.monitor, "save_accounts", None)
        try:
            if callable(save_accounts_fn):
                save_accounts_fn(remaining, deleted_account_ids=(sel_id,))
            else:
                shell.storage.delete_credentials(target.provider, account_id=sel_id, include_legacy=True)
        except QueryError as exc:
            shell.show_form_message(exc.message, "error")
            return
        shell.account_drafts.clear()
        shell._plan_selected_id = None
        shell._build_account_page(None, shell.storage.load_settings())
        shell.show_settings_page("account")
        shell.show_form_message("已删除套餐账号", "ok")


def test_plan_account_action(shell) -> None:
        try:
            existing_ids = {a.account_id for a in shell.storage.load_settings().effective_accounts()}
            sel_id = None if getattr(shell, "_plan_creating_new", False) else getattr(shell, "_plan_selected_id", None)
            acct, creds = collect_plan_account_from_form(
                shell, account_id=sel_id, existing_account_ids=existing_ids,
            )
        except FieldValidationError as exc:
            shell.show_form_message(exc.message, "error")
            shell.focus_settings_field(exc.field, shake=True)
            return
        except QueryError as exc:
            shell.show_form_message(exc.message, "error")
            return

        test_fn = getattr(shell.monitor, "test_plan_account", None)
        if not callable(test_fn):
            shell.show_form_message("当前监控后端不支持连接测试", "error")
            return
        shell._plan_test_seq = getattr(shell, "_plan_test_seq", 0) + 1
        seq = shell._plan_test_seq
        shell._plan_test_inflight = True
        if getattr(shell, "plan_test_btn", None) is not None:
            shell.plan_test_btn.setEnabled_(False)
        shell.show_form_message("正在测试连接…", "neutral")

        def worker():
            try:
                snaps = test_fn(acct, creds)
                shell._plan_test_events.put((seq, True, format_plan_test_result(snaps)))
            except QueryError as exc:
                shell._plan_test_events.put((seq, False, exc.message))
            except Exception as exc:
                logging.getLogger(__name__).exception("Unexpected error testing plan account")
                shell._plan_test_events.put((seq, False, str(exc) or "连接测试失败"))

        threading.Thread(target=worker, name="plan-test-account", daemon=True).start()


def drain_plan_test_events(shell) -> None:
        events = getattr(shell, "_plan_test_events", None)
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
        if seq != getattr(shell, "_plan_test_seq", 0):
            return
        shell._plan_test_inflight = False
        if getattr(shell, "plan_test_btn", None) is not None and getattr(shell, "_account_query", None) is None:
            shell.plan_test_btn.setEnabled_(True)
        if (
            shell.settings is not None
            and shell.settings.isVisible()
            and getattr(shell, "settings_page", None) == "account"
        ):
            shell.show_form_message(message, "ok" if ok else "error")


def build_preferences_page(shell, current):
        body, width, field_width = shell.settings_document("preferences")
        y = group_title(body, "外观与图形", T.GUTTER, field_width)
        start = y
        y, shell.quota_style_popup = popup_kv_row(
            body, QUOTA_STYLE_LABEL, y + T.CARD_PAD, field_width, list(QUOTA_STYLE_LABELS.values()),
            QUOTA_STYLES.index(shell.quota_style), accessibility=QUOTA_STYLE_LABEL, popup_width=148)
        shell.quota_style_popup.setTarget_(shell.actions)
        shell.quota_style_popup.setAction_("menuAction:")
        shell.quota_style_popup.setIdentifier_("quota-style-popup")
        y += T.ROW_GAP + 2
        # Visual style preview cards synced with quota_style_popup
        shell.quota_style_cards = {}
        card_gap = 10
        card_w = max(120, (field_width - card_gap) / 2)
        card_h = 56
        sample_reading = QuotaReading(
            QuotaWindow("five_hour", 28.0), "72.0%", "", "neutral", "", "", None)
        sample_low = QuotaReading(
            QuotaWindow("weekly", 78.0), "22.0%", "", "neutral", "", "", None)
        for idx, (style_key, title, desc) in enumerate((
            ("ring", "圆环仪表", "视觉直观聚焦余量"),
            ("default", "极简条形", "紧凑条形进度"),
        )):
            cx = T.PAGE_INSET + idx * (card_w + card_gap)
            selected = shell.quota_style == style_key
            card_bg = T.surface(
                body, cx, y, card_w, card_h,
                fill="info-tint" if selected else "well-inset",
                corner=10, behind=False)
            shell.quota_style_cards[style_key] = card_bg
            if style_key == "ring":
                mini_ring = QuotaRing.alloc().initWithFrame_(rect(10, 13, 30, 30))
                mini_ring.set_reading(sample_reading)
                card_bg.addSubview_(mini_ring)
            else:
                mini_top = QuotaBar.alloc().initWithFrame_(rect(10, 20, 30, 6))
                mini_top.set_reading(sample_reading, show_ticks=False, show_tip=False)
                mini_top.setAccessibilityElement_(False)
                mini_bottom = QuotaBar.alloc().initWithFrame_(rect(10, 30, 30, 6))
                mini_bottom.set_reading(sample_low, show_ticks=False, show_tip=False)
                mini_bottom.setAccessibilityElement_(False)
                card_bg.addSubview_(mini_top)
                card_bg.addSubview_(mini_bottom)
            _stretch(text_label(card_bg, title, 48, 10, max(1, card_w - 56), role="status"))
            _stretch(text_label(card_bg, desc, 48, 28, max(1, card_w - 56), role="caption", color=SECONDARY))
            hit = button(card_bg, "", 0, 0, card_w, shell.actions, f"quota-style-card:{style_key}", bezel="recessed", height=card_h)
            hit.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
            hit.setBordered_(False)
            hit.setTransparent_(True)
            hit.setAccessibilityLabel_(f"选择{title}")
        shell._quota_style_cards_y = y
        y += card_h + T.ROW_GAP + 2
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        theme_label = text_label(body, "界面外观主题", T.PAGE_INSET, y + 6, max(1, field_width - 220), role="body")
        theme_label.setAutoresizingMask_(A.NSViewWidthSizable)
        shell.theme_segments = _pin_right(KeyboardSegments.alloc().initWithFrame_(
            rect(T.PAGE_INSET + field_width - 210, y, 210, 28)))
        shell.theme_segments.setSegmentCount_(len(THEME_MODES))
        for idx, mode in enumerate(THEME_MODES):
            shell.theme_segments.setLabel_forSegment_(THEME_LABELS[mode], idx)
            shell.theme_segments.setWidth_forSegment_(68, idx)
        shell.theme_segments.setSelectedSegment_(THEME_MODES.index(shell.theme_mode))
        shell.theme_segments.setAccessibilityLabel_("界面外观主题")
        body.addSubview_(shell.theme_segments)
        y += 32 + T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        cpm_label = text_label(body, CARD_PLAN_MODE_LABEL, T.PAGE_INSET, y + 6, max(1, field_width - 220), role="body")
        cpm_label.setAutoresizingMask_(A.NSViewWidthSizable)
        shell.card_plan_mode_segments = _pin_right(KeyboardSegments.alloc().initWithFrame_(
            rect(T.PAGE_INSET + field_width - 210, y, 210, 28)))
        shell.card_plan_mode_segments.setSegmentCount_(len(CARD_PLAN_MODES))
        for idx, mode in enumerate(CARD_PLAN_MODES):
            shell.card_plan_mode_segments.setLabel_forSegment_(CARD_PLAN_MODE_LABELS[mode], idx)
            shell.card_plan_mode_segments.setWidth_forSegment_(103, idx)
        cur_cpm = getattr(shell, "card_plan_mode", "single")
        shell.card_plan_mode_segments.setSelectedSegment_(
            CARD_PLAN_MODES.index(cur_cpm) if cur_cpm in CARD_PLAN_MODES else 0
        )
        shell.card_plan_mode_segments.setAccessibilityLabel_(CARD_PLAN_MODE_LABEL)
        body.addSubview_(shell.card_plan_mode_segments)
        y = end_group(body, start, y + 32 + T.ROW_GAP, width)

        y = group_title(body, "自动刷新", y, field_width)
        start = y
        y, shell.fields["interval"], shell.field_wells["interval"] = kv_numeric_row(
            body, "刷新间隔（5–1440）", str(current.refresh_minutes),
            y + T.CARD_PAD, field_width, unit="分钟")
        y = end_group(body, start, y + T.ROW_GAP, width)
        alerts = current.alert
        y = build_alert_group(shell, body, y, field_width, width,
                                    alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset)
        body.setFrameSize_(F.NSMakeSize(width, y))
        shell.settings_key_order["preferences"] = [
            shell.quota_style_popup, shell.theme_segments, shell.card_plan_mode_segments,
            shell.fields["interval"], shell.alert_enabled_button,
            shell.fields["alert_threshold"], shell.alert_reset_button]
