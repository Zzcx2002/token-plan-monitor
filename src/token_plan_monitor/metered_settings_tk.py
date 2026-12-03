"""Pay-as-you-go (metered) settings page for the Windows Tk settings dialog."""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

from .metered_models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredProxyConfig,
    decimal_to_str,
    optional_decimal,
    parse_decimal,
)
from .metered_pricing import ModelPriceRule
from .metered_providers import METERED_PROVIDERS, get_metered_provider, validate_upstream_url
from .metered_views_tk import CopyPillButton
from .models import Credentials, QueryError
from .settings_rules import FieldValidationError
from .ui_graphics import RoundedPanel

if TYPE_CHECKING:
    from .settings_view import SettingsDialog

logger = logging.getLogger(__name__)


class MeteredSettingsPanel:
    """Renders and persists the 「按量」 settings tab inside ``SettingsDialog``."""

    def __init__(self, dialog: SettingsDialog, page_frame: ttk.Frame) -> None:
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
        outer.pack(fill="x", pady=(0, 10))
        frame = outer.content
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=title, style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10),
        )
        return frame

    def _entry(
        self, frame: tk.Misc, key: str, title: str, value: str, row: int, *, secret: bool = False
    ) -> ttk.Entry:
        ttk.Label(frame, text=title, style="Card.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(6, 4),
        )
        field = ttk.Entry(frame, width=28, show="•" if secret else "")
        field.insert(0, value)
        field.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        self.entries[key] = field
        self.errors[key] = ttk.Label(frame, style="FieldError.TLabel", wraplength=self.app.px(420))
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
        frame = self._panel("按量 API 账号")
        row = 1
        if accounts:
            ttk.Label(frame, text="已配置账号", style="Card.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(2, 4),
            )
            titles = [f"{a.label}（{get_metered_provider(a.provider).short_label}）" for a in accounts]
            self._acct_ids = [a.account_id for a in accounts]
            self.account_var = tk.StringVar(self.dialog.window)
            combo = ttk.Combobox(frame, state="readonly", values=titles, textvariable=self.account_var)
            idx = self._acct_ids.index(current.account_id) if current is not None else 0
            combo.current(idx)
            combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, 6))
            combo.bind("<<ComboboxSelected>>", self._on_account_selected)
            self.account_combo = combo
            row += 2
        else:
            self._acct_ids = []
            self.account_combo = None

        actions = ttk.Frame(frame, style="Card.TFrame")
        actions.grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 8))
        ttk.Button(actions, text="新增账号", style="Secondary.TButton", command=self._new_account).pack(
            side="left", padx=(0, 6),
        )
        self.test_button = ttk.Button(
            actions, text="测试连接", style="Secondary.TButton", command=self._test_account,
            state="disabled" if getattr(self.app, "_metered_test_inflight", False) else "normal",
        )
        self.test_button.pack(side="left", padx=(0, 6))
        self.delete_button = ttk.Button(
            actions, text="删除账号", style="Secondary.TButton", command=self._delete_account,
            state="normal" if current is not None else "disabled",
        )
        self.delete_button.pack(side="left")
        row += 1

        ttk.Label(frame, text="服务商", style="Card.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(4, 4),
        )
        self.provider_var = tk.StringVar(self.dialog.window)
        prov_combo = ttk.Combobox(
            frame, state="readonly",
            values=[s.label for s in METERED_PROVIDERS],
            textvariable=self.provider_var,
        )
        prov_ids = [s.id for s in METERED_PROVIDERS]
        prov_combo.current(prov_ids.index(provider))
        prov_combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, 6))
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
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 4))
        row += 1

        id_field = self._entry(frame, "m_id", "账号标识（仅小写字母/数字/-/_）", acct_id_val, row)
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
            ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 4))
            row += 1

        if spec.auth_kind == "ak_sk":
            existing_ak = ""
            if current is not None:
                try:
                    existing_ak = self.app.storage.load_metered_secret(current.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
            self._entry(frame, "m_ak", "AccessKey ID", existing_ak, row)
            row += 3
            self._entry(frame, "m_sk", "Secret AccessKey（留空保持已有值）", "", row, secret=True)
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
            self._entry(frame, "m_api_key", key_title, "", row, secret=True)
            row += 3

        self._entry(frame, "m_base_url", "上游 HTTPS Base URL", acct_base_val, row)
        row += 3
        self._entry(frame, "m_currency", "结算币种（如 CNY / USD）", acct_curr_val, row)
        row += 3

        for key, title, attr in (
            ("m_daily_budget", f"日预算上限（{acct_curr_val}，留空不限制）", "daily_budget"),
            ("m_monthly_budget", f"月预算上限（{acct_curr_val}，留空不限制）", "monthly_budget"),
            ("m_balance_thresh", f"低余额预警阈值（{acct_curr_val}）", "balance_alert_threshold"),
            ("m_spike_thresh", f"10 分钟消费突增阈值（{acct_curr_val}）", "spike_10m_threshold"),
        ):
            val = decimal_to_str(getattr(current, attr)) or "" if current else ""
            self._entry(frame, key, title, val, row)
            row += 3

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
        inject_chk.grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 6))
        row += 1

        base_norm = acct_base_val.rstrip("/")
        proxy_suffix = "/v1" if base_norm.endswith("/v1") else ""
        proxy_url = f"http://127.0.0.1:{prefs.proxy.port}/p/{acct_id_val}{proxy_suffix}"
        CopyPillButton(frame, "复制本地代理地址", proxy_url).grid(
            row=row, column=0, sticky="w", pady=(2, 2),
        )

    def _build_pipeline_card(self, prefs: MeteredPreferences) -> None:
        frame = self._panel("实时计量通道（默认全关，仅本机）")
        self.proxy_enabled_var = tk.BooleanVar(self.dialog.window, prefs.proxy.enabled)
        ttk.Checkbutton(
            frame,
            text="开启本地回环计量代理（127.0.0.1，零正文落盘）",
            variable=self.proxy_enabled_var,
            style="Card.TCheckbutton",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 4))

        self._entry(frame, "m_proxy_port", "代理监听端口（1024–65535）", str(prefs.proxy.port), 2)

        self.stream_usage_var = tk.BooleanVar(self.dialog.window, prefs.proxy.inject_stream_usage)
        ttk.Checkbutton(
            frame,
            text="流式请求自动附带 include_usage",
            variable=self.stream_usage_var,
            style="Card.TCheckbutton",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 6))

        proxy_token = None
        if hasattr(self.app, "metered_monitor") and self.app.metered_monitor is not None:
            try:
                proxy_token = self.app.metered_monitor.get_proxy_token()
            except Exception:
                proxy_token = None
        tok_row = ttk.Frame(frame, style="Card.TFrame")
        tok_row.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        tok_btn = CopyPillButton(tok_row, "复制本地代理令牌", proxy_token or "")
        if not proxy_token:
            tok_btn.configure(state="disabled")
        tok_btn.pack(side="left")
        ttk.Label(
            tok_row,
            text="启用 Key 注入时，客户端需携带此本地令牌" if proxy_token else "本地代理令牌暂不可用",
            style="CardMuted.TLabel",
            wraplength=self.app.px(260),
        ).pack(side="left", padx=(8, 0))

        self.log_enabled_var = tk.BooleanVar(self.dialog.window, prefs.log_reader.enabled)
        ttk.Checkbutton(
            frame,
            text="开启免代理本机 Agent 日志被动计量",
            variable=self.log_enabled_var,
            style="Card.TCheckbutton",
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 2))
        self.log_claude_var = tk.BooleanVar(self.dialog.window, prefs.log_reader.claude_enabled)
        ttk.Checkbutton(
            frame, text="解析 Claude Code 会话日志", variable=self.log_claude_var, style="Card.TCheckbutton",
        ).grid(row=8, column=0, columnspan=2, sticky="w", padx=(16, 0))
        self.log_codex_var = tk.BooleanVar(self.dialog.window, prefs.log_reader.codex_enabled)
        ttk.Checkbutton(
            frame, text="解析 Codex 会话日志", variable=self.log_codex_var, style="Card.TCheckbutton",
        ).grid(row=9, column=0, columnspan=2, sticky="w", padx=(16, 0))
        self.log_antigravity_var = tk.BooleanVar(
            self.dialog.window, prefs.log_reader.antigravity_enabled
        )
        ttk.Checkbutton(
            frame,
            text="解析 Antigravity 会话日志",
            variable=self.log_antigravity_var,
            style="Card.TCheckbutton",
        ).grid(row=10, column=0, columnspan=2, sticky="w", padx=(16, 0))

    def _build_fx_and_pricing_card(
        self, prefs: MeteredPreferences, current: MeteredAccountConfig | None, spec
    ) -> None:
        frame = self._panel("多币种参考汇率与自定义单价")
        self.alert_enabled_var = tk.BooleanVar(self.dialog.window, prefs.alert_enabled)
        ttk.Checkbutton(
            frame, text="启用按量余额 / 预算 / 突增系统通知",
            variable=self.alert_enabled_var, style="Card.TCheckbutton",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 4))

        self.fx_enabled_var = tk.BooleanVar(self.dialog.window, prefs.fx.enabled)
        ttk.Checkbutton(
            frame, text="开启参考汇率汇总折算（结果带 ≈ 前缀）",
            variable=self.fx_enabled_var, style="Card.TCheckbutton",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 4))

        usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
        self._entry(frame, "m_fx_usd", "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", 3)

        curr_unit = current.currency if current is not None else spec.default_currency
        self._entry(frame, "m_price_prefix", "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", 6)
        self._entry(frame, "m_price_in", f"输入单价（{curr_unit} / 百万 Token）", "", 9)
        self._entry(frame, "m_price_out", f"输出单价（{curr_unit} / 百万 Token）", "", 12)

        price_row = ttk.Frame(frame, style="Card.TFrame")
        price_row.grid(row=15, column=0, columnspan=2, sticky="ew", pady=(6, 2))
        ttk.Button(price_row, text="保存单价覆盖", style="Secondary.TButton", command=self._add_price).pack(
            side="left",
        )
        overrides = self.app.storage.load_pricing_overrides()
        ttk.Label(
            price_row, text=f"已保存自定义单价：{len(overrides)} 条", style="CardMuted.TLabel",
        ).pack(side="left", padx=(10, 0))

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

    def _collect_account(self) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
        provider = self._form_provider
        spec = get_metered_provider(provider)
        acct_id = self.entries["m_id"].get().strip()
        label_txt = self.entries["m_label"].get().strip()
        base_url = self.entries["m_base_url"].get().strip()
        if base_url:
            try:
                base_url = validate_upstream_url(base_url)
            except QueryError as exc:
                raise FieldValidationError("m_base_url", exc.message) from exc
        elif provider == "openai_compatible":
            raise FieldValidationError("m_base_url", "通用兼容模式必须填写 https:// 上游 Base URL")

        currency = self.entries["m_currency"].get().strip().upper() or spec.default_currency

        def _opt_money(key: str):
            raw = self.entries[key].get().strip()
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

        reuse = bool(self.reuse_var.get()) if self.reuse_var is not None else False
        existing_acct = next(
            (a for a in self.app.storage.load_metered_preferences().accounts if a.account_id == acct_id),
            None,
        )
        preserve_region = existing_acct.region if existing_acct is not None else "cn-beijing"
        preserve_refresh = existing_acct.refresh_minutes if existing_acct is not None else 15
        inject_key = False if spec.auth_kind == "ak_sk" else bool(self.inject_key_var.get())

        try:
            acct = MeteredAccountConfig(
                account_id=acct_id,
                provider=provider,
                label=label_txt,
                enabled=bool(self.enabled_var.get()),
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
            ak = self.entries["m_ak"].get().strip()
            sk = self.entries["m_sk"].get().strip()
            if not sk and not self._creating_new:
                sk = self.app.storage.load_metered_secret(acct.account_id, "secret_access_key") or ""
            if ak or sk:
                try:
                    creds = Credentials(ak, sk)
                except QueryError as exc:
                    raise FieldValidationError("m_ak" if not ak else "m_sk", exc.message) from exc
        elif spec.auth_kind != "ak_sk":
            raw_key = self.entries["m_api_key"].get().strip()
            if raw_key:
                api_key = raw_key
            elif not self._creating_new:
                api_key = self.app.storage.load_metered_secret(acct.account_id, "api_key")
        return acct, api_key, creds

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

        def worker() -> None:
            try:
                msg = self.app.metered_monitor.test_account(acct, api_key=api_key, credentials=creds)
                self.app._metered_test_events.put((seq, True, msg))
            except QueryError as exc:
                self.app._metered_test_events.put((seq, False, exc.message))
            except Exception as exc:
                logger.exception("Unexpected error testing metered account")
                self.app._metered_test_events.put((seq, False, str(exc) or "连接测试失败"))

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
        prefix = self.entries["m_price_prefix"].get().strip().lower()
        in_raw = self.entries["m_price_in"].get().strip()
        out_raw = self.entries["m_price_out"].get().strip()
        if not prefix:
            self.dialog._show_validation_error("请填写模型前缀", "m_price_prefix")
            return
        try:
            in_p = parse_decimal(in_raw, field_name="input")
            out_p = parse_decimal(out_raw, field_name="output")
            if in_p < 0 or out_p < 0:
                raise ValueError("negative price")
        except ValueError:
            self.dialog._show_validation_error("请输入非负的输入/输出单价", "m_price_in")
            return
        provider = self._form_provider
        curr = self.entries["m_currency"].get().strip().upper() or "CNY"
        rule = ModelPriceRule(
            rule_id=f"custom.{provider}.{prefix}",
            provider=provider,
            model_prefix=prefix,
            currency=curr,
            input_per_m=in_p,
            output_per_m=out_p,
        )
        existing = [r for r in self.app.storage.load_pricing_overrides() if r.rule_id != rule.rule_id]
        existing.append(rule)
        self.app.storage.save_pricing_overrides(tuple(existing))
        self.app.metered_monitor.update_preferences(
            self.app.storage.load_metered_preferences(),
            pricing_overrides=tuple(existing),
        )
        self.build(selected_id=self._selected_id)
        self.dialog.show_form_message(f"已保存 {prefix} 单价覆盖", "ok")

    def save(self) -> None:
        self.dialog._clear_errors(tuple(self.entries))
        try:
            port_raw = self.entries["m_proxy_port"].get().strip()
            if not port_raw.isdigit():
                raise FieldValidationError("m_proxy_port", "代理端口必须是 1024–65535 整数")
            try:
                proxy_cfg = MeteredProxyConfig(
                    enabled=bool(self.proxy_enabled_var.get()),
                    port=int(port_raw),
                    inject_stream_usage=bool(self.stream_usage_var.get()),
                )
            except QueryError as exc:
                raise FieldValidationError("m_proxy_port", exc.message) from exc

            log_cfg = MeteredLogReaderConfig(
                enabled=bool(self.log_enabled_var.get()),
                claude_enabled=bool(self.log_claude_var.get()),
                codex_enabled=bool(self.log_codex_var.get()),
                antigravity_enabled=bool(self.log_antigravity_var.get()),
            )
            prefs = self.app.storage.load_metered_preferences()
            usd_raw = self.entries["m_fx_usd"].get().strip() or "7.25"
            try:
                usd_rate = parse_decimal(usd_raw, field_name="fx_usd")
                preserved_rates = [(c, r) for c, r in prefs.fx.rates if c != "USD"]
                fx_cfg = FxConversionConfig(
                    enabled=bool(self.fx_enabled_var.get()),
                    target_currency=prefs.fx.target_currency,
                    rates=tuple([("USD", usd_rate), *preserved_rates]),
                )
            except (ValueError, QueryError) as exc:
                raise FieldValidationError("m_fx_usd", "参考汇率必须是大于 0 的数字") from exc

            accounts = list(prefs.accounts)
            has_entered_secret = any(
                k in self.entries and bool(self.entries[k].get().strip())
                for k in ("m_api_key", "m_ak", "m_sk")
            )
            reuse_checked = self.reuse_var is not None and bool(self.reuse_var.get())
            should_save_acct = (
                bool(accounts)
                or self._creating_new
                or has_entered_secret
                or reuse_checked
            )
            saved_id = self._selected_id
            if should_save_acct:
                acct, api_key, creds = self._collect_account()
                if self._creating_new:
                    if any(a.account_id == acct.account_id for a in accounts):
                        raise FieldValidationError("m_id", f"账号标识 {acct.account_id} 已存在")
                    accounts.append(acct)
                else:
                    accounts = [acct if a.account_id == acct.account_id else a for a in accounts]
                    if not any(a.account_id == acct.account_id for a in accounts):
                        accounts.append(acct)
                if api_key:
                    self.app.storage.save_metered_secret(acct.account_id, "api_key", api_key)
                if creds is not None:
                    self.app.storage.save_metered_secret(acct.account_id, "access_key_id", creds.access_key_id)
                    self.app.storage.save_metered_secret(acct.account_id, "secret_access_key", creds.secret_access_key)
                saved_id = acct.account_id

            next_prefs = MeteredPreferences(
                accounts=tuple(accounts),
                proxy=proxy_cfg,
                log_reader=log_cfg,
                fx=fx_cfg,
                alert_enabled=bool(self.alert_enabled_var.get()),
            )
            self.app.storage.save_metered_preferences(next_prefs)
            self.app.metered_monitor.update_preferences(next_prefs, force_refresh=True)
            self.build(selected_id=saved_id)
            self.dialog.show_form_message("按量配置已保存", "ok")
        except FieldValidationError as exc:
            self.dialog._show_validation_error(exc.message, exc.field)
        except QueryError as exc:
            self.dialog.show_form_message(exc.message)
