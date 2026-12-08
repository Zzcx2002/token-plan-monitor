"""Pay-as-you-go (metered) settings page for the Windows Tk settings dialog."""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from ..core.models import Credentials, QueryError
from ..core.settings_rules import FieldValidationError, SettingsDialogHost
from ..metered.models import (
    MeteredAccountConfig,
    MeteredPreferences,
    decimal_to_str,
    parse_decimal,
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
from .metered_views import CopyPillButton
from .tk_widgets import RoundedPanel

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
        self.account_combo: ttk.Combobox | None = None
        self.provider_combo: ttk.Combobox | None = None
        self.reuse_var: tk.BooleanVar | None = None
        self.build()

    def build(
        self,
        selected_id: str | None = None,
        *,
        override_provider: str | None = None,
        creating_new: bool = False,
    ) -> None:
        for child in self.page_frame.winfo_children():
            child.destroy()
        self.entries.clear()
        self.errors.clear()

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

    def _panel(self, title: str) -> tk.Frame:
        app = self.app
        outer = RoundedPanel(
            self.page_frame, radius=14, fill=app.colors["card"],
            outline=app.colors["border"], background=app.colors["surface"],
            padding=(12, 10),
        )
        outer.pack(fill="x", pady=(0, app.px(10)))
        frame = outer.content
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=title, style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, app.px(10)),
        )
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
    ) -> ttk.Entry:
        ttk.Label(frame, text=title, style="Card.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(self.app.px(6), self.app.px(4)),
        )
        field = ttk.Entry(frame, width=28, show="•" if secret else "", style=style)
        field.insert(0, value)
        field.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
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
    ) -> ttk.Entry:
        pad_x = (0, self.app.px(8)) if col == 0 else (0, 0)
        ttk.Label(grid_frame, text=title, style="Card.TLabel").grid(
            row=row, column=col, sticky="w", padx=pad_x, pady=(self.app.px(6), self.app.px(4)),
        )
        field = ttk.Entry(grid_frame, width=14, style=style)
        field.insert(0, value)
        field.grid(row=row + 1, column=col, sticky="ew", padx=pad_x)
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
        if accounts:
            ttk.Label(frame, text="已配置账号", style="Card.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)),
            )
            titles = [f"{a.label}（{get_metered_provider(a.provider).short_label}）" for a in accounts]
            self._acct_ids = [a.account_id for a in accounts]
            self.account_var = tk.StringVar(self.dialog.window)
            combo = ttk.Combobox(frame, state="readonly", values=titles, textvariable=self.account_var)
            idx = self._acct_ids.index(current.account_id) if current is not None else 0
            combo.current(idx)
            combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, px(6)))
            combo.bind("<<ComboboxSelected>>", self._on_account_selected)
            self.account_combo = combo
            row += 2
        else:
            self._acct_ids = []
            self.account_combo = None

        actions = ttk.Frame(frame, style="Card.TFrame")
        actions.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(8)))
        ttk.Button(actions, text="新增账号", style="CardSecondary.TButton", command=self._new_account).pack(
            side="left", padx=(0, px(6)),
        )
        self.test_button = ttk.Button(
            actions, text="测试连接", style="CardSecondary.TButton", command=self._test_account,
            state="disabled" if getattr(self.app, "_metered_test_inflight", False) else "normal",
        )
        self.test_button.pack(side="left", padx=(0, px(6)))
        self.delete_button = ttk.Button(
            actions, text="删除账号", style="CardSecondary.TButton", command=self._delete_account,
            state="normal" if current is not None else "disabled",
        )
        self.delete_button.pack(side="left")
        row += 1

        ttk.Label(frame, text="服务商", style="Card.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(px(4), px(4)),
        )
        self.provider_var = tk.StringVar(self.dialog.window)
        prov_combo = ttk.Combobox(
            frame, state="readonly",
            values=[s.label for s in METERED_PROVIDERS],
            textvariable=self.provider_var,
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
            frame, "m_id", "账号标识（仅小写字母/数字/-/_）", acct_id_val, row, style="Mono.TEntry",
        )
        if current is not None:
            id_field.configure(state="disabled")
        row += 3

        self._entry(frame, "m_label", "显示名称", acct_label_val, row)
        row += 3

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
                    existing_ak = self.app.storage.load_metered_secret(current.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
            self._entry(frame, "m_ak", "AccessKey ID", existing_ak, row, style="Mono.TEntry")
            row += 3
            self._entry(
                frame, "m_sk", "Secret AccessKey（留空保持已有值）", "", row,
                secret=True, style="Mono.TEntry",
            )
            row += 3
            self._on_reuse_toggled()
        else:
            has_key = False
            if current is not None:
                try:
                    has_key = bool(self.app.storage.load_metered_secret(current.account_id, "api_key"))
                except QueryError:
                    has_key = False
            key_title = "API Key（已保存，留空保持不变）" if has_key else f"API Key（{spec.key_hint}）"
            self._entry(frame, "m_api_key", key_title, "", row, secret=True, style="Mono.TEntry")
            row += 3

        self._entry(frame, "m_base_url", "上游 HTTPS Base URL", acct_base_val, row, style="Mono.TEntry")
        row += 3
        self._entry(frame, "m_currency", "结算币种（如 CNY / USD）", acct_curr_val, row, style="Mono.TEntry")
        row += 3

        budget_grid = ttk.Frame(frame, style="Card.TFrame")
        budget_grid.grid(row=row, column=0, columnspan=2, sticky="ew")
        budget_grid.columnconfigure(0, weight=1, uniform="budget")
        budget_grid.columnconfigure(1, weight=1, uniform="budget")
        budget_specs = (
            ("m_daily_budget", f"日预算上限（{acct_curr_val}，留空不限制）", "daily_budget", 0, 0),
            ("m_monthly_budget", f"月预算上限（{acct_curr_val}，留空不限制）", "monthly_budget", 0, 1),
            ("m_balance_thresh", f"低余额预警阈值（{acct_curr_val}）", "balance_alert_threshold", 3, 0),
            ("m_spike_thresh", f"10 分钟消费突增阈值（{acct_curr_val}）", "spike_10m_threshold", 3, 1),
        )
        for key, title, attr, g_row, g_col in budget_specs:
            val = decimal_to_str(getattr(current, attr)) or "" if current else ""
            self._grid_entry(budget_grid, key, title, val, g_row, g_col, style="Mono.TEntry")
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

        base_norm = acct_base_val.rstrip("/")
        proxy_suffix = "/v1" if base_norm.endswith("/v1") else ""
        proxy_url = f"http://127.0.0.1:{prefs.proxy.port}/p/{acct_id_val}{proxy_suffix}"
        CopyPillButton(frame, "复制本地代理地址", proxy_url, style="CardSecondary.TButton").grid(
            row=row, column=0, sticky="w", pady=(px(2), px(2)),
        )

    def _build_pipeline_card(self, prefs: MeteredPreferences) -> None:
        px = self.app.px
        frame = self._panel("实时计量通道（默认全关，仅本机）")
        self.proxy_enabled_var = tk.BooleanVar(self.dialog.window, prefs.proxy.enabled)
        ttk.Checkbutton(
            frame,
            text="开启本地回环计量代理（127.0.0.1，零正文落盘）",
            variable=self.proxy_enabled_var,
            style="Card.TCheckbutton",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))

        self._entry(
            frame, "m_proxy_port", "代理监听端口（1024–65535）", str(prefs.proxy.port), 2,
            style="Mono.TEntry",
        )

        self.stream_usage_var = tk.BooleanVar(self.dialog.window, prefs.proxy.inject_stream_usage)
        ttk.Checkbutton(
            frame,
            text="流式请求自动附带 include_usage",
            variable=self.stream_usage_var,
            style="Card.TCheckbutton",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(px(4), px(6)))

        proxy_token = None
        if hasattr(self.app, "metered_monitor") and self.app.metered_monitor is not None:
            try:
                proxy_token = self.app.metered_monitor.get_proxy_token()
            except Exception:
                proxy_token = None
        tok_row = ttk.Frame(frame, style="Card.TFrame")
        tok_row.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(0, px(8)))
        tok_btn = CopyPillButton(
            tok_row, "复制本地代理令牌", proxy_token or "", style="CardSecondary.TButton",
        )
        if not proxy_token:
            tok_btn.configure(state="disabled")
        tok_btn.pack(side="left")
        ttk.Label(
            tok_row,
            text="启用 Key 注入时，客户端需携带此本地令牌" if proxy_token else "本地代理令牌暂不可用",
            style="CardMuted.TLabel",
            wraplength=px(260),
        ).pack(side="left", padx=(px(8), 0))

        self.log_enabled_var = tk.BooleanVar(self.dialog.window, prefs.log_reader.enabled)
        ttk.Checkbutton(
            frame,
            text="开启免代理本机 Agent 日志被动计量",
            variable=self.log_enabled_var,
            style="Card.TCheckbutton",
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(px(2), px(2)))
        self.log_claude_var = tk.BooleanVar(self.dialog.window, prefs.log_reader.claude_enabled)
        ttk.Checkbutton(
            frame, text="解析 Claude Code 会话日志", variable=self.log_claude_var, style="Card.TCheckbutton",
        ).grid(row=8, column=0, columnspan=2, sticky="w", padx=(px(16), 0))
        self.log_codex_var = tk.BooleanVar(self.dialog.window, prefs.log_reader.codex_enabled)
        ttk.Checkbutton(
            frame, text="解析 Codex 会话日志", variable=self.log_codex_var, style="Card.TCheckbutton",
        ).grid(row=9, column=0, columnspan=2, sticky="w", padx=(px(16), 0))
        self.log_antigravity_var = tk.BooleanVar(
            self.dialog.window, prefs.log_reader.antigravity_enabled
        )
        ttk.Checkbutton(
            frame,
            text="解析 Antigravity 会话日志",
            variable=self.log_antigravity_var,
            style="Card.TCheckbutton",
        ).grid(row=10, column=0, columnspan=2, sticky="w", padx=(px(16), 0))

    def _build_fx_and_pricing_card(
        self, prefs: MeteredPreferences, current: MeteredAccountConfig | None, spec
    ) -> None:
        px = self.app.px
        frame = self._panel("多币种参考汇率与自定义单价")
        self.alert_enabled_var = tk.BooleanVar(self.dialog.window, prefs.alert_enabled)
        ttk.Checkbutton(
            frame, text="启用按量余额 / 预算 / 突增系统通知",
            variable=self.alert_enabled_var, style="Card.TCheckbutton",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))

        self.fx_enabled_var = tk.BooleanVar(self.dialog.window, prefs.fx.enabled)
        ttk.Checkbutton(
            frame, text="开启参考汇率汇总折算（结果带 ≈ 前缀）",
            variable=self.fx_enabled_var, style="Card.TCheckbutton",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

        usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
        self._entry(
            frame, "m_fx_usd", "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", 3,
            style="Mono.TEntry",
        )

        curr_unit = current.currency if current is not None else spec.default_currency
        self._entry(
            frame, "m_price_prefix", "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", 6,
            style="Mono.TEntry",
        )
        self._entry(
            frame, "m_price_in", f"输入单价（{curr_unit} / 百万 Token）", "", 9,
            style="Mono.TEntry",
        )
        self._entry(
            frame, "m_price_out", f"输出单价（{curr_unit} / 百万 Token）", "", 12,
            style="Mono.TEntry",
        )

        price_row = ttk.Frame(frame, style="Card.TFrame")
        price_row.grid(row=15, column=0, columnspan=2, sticky="ew", pady=(px(6), px(2)))
        ttk.Button(price_row, text="保存单价覆盖", style="CardSecondary.TButton", command=self._add_price).pack(
            side="left",
        )
        overrides = self.app.storage.load_pricing_overrides()
        ttk.Label(
            price_row, text=f"已保存自定义单价：{len(overrides)} 条", style="CardMuted.TLabel",
        ).pack(side="left", padx=(px(10), 0))

    def _on_account_selected(self, _event=None) -> None:
        if self.account_combo is None:
            return
        idx = self.account_combo.current()
        if 0 <= idx < len(self._acct_ids):
            self.build(selected_id=self._acct_ids[idx])

    def _on_provider_selected(self, _event=None) -> None:
        if self.provider_combo is None:
            return
        idx = self.provider_combo.current()
        if 0 <= idx < len(METERED_PROVIDERS):
            self.build(
                selected_id=self._selected_id,
                override_provider=METERED_PROVIDERS[idx].id,
                creating_new=self._creating_new,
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
        self.build(creating_new=True)
        if "m_id" in self.entries:
            self.entries["m_id"].focus_set()

    def _delete_account(self) -> None:
        sel_id = self._selected_id
        if not sel_id:
            return
        confirm = getattr(self.app, "_confirm_override", None)
        ok = bool(confirm) if confirm is not None else messagebox.askyesno(
            "删除按量账号",
            f"确定删除按量账号「{sel_id}」？\n将删除该账号保存的凭据、官方账单缓存和本地事件记录。",
            parent=self.dialog.window,
        )
        if not ok:
            return
        prefs = self.app.storage.load_metered_preferences()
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
        self.app.storage.save_metered_preferences(next_prefs)
        self.app.storage.delete_metered_secrets(sel_id)
        self.app.storage.delete_metered_account_data(sel_id)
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
        )

    def _collect_account(self) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
        existing = self.app.storage.load_metered_preferences().accounts
        return validate_metered_account_form(
            self._account_form_input(),
            existing_accounts=existing,
            creating_new=self._creating_new,
            selected_id=self._selected_id,
            load_secret=self.app.storage.load_metered_secret,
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
        if (
            self.dialog.window is not None
            and self.dialog.window.winfo_exists()
            and self.dialog.page == "metered"
        ):
            self.dialog.show_form_message(message, "ok" if ok else "error")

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
        updated = save_custom_price_rule(self.app.storage, rule)
        self.app.metered_monitor.update_preferences(
            self.app.storage.load_metered_preferences(),
            pricing_overrides=updated,
        )
        self.build(selected_id=self._selected_id)
        self.dialog.show_form_message(f"已保存 {rule.model_prefix} 单价覆盖", "ok")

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
                log_enabled=bool(self.log_enabled_var.get()),
                log_claude=bool(self.log_claude_var.get()),
                log_codex=bool(self.log_codex_var.get()),
                log_antigravity=bool(self.log_antigravity_var.get()),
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
            self.app.metered_monitor.update_preferences(next_prefs, force_refresh=True)
            self.build(selected_id=saved_id)
            self.dialog.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self.dialog._show_validation_error(exc.message, exc.field)
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
