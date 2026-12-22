"""Account tab builder, validation, and multi-account actions for macOS SettingsWindow."""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import replace

import AppKit as A
import Foundation as F

from ..core.brand_icons import provider_brand_icon
from ..core.models import QueryError, is_keyless_auth_mode
from ..core.plan_profiles import (
    PLAN_SCOPE_LABELS,
    default_account_id,
    provider_plan_scopes,
    target_id_for,
)
from ..core.presentation import PLAN_LABELS
from ..core.settings_rules import validate_plan_account_form
from ..providers import get_provider
from . import theme as T
from .collapsible import CollapsibleSection, register_section
from .layout import FieldValidationError, validate_configuration
from .settings_cache import cached_cred_get, cached_cred_invalidate, cached_cred_set
from .widgets import (
    SECONDARY,
    _stretch,
    button,
    card_surface,
    checkbox,
    disambiguate_titles,
    disclosure_image,
    form_row,
    group_title,
    popup_kv_row,
    rect,
    set_popup_titles,
    stretch_label,
    text_label,
)


def _plan_account_title(acct) -> str:
    prov_label = get_provider(acct.provider).label
    base = f"{acct.label}（{prov_label}）" if acct.label else prov_label
    return base if acct.enabled else f"{base} [已停用]"


def invalidate_plan_test(shell) -> None:
    """Invalidate any in-flight plan account connection test."""
    shell._plan_test_seq = getattr(shell, "_plan_test_seq", 0) + 1
    shell._plan_test_inflight = False
    btn = getattr(shell, "plan_test_btn", None)
    if btn is not None:
        btn.setTitle_("测试连接")
        if getattr(shell, "_account_query", None) is None:
            btn.setEnabled_(True)


