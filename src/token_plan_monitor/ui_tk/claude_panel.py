"""Claude Code hookup panel inside the Windows Tk settings dialog."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk

from ..core import claude_code
from ..core.brand_icons import metered_account_brand_icon, model_brand_icon
from ..core.model_display import format_model_option_label
from ..core.models import ClaudeProviderPrefs
from ..core.settings_rules import SettingsDialogHost
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam
from .typography import font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale

#: Combobox sentinel rows; the free-form Entry next to each combobox wins when
#: its row is selected.
CUSTOM_MARKER = "自定义模型 ID…"
AUTO_UNSET = "不设置（保持现状）"
SUBAGENT_DEFAULT = "默认（保持现有值；为空时填入主模型）"

#: Status-label tones map to card-scoped caption styles so they sit on the panel.
_STATUS_STYLE = {
    "neutral": "CardCaption.TLabel",
    "warning": "CardCaptionWarning.TLabel",
    "error": "CardCaptionError.TLabel",
    "ok": "CardCaptionOk.TLabel",
}


class _WarningBannerFrame(tk.Frame):
    """1px-bordered warning banner wrapping a WarningBanner.TLabel."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str], text: str, wraplength: int) -> None:
        bg = colors.get("warning_surface", colors["card"])
        border = colors.get("warning", colors["border"])
        super().__init__(
            master,
            background=bg,
            highlightbackground=border,
            highlightcolor=border,
            highlightthickness=1,
            borderwidth=0,
        )
        ttk.Label(
            self,
            text=text,
            style="WarningBanner.TLabel",
            wraplength=wraplength,
            justify="left",
        ).pack(fill="x")

    def set_theme(self, colors: Mapping[str, str]) -> None:
        bg = colors.get("warning_surface", colors["card"])
        border = colors.get("warning", colors["border"])
        self.configure(background=bg, highlightbackground=border, highlightcolor=border)


class _FeedbackBanner(tk.Frame):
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


