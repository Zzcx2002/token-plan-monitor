"""Pay-as-you-go (metered) settings page for the Windows Tk settings dialog."""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from tkinter import messagebox, ttk
from types import SimpleNamespace

from ..core.brand_icons import metered_account_brand_icon, provider_brand_icon
from ..core.models import Credentials, QueryError
from ..core.plan_presentation import disambiguate_titles
from ..core.settings_rules import FieldValidationError, SettingsDialogHost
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
from .metered_settings_cards import (
    build_fx_and_pricing_card,
    build_pipeline_card,
    delete_custom_price_rule,
    render_pricing_overrides_list,
)
from .metered_views import CopyPillButton
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, RoundedPanel, VerticalSeam
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale
from .win32_effects import flush_view_layout, freeze_widget_redraw

logger = logging.getLogger(__name__)


class MeteredSettingsPanel:
    """Renders and persists the 「按量」 settings tab inside ``SettingsDialog``."""

    def __init__(self, dialog: SettingsDialogHost, page_frame: ttk.Frame) -> None:
        self.dialog = dialog
        self.app = dialog.app
        self.page_frame = page_frame
        self._selected_id: str | None = None
        self._creating_new = False
        self._form_provider = METERED_PROVIDERS[0].id
        self.entries: dict[str, ttk.Entry] = {}
        self.errors: dict[str, ttk.Label] = {}
        self.test_button: ttk.Button | None = None
        self.delete_button: ttk.Button | None = None
        self.account_combo: FluentSelect | None = None
        self.provider_combo: FluentSelect | None = None
        self.reuse_var: tk.BooleanVar | None = None
        self._override_count_label: ttk.Label | None = None
        self.build()

    def _bump_metered_test_seq(self) -> None:
        self.app._metered_test_seq = getattr(self.app, "_metered_test_seq", 0) + 1
        self.app._metered_test_inflight = False

    def _secret_cache(self) -> dict[tuple[str, str], str | None]:
        owner = self.dialog if self.dialog is not None else self
        cache = getattr(owner, "_metered_secret_cache", None)
        if cache is None:
            cache = {}
            owner._metered_secret_cache = cache
        return cache

    def _load_metered_secret_cached(self, account_id: str, field: str) -> str | None:
        cache = self._secret_cache()
        key = (account_id, field)
        if key in cache:
            return cache[key]
        val = self.app.storage.load_metered_secret(account_id, field)
        cache[key] = val
        return val

    def _invalidate_metered_secret_cache(self, account_id: str | None = None) -> None:
        owner = self.dialog if self.dialog is not None else self
        cache = getattr(owner, "_metered_secret_cache", None)
        if not cache:
            return
        if account_id is None:
            cache.clear()
            return
        for k in [k for k in cache if k[0] == account_id]:
            cache.pop(k, None)

    def _schedule_rebuild(self, callback: Callable[[], None]) -> None:
        win = self.dialog.window
        if win is None or not win.winfo_exists():
            return
        token = getattr(self.dialog, "_metered_rebuild_after", None)
        if token is not None:
            try:
                win.after_cancel(token)
            except tk.TclError:
                pass

        def _run() -> None:
            self.dialog._metered_rebuild_after = None
            if self.dialog.window is not None and self.dialog.window.winfo_exists():
                callback()

        self.dialog._metered_rebuild_after = win.after_idle(_run)

    def build(
        self,
        selected_id: str | None = None,
        *,
        override_provider: str | None = None,
        creating_new: bool = False,
    ) -> None:
        with freeze_widget_redraw(self.page_frame):
            for child in self.page_frame.winfo_children():
                child.destroy()
            self.entries.clear()
            self.errors.clear()
            for key in list(self.dialog.entries):
                if key.startswith("m_"):
                    self.dialog.entries.pop(key, None)
            for key in list(self.dialog.errors):
                if key.startswith("m_"):
                    self.dialog.errors.pop(key, None)

            prefs = self.app.storage.load_metered_preferences()
            accounts = list(prefs.accounts)
            current = self._resolve_selection(accounts, selected_id, creating_new)
            provider = override_provider or (
                current.provider if current is not None else METERED_PROVIDERS[0].id
            )
            self._form_provider = provider
            spec = get_metered_provider(provider)

            self._build_account_card(prefs, accounts, current, provider, spec)
            self._build_pipeline_card(prefs)
            self._build_fx_and_pricing_card(prefs, current, spec)
            flush_view_layout(self.page_frame)

    def _resolve_selection(
        self,
        accounts: list[MeteredAccountConfig],
        selected_id: str | None,
        creating_new: bool,
    ) -> MeteredAccountConfig | None:
        if creating_new:
            self._selected_id = None
            self._creating_new = True
            return None
        self._creating_new = False
        if selected_id and any(a.account_id == selected_id for a in accounts):
            self._selected_id = selected_id
        elif self._selected_id and any(a.account_id == self._selected_id for a in accounts):
            pass
        else:
            self._selected_id = accounts[0].account_id if accounts else None
        return next((a for a in accounts if a.account_id == self._selected_id), None)

    def _panel(self, title: str, *, subtitle: str | None = None) -> tk.Frame:
        app = self.app
        outer = RoundedPanel(
            self.page_frame, radius=14, fill=app.colors["card"],
            outline=app.colors["border"], outline_key="border",
            background=app.colors["surface"], padding=(14, 12),
        )
        outer.pack(fill="x", pady=(0, app.px(10)))
        frame = outer.content
        frame.columnconfigure(0, weight=1)
        header = ttk.Frame(frame, style="Card.TFrame")
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, app.px(10)))
        ttk.Label(header, text=title, style="Section.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(
                header,
                text=subtitle,
                style="CardCaption.TLabel",
                wraplength=app.px(440),
                justify="left",
            ).pack(anchor="w", pady=(app.px(2), 0))
        HairlineSeam(header, app.colors).pack(fill="x", pady=(app.px(8), 0))
        return frame

    def _entry(
        self,
        frame: tk.Misc,
        key: str,
        title: str,
        value: str,
        row: int,
        *,
        secret: bool = False,
        style: str = "TEntry",
        hint: str | None = None,
    ) -> ttk.Entry:
        ttk.Label(frame, text=title, style="CardFieldLabel.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(self.app.px(6), self.app.px(2 if hint else 4)),
        )
        entry_row = row + 1
        if hint:
            ttk.Label(
                frame,
                text=hint,
                style="CardCaption.TLabel",
                wraplength=self.app.px(440),
                justify="left",
            ).grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(0, self.app.px(4)))
            entry_row = row + 2
        entry_kw: dict[str, object] = {"width": 28, "show": "•" if secret else "", "style": style}
        if style == "Mono.TEntry":
            scale = getattr(self.app, "_popup_scale", None)
            s_val = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(frame)
            entry_kw["font"] = role_font(frame, make_font_bundle(self.app, frame), "mono", s_val)
        field = ttk.Entry(frame, **entry_kw)  # type: ignore[arg-type]
        field.insert(0, value)
        field.grid(row=entry_row, column=0, columnspan=2, sticky="ew")
        self.entries[key] = field
        self.errors[key] = ttk.Label(frame, style="FieldError.TLabel", wraplength=self.app.px(440))
        self.dialog.entries[key] = field
        self.dialog.errors[key] = self.errors[key]
        return field

    def _grid_entry(
        self,
        grid_frame: tk.Misc,
        key: str,
        title: str,
        value: str,
        row: int,
        col: int,
        *,
        style: str = "Mono.TEntry",
        hint: str | None = None,
    ) -> ttk.Entry:
        pad_x = (0, self.app.px(8)) if col == 0 else (0, 0)
        ttk.Label(grid_frame, text=title, style="CardFieldLabel.TLabel").grid(
            row=row, column=col, sticky="w", padx=pad_x, pady=(self.app.px(6), self.app.px(2 if hint else 4)),
        )
        entry_row = row + 1
        if hint:
            ttk.Label(
                grid_frame,
                text=hint,
                style="CardCaption.TLabel",
                wraplength=self.app.px(200),
                justify="left",
            ).grid(row=row + 1, column=col, sticky="w", padx=pad_x, pady=(0, self.app.px(4)))
            entry_row = row + 2
        entry_kw: dict[str, object] = {"width": 14, "style": style}
        if style == "Mono.TEntry":
            scale = getattr(self.app, "_popup_scale", None)
            s_val = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(grid_frame)
            entry_kw["font"] = role_font(grid_frame, make_font_bundle(self.app, grid_frame), "mono", s_val)
        field = ttk.Entry(grid_frame, **entry_kw)  # type: ignore[arg-type]
        field.insert(0, value)
        field.grid(row=entry_row, column=col, sticky="ew", padx=pad_x)
        self.entries[key] = field
        self.errors[key] = ttk.Label(
            grid_frame, style="FieldError.TLabel", wraplength=self.app.px(200),
        )
        self.errors[key]._wrap_to_parent = False
        self.dialog.entries[key] = field
        self.dialog.errors[key] = self.errors[key]
        return field

    def _build_account_card(
        self,
        prefs: MeteredPreferences,
        accounts: list[MeteredAccountConfig],
        current: MeteredAccountConfig | None,
        provider: str,
        spec,
    ) -> None:
        px = self.app.px
        frame = self._panel("按量 API 账号")
        row = 1
        ttk.Label(frame, text="账号管理", style="CardSubhead.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
        )
        row += 1
        if accounts:
            ttk.Label(frame, text="已配置账号", style="CardFieldLabel.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)),
            )
            raw_titles = [
                f"{a.label}（{get_metered_provider(a.provider).short_label}）"
                + ("" if a.enabled else " (已停用)")
                for a in accounts
            ]
            titles = disambiguate_titles(raw_titles, [a.account_id for a in accounts])
            self._acct_ids = [a.account_id for a in accounts]
            if current is None:
                titles.append("（新增账号）")
                self._acct_ids.append("__new__")
                idx = len(titles) - 1
            else:
                idx = self._acct_ids.index(current.account_id)
            self.account_var = tk.StringVar(self.dialog.window)
            acct_icons = [metered_account_brand_icon(a.provider, a.account_id) for a in accounts] + (
                [None] if current is None else []
            )
            combo = FluentSelect(
                frame, self.app.colors, self.app.font_family, state="readonly", values=titles,
                icons=acct_icons, textvariable=self.account_var, bg_key="card",
            )
            combo.current(idx)
            combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, px(6)))
            combo.bind("<<ComboboxSelected>>", self._on_account_selected)
            self.account_combo = combo
            row += 2
        else:
            self._acct_ids = []
            self.account_combo = None

        actions = ttk.Frame(frame, style="Card.TFrame")
        actions.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(6)))
        ttk.Button(actions, text="新增账号", style="CardSecondary.TButton", command=self._new_account).pack(
            side="left", padx=(0, px(8)),
        )
        self.test_button = ttk.Button(
            actions, text="测试连接", style="CardSecondary.TButton", command=self._test_account,
            state="disabled" if getattr(self.app, "_metered_test_inflight", False) else "normal",
        )
        self.test_button.pack(side="left")
        VerticalSeam(actions, self.app.colors).pack(side="left", padx=px(8))
        self.delete_button = ttk.Button(
            actions, text="删除账号", style="CardDanger.TButton", command=self._delete_account,
            state="normal" if current is not None else "disabled",
        )
        self.delete_button.pack(side="left")
        row += 1

        ttk.Label(frame, text="服务商", style="CardFieldLabel.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(px(4), px(4)),
        )
        self.provider_var = tk.StringVar(self.dialog.window)
        prov_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly",
            values=[s.label for s in METERED_PROVIDERS],
            icons=[provider_brand_icon(s.id) for s in METERED_PROVIDERS],
            textvariable=self.provider_var, bg_key="card",
        )
        prov_ids = [s.id for s in METERED_PROVIDERS]
        prov_combo.current(prov_ids.index(provider))
        prov_combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, px(6)))
        prov_combo.bind("<<ComboboxSelected>>", self._on_provider_selected)
        self.provider_combo = prov_combo
        row += 2

        provider_changed = current is not None and provider != current.provider
        acct_id_val = current.account_id if current else f"{provider.split('_')[0]}-main"
        acct_label_val = (
            spec.short_label if provider_changed
            else (current.label if current else spec.short_label)
        )
        acct_curr_val = (
            spec.default_currency if provider_changed
            else (current.currency if current else spec.default_currency)
        )
        acct_base_val = (
            spec.default_upstream_url if provider_changed
            else (current.base_url if current else spec.default_upstream_url)
        )
        acct_enabled_val = current.enabled if current else True
        if provider_changed:
            acct_reuse_val = spec.supports_reuse_plan_credentials
        elif current is not None:
            acct_reuse_val = current.reuse_plan_credentials
        else:
            acct_reuse_val = spec.supports_reuse_plan_credentials if self._creating_new else False
        acct_inject_val = (
            False if spec.auth_kind == "ak_sk" or provider_changed
            else (current.proxy_inject_key if current else False)
        )

        self.enabled_var = tk.BooleanVar(self.dialog.window, acct_enabled_val)
        ttk.Checkbutton(
            frame, text="启用此按量账号监控", variable=self.enabled_var, style="Card.TCheckbutton",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))
        row += 1

        id_field = self._entry(
            frame, "m_id", "账号标识", acct_id_val, row, style="Mono.TEntry", hint="仅小写字母 / 数字 / - / _",
        )
        if current is not None:
            id_field.configure(state="disabled")
        row += 4

        self._entry(frame, "m_label", "显示名称", acct_label_val, row)
        row += 3

        HairlineSeam(frame, self.app.colors).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(px(12), px(8)))
        row += 1
        ttk.Label(frame, text="认证与上游", style="CardSubhead.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
        )
        row += 1

        self.reuse_var = None
        if spec.supports_reuse_plan_credentials:
            self.reuse_var = tk.BooleanVar(self.dialog.window, acct_reuse_val)
            ttk.Checkbutton(
                frame,
                text="复用同服务商套餐监控的 AK/SK（免重复输入）",
                variable=self.reuse_var,
                style="Card.TCheckbutton",
                command=self._on_reuse_toggled,
            ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(4), px(4)))
            row += 1

        if spec.auth_kind == "ak_sk":
            existing_ak = ""
            if current is not None:
                try:
                    existing_ak = self._load_metered_secret_cached(current.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
            self._entry(frame, "m_ak", "AccessKey ID", existing_ak, row, style="Mono.TEntry")
            row += 3
            self._entry(
                frame, "m_sk", "Secret AccessKey", "", row,
                secret=True, style="Mono.TEntry", hint="留空保持已有值",
            )
            row += 4
            self._on_reuse_toggled()
        else:
            has_key = False
            if current is not None:
                try:
                    has_key = bool(self._load_metered_secret_cached(current.account_id, "api_key"))
                except QueryError:
                    has_key = False
            key_hint = "已保存，留空保持不变" if has_key else spec.key_hint
            self._entry(frame, "m_api_key", "API Key", "", row, secret=True, style="Mono.TEntry", hint=key_hint)
            row += 4

        self._entry(frame, "m_base_url", "上游 HTTPS Base URL", acct_base_val, row, style="Mono.TEntry")
        row += 3
        self._entry(frame, "m_currency", "结算币种", acct_curr_val, row, style="Mono.TEntry", hint="如 CNY / USD")
        row += 4

        HairlineSeam(frame, self.app.colors).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(px(12), px(8)))
        row += 1
        ttk.Label(frame, text="预算上限", style="CardSubhead.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
        )
        row += 1

        budget_grid = ttk.Frame(frame, style="Card.TFrame")
        budget_grid.grid(row=row, column=0, columnspan=2, sticky="ew")
        budget_grid.columnconfigure(0, weight=1, uniform="budget")
        budget_grid.columnconfigure(1, weight=1, uniform="budget")
        budget_specs = (
            ("m_daily_budget", "日预算上限", f"{acct_curr_val}，留空不限制", "daily_budget", 0, 0),
            ("m_monthly_budget", "月预算上限", f"{acct_curr_val}，留空不限制", "monthly_budget", 0, 1),
            ("m_balance_thresh", "低余额预警阈值", f"单位：{acct_curr_val}", "balance_alert_threshold", 4, 0),
            ("m_spike_thresh", "10 分钟突增阈值", f"单位：{acct_curr_val}", "spike_10m_threshold", 4, 1),
        )
        for key, title, hint, attr, g_row, g_col in budget_specs:
            val = decimal_to_str(getattr(current, attr)) or "" if current else ""
            self._grid_entry(budget_grid, key, title, val, g_row, g_col, style="Mono.TEntry", hint=hint)
        row += 1

        HairlineSeam(frame, self.app.colors).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(px(12), px(8)))
        row += 1
        ttk.Label(frame, text="代理路由", style="CardSubhead.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
        )
        row += 1

        self.inject_key_var = tk.BooleanVar(self.dialog.window, acct_inject_val)
        inject_chk = ttk.Checkbutton(
            frame,
            text="通过本地代理自动注入该账号 API Key",
            variable=self.inject_key_var,
            style="Card.TCheckbutton",
        )
        if spec.auth_kind == "ak_sk":
            self.inject_key_var.set(False)
            inject_chk.configure(state="disabled")
        inject_chk.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(4), px(6)))
        row += 1

        acct_passthrough_val = current.allow_unauthenticated_passthrough if current else False
        self.passthrough_var = tk.BooleanVar(self.dialog.window, acct_passthrough_val)
        ttk.Checkbutton(
            frame,
            text="允许本机免令牌透传",
            variable=self.passthrough_var,
            style="Card.TCheckbutton",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, px(2)))
        row += 1
        ttk.Label(
            frame,
            text="兼容无法附带 X-TPM-Proxy-Token 的客户端",
            style="CardCaption.TLabel",
            wraplength=px(440),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=(px(18), 0), pady=(0, px(8)))
        row += 1

        proxy_url = build_metered_proxy_url(
            prefs.proxy.port,
            SimpleNamespace(account_id=acct_id_val, base_url=acct_base_val),
        )
        CopyPillButton(frame, "复制本地代理地址", proxy_url, style="CardSecondary.TButton").grid(
            row=row, column=0, sticky="w", pady=(px(2), px(2)),
        )

    def _build_pipeline_card(self, prefs: MeteredPreferences) -> None:
        build_pipeline_card(self, prefs)

    def _build_fx_and_pricing_card(
        self, prefs: MeteredPreferences, current: MeteredAccountConfig | None, spec
    ) -> None:
        build_fx_and_pricing_card(self, prefs, current, spec)

    def _on_account_selected(self, _event=None) -> None:
        if self.account_combo is None:
            return
        idx = self.account_combo.current()
        if 0 <= idx < len(self._acct_ids):
            target_id = self._acct_ids[idx]
            self._bump_metered_test_seq()
            if target_id == "__new__":
                self._schedule_rebuild(lambda: self.build(creating_new=True))
            else:
                self._schedule_rebuild(lambda tid=target_id: self.build(selected_id=tid))

    def _on_provider_selected(self, _event=None) -> None:
        if self.provider_combo is None:
            return
        idx = self.provider_combo.current()
        if 0 <= idx < len(METERED_PROVIDERS):
            pid = METERED_PROVIDERS[idx].id
            self._bump_metered_test_seq()
            self._schedule_rebuild(
                lambda p=pid, sel=self._selected_id, new=self._creating_new: self.build(
                    selected_id=sel, override_provider=p, creating_new=new,
                )
            )

    def _on_reuse_toggled(self) -> None:
        if self.reuse_var is None:
            return
        reuse = bool(self.reuse_var.get())
        state = "disabled" if reuse else "normal"
        for key in ("m_ak", "m_sk"):
            if key in self.entries:
                self.entries[key].configure(state=state)

    def _new_account(self) -> None:
        self._bump_metered_test_seq()
        self.build(creating_new=True)
        if "m_id" in self.entries:
            self.entries["m_id"].focus_set()

    def _delete_account(self) -> None:
        sel_id = self._selected_id
        if not sel_id:
            return
        confirm = getattr(self.app, "_confirm_override", None)
        if confirm is not None:
            ok = bool(confirm()) if callable(confirm) else bool(confirm)
        else:
            ok = messagebox.askyesno(
                "删除按量账号",
                f"确定删除按量账号「{sel_id}」？\n将删除该账号保存的凭据、官方账单缓存和本地事件记录。",
                parent=self.dialog.window,
            )
        if not ok:
            return
        try:
            prefs = self.app.storage.load_metered_preferences()
            remaining = tuple(a for a in prefs.accounts if a.account_id != sel_id)
            if len(remaining) == len(prefs.accounts):
                return
            next_prefs = replace(prefs, accounts=remaining)
            self.app.storage.save_metered_preferences(next_prefs)
            self.app.storage.delete_metered_secrets(sel_id)
            self.app.storage.delete_metered_account_data(sel_id)
            self._invalidate_metered_secret_cache(sel_id)
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
            return
        self._bump_metered_test_seq()
        self.app.metered_monitor.update_preferences(next_prefs)
        self.build()
        self.dialog.show_form_message("已删除按量账号", "ok")

    def _account_form_input(self) -> MeteredAccountFormInput:
        provider = self._form_provider
        spec = get_metered_provider(provider)
        reuse = bool(self.reuse_var.get()) if self.reuse_var is not None else False
        inject_key = False if spec.auth_kind == "ak_sk" else bool(self.inject_key_var.get())
        return MeteredAccountFormInput(
            provider=provider,
            account_id=self.entries["m_id"].get(),
            label=self.entries["m_label"].get(),
            base_url=self.entries["m_base_url"].get(),
            currency=self.entries["m_currency"].get(),
            daily_budget=self.entries["m_daily_budget"].get(),
            monthly_budget=self.entries["m_monthly_budget"].get(),
            balance_threshold=self.entries["m_balance_thresh"].get(),
            spike_threshold=self.entries["m_spike_thresh"].get(),
            enabled=bool(self.enabled_var.get()),
            reuse_plan_credentials=reuse,
            proxy_inject_key=inject_key,
            api_key=self.entries["m_api_key"].get() if "m_api_key" in self.entries else "",
            ak=self.entries["m_ak"].get() if "m_ak" in self.entries else "",
            sk=self.entries["m_sk"].get() if "m_sk" in self.entries else "",
            allow_unauthenticated_passthrough=(
                bool(self.passthrough_var.get())
                if getattr(self, "passthrough_var", None) is not None
                else False
            ),
        )

    def _collect_account(self) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
        existing = self.app.storage.load_metered_preferences().accounts
        return validate_metered_account_form(
            self._account_form_input(),
            existing_accounts=existing,
            creating_new=self._creating_new,
            selected_id=self._selected_id,
            load_secret=self._load_metered_secret_cached,
        )

    def _test_account(self) -> None:
        self.dialog._clear_errors(tuple(self.entries))
        try:
            acct, api_key, creds = self._collect_account()
        except FieldValidationError as exc:
            self.dialog._show_validation_error(exc.message, exc.field)
            return
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
            return

        self.app._metered_test_seq += 1
        seq = self.app._metered_test_seq
        self.app._metered_test_inflight = True
        if self.test_button is not None:
            self.test_button.configure(state="disabled", text="测试中…")
        self.dialog.show_form_message("正在测试连接…", "neutral")

        monitor = self.app.metered_monitor
        events = self.app._metered_test_events

        def worker() -> None:
            try:
                msg = monitor.test_account(acct, api_key=api_key, credentials=creds)
                events.put((seq, True, msg))
            except QueryError as exc:
                events.put((seq, False, exc.message))
            except Exception as exc:
                logger.exception("Unexpected error testing metered account")
                events.put((seq, False, str(exc) or "连接测试失败"))

        threading.Thread(target=worker, name="metered-test-account", daemon=True).start()

    def drain_test_events(self) -> None:
        events = getattr(self.app, "_metered_test_events", None)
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
        if seq != getattr(self.app, "_metered_test_seq", 0):
            return
        self.app._metered_test_inflight = False
        if self.test_button is not None:
            try:
                if self.test_button.winfo_exists():
                    self.test_button.configure(state="normal", text="测试连接")
            except tk.TclError:
                pass
        tone = "ok" if ok else "error"
        if self.dialog.window is not None and self.dialog.window.winfo_exists():
            if self.dialog.page == "metered":
                self.dialog.show_form_message(message, tone)
            elif hasattr(self.dialog, "messages"):
                self.dialog.messages["metered"] = (message, tone)

    def _add_price(self) -> None:
        self.dialog._clear_errors(tuple(self.entries))
        try:
            rule = build_custom_price_rule(
                self._form_provider,
                self.entries["m_price_prefix"].get(),
                self.entries["m_price_in"].get(),
                self.entries["m_price_out"].get(),
                self.entries["m_currency"].get(),
            )
        except FieldValidationError as exc:
            self.dialog._show_validation_error(exc.message, exc.field)
            return
        try:
            updated = save_custom_price_rule(self.app.storage, rule)
            prefs = self.app.storage.load_metered_preferences()
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
            return
        self.app.metered_monitor.update_preferences(
            prefs,
            pricing_overrides=updated,
        )
        render_pricing_overrides_list(self, updated)
        self.dialog.show_form_message(f"已保存 {rule.model_prefix} 单价覆盖", "ok")

    def _delete_price(self, rule_id: str, prefix: str = "") -> None:
        try:
            updated = delete_custom_price_rule(self.app.storage, rule_id)
            prefs = self.app.storage.load_metered_preferences()
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
            return
        self.app.metered_monitor.update_preferences(
            prefs,
            pricing_overrides=updated,
        )
        render_pricing_overrides_list(self, updated)
        label = f" {prefix}" if prefix else ""
        self.dialog.show_form_message(f"已删除{label}单价覆盖", "ok")

    def save(self) -> None:
        self.dialog._clear_errors(tuple(self.entries))
        try:
            has_entered_secret = any(
                k in self.entries and bool(self.entries[k].get().strip())
                for k in ("m_api_key", "m_ak", "m_sk")
            )
            reuse_checked = self.reuse_var is not None and bool(self.reuse_var.get())
            form = MeteredSettingsFormInput(
                proxy_enabled=bool(self.proxy_enabled_var.get()),
                proxy_port=self.entries["m_proxy_port"].get(),
                inject_stream_usage=bool(self.stream_usage_var.get()),
                proxy_respect_env_proxy=bool(self.proxy_respect_env_var.get()),
                log_enabled=bool(self.log_enabled_var.get()),
                log_claude=bool(self.log_claude_var.get()),
                log_codex=bool(self.log_codex_var.get()),
                log_antigravity=bool(self.log_antigravity_var.get()),
                log_mimocode=bool(self.log_mimocode_var.get()),
                log_opencode=bool(self.log_opencode_var.get()),
                log_orca=bool(self.log_orca_var.get()),
                fx_enabled=bool(self.fx_enabled_var.get()),
                fx_usd=self.entries["m_fx_usd"].get(),
                alert_enabled=bool(self.alert_enabled_var.get()),
                account_form=self._account_form_input(),
                creating_new=self._creating_new,
                selected_id=self._selected_id,
                has_entered_secret=has_entered_secret,
                reuse_checked=reuse_checked,
            )
            next_prefs, saved_id = save_metered_settings_form(form, storage=self.app.storage)
            self._invalidate_metered_secret_cache(saved_id)
            if self._selected_id and self._selected_id != saved_id:
                self._invalidate_metered_secret_cache(self._selected_id)
            self.app.metered_monitor.update_preferences(next_prefs, force_refresh=True)
            self.build(selected_id=saved_id)
            self.dialog.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self.dialog._show_validation_error(exc.message, exc.field)
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
