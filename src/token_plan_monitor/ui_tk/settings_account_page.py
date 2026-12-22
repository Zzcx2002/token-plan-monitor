"""Multi-account plan settings tab builder, validation, test, and persistence."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from ..core.models import QueryError, is_keyless_auth_mode
from ..core.plan_profiles import (
    PLAN_SCOPE_LABELS,
    default_account_id,
    provider_plan_scopes,
    target_id_for,
)
from ..core.settings_rules import (
    FieldValidationError,
    validate_configuration,
)
from ..providers import get_provider
from .hookup_source_bar import apply_plan_to_hookup, open_hookup_target_menu
from .settings_account_state import (
    _ACCOUNT_FIELD_TO_ENTRY,
    _account_display_label,
    _bump_plan_test_seq,
    _collect_account_form,
    _ensure_accounts_loaded,
    _resolve_selected_account,
    _sync_account_combo,
    bump_account_cred_gen,
    invalidate_account_credentials_cache,
    load_account_credentials_async,
    set_account_editable,
    test_account_connection,
)
from .settings_account_state import _selected_plan_scope as _selected_plan_scope
from .settings_account_state import update_account_query as update_account_query
from .tk_collapsible import CollapsibleSection
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, RoundedPanel, VerticalSeam
from .win32_effects import flush_view_layout, freeze_widget_redraw

_SCOPE_PROVIDERS = ("volcengine", "bailian")


def _schedule_select_account(dialog: Any, chosen_id: str) -> None:
    window = getattr(dialog, "window", None)
    if window is None or not window.winfo_exists():
        return
    prev = getattr(dialog, "_account_select_after", None)
    if prev is not None:
        try:
            window.after_cancel(prev)
        except tk.TclError:
            pass
        dialog._account_select_after = None

    def _apply_select(cid: str = chosen_id) -> None:
        dialog._account_select_after = None
        if dialog.window is None or not dialog.window.winfo_exists() or "account" not in dialog.pages:
            return
        build_account_page(dialog, selected_id=cid, creating_new=False)

    dialog._account_select_after = window.after_idle(_apply_select)


def _add_help_toggle(
    card: tk.Misc, app: Any, note: str, help_text: str, open_text: str, close_text: str,
    *, start_row: int = 1,
) -> None:
    ttk.Label(card, text=note, style="CardCaption.TLabel", wraplength=app.px(440), justify="left").grid(
        row=start_row, column=0, sticky="w", pady=(app.px(6), 0) if start_row > 1 else 0,
    )
    callout = RoundedPanel(
        card,
        radius=10,
        fill=app.colors.get("well_inset", app.colors["surface"]),
        outline=app.colors.get("border_subtle", app.colors["border"]),
        outline_key="border_subtle",
        background=app.colors["card"],
        fill_key="well_inset",
        bg_key="card",
        shadow=False,
        padding=(10, 8),
    )
    ttk.Label(
        callout.content,
        text=help_text,
        style="WellMuted.TLabel",
        wraplength=app.px(420),
        justify="left",
    ).pack(anchor="w", fill="x")

    def toggle() -> None:
        if callout.winfo_manager():
            callout.grid_remove()
            btn.configure(text=open_text)
        else:
            callout.grid(row=start_row + 2, column=0, sticky="ew", pady=(app.px(6), 0))
            btn.configure(text=close_text)

    btn = ttk.Button(card, text=open_text, style="CompactCardGhost.TButton", command=toggle)
    btn.grid(row=start_row + 1, column=0, sticky="w", pady=(app.px(6), 0))


def build_account_page(
    dialog: Any,
    provider: str | None = None,
    *,
    selected_id: str | None = None,
    creating_new: bool = False,
    label_override: str | None = None,
    enabled_override: bool | None = None,
) -> None:
    if dialog.window is None or not dialog.window.winfo_exists() or "account" not in dialog.pages:
        return
    page = dialog.pages["account"]
    body = getattr(dialog, "body", None)
    freeze_target = body if (body is not None and dialog.window.winfo_viewable()) else None
    with freeze_widget_redraw(freeze_target):
        _build_account_page_inner(
            dialog,
            provider,
            selected_id=selected_id,
            creating_new=creating_new,
            label_override=label_override,
            enabled_override=enabled_override,
        )
        if freeze_target is not None:
            flush_view_layout(page)


def _build_account_page_inner(
    dialog: Any,
    provider: str | None = None,
    *,
    selected_id: str | None = None,
    creating_new: bool = False,
    label_override: str | None = None,
    enabled_override: bool | None = None,
) -> None:
    for child in dialog.pages["account"].winfo_children():
        child.destroy()
    bump_account_cred_gen(dialog)
    app = dialog.app
    accounts = _ensure_accounts_loaded(dialog)
    current = _resolve_selected_account(dialog, accounts, selected_id, creating_new)
    resolved_provider = provider or (current.provider if current is not None else dialog.settings.provider)
    dialog.provider = resolved_provider
    spec = get_provider(resolved_provider)
    dialog.provider_var.set(spec.label)

    expected_sel_id = getattr(dialog, "_selected_account_id", None)
    expected_creating_new = bool(getattr(dialog, "_creating_new_account", False))
    pending_cred_load = False
    if is_keyless_auth_mode(spec.auth_mode):
        dialog.existing = None
    else:
        cred_aid: str | None = None
        should_load = False
        if current is not None and current.provider == resolved_provider:
            cred_aid = current.account_id
            should_load = True
        elif not creating_new and len(accounts) <= 1:
            cred_aid = default_account_id(resolved_provider)
            should_load = True
        if not should_load:
            dialog.existing = None
        else:
            def _apply_loaded_creds(creds: Any, err: Exception | None) -> None:
                if (
                    getattr(dialog, "_selected_account_id", None) != expected_sel_id
                    or getattr(dialog, "provider", None) != resolved_provider
                    or bool(getattr(dialog, "_creating_new_account", False)) != expected_creating_new
                ):
                    return
                if err is not None:
                    if isinstance(err, QueryError):
                        dialog.messages["account"] = (err.message, "error")
                        if dialog.page == "account":
                            dialog._render_message()
                    hint_lbl = getattr(dialog, "entry_hints", {}).get("secret_key")
                    if hint_lbl is not None:
                        try:
                            if hint_lbl.winfo_exists():
                                hint_lbl.configure(text="必填")
                        except tk.TclError:
                            pass
                    return
                dialog.existing = creds
                if creds is not None and "access_key" in dialog.entries:
                    ak_entry = dialog.entries["access_key"]
                    try:
                        if ak_entry.winfo_exists() and not ak_entry.get():
                            ak_entry.insert(0, creds.access_key_id)
                    except tk.TclError:
                        pass
                hint_lbl = getattr(dialog, "entry_hints", {}).get("secret_key")
                if hint_lbl is not None:
                    final_hint = (
                        ("留空沿用已保存 Key" if creds else "必填")
                        if spec.auth_mode == "api_key"
                        else ("沿用原 AK 时可留空" if creds else "必填")
                    )
                    try:
                        if hint_lbl.winfo_exists():
                            hint_lbl.configure(text=final_hint)
                    except tk.TclError:
                        pass

            ready, loaded_creds, loaded_err = load_account_credentials_async(
                dialog, app.storage, resolved_provider, cred_aid, _apply_loaded_creds,
            )
            if ready:
                if isinstance(loaded_err, QueryError):
                    dialog.existing = None
                    dialog.messages["account"] = (loaded_err.message, "error")
                elif loaded_err is not None:
                    dialog.existing = None
                else:
                    dialog.existing = loaded_creds
            else:
                dialog.existing = None
                pending_cred_load = True

    panel = dialog._panel("account", "监控账号")
    row = 1
    if accounts:
        ttk.Label(panel, text="已配置账号", style="CardFieldLabel.TLabel").grid(row=row, column=0, sticky="w", pady=(0, app.px(4)))
        dialog.account_var = tk.StringVar(dialog.window)
        acct_combo = FluentSelect(
            panel, app.colors, app.font_family, textvariable=dialog.account_var, state="readonly", bg_key="card",
        )
        dialog.account_combo = acct_combo
        _sync_account_combo(dialog)

        def _on_select_account(_event: tk.Event) -> None:
            if dialog.account_query is not None:
                return
            ids = getattr(dialog, "_plan_account_ids", [])
            idx = acct_combo.current()
            if 0 <= idx < len(ids):
                chosen_id = ids[idx]
                if getattr(dialog, "_creating_new_account", False) or chosen_id != dialog._selected_account_id:
                    _bump_plan_test_seq(dialog)
                    dialog.account_drafts.clear()
                    dialog.messages.pop("account", None)
                    _schedule_select_account(dialog, chosen_id)

        acct_combo.bind("<<ComboboxSelected>>", _on_select_account)
        acct_combo.grid(row=row + 1, column=0, sticky="ew")
        row += 2
    else:
        dialog.account_combo = None
        dialog._plan_account_ids = []

    btn_bar = ttk.Frame(panel, style="Card.TFrame")
    btn_bar.grid(row=row, column=0, sticky="w", pady=(app.px(8), app.px(2)))
    dialog.add_account_button = ttk.Button(
        btn_bar, text="新增账号", style="CardSecondary.TButton", command=lambda: _start_new_account(dialog),
    )
    dialog.add_account_button.pack(side="left", padx=(0, app.px(8)))
    dialog.test_account_button = ttk.Button(
        btn_bar, text="测试连接", style="CardSecondary.TButton", command=lambda: test_account_connection(dialog, app),
    )
    dialog.test_account_button.pack(side="left")
    VerticalSeam(btn_bar, app.colors).pack(side="left", padx=app.px(8))
    can_delete = (not creating_new) and current is not None
    dialog.delete_account_button = ttk.Button(
        btn_bar, text="删除账号", style="CardDanger.TButton",
        state="normal" if can_delete else "disabled", command=lambda: delete_selected_account(dialog, app),
    )
    dialog.delete_account_button.pack(side="left")
    dialog.account_hookup_button = None
    if (not creating_new) and current is not None and current.enabled and get_provider(current.provider).supports_claude_hookup:
        dialog.account_hookup_button = ttk.Button(
            btn_bar, text="应用到 CLI ▾", style="CardSecondary.TButton",
            command=lambda acct=current: open_hookup_target_menu(
                app, dialog.account_hookup_button, lambda tid, a=acct: apply_plan_to_hookup(app, a, tid)
            ),
        )
        dialog.account_hookup_button.pack(side="left", padx=(app.px(8), 0))
    row += 1
    HairlineSeam(panel, app.colors).grid(row=row, column=0, sticky="ew", pady=(app.px(8), app.px(8)))
    row += 1

    ttk.Label(panel, text="监控服务商", style="CardFieldLabel.TLabel").grid(row=row, column=0, sticky="w", pady=(app.px(2), app.px(4)))
    prov_wrap = ttk.Frame(panel, style="Card.TFrame")
    prov_wrap.columnconfigure(0, weight=1)
    prov_wrap.grid(row=row + 1, column=0, sticky="ew")
    dialog.provider_combo = dialog._provider_selector(prov_wrap, dialog.provider_var, "account")
    row += 2

    label_val = label_override if label_override is not None else ("" if creating_new else (current.label if current else ""))
    dialog._entry(panel, "account_label", "账号别名", label_val, row, hint="可选，用于区分多个同服务商账号")
    row += 4

    enabled_val = enabled_override if enabled_override is not None else (True if creating_new else (current.enabled if current else True))
    dialog.account_enabled_var = tk.BooleanVar(dialog.window, enabled_val)
    dialog.account_enabled_check = ttk.Checkbutton(
        panel, text="启用此账号", variable=dialog.account_enabled_var, style="Card.TCheckbutton",
    )
    dialog.account_enabled_check.grid(row=row, column=0, sticky="w", pady=(app.px(6), 0))
    row += 1

    dialog.plan_scope_combo = None
    dialog.plan_scope_var = tk.StringVar(dialog.window, PLAN_SCOPE_LABELS["all"])
    dialog.account_advanced_section = None

    if is_keyless_auth_mode(spec.auth_mode):
        for k in ("access_key", "secret_key", "region"):
            dialog.entries.pop(k, None)
            dialog.errors.pop(k, None)
        local_card = dialog._panel("account", "本地探测（实验性）")
        _add_help_toggle(local_card, app, spec.credential_note, spec.help_text, "查看工作原理与边界", "收起说明")
        return

    credentials = dialog._panel("account", "账号凭据")
    ak = dialog.existing.access_key_id if dialog.existing else ""
    if current is not None and current.provider == resolved_provider:
        region = current.region
    elif dialog.settings.provider == resolved_provider and not creating_new:
        region = dialog.settings.region
    else:
        region = spec.default_region
    if spec.auth_mode == "api_key":
        for k in ("access_key",):
            dialog.entries.pop(k, None)
            dialog.errors.pop(k, None)
        if not creating_new:
            _ak_draft, secret, region = dialog.account_drafts.get(resolved_provider, ("", "", region))
        else:
            secret = ""
        hint = "读取凭据中…" if pending_cred_load else ("留空沿用已保存 Key" if dialog.existing else "必填")
        dialog._entry(
            credentials, "secret_key", spec.secret_key_label, secret, 1,
            secret=True, style="Mono.TEntry", hint=hint,
        )
        region_hint = "Region：cn / sgp / ams" if resolved_provider == "xiaomi_mimo" else "Region"
        dialog._entry(credentials, "region", "地域", region, 5, style="Mono.TEntry", hint=region_hint)
        cred_next_row = 9
    else:
        if not creating_new:
            ak, secret, region = dialog.account_drafts.get(resolved_provider, (ak, "", region))
        else:
            secret = ""
        dialog._entry(credentials, "access_key", spec.access_key_label, ak, 1, style="Mono.TEntry")
        hint = "读取凭据中…" if pending_cred_load else ("沿用原 AK 时可留空" if dialog.existing else "必填")
        dialog._entry(
            credentials, "secret_key", spec.secret_key_label, secret, 4,
            secret=True, style="Mono.TEntry", hint=hint,
        )
        dialog._entry(credentials, "region", "地域", region, 8, style="Mono.TEntry", hint="Region")
        cred_next_row = 12

    if resolved_provider in _SCOPE_PROVIDERS:
        scopes = provider_plan_scopes(resolved_provider)
        cur_scope = (
            current.plan_scope
            if (current is not None and current.provider == resolved_provider and current.plan_scope in scopes)
            else "all"
        )
        summary_text = "默认" if cur_scope == "all" else PLAN_SCOPE_LABELS.get(cur_scope, cur_scope)
        summary_tone = "default" if cur_scope == "all" else "info"
        adv_sec = CollapsibleSection(
            credentials,
            app.colors,
            app.font_family,
            "高级设置",
            summary=summary_text,
            summary_tone=summary_tone,
            section_key="account:advanced",
            state_store=getattr(dialog, "_section_expanded_state", None),
            scroll_body=getattr(dialog, "body", None),
            bg_key="card",
            px=app.px,
        )
        adv_sec.grid(row=cred_next_row, column=0, sticky="ew", pady=(app.px(6), 0))
        ttk.Label(adv_sec.body, text="监控套餐范围", style="CardFieldLabel.TLabel").grid(
            row=0, column=0, sticky="w", pady=(app.px(2), app.px(4)),
        )
        dialog.plan_scope_var = tk.StringVar(dialog.window, PLAN_SCOPE_LABELS.get(cur_scope, cur_scope))
        scope_combo = FluentSelect(
            adv_sec.body, app.colors, app.font_family, textvariable=dialog.plan_scope_var, state="readonly",
            values=[PLAN_SCOPE_LABELS.get(s, s) for s in scopes], bg_key="card",
        )
        scope_combo.current(scopes.index(cur_scope))
        scope_combo.grid(row=1, column=0, sticky="ew")

        def _on_scope_change(_event: tk.Event[Any] | None = None, _sec=adv_sec, _combo=scope_combo, _scopes=scopes) -> None:
            idx = _combo.current()
            chosen = _scopes[idx] if 0 <= idx < len(_scopes) else "all"
            if chosen == "all":
                _sec.set_summary("默认", tone="default")
            else:
                _sec.set_summary(PLAN_SCOPE_LABELS.get(chosen, chosen), tone="info")

        scope_combo.bind("<<ComboboxSelected>>", _on_scope_change)
        dialog.plan_scope_combo = scope_combo
        dialog.account_advanced_section = adv_sec
        cred_next_row += 1

    _add_help_toggle(
        credentials, app, spec.credential_note.format(store=app.storage.credential_store_name),
        spec.help_text,
        "如何获取 AK/SK" if spec.auth_mode == "ak_sk" else "如何获取凭据",
        "收起获取说明",
        start_row=cred_next_row,
    )


def _start_new_account(dialog: Any) -> None:
    if dialog.account_query is not None:
        return
    _bump_plan_test_seq(dialog)
    dialog.account_drafts.clear()
    dialog.messages.pop("account", None)
    build_account_page(dialog, dialog.settings.provider, creating_new=True)
    dialog.focus_account()


def handle_account_provider_change(dialog: Any) -> None:
    provider = dialog._label_to_id[dialog.provider_var.get()]
    if provider == dialog.provider or dialog.account_query is not None:
        return
    _bump_plan_test_seq(dialog)
    typed_label = dialog.entries["account_label"].get() if "account_label" in dialog.entries else None
    typed_enabled = (
        bool(dialog.account_enabled_var.get())
        if getattr(dialog, "account_enabled_var", None) is not None
        else None
    )
    prev_mode = get_provider(dialog.provider).auth_mode
    if (
        not getattr(dialog, "_creating_new_account", False)
        and not is_keyless_auth_mode(prev_mode)
        and "secret_key" in dialog.entries
        and "region" in dialog.entries
        and (prev_mode == "api_key" or "access_key" in dialog.entries)
    ):
        dialog.account_drafts[dialog.provider] = (
            dialog.entries["access_key"].get() if "access_key" in dialog.entries else "",
            dialog.entries["secret_key"].get(),
            dialog.entries["region"].get(),
        )
    dialog.messages.pop("account", None)
    build_account_page(
        dialog,
        provider,
        selected_id=getattr(dialog, "_selected_account_id", None),
        creating_new=getattr(dialog, "_creating_new_account", False),
        label_override=typed_label,
        enabled_override=typed_enabled,
    )
    if dialog.page == "account":
        dialog.focus_account()


def save_account_page(dialog: Any, app: Any) -> None:
    bump_account_cred_gen(dialog)
    _bump_plan_test_seq(dialog)
    clear_keys = tuple(k for k in ("account_label", "access_key", "secret_key", "region") if k in dialog.entries)
    if clear_keys:
        dialog._clear_errors(clear_keys)
    try:
        config, credentials, accounts, current = _collect_account_form(dialog)
    except FieldValidationError as exc:
        entry_key = _ACCOUNT_FIELD_TO_ENTRY.get(exc.field)
        dialog._show_validation_error(exc.message, entry_key if entry_key in dialog.entries else None)
        return

    if hasattr(app.monitor, "save_accounts"):
        if current is None:
            updated_accounts = [*accounts, config]
        else:
            updated_accounts = [config if a.account_id == current.account_id else a for a in accounts]
        target_id = target_id_for(
            config.account_id,
            None if config.plan_scope == "all" else config.plan_scope,
        )
        try:
            deleted_ids = (current.account_id,) if (current is not None and config.account_id != current.account_id) else ()
            receipt = app.monitor.save_accounts(
                updated_accounts,
                credentials_updates={config.account_id: credentials},
                deleted_account_ids=deleted_ids,
                active_target_id=target_id if config.enabled else None,
                query_account_id=config.account_id if config.enabled else None,
            )
        except QueryError as exc:
            dialog.show_form_message(exc.message)
            return
        dialog.settings = app.storage.load_settings()
        dialog._plan_accounts = list(dialog.settings.effective_accounts())
        dialog._selected_account_id = config.account_id
        dialog._creating_new_account = False
        dialog.existing = credentials
        invalidate_account_credentials_cache(dialog, config.provider, config.account_id)
        if current is not None and current.account_id != config.account_id:
            invalidate_account_credentials_cache(dialog, current.provider, current.account_id)
        dialog.account_drafts.clear()
        if not config.enabled:
            build_account_page(dialog, selected_id=config.account_id, creating_new=False)
            dialog.show_form_message("账号已保存（未启用）", "ok")
            return
        if getattr(dialog, "account_combo", None) is None:
            build_account_page(dialog, selected_id=config.account_id, creating_new=False)
        else:
            _sync_account_combo(dialog)
    else:
        current_settings = app.storage.load_settings()
        alerts = current_settings.alert
        spec = get_provider(dialog.provider)
        raw_vals = (
            ("", "", spec.default_region)
            if is_keyless_auth_mode(spec.auth_mode)
            else (
                ("", dialog.entries["secret_key"].get(), dialog.entries["region"].get())
                if spec.auth_mode == "api_key"
                else tuple(dialog.entries[k].get() for k in ("access_key", "secret_key", "region"))
            )
        )
        try:
            settings, legacy_creds = validate_configuration(
                dialog.provider, *raw_vals, str(current_settings.refresh_minutes), dialog.existing,
                alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset,
            )
            if legacy_creds is not None and legacy_creds != dialog.existing:
                app.storage.save_credentials(legacy_creds, dialog.provider)
                dialog.existing = legacy_creds
                invalidate_account_credentials_cache(dialog, dialog.provider)
            if settings != current_settings:
                app.storage.save_settings(settings)
        except FieldValidationError as exc:
            entry_key = _ACCOUNT_FIELD_TO_ENTRY.get(exc.field)
            dialog._show_validation_error(exc.message, entry_key if entry_key in dialog.entries else None)
            return
        except QueryError as exc:
            dialog.show_form_message(exc.message)
            return
        dialog.settings = settings
        dialog.account_drafts.clear()
        receipt = app.monitor.update_configuration(settings, legacy_creds, query=True)

    dialog._query_account_id = config.account_id
    dialog.account_query = receipt
    set_account_editable(dialog, False)
    dialog.show_form_message("已保存，正在查询套餐余量…", "neutral")


def delete_selected_account(dialog: Any, app: Any) -> None:
    if dialog.account_query is not None:
        return
    bump_account_cred_gen(dialog)
    accounts = _ensure_accounts_loaded(dialog)
    if getattr(dialog, "_creating_new_account", False) or not accounts:
        return
    sel_id = getattr(dialog, "_selected_account_id", None)
    target = next((a for a in accounts if a.account_id == sel_id), None)
    if target is None:
        return
    if not hasattr(app.monitor, "save_accounts"):
        dialog.show_form_message("当前环境不支持多账号删除", "error")
        return
    confirm = getattr(app, "_confirm_override", None)
    if confirm is not None:
        ok = bool(confirm(target)) if callable(confirm) else bool(confirm)
    else:
        title = _account_display_label(target)
        ok = messagebox.askyesno(
            "删除套餐账号",
            f"确定删除套餐账号「{title}」？\n将移除该账号的套餐监控配置与保存的凭据。",
            parent=dialog.window,
        )
    if not ok:
        return
    _bump_plan_test_seq(dialog)
    remaining = [a for a in accounts if a.account_id != sel_id]
    next_target = (
        target_id_for(
            remaining[0].account_id,
            None if remaining[0].plan_scope == "all" else remaining[0].plan_scope,
        )
        if remaining
        else ""
    )
    try:
        app.monitor.save_accounts(
            remaining,
            deleted_account_ids=(sel_id,),
            active_target_id=next_target,
        )
    except QueryError as exc:
        dialog.show_form_message(exc.message)
        return
    dialog.settings = app.storage.load_settings()
    dialog._plan_accounts = list(dialog.settings.effective_accounts())
    next_id = remaining[0].account_id if remaining else (
        dialog._plan_accounts[0].account_id if dialog._plan_accounts else None
    )
    dialog._selected_account_id = next_id
    dialog._creating_new_account = False
    invalidate_account_credentials_cache(dialog, target.provider, sel_id)
    dialog.account_drafts.clear()
    build_account_page(dialog, selected_id=next_id, creating_new=False)
    dialog.show_form_message("已删除账号", "ok")
