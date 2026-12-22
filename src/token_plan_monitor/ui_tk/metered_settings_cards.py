"""Pipeline, FX, and custom-pricing card builders for MeteredSettingsPanel."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

from ..core.brand_icons import metered_account_brand_icon, model_brand_icon, provider_brand_icon
from ..core.models import QueryError
from ..core.plan_presentation import disambiguate_titles
from ..metered.log_sources import LOG_SOURCES
from ..metered.models import MeteredAccountConfig, MeteredPreferences, decimal_to_str, parse_decimal
from ..metered.presentation import build_metered_proxy_url
from ..metered.providers import METERED_PROVIDERS, get_metered_provider
from .brand_icons import cached_brand_photo, is_dark_colors, make_brand_icon_label, set_checkbutton_brand_icon
from .metered_views import CopyPillButton
from .tk_collapsible import CollapsibleSection
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, RoundedPanel, VerticalSeam


def _budget_summary(prefs: MeteredPreferences, current: MeteredAccountConfig | None, currency: str) -> tuple[str, str]:
    vals = (
        ("日", getattr(current, "daily_budget", None) if current else None),
        ("月", getattr(current, "monthly_budget", None) if current else None),
        ("低余额", getattr(current, "balance_alert_threshold", None) if current else None),
        ("突增", getattr(current, "spike_10m_threshold", None) if current else None),
    )
    set_items = [(lbl, decimal_to_str(v)) for lbl, v in vals if v is not None]
    if not set_items and not prefs.alert_enabled:
        return "已关闭", "default"
    sym = "¥" if currency.upper() == "CNY" else ("$" if currency.upper() == "USD" else f"{currency} ")
    parts: list[str] = []
    if set_items:
        parts.append(f"{len(set_items)} 项已配置")
        parts.append(f"{set_items[0][0]} {sym}{set_items[0][1]}")
    elif prefs.alert_enabled:
        parts.append("告警通知已开启")
    return " · ".join(parts), "info"


def build_account_card(
    panel: Any,
    prefs: MeteredPreferences,
    accounts: list[MeteredAccountConfig],
    current: MeteredAccountConfig | None,
    provider: str,
    spec: Any,
) -> None:
    """Build the metered API account management, auth, budget, and proxy card."""
    px = panel.app.px
    frame = panel._panel("按量 API 账号")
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
        panel._acct_ids = [a.account_id for a in accounts]
        if current is None:
            titles.append("（新增账号）")
            panel._acct_ids.append("__new__")
            idx = len(titles) - 1
        else:
            idx = panel._acct_ids.index(current.account_id)
        panel.account_var = tk.StringVar(panel.dialog.window)
        acct_icons = [metered_account_brand_icon(a.provider, a.account_id) for a in accounts] + (
            [None] if current is None else []
        )
        combo = FluentSelect(
            frame, panel.app.colors, panel.app.font_family, state="readonly", values=titles,
            icons=acct_icons, textvariable=panel.account_var, bg_key="card",
        )
        combo.current(idx)
        combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, px(6)))
        combo.bind("<<ComboboxSelected>>", panel._on_account_selected)
        panel.account_combo = combo
        row += 2
    else:
        panel._acct_ids = []
        panel.account_combo = None

    actions = ttk.Frame(frame, style="Card.TFrame")
    actions.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(6)))
    ttk.Button(actions, text="新增账号", style="CardSecondary.TButton", command=panel._new_account).pack(
        side="left", padx=(0, px(8)),
    )
    panel.test_button = ttk.Button(
        actions, text="测试连接", style="CardSecondary.TButton", command=panel._test_account,
        state="disabled" if getattr(panel.app, "_metered_test_inflight", False) else "normal",
    )
    panel.test_button.pack(side="left")
    VerticalSeam(actions, panel.app.colors).pack(side="left", padx=px(8))
    panel.delete_button = ttk.Button(
        actions, text="删除账号", style="CardDanger.TButton", command=panel._delete_account,
        state="normal" if current is not None else "disabled",
    )
    panel.delete_button.pack(side="left")
    row += 1

    ttk.Label(frame, text="服务商", style="CardFieldLabel.TLabel").grid(
        row=row, column=0, columnspan=2, sticky="w", pady=(px(4), px(4)),
    )
    panel.provider_var = tk.StringVar(panel.dialog.window)
    prov_combo = FluentSelect(
        frame, panel.app.colors, panel.app.font_family, state="readonly",
        values=[s.label for s in METERED_PROVIDERS],
        icons=[provider_brand_icon(s.id) for s in METERED_PROVIDERS],
        textvariable=panel.provider_var, bg_key="card",
    )
    prov_ids = [s.id for s in METERED_PROVIDERS]
    prov_combo.current(prov_ids.index(provider))
    prov_combo.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(0, px(6)))
    prov_combo.bind("<<ComboboxSelected>>", panel._on_provider_selected)
    panel.provider_combo = prov_combo
    row += 2

    provider_changed = current is not None and provider != current.provider
    acct_id_val = current.account_id if current else f"{provider.split('_')[0]}-main"
    acct_label_val = spec.short_label if provider_changed else (current.label if current else spec.short_label)
    acct_curr_val = spec.default_currency if provider_changed else (current.currency if current else spec.default_currency)
    acct_base_val = spec.default_upstream_url if provider_changed else (current.base_url if current else spec.default_upstream_url)
    acct_enabled_val = current.enabled if current else True
    if provider_changed:
        acct_reuse_val = spec.supports_reuse_plan_credentials
    elif current is not None:
        acct_reuse_val = current.reuse_plan_credentials
    else:
        acct_reuse_val = spec.supports_reuse_plan_credentials if panel._creating_new else False
    acct_inject_val = (
        False if spec.auth_kind == "ak_sk" or provider_changed
        else (current.proxy_inject_key if current else False)
    )

    panel._acct_meta = {
        "acct_id_val": acct_id_val,
        "acct_curr_val": acct_curr_val,
        "acct_base_val": acct_base_val,
        "acct_inject_val": acct_inject_val,
        "acct_passthrough_val": current.allow_unauthenticated_passthrough if current else False,
        "current": current,
        "provider": provider,
        "spec": spec,
    }

    panel.enabled_var = tk.BooleanVar(panel.dialog.window, acct_enabled_val)
    ttk.Checkbutton(
        frame, text="启用此按量账号监控", variable=panel.enabled_var, style="Card.TCheckbutton",
    ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))
    row += 1

    panel._entry(frame, "m_label", "显示名称", acct_label_val, row)
    row += 3

    HairlineSeam(frame, panel.app.colors).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(px(10), px(8)))
    row += 1
    ttk.Label(frame, text="认证凭据", style="CardSubhead.TLabel").grid(
        row=row, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )
    row += 1

    panel.reuse_var = None
    if spec.supports_reuse_plan_credentials:
        panel.reuse_var = tk.BooleanVar(panel.dialog.window, acct_reuse_val)
        ttk.Checkbutton(
            frame, text="复用同服务商套餐监控的 AK/SK（免重复输入）",
            variable=panel.reuse_var, style="Card.TCheckbutton", command=panel._on_reuse_toggled,
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(4), px(4)))
        row += 1

    expected_sel = getattr(panel, "_selected_id", None)
    expected_creating = bool(getattr(panel, "_creating_new", False))
    if spec.auth_kind == "ak_sk":
        existing_ak = ""
        if current is not None:
            def _fill_ak(val: str | None) -> None:
                if (
                    getattr(panel, "_selected_id", None) != expected_sel
                    or getattr(panel, "_form_provider", None) != provider
                    or bool(getattr(panel, "_creating_new", False)) != expected_creating
                ):
                    return
                if val and "m_ak" in panel.entries:
                    entry = panel.entries["m_ak"]
                    try:
                        if entry.winfo_exists() and not entry.get():
                            entry.insert(0, val)
                    except tk.TclError:
                        pass

            loader = getattr(panel, "_load_metered_secret_async", None)
            if callable(loader):
                ready, loaded = loader(current.account_id, "access_key_id", _fill_ak)
                existing_ak = (loaded or "") if ready else ""
            else:
                try:
                    existing_ak = panel._load_metered_secret_cached(current.account_id, "access_key_id") or ""
                except QueryError:
                    existing_ak = ""
        panel._entry(frame, "m_ak", "AccessKey ID", existing_ak, row, style="Mono.TEntry")
        row += 3
        panel._entry(
            frame, "m_sk", "Secret AccessKey", "", row,
            secret=True, style="Mono.TEntry", hint="留空保持已有值",
        )
        row += 4
        panel._on_reuse_toggled()
    else:
        has_key = False
        pending_key = False
        if current is not None:
            def _on_api_key_loaded(val: str | None) -> None:
                if (
                    getattr(panel, "_selected_id", None) != expected_sel
                    or getattr(panel, "_form_provider", None) != provider
                    or bool(getattr(panel, "_creating_new", False)) != expected_creating
                ):
                    return
                hint_lbl = getattr(panel, "entry_hints", {}).get("m_api_key")
                if hint_lbl is not None:
                    try:
                        if hint_lbl.winfo_exists():
                            hint_lbl.configure(text="已保存，留空保持不变" if val else spec.key_hint)
                    except tk.TclError:
                        pass

            loader = getattr(panel, "_load_metered_secret_async", None)
            if callable(loader):
                ready, loaded = loader(current.account_id, "api_key", _on_api_key_loaded)
                has_key = bool(loaded) if ready else False
                pending_key = not ready
            else:
                try:
                    has_key = bool(panel._load_metered_secret_cached(current.account_id, "api_key"))
                except QueryError:
                    has_key = False
        key_hint = "读取凭据中…" if pending_key else ("已保存，留空保持不变" if has_key else spec.key_hint)
        panel._entry(frame, "m_api_key", "API Key", "", row, secret=True, style="Mono.TEntry", hint=key_hint)
        row += 4

    if provider == "openai_compatible":
        panel._entry(
            frame, "m_base_url", "上游 HTTPS Base URL", acct_base_val, row,
            style="Mono.TEntry", hint="OpenAI 兼容服务商必填",
        )
        row += 4

    HairlineSeam(frame, panel.app.colors).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(px(10), px(6)))
    row += 1
    panel.log_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.enabled)
    ttk.Checkbutton(
        frame,
        text="开启免代理本机 Agent 日志被动计量",
        variable=panel.log_enabled_var,
        style="Card.TCheckbutton",
    ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(2), px(2)))
    row += 1

    b_summary, b_tone = _budget_summary(prefs, current, acct_curr_val)
    budget_sec = CollapsibleSection(
        frame, panel.app.colors, panel.app.font_family, "预算与低余额告警",
        summary=b_summary, summary_tone=b_tone,
        section_key="metered:budget", state_store=getattr(panel.dialog, "_section_expanded_state", None),
        scroll_body=getattr(panel.dialog, "body", None), bg_key="card", px=px,
    )
    budget_sec.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(px(4), 0))
    panel.alert_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.alert_enabled)
    ttk.Checkbutton(
        budget_sec.body, text="启用按量余额 / 预算 / 突增系统通知",
        variable=panel.alert_enabled_var, style="Card.TCheckbutton",
    ).grid(row=0, column=0, sticky="w", pady=(px(2), px(6)))

    budget_grid = ttk.Frame(budget_sec.body, style="Card.TFrame")
    budget_grid.grid(row=1, column=0, sticky="ew")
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
        panel._grid_entry(budget_grid, key, title, val, g_row, g_col, style="Mono.TEntry", hint=hint)
    budget_sec.register_fields(
        panel.dialog, "m_daily_budget", "m_monthly_budget", "m_balance_thresh", "m_spike_thresh",
    )
    panel.budget_section = budget_sec


def build_pipeline_card(panel: Any, prefs: MeteredPreferences) -> None:
    """Build the collapsible local proxy, advanced account fields, and 7+1 log-source section."""
    px = panel.app.px
    meta = getattr(panel, "_acct_meta", {})
    acct_id_val = str(meta.get("acct_id_val", ""))
    acct_curr_val = str(meta.get("acct_curr_val", "CNY"))
    acct_base_val = str(meta.get("acct_base_val", ""))
    acct_inject_val = bool(meta.get("acct_inject_val", False))
    acct_passthrough_val = bool(meta.get("acct_passthrough_val", False))
    current = meta.get("current")
    provider = str(meta.get("provider", ""))
    spec = meta.get("spec")

    metered_state = getattr(panel.app, "_metered_state", None)
    proxy_error = getattr(metered_state, "proxy_error", None) or ""
    enabled_logs = sum(1 for src in LOG_SOURCES if bool(getattr(prefs.log_reader, src.config_flag, True)))
    if proxy_error:
        pipe_summary, pipe_tone = "代理启动失败", "warning"
    elif prefs.proxy.enabled:
        pipe_summary, pipe_tone = f"运行中 :{prefs.proxy.port}", "info"
    elif enabled_logs < len(LOG_SOURCES):
        pipe_summary, pipe_tone = f"{enabled_logs}/{len(LOG_SOURCES)} 日志源", "info"
    else:
        pipe_summary, pipe_tone = "代理已关闭", "default"

    outer = panel._panel("进阶配置")
    pipe_sec = CollapsibleSection(
        outer, panel.app.colors, panel.app.font_family, "本地代理与 7+1 本机日志明细",
        summary=pipe_summary, summary_tone=pipe_tone, expanded=bool(proxy_error),
        section_key="metered:pipeline", state_store=getattr(panel.dialog, "_section_expanded_state", None),
        scroll_body=getattr(panel.dialog, "body", None), bg_key="card", px=px,
    )
    pipe_sec.grid(row=1, column=0, columnspan=2, sticky="ew")
    if proxy_error:
        pipe_sec.expand()
    panel.pipeline_section = pipe_sec
    panel._advanced_host = outer
    frame = pipe_sec.body
    frame.columnconfigure(0, weight=1)

    ttk.Label(frame, text="本地回环代理", style="CardSubhead.TLabel").grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )
    panel.proxy_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.proxy.enabled)
    ttk.Checkbutton(
        frame, text="开启本地回环计量代理",
        variable=panel.proxy_enabled_var, style="Card.TCheckbutton",
    ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), 0))
    ttk.Label(
        frame, text="127.0.0.1 本地监听，零正文落盘",
        style="CardCaption.TLabel", wraplength=px(420),
    ).grid(row=2, column=0, columnspan=2, sticky="w", padx=(px(18), 0), pady=(0, px(4)))

    panel._entry(
        frame, "m_proxy_port", "代理监听端口", str(prefs.proxy.port), 3,
        style="Mono.TEntry", hint="有效范围 1024–65535",
    )
    panel.stream_usage_var = tk.BooleanVar(panel.dialog.window, prefs.proxy.inject_stream_usage)
    ttk.Checkbutton(
        frame, text="流式请求自动附带 include_usage",
        variable=panel.stream_usage_var, style="Card.TCheckbutton",
    ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(px(4), px(2)))

    panel.proxy_respect_env_var = tk.BooleanVar(panel.dialog.window, prefs.proxy_respect_env_proxy)
    ttk.Checkbutton(
        frame, text="遵守系统 HTTPS_PROXY（尊重环境变量代理）",
        variable=panel.proxy_respect_env_var, style="Card.TCheckbutton",
    ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

    panel.inject_key_var = tk.BooleanVar(panel.dialog.window, acct_inject_val)
    inject_chk = ttk.Checkbutton(
        frame, text="通过本地代理自动注入该账号 API Key",
        variable=panel.inject_key_var, style="Card.TCheckbutton",
    )
    if spec is not None and spec.auth_kind == "ak_sk":
        panel.inject_key_var.set(False)
        inject_chk.configure(state="disabled")
    inject_chk.grid(row=9, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

    panel.passthrough_var = tk.BooleanVar(panel.dialog.window, acct_passthrough_val)
    ttk.Checkbutton(
        frame, text="允许本机免令牌透传（兼容无法附带 X-TPM-Proxy-Token 的客户端）",
        variable=panel.passthrough_var, style="Card.TCheckbutton",
    ).grid(row=10, column=0, columnspan=2, sticky="w", pady=(0, px(6)))

    proxy_token = getattr(metered_state, "proxy_token", None)
    if not proxy_token and hasattr(panel.app, "metered_monitor") and panel.app.metered_monitor is not None:
        try:
            proxy_token = panel.app.metered_monitor.get_proxy_token()
        except Exception:
            proxy_token = None
    proxy_url = build_metered_proxy_url(
        prefs.proxy.port, SimpleNamespace(account_id=acct_id_val, base_url=acct_base_val),
    )
    copy_row = ttk.Frame(frame, style="Card.TFrame")
    copy_row.grid(row=11, column=0, columnspan=2, sticky="ew", pady=(0, px(6)))
    CopyPillButton(copy_row, "复制本地代理地址", proxy_url, style="CardSecondary.TButton").pack(
        side="left", padx=(0, px(8)),
    )
    tok_btn = CopyPillButton(
        copy_row, "复制本地代理令牌", proxy_token or "", style="CardSecondary.TButton",
    )
    if not proxy_token:
        tok_btn.configure(state="disabled")
    tok_btn.pack(side="left")

    HairlineSeam(frame, panel.app.colors).grid(row=12, column=0, columnspan=2, sticky="ew", pady=(px(8), px(6)))
    ttk.Label(frame, text="账号标识与上游地址", style="CardSubhead.TLabel").grid(
        row=13, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )
    r = 14
    id_field = panel._entry(
        frame, "m_id", "账号标识", acct_id_val, r, style="Mono.TEntry", hint="仅小写字母 / 数字 / - / _",
    )
    if current is not None:
        id_field.configure(state="disabled")
    r += 4
    reg_fields = ["m_proxy_port", "m_id", "m_currency"]
    if provider != "openai_compatible":
        panel._entry(frame, "m_base_url", "上游 HTTPS Base URL", acct_base_val, r, style="Mono.TEntry")
        r += 3
        reg_fields.append("m_base_url")
    panel._entry(frame, "m_currency", "结算币种", acct_curr_val, r, style="Mono.TEntry", hint="如 CNY / USD")
    r += 4
    pipe_sec.register_fields(panel.dialog, *reg_fields)

    HairlineSeam(frame, panel.app.colors).grid(row=r, column=0, columnspan=2, sticky="ew", pady=(px(10), px(8)))
    r += 1
    ttk.Label(frame, text="本机日志数据源明细（7 + 1）", style="CardSubhead.TLabel").grid(
        row=r, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )
    r += 1
    log_grid = ttk.Frame(frame, style="Card.TFrame")
    log_grid.grid(row=r, column=0, columnspan=2, sticky="ew", padx=(px(4), 0))
    log_grid.columnconfigure(0, weight=1, uniform="log_col")
    log_grid.columnconfigure(1, weight=1, uniform="log_col")
    log_icon_sz = max(12, px(15))
    log_checks: list[tuple[ttk.Checkbutton, str, str]] = []
    for idx, src in enumerate(LOG_SOURCES):
        var = tk.BooleanVar(panel.dialog.window, bool(getattr(prefs.log_reader, src.config_flag, True)))
        setattr(panel, src.tk_var_attr, var)
        cell = ttk.Frame(log_grid, style="Card.TFrame")
        cell.grid(
            row=idx // 2,
            column=idx % 2,
            sticky="ew",
            padx=(0, px(10)) if idx % 2 == 0 else (0, 0),
            pady=(px(1), px(3)),
        )
        cb = ttk.Checkbutton(cell, text=src.label, variable=var, style="Card.TCheckbutton")
        set_checkbutton_brand_icon(
            cb, src.brand_icon, log_icon_sz, colors=panel.app.colors, bg_key="card", label=src.label,
        )
        cb.pack(anchor="w")
        ttk.Label(cell, text=src.short_source_hint, style="CardCaption.TLabel").pack(anchor="w", padx=(px(20), 0))
        log_checks.append((cb, src.brand_icon, src.label))

    HairlineSeam(frame, panel.app.colors).grid(row=r + 1, column=0, columnspan=2, sticky="ew", pady=(px(8), px(6)))
    panel.log_orca_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.orca_enabled)
    orca_label = "包含 Orca 调用会话（agy-sessions、托管账号与来源标记）"
    orca_cb = ttk.Checkbutton(frame, text=orca_label, variable=panel.log_orca_var, style="Card.TCheckbutton")
    set_checkbutton_brand_icon(
        orca_cb, "orca", log_icon_sz, colors=panel.app.colors, bg_key="card", label=orca_label,
    )
    orca_cb.grid(row=r + 2, column=0, columnspan=2, sticky="w", padx=(px(4), 0))
    log_checks.append((orca_cb, "orca", orca_label))

    ttk.Label(
        frame,
        text="本地代理与本机日志同时开启时，自动按请求 ID 1:1 去重，不重复计费。",
        style="CardCaption.TLabel",
        wraplength=px(420),
        justify="left",
    ).grid(row=r + 3, column=0, columnspan=2, sticky="w", padx=(px(4), 0), pady=(px(6), 0))

    def _retheme_log_icons(colors: Mapping[str, str], *, _checks=log_checks, _sz=log_icon_sz) -> None:
        for cb, icon_id, label_txt in _checks:
            if cb.winfo_exists():
                set_checkbutton_brand_icon(cb, icon_id, _sz, colors=colors, bg_key="card", label=label_txt)

    frame.set_theme = _retheme_log_icons  # type: ignore[attr-defined]


def build_fx_and_pricing_card(
    panel: Any,
    prefs: MeteredPreferences,
    current: MeteredAccountConfig | None,
    spec: Any,
) -> None:
    """Build the collapsible FX reference rate and custom model-pricing section."""
    px = panel.app.px
    overrides = panel.app.storage.load_pricing_overrides()
    fx_parts: list[str] = []
    if prefs.fx.enabled:
        fx_parts.append("汇率折算已开")
    if overrides:
        fx_parts.append(f"已保存 {len(overrides)} 条")
    fx_summary = " · ".join(fx_parts) if fx_parts else "默认"
    host = getattr(panel, "_advanced_host", None) or panel._panel("汇率与自定义单价")
    fx_sec = CollapsibleSection(
        host, panel.app.colors, panel.app.font_family, "汇率与自定义单价",
        summary=fx_summary, summary_tone="info" if fx_parts else "default",
        section_key="metered:fx", state_store=getattr(panel.dialog, "_section_expanded_state", None),
        scroll_body=getattr(panel.dialog, "body", None), bg_key="card", px=px,
    )
    fx_sec.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(px(4), 0))
    panel.fx_section = fx_sec
    frame = fx_sec.body
    frame.columnconfigure(0, weight=1)

    panel.fx_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.fx.enabled)
    ttk.Checkbutton(
        frame, text="开启参考汇率汇总折算（结果带 ≈ 前缀）",
        variable=panel.fx_enabled_var, style="Card.TCheckbutton",
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

    usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
    panel._entry(
        frame, "m_fx_usd", "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", 1,
        style="Mono.TEntry",
    )

    HairlineSeam(frame, panel.app.colors).grid(
        row=4, column=0, columnspan=2, sticky="ew", pady=(px(10), px(8)),
    )
    ttk.Label(frame, text="自定义模型单价", style="CardSubhead.TLabel").grid(
        row=5, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )

    curr_unit = current.currency if current is not None else spec.default_currency
    panel._entry(
        frame, "m_price_prefix", "模型前缀", "", 6,
        style="Mono.TEntry", hint="补充或覆盖单价，例如 deepseek-chat",
    )
    panel._entry(
        frame, "m_price_in", "输入单价", "", 10,
        style="Mono.TEntry", hint=f"{curr_unit} / 百万 Token",
    )
    panel._entry(
        frame, "m_price_out", "输出单价", "", 14,
        style="Mono.TEntry", hint=f"{curr_unit} / 百万 Token",
    )
    fx_sec.register_fields(panel.dialog, "m_fx_usd", "m_price_prefix", "m_price_in", "m_price_out")

    price_row = ttk.Frame(frame, style="Card.TFrame")
    price_row.grid(row=18, column=0, columnspan=2, sticky="ew", pady=(px(8), px(2)))
    ttk.Button(price_row, text="保存单价覆盖", style="CardSecondary.TButton", command=panel._add_price).pack(
        side="left",
    )
    panel._override_count_label = ttk.Label(
        price_row, text=f"已保存自定义单价：{len(overrides)} 条", style="CardCaption.TLabel",
    )
    panel._override_count_label.pack(side="left", padx=(px(10), 0))
    panel._overrides_frame = ttk.Frame(frame, style="Card.TFrame")
    panel._overrides_frame.grid(row=19, column=0, columnspan=2, sticky="ew", pady=(px(6), 0))
    render_pricing_overrides_list(panel, overrides)


def delete_custom_price_rule(storage: Any, rule_id: str) -> tuple[Any, ...]:
    """Delete a custom price rule by ``rule_id`` and return the updated tuple."""
    existing = [r for r in storage.load_pricing_overrides() if r.rule_id != rule_id]
    updated = tuple(existing)
    storage.save_pricing_overrides(updated)
    return updated


def render_pricing_overrides_list(panel: Any, overrides: tuple[Any, ...]) -> None:
    """Render saved custom pricing override rows with per-row delete buttons."""
    count_lbl = getattr(panel, "_override_count_label", None)
    if count_lbl is not None and count_lbl.winfo_exists():
        count_lbl.configure(text=f"已保存自定义单价：{len(overrides)} 条")
    container = getattr(panel, "_overrides_frame", None)
    if container is None or not container.winfo_exists():
        return
    for child in container.winfo_children():
        child.destroy()
    if not overrides:
        container.grid_remove()
        return
    container.grid()
    px = panel.app.px
    colors = panel.app.colors
    box = RoundedPanel(
        container,
        radius=10,
        fill=colors.get("well_inset", colors["surface"]),
        outline=colors.get("border_subtle", colors["border"]),
        outline_key="border_subtle",
        background=colors["card"],
        fill_key="well_inset",
        bg_key="card",
        shadow=False,
        padding=(10, 8),
    )
    box.pack(fill="x")
    list_host = box.content
    icon_sz = max(12, px(14))
    brand_widgets: list[tuple[tk.Label, str]] = []
    icon_photos: list[Any] = []
    for idx, rule in enumerate(overrides):
        if idx > 0:
            HairlineSeam(list_host, colors).pack(fill="x", pady=(px(6), px(6)))
        row = ttk.Frame(list_host, style="Well.TFrame")
        row.pack(fill="x")
        left_col = ttk.Frame(row, style="Well.TFrame")
        left_col.pack(side="left", fill="x", expand=True)
        top_line = ttk.Frame(left_col, style="Well.TFrame")
        top_line.pack(anchor="w")
        prov_icon_id = provider_brand_icon(rule.provider)
        prov_icon = make_brand_icon_label(top_line, prov_icon_id, icon_sz, colors=colors, bg_key="well_inset")
        if prov_icon is not None and prov_icon_id is not None:
            prov_icon[0].pack(side="left", padx=(0, px(4)))
            icon_photos.append(prov_icon[1])
            brand_widgets.append((prov_icon[0], prov_icon_id))
        ttk.Label(top_line, text=rule.provider, style="WellMuted.TLabel").pack(side="left")
        ttk.Label(top_line, text="·", style="WellMuted.TLabel").pack(side="left", padx=px(4))
        mdl_icon_id = model_brand_icon(rule.model_prefix)
        mdl_icon = make_brand_icon_label(top_line, mdl_icon_id, icon_sz, colors=colors, bg_key="well_inset")
        if mdl_icon is not None and mdl_icon_id is not None:
            mdl_icon[0].pack(side="left", padx=(0, px(4)))
            icon_photos.append(mdl_icon[1])
            brand_widgets.append((mdl_icon[0], mdl_icon_id))
        ttk.Label(top_line, text=rule.model_prefix, style="WellMono.TLabel").pack(side="left")
        in_str = decimal_to_str(rule.input_per_m) or "0"
        out_str = decimal_to_str(rule.output_per_m) or "0"
        ttk.Label(
            left_col,
            text=f"{rule.currency} 入 {in_str} / 出 {out_str} /M",
            style="WellNumeric.TLabel",
        ).pack(anchor="w", pady=(px(2), 0))
        ttk.Button(
            row,
            text="删除",
            style="CompactWellDanger.TButton",
            command=lambda rid=rule.rule_id, pfx=rule.model_prefix: panel._delete_price(rid, pfx),
        ).pack(side="right", padx=(px(8), 0))
    list_host._brand_photos = icon_photos  # type: ignore[attr-defined]

    def _retheme_override_icons(next_colors: Mapping[str, str], *, _items=brand_widgets, _host=list_host, _sz=icon_sz) -> None:
        dark_now = is_dark_colors(next_colors)
        bg = str(next_colors.get("well_inset") or next_colors.get("surface") or next_colors.get("card") or "#ffffff")
        next_photos: list[Any] = []
        for lbl, icon_id in _items:
            if not lbl.winfo_exists():
                continue
            photo = cached_brand_photo(lbl, icon_id, _sz, dark=dark_now, background=bg)
            if photo is not None:
                next_photos.append(photo)
                lbl.configure(image=photo, bg=bg)
            else:
                lbl.configure(image="", bg=bg)
        _host._brand_photos = next_photos  # type: ignore[attr-defined]

    list_host.set_theme = _retheme_override_icons  # type: ignore[attr-defined]
