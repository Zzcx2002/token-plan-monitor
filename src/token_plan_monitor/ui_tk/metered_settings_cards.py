"""Pipeline, FX, and custom-pricing card builders for MeteredSettingsPanel."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk
from typing import Any

from ..core.brand_icons import model_brand_icon, provider_brand_icon
from ..metered.models import MeteredAccountConfig, MeteredPreferences, decimal_to_str, parse_decimal
from .brand_icons import cached_brand_photo, is_dark_colors, make_brand_icon_label, set_checkbutton_brand_icon
from .metered_views import CopyPillButton
from .tk_widgets import HairlineSeam, RoundedPanel


def build_pipeline_card(panel: Any, prefs: MeteredPreferences) -> None:
    """Build the local proxy and passive log-reader pipeline settings card."""
    px = panel.app.px
    frame = panel._panel("实时计量通道", subtitle="本地日志默认开启，代理默认关闭，均仅本机")
    ttk.Label(frame, text="本地回环代理", style="CardSubhead.TLabel").grid(
        row=1, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )
    panel.proxy_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.proxy.enabled)
    ttk.Checkbutton(
        frame,
        text="开启本地回环计量代理",
        variable=panel.proxy_enabled_var,
        style="Card.TCheckbutton",
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(px(2), 0))
    ttk.Label(
        frame,
        text="127.0.0.1 本地监听，零正文落盘",
        style="CardCaption.TLabel",
        wraplength=px(440),
    ).grid(row=3, column=0, columnspan=2, sticky="w", padx=(px(18), 0), pady=(0, px(4)))

    panel._entry(
        frame, "m_proxy_port", "代理监听端口", str(prefs.proxy.port), 4,
        style="Mono.TEntry", hint="有效范围 1024–65535",
    )

    panel.stream_usage_var = tk.BooleanVar(panel.dialog.window, prefs.proxy.inject_stream_usage)
    ttk.Checkbutton(
        frame,
        text="流式请求自动附带 include_usage",
        variable=panel.stream_usage_var,
        style="Card.TCheckbutton",
    ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(px(4), px(2)))

    panel.proxy_respect_env_var = tk.BooleanVar(
        panel.dialog.window, prefs.proxy_respect_env_proxy,
    )
    ttk.Checkbutton(
        frame,
        text="遵守系统 HTTPS_PROXY（尊重环境变量代理）",
        variable=panel.proxy_respect_env_var,
        style="Card.TCheckbutton",
    ).grid(row=9, column=0, columnspan=2, sticky="w", pady=(0, px(6)))

    proxy_token = getattr(getattr(panel.app, "_metered_state", None), "proxy_token", None)
    if not proxy_token and hasattr(panel.app, "metered_monitor") and panel.app.metered_monitor is not None:
        try:
            proxy_token = panel.app.metered_monitor.get_proxy_token()
        except Exception:
            proxy_token = None
    tok_row = ttk.Frame(frame, style="Card.TFrame")
    tok_row.grid(row=10, column=0, columnspan=2, sticky="ew", pady=(0, px(4)))
    tok_btn = CopyPillButton(
        tok_row, "复制本地代理令牌", proxy_token or "", style="CardSecondary.TButton",
    )
    if not proxy_token:
        tok_btn.configure(state="disabled")
    tok_btn.pack(side="left")
    ttk.Label(
        tok_row,
        text="启用 Key 注入时，客户端需携带此本地令牌" if proxy_token else "本地代理令牌暂不可用",
        style="CardCaption.TLabel",
        wraplength=px(240),
    ).pack(side="left", padx=(px(8), 0))

    HairlineSeam(frame, panel.app.colors).grid(
        row=11, column=0, columnspan=2, sticky="ew", pady=(px(10), px(8)),
    )
    ttk.Label(frame, text="本机日志被动读取", style="CardSubhead.TLabel").grid(
        row=12, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )

    panel.log_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.enabled)
    ttk.Checkbutton(
        frame,
        text="开启免代理本机 Agent 日志被动计量",
        variable=panel.log_enabled_var,
        style="Card.TCheckbutton",
    ).grid(row=13, column=0, columnspan=2, sticky="w", pady=(px(2), px(2)))
    panel.log_claude_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.claude_enabled)
    panel.log_codex_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.codex_enabled)
    panel.log_antigravity_var = tk.BooleanVar(
        panel.dialog.window, prefs.log_reader.antigravity_enabled
    )
    panel.log_mimocode_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.mimocode_enabled)
    panel.log_opencode_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.opencode_enabled)
    panel.log_orca_var = tk.BooleanVar(panel.dialog.window, prefs.log_reader.orca_enabled)
    log_icon_sz = max(12, px(15))
    log_checks: list[tuple[ttk.Checkbutton, str, str]] = []
    for row_idx, (var, label_txt, icon_id) in enumerate((
        (panel.log_claude_var, "解析 Claude Code 会话日志", "claude_code"),
        (panel.log_codex_var, "解析 Codex 会话日志", "codex"),
        (panel.log_antigravity_var, "解析 Antigravity 会话日志", "antigravity"),
        (panel.log_mimocode_var, "解析 MiMo Code 会话日志", "xiaomi_mimo"),
        (panel.log_opencode_var, "解析 OpenCode 会话日志", "opencode"),
        (panel.log_orca_var, "包含 Orca 调用会话（agy-sessions、托管账号与来源标记）", "orca"),
    ), start=14):
        cb = ttk.Checkbutton(frame, text=label_txt, variable=var, style="Card.TCheckbutton")
        set_checkbutton_brand_icon(
            cb, icon_id, log_icon_sz, colors=panel.app.colors, bg_key="card", label=label_txt,
        )
        cb.grid(row=row_idx, column=0, columnspan=2, sticky="w", padx=(px(16), 0))
        log_checks.append((cb, icon_id, label_txt))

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
    """Build the FX reference rate and custom model-pricing card."""
    px = panel.app.px
    frame = panel._panel("多币种参考汇率与自定义单价")
    ttk.Label(frame, text="通知与参考汇率", style="CardSubhead.TLabel").grid(
        row=1, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )
    panel.alert_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.alert_enabled)
    ttk.Checkbutton(
        frame, text="启用按量余额 / 预算 / 突增系统通知",
        variable=panel.alert_enabled_var, style="Card.TCheckbutton",
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(px(2), px(4)))

    panel.fx_enabled_var = tk.BooleanVar(panel.dialog.window, prefs.fx.enabled)
    ttk.Checkbutton(
        frame, text="开启参考汇率汇总折算（结果带 ≈ 前缀）",
        variable=panel.fx_enabled_var, style="Card.TCheckbutton",
    ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

    usd_rate = prefs.fx.rate_map().get("USD", parse_decimal("7.25"))
    panel._entry(
        frame, "m_fx_usd", "1 USD 折算 CNY 参考汇率", decimal_to_str(usd_rate) or "7.25", 4,
        style="Mono.TEntry",
    )

    HairlineSeam(frame, panel.app.colors).grid(
        row=7, column=0, columnspan=2, sticky="ew", pady=(px(12), px(8)),
    )
    ttk.Label(frame, text="自定义模型单价", style="CardSubhead.TLabel").grid(
        row=8, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
    )

    curr_unit = current.currency if current is not None else spec.default_currency
    panel._entry(
        frame, "m_price_prefix", "模型前缀", "", 9,
        style="Mono.TEntry", hint="补充或覆盖单价，例如 deepseek-chat",
    )
    panel._entry(
        frame, "m_price_in", "输入单价", "", 13,
        style="Mono.TEntry", hint=f"{curr_unit} / 百万 Token",
    )
    panel._entry(
        frame, "m_price_out", "输出单价", "", 17,
        style="Mono.TEntry", hint=f"{curr_unit} / 百万 Token",
    )

    price_row = ttk.Frame(frame, style="Card.TFrame")
    price_row.grid(row=21, column=0, columnspan=2, sticky="ew", pady=(px(8), px(2)))
    ttk.Button(price_row, text="保存单价覆盖", style="CardSecondary.TButton", command=panel._add_price).pack(
        side="left",
    )
    overrides = panel.app.storage.load_pricing_overrides()
    panel._override_count_label = ttk.Label(
        price_row, text=f"已保存自定义单价：{len(overrides)} 条", style="CardCaption.TLabel",
    )
    panel._override_count_label.pack(side="left", padx=(px(10), 0))
    panel._overrides_frame = ttk.Frame(frame, style="Card.TFrame")
    panel._overrides_frame.grid(row=22, column=0, columnspan=2, sticky="ew", pady=(px(6), 0))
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