class ClaudePanel:
    """The Claude Code hookup card inside the settings dialog.

    Holds only view state (comboboxes, entries, status label); per-provider
    drafts, the catalogue queue and the background thread all stay on the
    owning :class:`MonitorUI`. The three model pairs share one rule: a typed
    custom ID always outranks the combobox selection, and the leading
    "unset/default" rows mean "do not touch that env key".
    """

    def __init__(self, dialog: SettingsDialogHost, frame: ttk.Frame, seed: dict[str, str]):
        self.dialog = dialog
        self.app = dialog.app
        self.frame = frame
        # Mirrored into dialog.entries so the shared field-tagged validation
        # can focus a Claude entry exactly like a credential entry.
        self.entries: dict[str, ttk.Entry] = {}
        self.ark_plan_combo: FluentSelect | None = None
        self.options = self.app.effective_claude_options(
            dialog.claude_provider, base_url=seed.get("claude_base_url", "")
        )
        spec = get_provider(dialog.claude_provider)

        self._build_catalog_row(frame, seed.get("claude_base_url", ""))
        self._build_model_selectors(frame, seed)
        self._build_endpoint_and_actions(frame, seed, spec)

    def _build_catalog_row(self, frame: ttk.Frame, base_url: str = "") -> None:
        px = self.app.px
        ttk.Label(frame, text="模型与目录", style="CardSubhead.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, px(6)),
        )

        catalog_row = ttk.Frame(frame, style="Card.TFrame")
        catalog_row.grid(row=2, column=0, columnspan=2, sticky="ew")
        catalog_row.columnconfigure(0, weight=0)
        catalog_row.columnconfigure(1, weight=1)
        self.refresh_btn = ttk.Button(
            catalog_row,
            text="刷新模型列表",
            style="CardSecondary.TButton",
            command=lambda: self.app.refresh_models(self.dialog.claude_provider),
        )
        self.refresh_btn.grid(row=0, column=0, sticky="w")
        self.set_refreshing(self.dialog.claude_provider in getattr(self.app, "_catalog_inflight", ()))
        status_text, status_tone = self.app.catalog_status_for(
            self.dialog.claude_provider, base_url=base_url
        )
        self.status_label = ttk.Label(
            catalog_row,
            text=status_text,
            style=_STATUS_STYLE.get(status_tone, "CardCaption.TLabel"),
            wraplength=px(300),
        )
        self.status_label.grid(row=0, column=1, sticky="ew", padx=(px(10), 0))

    def _build_model_selectors(self, frame: ttk.Frame, seed: dict[str, str]) -> None:
        px = self.app.px
        known = [option.id for option in self.options]
        labels = [format_model_option_label(option.id, option.label) for option in self.options]
        model_icons = [model_brand_icon(oid) for oid in known]

        # --- Main model -----------------------------------------------------
        ttk.Label(frame, text="模型", style="CardFieldLabel.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(px(8), px(4))
        )
        model_values = labels + [CUSTOM_MARKER]
        self.model_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly", values=model_values,
            icons=model_icons + [None], bg_key="card",
        )
        model_index = (
            known.index(seed["claude_model"])
            if seed["claude_model"] in known else len(known)
        )
        self.model_combo.current(model_index)
        self.model_combo.grid(row=4, column=0, columnspan=2, sticky="ew")
        self._entry(
            5,
            "claude_model",
            "自定义模型 ID",
            seed["claude_custom"],
            hint="在此填写时优先于上方选择",
        )

        # --- Auto mode classifier (optional) --------------------------------
        ttk.Label(
            frame, text="Auto mode 分类模型", style="CardFieldLabel.TLabel",
        ).grid(row=9, column=0, columnspan=2, sticky="w", pady=(px(8), px(2)))
        ttk.Label(
            frame,
            text="可选；用该模型判断每条命令是否安全，建议选轻量模型以免判断超时。",
            style="CardCaption.TLabel",
            wraplength=px(440),
        ).grid(row=10, column=0, columnspan=2, sticky="w", pady=(0, px(4)))
        auto_values = [AUTO_UNSET] + labels + [CUSTOM_MARKER]
        self.auto_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly", values=auto_values,
            icons=[None] + model_icons + [None], bg_key="card",
        )
        if seed["claude_auto_custom"]:
            auto_index = len(auto_values) - 1
        elif seed["claude_auto_model"] in known:
            auto_index = 1 + known.index(seed["claude_auto_model"])
        else:
            auto_index = 0
        self.auto_combo.current(auto_index)
        self.auto_combo.grid(row=11, column=0, columnspan=2, sticky="ew")
        self._entry(
            12,
            "claude_auto_model",
            "Auto mode 自定义模型 ID",
            seed["claude_auto_custom"],
            hint="优先于上方选择；留空且选「不设置」时不写入",
        )

        # --- Explicit subagent model (optional) -----------------------------
        ttk.Label(
            frame, text="Subagent 模型", style="CardFieldLabel.TLabel",
        ).grid(row=16, column=0, columnspan=2, sticky="w", pady=(px(8), px(2)))
        ttk.Label(
            frame,
            text="可选；默认保持现有值，为空时填入主模型。",
            style="CardCaption.TLabel",
            wraplength=px(440),
        ).grid(row=17, column=0, columnspan=2, sticky="w", pady=(0, px(4)))
        subagent_values = [SUBAGENT_DEFAULT] + labels + [CUSTOM_MARKER]
        self.subagent_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly", values=subagent_values,
            icons=[None] + model_icons + [None], bg_key="card",
        )
        if seed["claude_subagent_custom"]:
            subagent_index = len(subagent_values) - 1
        elif seed["claude_subagent_model"] in known:
            subagent_index = 1 + known.index(seed["claude_subagent_model"])
        else:
            subagent_index = 0
        self.subagent_combo.current(subagent_index)
        self.subagent_combo.grid(row=18, column=0, columnspan=2, sticky="ew")
        self._entry(
            19,
            "claude_subagent_model",
            "Subagent 自定义模型 ID",
            seed["claude_subagent_custom"],
            hint="优先于上方选择；留空且选「默认」时沿用现有规则",
        )

    def _build_endpoint_and_actions(
        self, frame: ttk.Frame, seed: dict[str, str], spec
    ) -> None:
        px = self.app.px
        HairlineSeam(frame, self.app.colors).grid(
            row=23, column=0, columnspan=2, sticky="ew", pady=(px(12), px(8)),
        )
        ttk.Label(frame, text="端点、认证与代理", style="CardSubhead.TLabel").grid(
            row=24, column=0, columnspan=2, sticky="w", pady=(0, px(4)),
        )
        base_row = 25
        if self.dialog.claude_provider == "volcengine":
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            ttk.Label(frame, text="方舟套餐地址", style="CardFieldLabel.TLabel").grid(
                row=base_row, column=0, columnspan=2, sticky="w", pady=(px(4), px(4))
            )
            plan = FluentSelect(
                frame, self.app.colors, self.app.font_family, state="readonly",
                values=("自定义或选择套餐…", "Agent Plan", "Coding Plan"),
                icons=(None, "volcengine", "volcengine"), bg_key="card",
            )
            url = seed["claude_base_url"]
            plan.current(urls.index(url) if url in urls else 0)
            plan.grid(row=base_row + 1, column=0, columnspan=2, sticky="ew")

            def select_plan(event):
                idx = plan.current()
                new_url = urls[idx] if 0 <= idx < len(urls) else ""
                field = self.entries["base_url"]
                field.delete(0, "end")
                field.insert(0, new_url)
                provider = self.dialog.claude_provider
                options = self.app.effective_claude_options(provider, base_url=new_url)
                self.apply_catalog_options(options)
                text, tone = self.app.catalog_status_for(provider, base_url=new_url)
                self.app.set_catalog_status(provider, text, tone, base_url=new_url)
                if new_url:
                    self.app.maybe_auto_fetch(provider)

            plan.bind("<<ComboboxSelected>>", select_plan)
            self.ark_plan_combo = plan
            base_row += 2

        self._entry(
            base_row,
            "base_url",
            "Anthropic Base URL",
            seed["claude_base_url"],
            hint="留空使用服务商默认地址",
        )
        has_key = bool(self.app.stored_inference_key(self.dialog.claude_provider))
        key_hint = "已保存，留空保持不变" if has_key else f"必填{spec.inference_key_hint}"
        self._entry(base_row + 4, "api_key", "推理 API Key", "", secret=True, hint=key_hint)

        next_row = base_row + 8
        metered_state = getattr(self.app, "_metered_state", None)
        routed_accounts = (
            [
                a for a in metered_state.accounts
                if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
            ]
            if metered_state is not None
            else []
        )
        self.proxy_account_select: FluentSelect | None = None
        self._proxy_account_ids: list[str] = [a.config.account_id for a in routed_accounts]
        if metered_state is not None and metered_state.proxy_running and routed_accounts:
            if len(routed_accounts) > 1:
                proxy_row = ttk.Frame(frame, style="Card.TFrame")
                proxy_row.grid(row=next_row, column=0, columnspan=2, sticky="ew", pady=(px(6), 0))
                ttk.Button(
                    proxy_row,
                    text="通过本地计量代理路由",
                    style="CardSecondary.TButton",
                    command=self._fill_metered_proxy,
                ).pack(side="left")
                self.proxy_account_select = FluentSelect(
                    proxy_row,
                    self.app.colors,
                    self.app.font_family,
                    state="readonly",
                    values=tuple(f"{a.config.label} ({a.config.provider})" for a in routed_accounts),
                    icons=[metered_account_brand_icon(a.config.provider, a.config.account_id) for a in routed_accounts],
                    bg_key="card",
                )
                default_idx = next((i for i, a in enumerate(routed_accounts) if a.config.enabled), 0)
                self.proxy_account_select.current(default_idx)
                self.proxy_account_select.pack(side="left", fill="x", expand=True, padx=(px(8), 0))
            else:
                ttk.Button(
                    frame,
                    text="通过本地计量代理路由",
                    style="CardSecondary.TButton",
                    command=self._fill_metered_proxy,
                ).grid(row=next_row, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
            next_row += 1

        if not spec.claude_base_url_verified:
            _WarningBannerFrame(
                frame,
                self.app.colors,
                "⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。",
                px(420),
            ).grid(row=next_row, column=0, columnspan=2, sticky="ew", pady=(px(8), 0))
            next_row += 1

        HairlineSeam(frame, self.app.colors).grid(
            row=next_row, column=0, columnspan=2, sticky="ew", pady=(px(12), px(8)),
        )
        ttk.Label(frame, text="写入与恢复操作", style="CardSubhead.TLabel").grid(
            row=next_row + 1, column=0, columnspan=2, sticky="w", pady=(0, px(6)),
        )
        apply_row = next_row + 2
        # No key equivalent: an accidental Enter must never trigger an
        # external config change, so the write button is click-only.
        ttk.Button(
            frame,
            text="写入 Claude 配置",
            style="CardPrimary.TButton",
            command=self.dialog.apply_claude,
        ).grid(row=apply_row, column=0, columnspan=2, sticky="w")
        self.feedback_box = _FeedbackBanner(
            frame, self.app.colors, self.app.font_family, px(420), px(10), px(6),
        )
        self.feedback_box.grid(row=apply_row + 1, column=0, columnspan=2, sticky="ew", pady=(px(8), 0))
        self.feedback_box.grid_remove()
        self.feedback = self.feedback_box.label

    def _fill_metered_proxy(self) -> None:
        state = getattr(self.app, "_metered_state", None)
        if state is None or not state.accounts:
            self.dialog._claude_feedback("请先在「按量」设置页添加按量账号", "error")
            return
        candidates = [
            a for a in state.accounts
            if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
        ]
        if not candidates:
            self.dialog._claude_feedback("当前没有可用于代理路由的按量账号", "error")
            return
        if not state.proxy_running:
            self.dialog._claude_feedback("请先在「按量」设置页开启本地计量代理", "error")
            return
        acct = None
        picker = getattr(self, "proxy_account_select", None)
        picker_ids = getattr(self, "_proxy_account_ids", ())
        if len(candidates) > 1 and picker is not None:
            idx = picker.current()
            if 0 <= idx < len(picker_ids):
                target_id = picker_ids[idx]
                acct = next((a for a in candidates if a.config.account_id == target_id), None)
        if acct is None:
            acct = next((a for a in candidates if a.config.enabled), candidates[0])
        url = claude_code.metered_proxy_anthropic_url(state.proxy_port, acct.config.account_id)
        url_entry = self.entries.get("base_url")
        if url_entry is not None:
            url_entry.delete(0, "end")
            url_entry.insert(0, url)
        msg = f"已填入按量代理路由：{acct.config.label}"
        tone = "ok"
        key_entry = self.entries.get("api_key")
        has_entered_key = bool(key_entry is not None and key_entry.get().strip())
        has_stored_key = bool(self.app.stored_inference_key(self.dialog.claude_provider))
        if acct.config.proxy_inject_key:
            token = getattr(getattr(self.app, "_metered_state", None), "proxy_token", None) or (
                self.app.metered_monitor.get_proxy_token()
                if hasattr(self.app, "metered_monitor") and self.app.metered_monitor is not None
                else None
            )
            if token and key_entry is not None:
                key_entry.delete(0, "end")
                key_entry.insert(0, token)
                msg += "（已填入本地代理令牌）"
            elif not token:
                msg = f"{msg}；本地代理令牌尚未就绪，直接请求可能返回 401"
                tone = "warning"
        elif acct.config.allow_unauthenticated_passthrough:
            if not has_entered_key and not has_stored_key:
                msg = f"{msg}；该账号已关闭密钥注入，请填写上游 API Key（否则将返回 401）"
                tone = "warning"
            else:
                msg += "（透传模式）"
        else:
            msg = f"{msg}；该账号未开启密钥注入且未允许无鉴权透传，未携带有效密钥将返回 401"
            tone = "warning"
        self.dialog._claude_feedback(msg, tone)

    def _entry(
        self, row: int, key: str, label: str, value: str, *, secret: bool = False, hint: str | None = None
    ) -> ttk.Entry:
        px = self.app.px
        ttk.Label(self.frame, text=label, style="CardFieldLabel.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(px(6), px(2 if hint else 5))
        )
        entry_row = row + 1
        if hint:
            ttk.Label(
                self.frame,
                text=hint,
                style="CardCaption.TLabel",
                wraplength=px(440),
                justify="left",
            ).grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(0, px(4)))
            entry_row = row + 2
        scale = getattr(self.app, "_popup_scale", None)
        s_val = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(self.frame)
        mono_font = role_font(self.frame, make_font_bundle(self.app, self.frame), "mono", s_val)
        field = ttk.Entry(
            self.frame, width=28, show="•" if secret else "", style="Mono.TEntry", font=mono_font
        )
        field.insert(0, value)
        field.grid(row=entry_row, column=0, columnspan=2, sticky="ew")
        # The error label stays ungridded until the shared validator tags
        # this field; the row below each entry is reserved for it.
        error = ttk.Label(
            self.frame,
            text="",
            style="FieldError.TLabel",
            wraplength=px(440),
        )
        self.entries[key] = field
        self.dialog.entries[key] = field
        self.dialog.errors[key] = error
        return field

    def form_values(self):
        """Snapshot the section: (popup id, custom, base url, key, prefs)."""
        known = [option.id for option in self.options]
        index = self.model_combo.current()
        popup = known[index] if 0 <= index < len(known) else ""
        custom = self.entries["claude_model"].get().strip()
        # Leading "unset/default" row shifts the catalogue by one; the last
        # row is the custom marker, whose value lives in the text field.
        auto_index = self.auto_combo.current()
        auto_popup = known[auto_index - 1] if 1 <= auto_index <= len(known) else ""
        auto_custom = self.entries["claude_auto_model"].get().strip()
        subagent_index = self.subagent_combo.current()
        subagent_popup = (
            known[subagent_index - 1] if 1 <= subagent_index <= len(known) else ""
        )
        subagent_custom = self.entries["claude_subagent_model"].get().strip()
        base_url = self.entries["base_url"].get().strip()
        key = self.entries["api_key"].get()
        prefs = ClaudeProviderPrefs(
            model="" if custom else popup,
            custom_model=custom,
            base_url=base_url,
            auto_mode_model="" if auto_custom else auto_popup,
            auto_mode_custom_model=auto_custom,
            subagent_model="" if subagent_custom else subagent_popup,
            subagent_custom_model=subagent_custom,
        )
        return popup, custom, base_url, key, prefs

    def apply_catalog_options(self, options) -> None:
        """Rebuild just the comboboxes in place, preserving the selection."""
        popup, custom, _base, _key, prefs = self.form_values()
        current_auto = prefs.auto_mode_custom_model or prefs.auto_mode_model
        current_subagent = prefs.subagent_custom_model or prefs.subagent_model
        self.options = options
        known = [option.id for option in options]
        labels = [format_model_option_label(option.id, option.label) for option in options]
        model_icons = [model_brand_icon(oid) for oid in known]

        self.model_combo.configure(values=labels + [CUSTOM_MARKER], icons=model_icons + [None])
        if custom:
            self.model_combo.current(len(known))
        elif popup in known:
            self.model_combo.current(known.index(popup))
        elif popup:
            self.entries["claude_model"].delete(0, "end")
            self.entries["claude_model"].insert(0, popup)
            self.model_combo.current(len(known))
        else:
            self.model_combo.current(0)

        self._restore_optional_combo(
            self.auto_combo,
            AUTO_UNSET,
            labels,
            known,
            prefs.auto_mode_custom_model,
            current_auto,
            "claude_auto_model",
        )
        self._restore_optional_combo(
            self.subagent_combo,
            SUBAGENT_DEFAULT,
            labels,
            known,
            prefs.subagent_custom_model,
            current_subagent,
            "claude_subagent_model",
        )

    def _restore_optional_combo(
        self,
        combo: FluentSelect,
        placeholder: str,
        labels: list[str],
        known: list[str],
        custom_value: str,
        current_value: str,
        entry_key: str,
    ) -> None:
        combo.configure(
            values=[placeholder] + labels + [CUSTOM_MARKER],
            icons=[None] + [model_brand_icon(oid) for oid in known] + [None],
        )
        if custom_value:
            combo.current(len(known) + 1)
        elif current_value in known:
            combo.current(1 + known.index(current_value))
        elif current_value:
            self.entries[entry_key].delete(0, "end")
            self.entries[entry_key].insert(0, current_value)
            combo.current(len(known) + 1)
        else:
            combo.current(0)

    def set_refreshing(self, busy: bool) -> None:
        btn = getattr(self, "refresh_btn", None)
        if btn is not None and btn.winfo_exists():
            btn.configure(
                state="disabled" if busy else "normal",
                text="刷新中…" if busy else "刷新模型列表",
            )

    def set_status(self, text: str, tone: str) -> None:
        if self.status_label.winfo_exists():
            self.status_label.configure(
                text=text, style=_STATUS_STYLE.get(tone, "CardCaption.TLabel")
            )
