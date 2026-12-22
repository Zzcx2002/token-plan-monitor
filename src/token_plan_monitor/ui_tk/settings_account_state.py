"""State helpers, form collection, connection testing, and editability for account settings."""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from ..core.brand_icons import provider_brand_icon
from ..core.models import Credentials, MonitorViewState, is_keyless_auth_mode
from ..core.plan_profiles import (
    MultiPlanViewState,
    PlanAccountConfig,
    default_account_id,
    provider_plan_scopes,
)
from ..core.presentation import PLAN_LABELS
from ..core.settings_rules import (
    FieldValidationError,
    account_query_result,
    validate_plan_account_form,
)
from ..providers import get_provider
from .popup_plans import disambiguate_titles

_ACCOUNT_FIELD_TO_ENTRY = {
    "ak": "access_key",
    "sk": "secret_key",
    "region": "region",
    "label": "account_label",
}


def _load_account_credentials(
    storage: Any, provider: str, account_id: str | None = None, *, dialog: Any = None,
) -> Credentials | None:
    cache: dict[tuple[str, str | None], Credentials | None] | None = None
    key = (provider, account_id)
    if dialog is not None:
        cache = getattr(dialog, "_account_cred_cache", None)
        if cache is None:
            cache = {}
            dialog._account_cred_cache = cache
        if key in cache:
            return cache[key]
    creds: Credentials | None = None
    if account_id is not None:
        try:
            creds = storage.load_credentials(provider, account_id=account_id)
        except TypeError:
            creds = storage.load_credentials(provider)
    else:
        creds = storage.load_credentials(provider)
    if cache is not None:
        cache[key] = creds
    return creds


def bump_account_cred_gen(dialog: Any) -> int:
    """Unconditionally advance the async credential load generation to invalidate in-flight polls."""
    gen = int(getattr(dialog, "_account_cred_gen", 0)) + 1
    dialog._account_cred_gen = gen
    return gen


def load_account_credentials_async(
    dialog: Any,
    storage: Any,
    provider: str,
    account_id: str | None,
    on_loaded: Callable[[Credentials | None, Exception | None], None],
    *,
    fast_wait_s: float = 0.004,
) -> tuple[bool, Credentials | None, Exception | None]:
    """Return cached or fast-loaded credentials immediately, or backfill cold vault reads asynchronously."""
    gen = bump_account_cred_gen(dialog)
    cache = getattr(dialog, "_account_cred_cache", None)
    if cache is None:
        cache = {}
        dialog._account_cred_cache = cache
    key = (provider, account_id)
    if key in cache:
        return True, cache[key], None

    done = threading.Event()
    result_q: queue.SimpleQueue[tuple[Credentials | None, Exception | None]] = queue.SimpleQueue()

    def _worker() -> None:
        try:
            val = _load_account_credentials(storage, provider, account_id, dialog=None)
            result_q.put((val, None))
        except Exception as exc:
            result_q.put((None, exc))
        finally:
            done.set()

    threading.Thread(target=_worker, name="account-cred-load", daemon=True).start()
    if fast_wait_s > 0 and done.wait(timeout=fast_wait_s):
        try:
            val, err = result_q.get_nowait()
            if err is None:
                cache[key] = val
            return True, val, err
        except queue.Empty:
            pass

    win = getattr(dialog, "window", None)
    if win is not None and hasattr(win, "after"):
        def _poll() -> None:
            if getattr(dialog, "_account_cred_gen", 0) != gen:
                return
            try:
                if not win.winfo_exists():
                    return
            except Exception:
                return
            try:
                val, err = result_q.get_nowait()
            except queue.Empty:
                with suppress(Exception):
                    win.after(25, _poll)
                return
            if err is None:
                cache[key] = val
            on_loaded(val, err)

        with suppress(Exception):
            win.after(25, _poll)
    return False, None, None


def invalidate_account_credentials_cache(
    dialog: Any, provider: str | None = None, account_id: str | None = None,
) -> None:
    if dialog is None:
        return
    cache = getattr(dialog, "_account_cred_cache", None)
    if not cache:
        return
    if provider is None and account_id is None:
        cache.clear()
        return
    for k in [k for k in cache if (provider is None or k[0] == provider) and (account_id is None or k[1] == account_id)]:
        cache.pop(k, None)


def load_inference_key_cached(
    dialog: Any, storage: Any, provider: str, *, account_id: str | None = None
) -> str | None:
    def _load() -> str | None:
        if account_id:
            try:
                return storage.load_inference_key(provider, account_id=account_id)
            except TypeError:
                return storage.load_inference_key(provider)
        return storage.load_inference_key(provider)

    if dialog is None:
        return _load()
    cache = getattr(dialog, "_inference_key_cache", None)
    if cache is None:
        cache = {}
        dialog._inference_key_cache = cache
    key = (provider, account_id)
    if key in cache:
        return cache[key]
    val = _load()
    cache[key] = val
    return val


def set_inference_key_cached(
    dialog: Any, provider: str, value: str | None, *, account_id: str | None = None
) -> None:
    if dialog is None:
        return
    cache = getattr(dialog, "_inference_key_cache", None)
    if cache is None:
        cache = {}
        dialog._inference_key_cache = cache
    cache[(provider, account_id)] = value


def save_inference_key_scoped(
    storage: Any, api_key: str, provider: str, *, account_id: str | None = None
) -> None:
    if account_id:
        try:
            storage.save_inference_key(api_key, provider, account_id=account_id)
            return
        except TypeError:
            pass
    storage.save_inference_key(api_key, provider)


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
    icons = [provider_brand_icon(a.provider) for a in accounts] + ([None] if creating_new else [])
    if creating_new:
        titles.append("（新增账号）")
    dialog._plan_account_ids = acct_ids
    combo.configure(values=titles, icons=icons)
    sel_id = getattr(dialog, "_selected_account_id", None)
    if creating_new:
        combo.current(len(titles) - 1)
    elif sel_id in acct_ids:
        combo.current(acct_ids.index(sel_id))
    else:
        combo.current(0)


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
    if spec.auth_mode == "api_key":
        ak, sk, region = "", dialog.entries["secret_key"].get(), dialog.entries["region"].get()
    elif not is_keyless_auth_mode(spec.auth_mode):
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
        dialog._plan_test_after = None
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
                dialog._plan_test_after = dialog.window.after(30, _poll)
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
        dialog._plan_test_after = dialog.window.after(30, _poll)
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
        if state.error_category in ("authentication", "configuration"):
            target_entry = dialog.entries.get("access_key") or dialog.entries.get("secret_key")
            if target_entry is not None and target_entry.winfo_exists():
                target_entry.focus_set()
        elif (
            state.error_category == "no_active_plan"
            and "region" in dialog.entries
            and dialog.entries["region"].winfo_exists()
        ):
            dialog.entries["region"].focus_set()
        else:
            dialog.save_button.focus_set()