def refresh_plan_account_popup(shell, current=None, accounts=None) -> None:
    """Sync the configured plan accounts popup after save/delete/create."""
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
            shell.settings_ctrl._build_account_page(
                shell.settings_provider, target_cfg,
                selected_id=selected_id, creating_new=creating_new,
            )
            if sk_val and "sk" in shell.fields:
                shell.fields["sk"].setStringValue_(sk_val)
            if saved_msg is not None:
                shell.settings_messages["account"] = saved_msg
            if getattr(shell, "settings_page", None) == "account":
                shell.settings_ctrl.show_settings_page("account")
            if getattr(shell, "_account_query", None) is not None:
                shell.settings_ctrl.set_account_editable(False)
        return
    if not accts:
        shell._plan_account_ids = []
        set_popup_titles(popup, [])
        if getattr(shell, "plan_delete_btn", None) is not None:
            shell.plan_delete_btn.setEnabled_(False)
        return
    titles = disambiguate_titles([_plan_account_title(a) for a in accts], [a.account_id for a in accts])
    account_ids: list[str | None] = [a.account_id for a in accts]
    icon_ids: list[str | None] = [provider_brand_icon(a.provider) for a in accts]
    if creating_new:
        titles.append("（新增账号）")
        account_ids.append(None)
        icon_ids.append(None)
        sel_idx = len(titles) - 1
    elif selected_id in account_ids:
        sel_idx = account_ids.index(selected_id)
    else:
        sel_idx = 0
        shell._plan_selected_id = accts[0].account_id
    shell._plan_account_ids = account_ids
    set_popup_titles(popup, titles, icon_ids=icon_ids)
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
    """Build the plan account settings page."""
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
    if is_keyless_auth_mode(spec.auth_mode) or creating_new:
        shell.existing = None
    else:
        try:
            if current_acct is not None and resolved_provider == current_acct.provider:
                shell.existing = cached_cred_get(
                    shell,
                    ("plan_creds", resolved_provider, current_acct.account_id),
                    lambda: shell.storage.load_credentials(
                        resolved_provider, account_id=current_acct.account_id,
                    ),
                )
            elif not creating_new and len(accounts) <= 1:
                acct_id = default_account_id(resolved_provider)
                shell.existing = cached_cred_get(
                    shell,
                    ("plan_creds", resolved_provider, acct_id),
                    lambda: shell.storage.load_credentials(resolved_provider, account_id=acct_id),
                )
            else:
                shell.existing = None
        except QueryError as exc:
            shell.existing = None
            shell.settings_messages["account"] = (exc.message, "error")

    for stale_key in ("ak", "sk", "region", "plan_label"):
        shell.fields.pop(stale_key, None)
        shell.field_wells.pop(stale_key, None)

    body, width, field_width = shell.settings_ctrl.settings_document("account")
    key_views = []
    card_start = group_title(body, "账号连接", T.GUTTER, field_width)
    y = card_start + T.CARD_PAD

    if accounts:
        titles = disambiguate_titles(
            [_plan_account_title(a) for a in accounts],
            [a.account_id for a in accounts],
        )
        account_ids: list[str | None] = [a.account_id for a in accounts]
        icon_ids: list[str | None] = [provider_brand_icon(a.provider) for a in accounts]
        if creating_new:
            titles.append("（新增账号）")
            account_ids.append(None)
            icon_ids.append(None)
            sel_idx = len(titles) - 1
        elif current_acct is not None:
            sel_idx = account_ids.index(current_acct.account_id)
        else:
            sel_idx = 0
        shell._plan_account_ids = account_ids
        y, shell.plan_account_popup = popup_kv_row(
            body, "已配置账号", y, field_width, titles, sel_idx, popup_width=210, icon_ids=icon_ids,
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
    test_busy = bool(getattr(shell, "_plan_test_inflight", False))
    shell.plan_test_btn = button(
        body, "测试中…" if test_busy else "测试连接", T.PAGE_INSET + 96, y, 88,
        shell.actions, "plan-test-account", bezel="recessed", height=26,
    )
    shell.plan_test_btn.setEnabled_(
        not test_busy and getattr(shell, "_account_query", None) is None
    )
    shell.plan_delete_btn = button(
        body, "删除账号", T.PAGE_INSET + 192, y, 88,
        shell.actions, "plan-delete-account", bezel="recessed", height=26,
    )
    shell.plan_delete_btn.setEnabled_(current_acct is not None)
    key_views.extend((shell.plan_new_btn, shell.plan_test_btn, shell.plan_delete_btn))
    shell.plan_hookup_btn = None
    if not creating_new and current_acct is not None and current_acct.enabled and get_provider(current_acct.provider).supports_claude_hookup:
        shell.plan_hookup_btn = button(
            body, "应用到 CLI ▾", T.PAGE_INSET + 288, y, 102,
            shell.actions, f"hookup-menu:{current_acct.provider}:{current_acct.account_id}:", bezel="recessed", height=26,
        )
        key_views.append(shell.plan_hookup_btn)
    y += 32

    y, shell.provider_popup = shell.settings_ctrl.settings_provider_popup(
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
    shell.account_advanced_section = None
    if len(scopes) <= 1:
        hidden_scope = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(0, 0, 10, 10), False)
        set_popup_titles(hidden_scope, [PLAN_SCOPE_LABELS[s] for s in scopes])
        if scopes:
            hidden_scope.selectItemAtIndex_(0)
        hidden_scope.setHidden_(True)
        body.addSubview_(hidden_scope)
        shell.plan_scope_popup = hidden_scope

    _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
    y += T.SEAM_HEIGHT + T.ROW_GAP

    if is_keyless_auth_mode(spec.auth_mode):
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
    if spec.auth_mode == "api_key":
        sk_hint = "留空沿用已保存 Key" if shell.existing else "必填"
        region_title = "地域（Region：cn / sgp / ams）" if resolved_provider == "xiaomi_mimo" else "地域（Region）"
        cred_rows = (
            ("sk", f"{spec.secret_key_label}（{sk_hint}）", secret, True),
            ("region", region_title, region, False),
        )
    else:
        sk_hint = "沿用原 AK 时可留空" if shell.existing else "必填"
        cred_rows = (
            ("ak", spec.access_key_label, ak, False),
            ("sk", f"{spec.secret_key_label}（{sk_hint}）", secret, True),
            ("region", "地域（Region）", region, False),
        )
    for key, title, value, secure in cred_rows:
        y, shell.fields[key], shell.field_wells[key] = form_row(body, title, value, secure, y, field_width)
        if key in ("ak", "sk") and hasattr(shell.fields[key], "setFont_"):
            shell.fields[key].setFont_(T.mono_font(12.0))
        key_views.append(shell.fields[key])
        y += T.ROW_GAP
    if len(scopes) > 1:
        scope_summary = "默认" if cur_scope == "all" else PLAN_SCOPE_LABELS.get(cur_scope, cur_scope)
        adv_sec = CollapsibleSection(
            body, y, width, "高级设置",
            summary=scope_summary, summary_tone="default" if cur_scope == "all" else "info",
            section_key="account:advanced",
            state_store=getattr(shell, "_section_expanded_state", None),
            page="account", ctrl=shell.settings_ctrl,
        )
        adv_y, shell.plan_scope_popup = popup_kv_row(
            adv_sec.body_view, "监控套餐范围", T.ROW_GAP, adv_sec.content_width,
            [PLAN_SCOPE_LABELS[s] for s in scopes], scopes.index(cur_scope), popup_width=190,
        )
        shell.plan_scope_popup.setAccessibilityLabel_("监控套餐范围")
        adv_sec.key_views = [shell.plan_scope_popup]
        y = adv_sec.finish_body(adv_y + T.ROW_GAP) + T.ROW_GAP
        register_section(body, adv_sec, ui=shell)
        shell.account_advanced_section = adv_sec
        key_views.append(adv_sec.header_button)
    y += stretch_label(body, spec.credential_note.format(store=shell.storage.credential_store_name),
                       y, field_width, role="detail", color=SECONDARY) + 2
    shell.help_expanded = False
    help_title = "如何获取 AK/SK" if spec.auth_mode == "ak_sk" else "如何获取凭据"
    shell.help_button = button(body, help_title, T.PAGE_INSET, y, 144,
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
    body._relayout_hook = shell.settings_ctrl._layout_credential_help
    body.setFrameSize_(F.NSMakeSize(width, y + T.CARD_PAD + T.GROUP_GAP))
    key_views.append(shell.help_button)
    shell.settings_key_order["account"] = key_views


def collect_plan_account_from_form(
    shell,
    *,
    account_id: str | None = None,
    existing_account_ids=(),
):
    """Validate and collect a PlanAccountConfig + optional Credentials from the form."""
    provider = shell.settings_provider
    spec = get_provider(provider)
    ak = str(shell.fields["ak"].stringValue()) if (not is_keyless_auth_mode(spec.auth_mode) and "ak" in shell.fields) else ""
    sk = str(shell.fields["sk"].stringValue()) if (not is_keyless_auth_mode(spec.auth_mode) and "sk" in shell.fields) else ""
    region = (
        str(shell.fields["region"].stringValue())
        if (not is_keyless_auth_mode(spec.auth_mode) and "region" in shell.fields)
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
    """Persist plan account changes and trigger account query if enabled."""
    current = shell.storage.load_settings()
    save_accounts_fn = getattr(shell.monitor, "save_accounts", None)
    if not callable(save_accounts_fn):
        alerts = current.alert
        spec = get_provider(shell.settings_provider)
        raw_vals = (
            tuple(str(shell.fields[key].stringValue()) if key in shell.fields else "" for key in ("ak", "sk", "region"))
            if not is_keyless_auth_mode(spec.auth_mode)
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
            cached_cred_set(shell, ("plan_creds", settings.provider, None), credentials)
        if settings != current:
            shell.storage.save_settings(settings)
        shell._account_query = shell.monitor.update_configuration(settings, credentials, query=True)
        shell._account_query_id = None
        shell.account_drafts.clear()
        shell.settings_ctrl.set_account_editable(False)
        shell.settings_ctrl.show_form_message("已保存，正在查询套餐余量…", "neutral")
        return

    existing_accounts = list(current.effective_accounts())
    existing_ids = {a.account_id for a in existing_accounts}
    creating_new = bool(getattr(shell, "_plan_creating_new", False))
    selected_id = getattr(shell, "_plan_selected_id", None)
    target_acct_id: str | None = None
    old_acct = None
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

    deleted_ids = (
        (selected_id,)
        if (not creating_new and selected_id and acct.account_id != selected_id)
        else ()
    )
    cred_updates = {acct.account_id: creds} if creds is not None else {}
    active_tid = target_id_for(
        acct.account_id, None if acct.plan_scope == "all" else acct.plan_scope,
    )
    receipt = save_accounts_fn(
        updated_accounts,
        credentials_updates=cred_updates,
        deleted_account_ids=deleted_ids,
        active_target_id=active_tid if acct.enabled else None,
        query_account_id=acct.account_id if acct.enabled else None,
    )
    shell.account_drafts.clear()
    shell._plan_selected_id = acct.account_id
    shell._plan_creating_new = False
    refreshed = shell.storage.load_settings()
    shell._settings_current = refreshed
    shell.existing = creds
    if creds is not None:
        cached_cred_set(shell, ("plan_creds", acct.provider, acct.account_id), creds)
    else:
        cached_cred_invalidate(shell, key=("plan_creds", acct.provider, acct.account_id))
    for did in deleted_ids:
        cached_cred_invalidate(shell, prefix=("plan_creds", acct.provider, did))
        cached_cred_invalidate(shell, key=("plan_creds", acct.provider, None))
        if old_acct is not None and old_acct.provider != acct.provider:
            cached_cred_invalidate(shell, prefix=("plan_creds", old_acct.provider, did))
            cached_cred_invalidate(shell, key=("plan_creds", old_acct.provider, None))
    if acct.enabled:
        shell._account_query = receipt
        shell._account_query_id = acct.account_id
        refresh_plan_account_popup(shell, current=refreshed, accounts=updated_accounts)
        shell.settings_ctrl.set_account_editable(False)
        shell.settings_ctrl.show_form_message("已保存，正在查询套餐余量…", "neutral")
    else:
        shell.settings_ctrl._build_account_page(selected_id=acct.account_id)
        shell.settings_ctrl.show_settings_page("account")
        shell.settings_ctrl.show_form_message("账号已保存（未启用）", "ok")


def format_plan_test_result(snapshots) -> str:
    """Format a user-facing summary string from plan test query snapshots."""
    names = list(
        dict.fromkeys(
            PLAN_LABELS.get(s.plan_type, s.plan_name or s.plan_type)
            for s in (snapshots or ())
            if getattr(s, "plan_type", "") or getattr(s, "plan_name", "")
        )
    )
    if not names:
        return "连接成功：账号有效，当前暂无活跃套餐"
    return f"连接成功：已发现 {'、'.join(names)}"


def delete_plan_account_action(shell) -> None:
    """Confirm and delete the currently selected plan account."""
    sel_id = getattr(shell, "_plan_selected_id", None)
    if not sel_id:
        return
    current = shell.storage.load_settings()
    accounts = list(current.effective_accounts())
    target = next((a for a in accounts if a.account_id == sel_id), None)
    if target is None:
        return
    title = target.label or get_provider(target.provider).label
    confirm_fn = shell.__dict__.get("_confirm_delete_plan_account") or shell.settings_ctrl._confirm_delete_plan_account
    if not confirm_fn(title):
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
        shell.settings_messages["account"] = (exc.message, "error")
        if getattr(shell, "settings_page", None) == "account":
            shell.settings_ctrl.render_settings_message()
        return
    cached_cred_invalidate(shell, key=("plan_creds", target.provider, sel_id))
    cached_cred_invalidate(shell, key=("plan_creds", target.provider, None))
    shell.account_drafts.clear()
    shell._plan_selected_id = None
    refreshed = shell.storage.load_settings()
    shell._settings_current = refreshed
    shell.settings_ctrl._build_account_page(None, refreshed)
    shell.settings_messages["account"] = ("已删除套餐账号", "ok")
    if getattr(shell, "settings_page", None) == "account":
        shell.settings_ctrl.show_settings_page("account")
    shell.settings_ctrl.render_settings_message()


def test_plan_account_action(shell) -> None:
    """Run an asynchronous connection test for the plan account form."""
    if getattr(shell, "_plan_test_inflight", False) or getattr(shell, "_account_query", None) is not None:
        return
    if hasattr(shell, "clear_field_errors"):
        shell.clear_field_errors()
    try:
        existing_ids = {a.account_id for a in shell.storage.load_settings().effective_accounts()}
        sel_id = None if getattr(shell, "_plan_creating_new", False) else getattr(shell, "_plan_selected_id", None)
        acct, creds = collect_plan_account_from_form(
            shell, account_id=sel_id, existing_account_ids=existing_ids,
        )
    except FieldValidationError as exc:
        shell.settings_ctrl.show_form_message(exc.message, "error")
        if hasattr(shell, "show_field_error"):
            shell.show_field_error(exc.field, exc.message)
        shell.settings_ctrl.focus_settings_field(exc.field, shake=True)
        return
    except QueryError as exc:
        shell.settings_ctrl.show_form_message(exc.message, "error")
        return

    test_fn = getattr(shell.monitor, "test_plan_account", None)
    if not callable(test_fn):
        shell.settings_ctrl.show_form_message("当前监控后端不支持连接测试", "error")
        return
    shell._plan_test_seq = getattr(shell, "_plan_test_seq", 0) + 1
    seq = shell._plan_test_seq
    shell._plan_test_inflight = True
    if getattr(shell, "plan_test_btn", None) is not None:
        shell.plan_test_btn.setTitle_("测试中…")
        shell.plan_test_btn.setEnabled_(False)
    shell.settings_messages["account"] = ("正在测试连接…", "neutral")
    if getattr(shell, "settings_page", None) == "account":
        shell.settings_ctrl.render_settings_message()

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
    """Drain completed plan connection test results on the main thread."""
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
    btn = getattr(shell, "plan_test_btn", None)
    if btn is not None:
        btn.setTitle_("测试连接")
        if getattr(shell, "_account_query", None) is None:
            btn.setEnabled_(True)
    shell.settings_messages["account"] = (message, "ok" if ok else "error")
    if (
        shell.settings is not None
        and shell.settings.isVisible()
        and getattr(shell, "settings_page", None) == "account"
    ):
        shell.settings_ctrl.render_settings_message()
