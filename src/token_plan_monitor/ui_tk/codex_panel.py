"""Codex CLI hookup panel widget for the Windows Tk settings dialog."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk
from typing import Any

from ..core.brand_icons import model_brand_icon, provider_brand_icon
from ..core.codex_controller import CodexProviderPrefs
from ..providers import get_provider
from .tk_containers import SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam
from .typography import font_tuple, make_font_bundle
from .win32_display import dpi_scale

_PLAN_PRESETS = {
    "volcengine": (
        ("自定义或选择套餐…", ""),
        ("Agent Plan（/api/plan/v3）", "agent_plan"),
        ("Coding Plan（/api/coding/v3）", "coding_plan"),
    ),
    "bailian": (
        ("Token Plan（responses）", "token_plan"),
        ("Coding Plan（chat）", "coding_plan"),
    ),
}


_CODEX_STATUS_STYLE = {
    "ok": "CardCaptionOk.TLabel",
    "warning": "CardCaptionWarning.TLabel",
    "error": "CardCaptionError.TLabel",
    "neutral": "CardCaption.TLabel",
}


class _CodexFeedbackBanner(tk.Frame):
    """1px-bordered semantic feedback banner that re-themes cleanly."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        wraplength: int,
        padx: int,
        pady: int,
    ) -> None:
        self._colors = colors
        self._tone = "neutral"
        bg, border, fg = self._palette(colors, self._tone)
        super().__init__(
            master,
            background=bg,
            highlightbackground=border,
            highlightcolor=border,
            highlightthickness=1,
            borderwidth=0,
        )
        self.label = tk.Label(
            self,
            text="",
            font=font_tuple(make_font_bundle(font_family, master), "caption", dpi_scale(master)),
            background=bg,
            foreground=fg,
            wraplength=wraplength,
            justify="left",
            anchor="w",
        )
        self.label.pack(fill="x", padx=padx, pady=pady)

    @staticmethod
    def _palette(colors: Mapping[str, str], tone: str) -> tuple[str, str, str]:
        if tone == "ok":
            return (
                colors.get("status_ok_tint", colors["card"]),
                colors.get("status_ok_dot", colors["success"]),
                colors.get("status_ok_text", colors["success"]),
            )
        if tone == "warning":
            return (
                colors.get("status_warning_tint", colors["warning_surface"]),
                colors.get("status_warning_dot", colors["warning"]),
                colors.get("status_warning_text", colors["warning"]),
            )
        if tone == "error":
            return (
                colors.get("status_error_tint", colors["warning_surface"]),
                colors.get("danger_border", colors["error"]),
                colors.get("status_error_text", colors["error"]),
            )
        return (
            colors.get("status_muted_tint", colors["card"]),
            colors.get("border_subtle", colors["border"]),
            colors.get("status_muted_text", colors["muted"]),
        )

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self._apply()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors = colors
        self._apply()

    def _apply(self) -> None:
        bg, border, fg = self._palette(self._colors, self._tone)
        self.configure(background=bg, highlightbackground=border, highlightcolor=border)
        self.label.configure(background=bg, foreground=fg)


