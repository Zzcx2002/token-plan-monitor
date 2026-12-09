"""Multi-account plan settings tab builder, validation, test, and persistence."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from ..core.models import Credentials, MonitorViewState, QueryError
from ..core.plan_profiles import (
    PLAN_SCOPE_LABELS,
    MultiPlanViewState,
    PlanAccountConfig,
    default_account_id,
    provider_plan_scopes,
    target_id_for,
)
from ..core.presentation import PLAN_LABELS
from ..core.settings_rules import (
    FieldValidationError,
    account_query_result,
    validate_configuration,
    validate_plan_account_form,
)
from ..providers import get_provider
from .popup_plans import disambiguate_titles
from .tk_select import FluentSelect

_ACCOUNT_FIELD_TO_ENTRY = {
    "ak": "access_key",
    "sk": "secret_key",
    "region": "region",
    "label": "account_label",
}
_SCOPE_PROVIDERS = ("volcengine", "bailian")


def _load_account_credentials(
    storage: Any, provider: str, account_id: str | None = None
) -> Credentials | None:
    if account_id is not None:
        try:
            return storage.load_credentials(provider, account_id=account_id)
        except TypeError:
            pass
    return storage.load_credentials(provider)


def _account_display_label(acct: PlanAccountConfig) -> str:
    prov_label = get_provider(acct.provider).label
    base = f"{acct.label}（{prov_label}）" if acct.label else prov_label
    return f"{base} (已停用)" if not acct.enabled else base


def _ensure_accounts_loaded(dialog: Any) -> list[PlanAccountConfig]:
    accounts = getattr(dialog, "_plan_accounts", None)
    if accounts is None:
        accounts = list(dialog.settings.effective_accounts())
        dialog._plan_accounts = accounts
    return accounts


def _resolve_selected_account(
    dialog: Any,
    accounts: list[PlanAccountConfig],
    selected_id: str | None,
    creating_new: bool,
) -> PlanAccountConfig | None:
    if creating_new:
        dialog._creating_new_account = True
        dialog._selected_account_id = None
        return None
    dialog._creating_new_account = False
    candidate = selected_id or getattr(dialog, "_selected_account_id", None)
    if candidate and any(a.account_id == candidate for a in accounts):
        dialog._selected_account_id = candidate
    else:
        multi = getattr(dialog.app, "_multi_state", None)
        active = multi.active_state if isinstance(multi, MultiPlanViewState) else None
        active_aid = active.account_id if active is not None else ""
        if active_aid and any(a.account_id == active_aid for a in accounts):
            dialog._selected_account_id = active_aid
        else:
            dialog._selected_account_id = accounts[0].account_id if accounts else None
    return next((a for a in accounts if a.account_id == dialog._selected_account_id), None)


def _selected_plan_scope(dialog: Any, provider: str) -> str:
    scopes = provider_plan_scopes(provider)
    combo = getattr(dialog, "plan_scope_combo", None)
    if combo is not None and combo.winfo_exists():
        idx = combo.current()
        if 0 <= idx < len(scopes):
            return scopes[idx]
    return "all"


def _bump_plan_test_seq(dialog: Any) -> int:
    seq = getattr(dialog, "_plan_test_seq", 0) + 1
    dialog._plan_test_seq = seq
    dialog._plan_test_inflight = False
    btn = getattr(dialog, "test_account_button", None)
    if btn is not None and btn.winfo_exists():
        btn.configure(text="测试连接")
        if getattr(dialog, "account_query", None) is None:
            btn.configure(state="normal")
    return seq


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


def _sync_account_combo(dialog: Any) -> None:
    combo = getattr(dialog, "account_combo", None)
    if combo is None or not combo.winfo_exists():
        return
    accounts = _ensure_accounts_loaded(dialog)
    if not accounts:
        return
    acct_ids = [a.account_id for a in accounts]
    titles = disambiguate_titles([_account_display_label(a) for a in accounts], acct_ids)
    creating_new = bool(getattr(dialog, "_creating_new_account", False))
    if creating_new:
        titles.append("（新增账号）")
    dialog._plan_account_ids = acct_ids
    combo.configure(values=titles)
    sel_id = getattr(dialog, "_selected_account_id", None)
    if creating_new:
        combo.current(len(titles) - 1)
    elif sel_id in acct_ids:
        combo.current(acct_ids.index(sel_id))
    else:
        combo.current(0)


def _add_help_toggle(
    card: tk.Misc, app: Any, note: str, help_text: str, open_text: str, close_text: str,
) -> None:
    ttk.Label(card, text=note, style="CardMuted.TLabel", wraplength=app.px(440), justify="left").grid(
        row=1, column=0, sticky="w",
    )
    guidance = ttk.Label(card, text=help_text, style="CardMuted.TLabel", wraplength=app.px(440), justify="left")

    def toggle() -> None:
        if guidance.winfo_manager():
            guidance.grid_remove()
            btn.configure(text=open_text)
        else:
            guidance.grid(row=3, column=0, sticky="w", pady=(app.px(4), 0))
            btn.configure(text=close_text)

    btn = ttk.Button(card, text=open_text, style="CardSecondary.TButton", command=toggle)
    btn.grid(row=2, column=0, sticky="w", pady=(app.px(6), 0))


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
    for child in dialog.pages["account"].winfo_children():
        child.destroy()
    app = dialog.app
    accounts = _ensure_accounts_loaded(dialog)
    current = _resolve_selected_account(dialog, accounts, selected_id, creating_new)
    resolved_provider = provider or (current.provider if current is not None else dialog.settings.provider)
    dialog.provider = resolved_provider
    spec = get_provider(resolved_provider)
    dialog.provider_var.set(spec.label)

    if spec.auth_mode == "local_ls":
        dialog.existing = None
    else:
        try:
            if current is not None and current.provider == resolved_provider:
                dialog.existing = _load_account_credentials(app.storage, resolved_provider, current.account_id)
            elif not creating_new and len(accounts) <= 1:
                dialog.existing = _load_account_credentials(
                    app.storage, resolved_provider, default_account_id(resolved_provider)
                )
            else:
                dialog.existing = None
        except QueryError as exc:
            dialog.existing = None
            dialog.messages["account"] = (exc.message, "error")

    panel = dialog._panel("account", "监控账号")
    row = 1
    if accounts:
        ttk.Label(panel, text="已配置账号", style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=(0, app.px(4)))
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
    btn_bar.grid(row=row, column=0, sticky="w", pady=(app.px(8), app.px(6)))
    dialog.add_account_button = ttk.Button(
        btn_bar, text="新增账号", style="CardSecondary.TButton", command=lambda: _start_new_account(dialog),
    )
    dialog.add_account_button.pack(side="left", padx=(0, app.px(6)))
    dialog.test_account_button = ttk.Button(
        btn_bar, text="测试连接", style="CardSecondary.TButton", command=lambda: test_account_connection(dialog, app),
    )
    dialog.test_account_button.pack(side="left", padx=(0, app.px(6)))
    can_delete = (not creating_new) and current is not None
    dialog.delete_account_button = ttk.Button(
        btn_bar, text="删除账号", style="CardSecondary.TButton",
        state="normal" if can_delete else "disabled", command=lambda: delete_selected_account(dialog, app),
    )
    dialog.delete_account_button.pack(side="left")
    row += 1

    ttk.Label(panel, text="监控服务商", style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=(app.px(4), app.px(4)))
    prov_wrap = ttk.Frame(panel, style="Card.TFrame")
    prov_wrap.columnconfigure(0, weight=1)
    prov_wrap.grid(row=row + 1, column=0, sticky="ew")
    dialog.provider_combo = dialog._provider_selector(prov_wrap, dialog.provider_var, "account")
    row += 2

    label_val = label_override if label_override is not None else ("" if creating_new else (current.label if current else ""))
    dialog._entry(panel, "account_label", "账号别名（可选）", label_val, row)
    row += 3

    enabled_val = enabled_override if enabled_override is not None else (True if creating_new else (current.enabled if current else True))
    dialog.account_enabled_var = tk.BooleanVar(dialog.window, enabled_val)
    dialog.account_enabled_check = ttk.Checkbutton(
        panel, text="启用此账号", variable=dialog.account_enabled_var, style="Card.TCheckbutton",
    )
    dialog.account_enabled_check.grid(row=row, column=0, sticky="w", pady=(app.px(6), 0))
    row += 1

    if resolved_provider in _SCOPE_PROVIDERS:
        scopes = provider_plan_scopes(resolved_provider)
        cur_scope = (
            current.plan_scope
            if (current is not None and current.provider == resolved_provider and current.plan_scope in scopes)
            else "all"
        )
        ttk.Label(panel, text="监控套餐范围", style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=(app.px(8), app.px(4)))
        dialog.plan_scope_var = tk.StringVar(dialog.window, PLAN_SCOPE_LABELS.get(cur_scope, cur_scope))
        scope_combo = FluentSelect(
            panel, app.colors, app.font_family, textvariable=dialog.plan_scope_var, state="readonly",
            values=[PLAN_SCOPE_LABELS.get(s, s) for s in scopes], bg_key="card",
        )
        scope_combo.current(scopes.index(cur_scope))
        scope_combo.grid(row=row + 1, column=0, sticky="ew")
        dialog.plan_scope_combo = scope_combo
    else:
        dialog.plan_scope_combo = None
        dialog.plan_scope_var = tk.StringVar(dialog.window, PLAN_SCOPE_LABELS["all"])

    if spec.auth_mode == "local_ls":
        for k in ("access_key", "secret_key", "region"):
            dialog.entries.pop(k, None)
            dialog.errors.pop(k, None)
        local_card = dialog._panel("account", "本地探测（实验性）")
        _add_help_toggle(local_card, app, spec.credential_note, spec.help_text, "查看工作原理与边界", "收起说明")
        return

    credentials = dialog._panel("account", "账号凭据")
    _add_help_toggle(
        credentials, app, spec.credential_note.format(store=app.storage.credential_store_name),
        spec.help_text,
        "如何获取 AK/SK" if spec.auth_mode == "ak_sk" else "如何获取凭据",
        "收起获取说明",
    )
    ak = dialog.existing.access_key_id if dialog.existing else ""
    if current is not None and current.provider == resolved_provider:
        region = current.region
    elif dialog.settings.provider == resolved_provider and not creating_new:
        region = dialog.settings.region
    else:
        region = spec.default_region
    if not creating_new:
        ak, secret, region = dialog.account_drafts.get(resolved_provider, (ak, "", region))
    else:
        secret = ""
    dialog._entry(credentials, "access_key", spec.access_key_label, ak, 4, style="Mono.TEntry")
    hint = "沿用原 AK 时可留空" if dialog.existing else "必填"
    dialog._entry(credentials, "secret_key", f"{spec.secret_key_label}（{hint}）", secret, 7, secret=True, style="Mono.TEntry")
    dialog._entry(credentials, "region", "地域（Region）", region, 10, style="Mono.TEntry")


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
    if (
        not getattr(dialog, "_creating_new_account", False)
        and get_provider(dialog.provider).auth_mode != "local_ls"
        and all(k in dialog.entries for k in ("access_key", "secret_key", "region"))
    ):
        dialog.account_drafts[dialog.provider] = tuple(
            dialog.entries[key].get() for key in ("access_key", "secret_key", "region")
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


def _collect_account_form(
    dialog: Any,
) -> tuple[PlanAccountConfig, Credentials | None, list[PlanAccountConfig], PlanAccountConfig | None]:
    spec = get_provider(dialog.provider)
    accounts = _ensure_accounts_loaded(dialog)
    creating_new = bool(getattr(dialog, "_creating_new_account", False))
    current = (
        None
        if creating_new
        else next((a for a in accounts if a.account_id == getattr(dialog, "_selected_account_id", None)), None)
    )
    label = dialog.entries["account_label"].get() if "account_label" in dialog.entries else ""
    enabled = bool(dialog.account_enabled_var.get()) if getattr(dialog, "account_enabled_var", None) is not None else True
    plan_scope = _selected_plan_scope(dialog, dialog.provider)
    if spec.auth_mode != "local_ls":
        ak = dialog.entries["access_key"].get()
        sk = dialog.entries["secret_key"].get()
        region = dialog.entries["region"].get()
    else:
        ak, sk, region = "", "", spec.default_region

    if creating_new or current is None:
        target_id = None
    elif (
        len(accounts) == 1
        and current.account_id == default_account_id(current.provider)
        and dialog.provider != current.provider
    ):
        target_id = default_account_id(dialog.provider)
    else:
        target_id = current.account_id

    existing_ids = tuple(a.account_id for a in accounts if current is None or a.account_id != current.account_id)
    config, credentials = validate_plan_account_form(
        dialog.provider, ak, sk, region, label, plan_scope, enabled,
        account_id=target_id, existing_credentials=dialog.existing, existing_account_ids=existing_ids,
    )
    return config, credentials, accounts, current


def save_account_page(dialog: Any, app: Any) -> None:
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
            receipt = app.monitor.save_accounts(
                updated_accounts,
                credentials_updates={config.account_id: credentials},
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
            tuple(dialog.entries[k].get() for k in ("access_key", "secret_key", "region"))
            if spec.auth_mode != "local_ls"
            else ("", "", spec.default_region)
        )
        try:
            settings, legacy_creds = validate_configuration(
                dialog.provider, *raw_vals, str(current_settings.refresh_minutes), dialog.existing,
                alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset,
            )
            if legacy_creds is not None and legacy_creds != dialog.existing:
                app.storage.save_credentials(legacy_creds, dialog.provider)
                dialog.existing = legacy_creds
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
    dialog.account_drafts.clear()
    build_account_page(dialog, selected_id=next_id, creating_new=False)
    dialog.show_form_message("已删除账号", "ok")


def test_account_connection(dialog: Any, app: Any) -> None:
    if dialog.account_query is not None or getattr(dialog, "_plan_test_inflight", False):
        return
    clear_keys = tuple(k for k in ("account_label", "access_key", "secret_key", "region") if k in dialog.entries)
    if clear_keys:
        dialog._clear_errors(clear_keys)
    try:
        config, credentials, _accounts, _current = _collect_account_form(dialog)
    except FieldValidationError as exc:
        entry_key = _ACCOUNT_FIELD_TO_ENTRY.get(exc.field)
        dialog._show_validation_error(exc.message, entry_key if entry_key in dialog.entries else None)
        return
    tester = getattr(app.monitor, "test_plan_account", None)
    if not callable(tester):
        dialog.show_form_message("当前环境不支持连接测试", "error")
        return
    seq = getattr(dialog, "_plan_test_seq", 0) + 1
    dialog._plan_test_seq = seq
    dialog._plan_test_inflight = True
    test_queue: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()
    dialog._plan_test_queue = test_queue
    btn = getattr(dialog, "test_account_button", None)
    if btn is not None and btn.winfo_exists():
        btn.configure(text="测试中…", state="disabled")
    dialog.show_form_message("正在测试账号连接…", "neutral")

    def _poll() -> None:
        if (
            dialog.window is None
            or not dialog.window.winfo_exists()
            or getattr(dialog, "_plan_test_seq", 0) != seq
        ):
            return
        try:
            msg, tone = test_queue.get_nowait()
        except queue.Empty:
            if getattr(dialog, "_plan_test_seq", 0) == seq and getattr(dialog, "_plan_test_inflight", False):
                dialog.window.after(30, _poll)
            return
        if getattr(dialog, "_plan_test_seq", 0) != seq:
            return
        dialog._plan_test_inflight = False
        tbtn = getattr(dialog, "test_account_button", None)
        if tbtn is not None and tbtn.winfo_exists():
            tbtn.configure(text="测试连接")
            if dialog.account_query is None:
                tbtn.configure(state="normal")
        dialog.messages["account"] = (msg, tone)
        if dialog.page == "account":
            dialog._render_message()

    def _worker() -> None:
        try:
            snapshots = tester(config, credentials)
            names = list(dict.fromkeys(
                PLAN_LABELS.get(s.plan_type, s.plan_type) for s in snapshots if getattr(s, "plan_type", "")
            ))
            msg = f"连接成功：已发现 {'、'.join(names)}" if names else "连接成功：账号有效，当前暂无活跃套餐"
            tone = "ok"
        except Exception as exc:
            msg = f"连接失败：{getattr(exc, 'message', None) or str(exc)}"
            tone = "error"
        test_queue.put((msg, tone))

    if dialog.window is not None and dialog.window.winfo_exists():
        dialog.window.after(30, _poll)
    threading.Thread(target=_worker, name="plan-account-test", daemon=True).start()


def set_account_editable(dialog: Any, editable: bool) -> None:
    combo_state = "readonly" if editable else "disabled"
    for attr in ("provider_combo", "account_combo", "plan_scope_combo"):
        widget = getattr(dialog, attr, None)
        if widget is not None and widget.winfo_exists():
            widget.configure(state=combo_state)
    for attr in ("add_account_button", "test_account_button"):
        btn = getattr(dialog, attr, None)
        if btn is not None and btn.winfo_exists():
            btn.configure(state="normal" if editable else "disabled")
    del_btn = getattr(dialog, "delete_account_button", None)
    if del_btn is not None and del_btn.winfo_exists():
        can_del = (
            editable
            and not getattr(dialog, "_creating_new_account", False)
            and bool(_ensure_accounts_loaded(dialog))
        )
        del_btn.configure(state="normal" if can_del else "disabled")
    chk = getattr(dialog, "account_enabled_check", None)
    if chk is not None and chk.winfo_exists():
        chk.configure(state="normal" if editable else "disabled")
    for key in ("account_label", "access_key", "secret_key", "region"):
        entry = dialog.entries.get(key)
        if entry is not None and entry.winfo_exists():
            entry.configure(state="normal" if editable else "disabled")
    dialog._update_save_button()


def update_account_query(dialog: Any, state_or_multi: MonitorViewState | MultiPlanViewState) -> None:
    if dialog.account_query is None or dialog.window is None:
        return
    if isinstance(state_or_multi, MultiPlanViewState):
        q_aid = getattr(dialog, "_query_account_id", None)
        state = next((it for it in state_or_multi.items if q_aid and it.account_id == q_aid), None)
        state = state or state_or_multi.active_state
        if state is None:
            return
    else:
        state = state_or_multi
    result = account_query_result(state, dialog.account_query)
    if result is None:
        return
    dialog.account_query = None
    dialog._query_account_id = None
    set_account_editable(dialog, True)
    _sync_account_combo(dialog)
    if result == "success":
        if "secret_key" in dialog.entries and dialog.entries["secret_key"].winfo_exists():
            dialog.entries["secret_key"].delete(0, "end")
        dialog.messages["account"] = ("连接成功", "ok")
        if dialog.page == "account":
            dialog.close(commit=True)
            dialog.app.show_popup()
        return
    text = (
        "查询来源已切换，请再次查询。"
        if result == "superseded"
        else f"已保存，查询失败。{state.error or '请稍后重试。'}"
    )
    dialog.messages["account"] = (text, "error")
    if dialog.page == "account":
        dialog._render_message()
        if state.error_category in ("authentication", "configuration") and "access_key" in dialog.entries:
            dialog.entries["access_key"].focus_set()
        elif state.error_category == "no_active_plan" and "region" in dialog.entries:
            dialog.entries["region"].focus_set()
        else:
            dialog.save_button.focus_set()
