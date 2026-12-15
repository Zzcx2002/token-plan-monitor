"""Pipeline, FX, and custom-pricing card builders for MeteredSettingsPanel."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from ..metered.models import MeteredAccountConfig, MeteredPreferences, decimal_to_str, parse_decimal
from .metered_views import CopyPillButton


def build_pipeline_card(panel: Any, prefs: MeteredPreferences) -> None:
    """Build the local proxy and passive log-reader pipeline settings card."""
    px = panel.app.px
    frame = panel._panel("实时计量通道（本地日志默认开启，代理默认关闭，均仅本机）")
    panel.proxy_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.proxy.enabled)
    ttk.Checkbutton(
        frame,
        text="开启本地回环计量代理（127.0.0.1，零正文落盘）",
        variable=panel.proxy_enabled_var,
        style="Card.TCheckbutton",
    ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))

    panel._entry(
        frame, "m_proxy_port", "代理监听端口（1024–65535）", str(prefs.proxy.port), 2,
        style="Mono.TEntry",
    )

    panel.stream_usage_var = tk.BooleanVar(panel.dialog.window, prefs.proxy.inject_stream_usage)
    ttk.Checkbutton(
        frame,
        text="流式请求自动附带 include_usage",
        variable=panel.stream_usage_var,
        style="Card.TCheckbutton",
    ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(px(4), px(2)))

    panel.proxy_respect_env_var = tk.BooleanVar(
        panel.dialog.window, prefs.proxy_respect_env_proxy,
    )
    ttk.Checkbutton(
        frame,
        text="遵守系统 HTTPS_PROXY（尊重环境变量代理）",
        variable=panel.proxy_respect_env_var,
        style="Card.TCheckbutton",
    ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(0, px(6)))

    proxy_token = getattr(getattr(panel.app, "_metered_state", None), "proxy_token", None)
    if not proxy_token and hasattr(panel.app, "metered_monitor") and panel.app.metered_monitor is not None:
        try:
            proxy_token = panel.app.metered_monitor.get_proxy_token()
        except Exception:
            proxy_token = None
    tok_row = ttk.Frame(frame, style="Card.TFrame")
    tok_row.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(0, px(8)))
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

    panel.log_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.enabled)
    ttk.Checkbutton(
        frame,
        text="开启免代理本机 Agent 日志被动计量",
        variable=panel.log_enabled_var,
        style="Card.TCheckbutton",
    ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(px(2), px(2)))
    panel.log_claude_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.claude_enabled)
    ttk.Checkbutton(
        frame, text="解析 Claude Code 会话日志", variable=panel.log_claude_var, style="Card.TCheckbutton",
    ).grid(row=9, column=0, columnspan=2, sticky="w", padx=(px(16), 0))
    panel.log_codex_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.codex_enabled)
    ttk.Checkbutton(
        frame, text="解析 Codex 会话日志", variable=panel.log_codex_var, style="Card.TCheckbutton",
    ).grid(row=10, column=0, columnspan=2, sticky="w", padx=(px(16), 0))
    panel.log_antigravity_var = tk.BooleanVar(
        panel.dialog.window, prefs.log_reader.antigravity_enabled
    )
    ttk.Checkbutton(
        frame,
        text="解析 Antigravity 会话日志",
        variable=panel.log_antigravity_var,
        style="Card.TCheckbutton",
    ).grid(row=11, column=0, columnspan=2, sticky="w", padx=(px(16), 0))


def build_fx_and_pricing_card(
    panel: Any,
    prefs: MeteredPreferences,
    current: MeteredAccountConfig | None,
    spec: Any,
) -> None:
    """Build the FX reference rate and custom model-pricing card."""
    px = panel.app.px
    frame = panel._panel("多币种参考汇率与自定义单价")
    panel.alert_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.alert_enabled)
    ttk.Checkbutton(
        frame, text="启用按量余额 / 预算 / 突增系统通知",
        variable=panel.alert_enabled_var, style="Card.TCheckbutton",
    ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))

    panel.fx_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.fx.enabled)
    ttk.Checkbutton(
        frame, text="开启参考汇率汇总折算（结果带 ≈ 前缀）",
        variable=panel.fx_enabled_var, style="Card.TCheckbutton",
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

    usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
    panel._entry(
        frame, "m_fx_usd", "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", 3,
        style="Mono.TEntry",
    )

    curr_unit = current.currency if current is not None else spec.default_currency
    panel._entry(
        frame, "m_price_prefix", "补充/覆盖模型单价 · 模型前缀（如 deepseek-chat）", "", 6,
        style="Mono.TEntry",
    )
    panel._entry(
        frame, "m_price_in", f"输入单价（{curr_unit} / 百万 Token）", "", 9,
        style="Mono.TEntry",
    )
    panel._entry(
        frame, "m_price_out", f"输出单价（{curr_unit} / 百万 Token）", "", 12,
        style="Mono.TEntry",
    )

    price_row = ttk.Frame(frame, style="Card.TFrame")
    price_row.grid(row=15, column=0, columnspan=2, sticky="ew", pady=(px(6), px(2)))
    ttk.Button(price_row, text="保存单价覆盖", style="CardSecondary.TButton", command=panel._add_price).pack(
        side="left",
    )
    overrides = panel.app.storage.load_pricing_overrides()
    panel._override_count_label = ttk.Label(
        price_row, text=f"已保存自定义单价：{len(overrides)} 条", style="CardMuted.TLabel",
    )
    panel._override_count_label.pack(side="left", padx=(px(10), 0))
    panel._overrides_frame = ttk.Frame(frame, style="Card.TFrame")
    panel._overrides_frame.grid(row=16, column=0, columnspan=2, sticky="ew", pady=(px(4), 0))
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
    px = panel.app.px
    for rule in overrides:
        row = ttk.Frame(container, style="Card.TFrame")
        row.pack(fill="x", pady=(px(2), 0))
        in_str = decimal_to_str(rule.input_per_m) or "0"
        out_str = decimal_to_str(rule.output_per_m) or "0"
        text = f"{rule.provider} · {rule.model_prefix}（{rule.currency} 入 {in_str} / 出 {out_str} /M）"
        ttk.Label(row, text=text, style="CardMuted.TLabel").pack(side="left", anchor="w")
        ttk.Button(
            row,
            text="删除",
            style="CardSecondary.TButton",
            command=lambda rid=rule.rule_id, pfx=rule.model_prefix: panel._delete_price(rid, pfx),
        ).pack(side="right", padx=(px(8), 0))