class CodexPanel:
    """Codex CLI connection & model configuration panel inside SettingsDialog."""

    def __init__(self, dialog: Any, panel: ttk.Frame, seed: dict[str, str]) -> None:
        self.dialog = dialog
        self.app = dialog.app
        self.panel = panel
        self.provider = dialog.codex_provider
        self.spec = get_provider(self.provider)
        self.options = self.app.effective_codex_options(
            self.provider, base_url=seed.get("codex_base_url", "")
        )

        px = self.app.px
        row = 1
        ttk.Label(panel, text="模型与目录", style="CardSubhead.TLabel").grid(
            row=row, column=0, sticky="w", pady=(0, px(6)),
        )
        row += 1
        ttk.Label(panel, text="目标模型", style="CardFieldLabel.TLabel").grid(
            row=row, column=0, sticky="w", pady=(0, px(4)),
        )
        row += 1
        model_bar = ttk.Frame(panel, style="Card.TFrame")
        model_bar.columnconfigure(0, weight=1)
        model_bar.grid(row=row, column=0, sticky="ew")
        self.model_var = tk.StringVar(dialog.window, seed["codex_model"])
        self.model_combo = FluentSelect(
            model_bar,
            self.app.colors,
            self.app.font_family,
            textvariable=self.model_var,
            state="readonly",
            values=[opt.id for opt in self.options],
            icon_resolver=model_brand_icon,
            bg_key="card",
        )
        self.model_combo.grid(row=0, column=0, sticky="ew")
        self.refresh_btn = ttk.Button(
            model_bar,
            text="刷新模型",
            style="CardSecondary.TButton",
            command=lambda: self.app.refresh_codex_models(self.provider),
        )
        self.refresh_btn.grid(row=0, column=1, padx=(px(8), 0))
        codex_ctrl = getattr(self.app, "codex_ctrl", None)
        inflight = getattr(codex_ctrl._codex_ctrl(), "catalog_inflight", ()) if codex_ctrl is not None else ()
        self.set_refreshing(self.provider in inflight)
        row += 1

        status_text, status_tone = self.app.codex_catalog_status_for(
            self.provider, base_url=seed.get("codex_base_url", "")
        )
        self.catalog_status_label = ttk.Label(
            panel,
            text=status_text,
            style=_CODEX_STATUS_STYLE.get(status_tone, "CardCaption.TLabel"),
            wraplength=px(440),
            justify="left",
        )
        self.catalog_status_label.grid(row=row, column=0, sticky="w", pady=(px(4), px(6)))
        row += 1

        dialog._entry(
            panel,
            "codex_custom_model",
            "自定义模型 ID",
            seed["codex_custom"],
            row,
            style="Mono.TEntry",
            hint="填写后优先于上方选择",
        )
        row += 4

        HairlineSeam(panel, self.app.colors).grid(row=row, column=0, sticky="ew", pady=(px(12), px(8)))
        row += 1
        ttk.Label(panel, text="端点、认证与代理", style="CardSubhead.TLabel").grid(
            row=row, column=0, sticky="w", pady=(0, px(4)),
        )
        row += 1

        self.plan_var: tk.StringVar | None = None
        self.plan_combo: FluentSelect | None = None
        presets = _PLAN_PRESETS.get(self.provider)
        if presets:
            ttk.Label(panel, text="套餐端点预设", style="CardFieldLabel.TLabel").grid(
                row=row, column=0, sticky="w", pady=(px(4), px(4)),
            )
            row += 1
            self.plan_var = tk.StringVar(dialog.window)
            prov_icon = provider_brand_icon(self.provider)
            self.plan_combo = FluentSelect(
                panel,
                self.app.colors,
                self.app.font_family,
                textvariable=self.plan_var,
                state="readonly",
                values=[title for title, _key in presets],
                icons=[prov_icon if pkey else None for _title, pkey in presets],
                bg_key="card",
            )
            cur_base = seed["codex_base_url"]
            matched_idx = 0
            region_now = dialog.entries["codex_region"].get() if "codex_region" in dialog.entries else self.spec.default_region
            for idx, (_title, pkey) in enumerate(presets):
                if pkey and cur_base and cur_base == self.spec.default_codex_base_url(region_now, pkey):
                    matched_idx = idx
                    break
            self.plan_combo.current(matched_idx)
            self.plan_combo.bind("<<ComboboxSelected>>", self._on_plan_preset_change)
            self.plan_combo.grid(row=row, column=0, sticky="ew", pady=(0, px(8)))
            row += 1

        dialog._entry(panel, "codex_base_url", "OpenAI / Responses Base URL", seed["codex_base_url"], row, style="Mono.TEntry")
        row += 3

        meta_row = ttk.Frame(panel, style="Card.TFrame")
        meta_row.columnconfigure(0, weight=1)
        meta_row.columnconfigure(1, weight=1)
        meta_row.grid(row=row, column=0, sticky="ew", pady=(px(6), px(8)))
        ttk.Label(meta_row, text="Wire API 协议", style="CardFieldLabel.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(meta_row, text="推理强度", style="CardFieldLabel.TLabel").grid(
            row=0, column=1, sticky="w", padx=(px(8), 0),
        )
        self.wire_var = tk.StringVar(dialog.window, seed["codex_wire_api"])
        self.wire_combo = FluentSelect(
            meta_row,
            self.app.colors,
            self.app.font_family,
            textvariable=self.wire_var,
            state="readonly",
            values=["responses", "chat"],
            bg_key="card",
        )
        self.wire_combo.grid(row=1, column=0, sticky="ew", pady=(px(4), 0))
        self.effort_var = tk.StringVar(dialog.window, seed["codex_reasoning_effort"] or "默认")
        self.effort_combo = FluentSelect(
            meta_row,
            self.app.colors,
            self.app.font_family,
            textvariable=self.effort_var,
            state="readonly",
            values=["默认", "low", "medium", "high"],
            bg_key="card",
        )
        self.effort_combo.grid(row=1, column=1, sticky="ew", padx=(px(8), 0), pady=(px(4), 0))
        row += 1

        ttk.Label(panel, text="认证方式", style="CardFieldLabel.TLabel").grid(
            row=row, column=0, sticky="w", pady=(px(4), px(2)),
        )
        row += 1
        ttk.Label(panel, text="不修改 ~/.codex/auth.json", style="CardCaption.TLabel").grid(
            row=row, column=0, sticky="w", pady=(0, px(4)),
        )
        row += 1
        self.auth_style_var = tk.StringVar(dialog.window, seed["codex_auth_style"])
        self.auth_seg = SegmentedBar(
            panel,
            self.app.colors,
            self.app.font_family,
            (("bearer", "直写 Token (0o600)"), ("env_key", "环境变量 env_key")),
            selected_key=seed["codex_auth_style"],
            on_select=lambda key: self._sync_auth_fields(key),
            variant="compact",
            bg_key="card",
            variable=self.auth_style_var,
            proportional=True,
        )
        self.auth_seg.grid(row=row, column=0, sticky="w", pady=(0, px(6)))
        row += 1

        has_key = bool(self.app.stored_codex_inference_key(self.provider))
        key_hint = "已保存，留空保持不变" if has_key else f"必填{self.spec.inference_key_hint}"
        dialog._entry(
            panel, "codex_api_key", "推理 API Key", "", row,
            secret=True, style="Mono.TEntry", hint=key_hint,
        )
        row += 4
        dialog._entry(
            panel, "codex_env_key", "环境变量名", seed["codex_env_key"], row,
            style="Mono.TEntry", hint="env_key，例如 OPENAI_API_KEY",
        )
        row += 4

        proxy_bar = ttk.Frame(panel, style="Card.TFrame")
        proxy_bar.grid(row=row, column=0, sticky="ew", pady=(px(6), 0))
        self.proxy_btn = ttk.Button(
            proxy_bar,
            text="通过本地计量代理路由",
            style="CardSecondary.TButton",
            command=lambda: self.app.fill_codex_metered_proxy(self.provider),
        )
        self.proxy_btn.pack(side="left")
        row += 1

        HairlineSeam(panel, self.app.colors).grid(row=row, column=0, sticky="ew", pady=(px(12), px(8)))
        row += 1
        ttk.Label(panel, text="写入与恢复操作", style="CardSubhead.TLabel").grid(
            row=row, column=0, sticky="w", pady=(0, px(6)),
        )
        row += 1

        btn_bar = ttk.Frame(panel, style="Card.TFrame")
        btn_bar.grid(row=row, column=0, sticky="ew", pady=(0, px(4)))
        self.apply_btn = ttk.Button(
            btn_bar,
            text="写入 Codex 配置",
            style="CardPrimary.TButton",
            command=lambda: self.app.apply_codex_config(self.provider),
        )
        self.apply_btn.pack(side="left")
        self.restore_btn = ttk.Button(
            btn_bar,
            text="恢复 OpenAI 默认",
            style="CardDanger.TButton",
            command=self.app.restore_codex_default,
        )
        self.restore_btn.pack(side="right")
        row += 1

        self.feedback_row = row
        self.feedback_box = _CodexFeedbackBanner(
            panel, self.app.colors, self.app.font_family, px(420), px(10), px(6),
        )
        self.feedback_label = self.feedback_box.label
        self._sync_auth_fields(seed["codex_auth_style"])

    def _on_plan_preset_change(self, _event: tk.Event | None = None) -> None:
        presets = _PLAN_PRESETS.get(self.provider)
        if not presets or self.plan_combo is None:
            return
        idx = self.plan_combo.current()
        if not 0 <= idx < len(presets):
            return
        pkey = presets[idx][1]
        if not pkey:
            return
        region = self.dialog.entries["codex_region"].get() if "codex_region" in self.dialog.entries else self.spec.default_region
        url = self.spec.default_codex_base_url(region, pkey)
        if url and "codex_base_url" in self.dialog.entries:
            entry = self.dialog.entries["codex_base_url"]
            entry.delete(0, "end")
            entry.insert(0, url)
        self.wire_var.set(self.spec.default_codex_wire_api(pkey))
        if url:
            opts = self.app.effective_codex_options(self.provider, base_url=url)
            self.apply_catalog_options(opts)
            text, tone = self.app.codex_catalog_status_for(self.provider, base_url=url)
            self.app.set_codex_catalog_status(self.provider, text, tone, base_url=url)
            if hasattr(self.app, "codex_ctrl") and hasattr(self.app.codex_ctrl, "maybe_auto_fetch_codex"):
                self.app.codex_ctrl.maybe_auto_fetch_codex(self.provider)

    def apply_catalog_options(self, opts) -> None:
        self.options = opts
        if not self.model_combo.winfo_exists():
            return
        names = [o.id for o in opts]
        cur_id = self.model_var.get().strip()
        self.model_combo.configure(values=names)
        custom_entry = self.dialog.entries.get("codex_custom_model")
        custom_val = (
            custom_entry.get().strip()
            if custom_entry is not None and custom_entry.winfo_exists()
            else ""
        )
        if cur_id and cur_id in names:
            self.model_var.set(cur_id)
        else:
            if cur_id and not custom_val and custom_entry is not None and custom_entry.winfo_exists():
                custom_entry.delete(0, "end")
                custom_entry.insert(0, cur_id)
            self.model_var.set(names[0] if names else "")

    def _sync_auth_fields(self, style: str | None = None) -> None:
        is_bearer = (style or self.auth_style_var.get()) == "bearer"
        api_entry = self.dialog.entries.get("codex_api_key")
        env_entry = self.dialog.entries.get("codex_env_key")
        if api_entry is not None and api_entry.winfo_exists():
            api_entry.configure(state="normal" if is_bearer else "disabled")
        if env_entry is not None and env_entry.winfo_exists():
            env_entry.configure(state="disabled" if is_bearer else "normal")

    def set_refreshing(self, busy: bool) -> None:
        btn = getattr(self, "refresh_btn", None)
        if btn is not None and btn.winfo_exists():
            btn.configure(
                state="disabled" if busy else "normal",
                text="刷新中…" if busy else "刷新模型",
            )

    def set_status(self, text: str, tone: str) -> None:
        lbl = getattr(self, "catalog_status_label", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(
                text=text,
                style=_CODEX_STATUS_STYLE.get(tone, "CardCaption.TLabel"),
            )

    def form_values(self) -> tuple[str, str, str, str, str, str, str, CodexProviderPrefs]:
        popup_model = self.model_var.get().strip()
        custom_model = self.dialog.entries["codex_custom_model"].get().strip() if "codex_custom_model" in self.dialog.entries else ""
        base_url = self.dialog.entries["codex_base_url"].get().strip() if "codex_base_url" in self.dialog.entries else ""
        wire_api = self.wire_var.get().strip()
        auth_style = self.auth_style_var.get().strip()
        api_key = self.dialog.entries["codex_api_key"].get() if "codex_api_key" in self.dialog.entries else ""
        env_key = self.dialog.entries["codex_env_key"].get().strip() if "codex_env_key" in self.dialog.entries else ""
        raw_effort = self.effort_var.get().strip()
        effort = "" if raw_effort in ("", "默认") else raw_effort
        prefs = CodexProviderPrefs(
            model="" if custom_model else popup_model,
            custom_model=custom_model,
            base_url=base_url,
            wire_api=wire_api,
            auth_style=auth_style,
            env_key=env_key,
            reasoning_effort=effort,
        )
        return popup_model, custom_model, base_url, wire_api, auth_style, api_key, env_key, prefs
