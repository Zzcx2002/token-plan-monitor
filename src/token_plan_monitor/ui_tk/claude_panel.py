"""Claude Code hookup panel inside the Windows Tk settings dialog."""
from __future__ import annotations

from tkinter import ttk

from ..core import claude_code
from ..core.models import ClaudeProviderPrefs
from ..core.settings_rules import SettingsDialogHost
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from .tk_select import FluentSelect

#: Combobox sentinel rows; the free-form Entry next to each combobox wins when
#: its row is selected.
CUSTOM_MARKER = "自定义模型 ID…"
AUTO_UNSET = "不设置（保持现状）"
SUBAGENT_DEFAULT = "默认（保持现有值；为空时填入主模型）"

#: Status-label tones map to card-scoped ttk styles so they sit on the panel.
_STATUS_STYLE = {
    "neutral": "CardMuted.TLabel",
    "warning": "CardWarning.TLabel",
    "ok": "CardSuccess.TLabel",
}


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
        self.options = self.app.effective_claude_options(dialog.claude_provider)
        spec = get_provider(dialog.claude_provider)

        self._build_catalog_row(frame)
        self._build_model_selectors(frame, seed)
        self._build_endpoint_and_actions(frame, seed, spec)

    def _build_catalog_row(self, frame: ttk.Frame) -> None:
        px = self.app.px
        ttk.Label(
            frame,
            text="选择模型后点击下方按钮，把服务商接入信息写入 Claude Code 本地配置。",
            style="CardMuted.TLabel",
            wraplength=px(440),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, px(8)))

        catalog_row = ttk.Frame(frame, style="Card.TFrame")
        catalog_row.grid(row=2, column=0, columnspan=2, sticky="ew")
        catalog_row.columnconfigure(0, weight=0)
        catalog_row.columnconfigure(1, weight=1)
        refresh = ttk.Button(
            catalog_row,
            text="刷新模型列表",
            style="CardSecondary.TButton",
            command=lambda: self.app.refresh_models(self.dialog.claude_provider),
        )
        refresh.grid(row=0, column=0, sticky="w")
        status_text, status_tone = self.app.catalog_status_for(self.dialog.claude_provider)
        self.status_label = ttk.Label(
            catalog_row,
            text=status_text,
            style=_STATUS_STYLE.get(status_tone, "CardMuted.TLabel"),
            wraplength=px(300),
        )
        self.status_label.grid(row=0, column=1, sticky="ew", padx=(px(10), 0))

    def _build_model_selectors(self, frame: ttk.Frame, seed: dict[str, str]) -> None:
        px = self.app.px
        known = [option.id for option in self.options]
        labels = [option.label for option in self.options]

        # --- Main model -----------------------------------------------------
        ttk.Label(frame, text="模型", style="Card.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(px(6), px(5))
        )
        model_values = labels + [CUSTOM_MARKER]
        self.model_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly", values=model_values, bg_key="card",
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
            "自定义模型 ID（在此填写时优先于上方选择）",
            seed["claude_custom"],
        )

        # --- Auto mode classifier (optional) --------------------------------
        ttk.Label(
            frame, text="Auto mode 分类模型（可选）", style="Card.TLabel",
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(px(6), px(5)))
        auto_values = [AUTO_UNSET] + labels + [CUSTOM_MARKER]
        self.auto_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly", values=auto_values, bg_key="card",
        )
        if seed["claude_auto_custom"]:
            auto_index = len(auto_values) - 1
        elif seed["claude_auto_model"] in known:
            auto_index = 1 + known.index(seed["claude_auto_model"])
        else:
            auto_index = 0
        self.auto_combo.current(auto_index)
        self.auto_combo.grid(row=9, column=0, columnspan=2, sticky="ew")
        ttk.Label(
            frame,
            text=(
                "Auto mode 用该模型判断每条命令是否安全。建议选轻量模型："
                "分类模型偏重时判断可能超时，工具调用会被拦下重试。"
            ),
            style="CardMuted.TLabel",
            wraplength=px(440),
        ).grid(row=10, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        self._entry(
            11,
            "claude_auto_model",
            "Auto mode 自定义模型 ID（优先于上方选择；留空且选「不设置」时不写入）",
            seed["claude_auto_custom"],
        )

        # --- Explicit subagent model (optional) -----------------------------
        ttk.Label(
            frame, text="Subagent 模型（可选）", style="Card.TLabel",
        ).grid(row=14, column=0, columnspan=2, sticky="w", pady=(px(6), px(5)))
        subagent_values = [SUBAGENT_DEFAULT] + labels + [CUSTOM_MARKER]
        self.subagent_combo = FluentSelect(
            frame, self.app.colors, self.app.font_family, state="readonly", values=subagent_values, bg_key="card",
        )
        if seed["claude_subagent_custom"]:
            subagent_index = len(subagent_values) - 1
        elif seed["claude_subagent_model"] in known:
            subagent_index = 1 + known.index(seed["claude_subagent_model"])
        else:
            subagent_index = 0
        self.subagent_combo.current(subagent_index)
        self.subagent_combo.grid(row=15, column=0, columnspan=2, sticky="ew")
        self._entry(
            16,
            "claude_subagent_model",
            "Subagent 自定义模型 ID（优先于上方选择；留空且选「默认」时沿用现有规则）",
            seed["claude_subagent_custom"],
        )

    def _build_endpoint_and_actions(
        self, frame: ttk.Frame, seed: dict[str, str], spec
    ) -> None:
        px = self.app.px
        base_row = 19
        if self.dialog.claude_provider == "volcengine":
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            ttk.Label(frame, text="方舟套餐地址", style="Card.TLabel").grid(
                row=base_row, column=0, columnspan=2, sticky="w", pady=(px(6), px(5))
            )
            plan = FluentSelect(
                frame, self.app.colors, self.app.font_family, state="readonly",
                values=("自定义或选择套餐…", "Agent Plan", "Coding Plan"), bg_key="card",
            )
            url = seed["claude_base_url"]
            plan.current(urls.index(url) if url in urls else 0)
            plan.grid(row=base_row + 1, column=0, columnspan=2, sticky="ew")

            def select_plan(event):
                field = self.entries["base_url"]
                field.delete(0, "end")
                field.insert(0, urls[plan.current()])

            plan.bind("<<ComboboxSelected>>", select_plan)
            base_row += 2

        self._entry(
            base_row,
            "base_url",
            "Anthropic Base URL（留空使用服务商默认地址）",
            seed["claude_base_url"],
        )
        key_title = (
            "推理 API Key（已保存，留空保持不变）"
            if self.app.stored_inference_key(self.dialog.claude_provider)
            else f"推理 API Key（必填{spec.inference_key_hint}）"
        )
        self._entry(base_row + 3, "api_key", key_title, "", secret=True)

        next_row = base_row + 6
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
            ttk.Label(
                frame,
                text="⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。",
                style="CardWarning.TLabel",
                wraplength=px(440),
            ).grid(row=next_row, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
            apply_row = next_row + 1
        else:
            apply_row = next_row
        # No key equivalent: an accidental Enter must never trigger an
        # external config change, so the write button is click-only.
        ttk.Button(
            frame,
            text="写入 Claude 配置",
            style="CardPrimary.TButton",
            command=self.dialog.apply_claude,
        ).grid(row=apply_row, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        self.feedback = ttk.Label(
            frame,
            style="CardMuted.TLabel",
            wraplength=px(440),
            justify="left",
        )
        self.feedback.grid(row=apply_row + 1, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        self.feedback.grid_remove()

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
        self, row: int, key: str, label: str, value: str, *, secret: bool = False
    ) -> ttk.Entry:
        px = self.app.px
        ttk.Label(self.frame, text=label, style="Card.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(px(6), px(5))
        )
        field = ttk.Entry(
            self.frame, width=28, show="•" if secret else "", style="Mono.TEntry"
        )
        field.insert(0, value)
        field.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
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
        labels = [option.label for option in options]

        self.model_combo.configure(values=labels + [CUSTOM_MARKER])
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
        combo.configure(values=[placeholder] + labels + [CUSTOM_MARKER])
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

    def set_status(self, text: str, tone: str) -> None:
        self.status_label.configure(
            text=text, style=_STATUS_STYLE.get(tone, "CardMuted.TLabel")
        )
