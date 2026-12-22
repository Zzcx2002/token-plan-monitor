"""Declarative multi-CLI hookup page (Hermes / OpenClaw) and target switcher for Windows Tk."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from tkinter import ttk
from typing import Any

from ..core import hermes_cli, openclaw_cli
from ..core.brand_icons import model_brand_icon, provider_brand_icon
from ..core.hermes_cli import HermesApplyRequest, HermesConfigError
from ..core.hookup_presets import PLAN_ENDPOINT_PRESETS as _PLAN_PRESETS
from ..core.hookup_presets import (
    resolve_account_region,
    resolve_active_plan_type,
)
from ..core.hookup_targets import (
    GENERIC_HOOKUP_TARGET_IDS,
    HOOKUP_TARGET_ORDER,
    HOOKUP_TARGETS,
    GenericHookupPrefs,
    get_hookup_target,
)
from ..core.model_catalog import is_own_local_proxy_url
from ..core.models import QueryError
from ..core.openclaw_cli import OpenClawApplyRequest, OpenClawConfigError, OpenClawPaths
from ..core.settings_rules import FieldValidationError, validate_generic_hookup_form
from ..providers import HOOKUP_PROVIDERS, get_provider
from .hookup_source_bar import active_hookup_account_id, plan_states_from_app, reset_hookup_source_state
from .settings_account_state import (
    load_inference_key_cached,
    save_inference_key_scoped,
    set_inference_key_cached,
)
from .tk_collapsible import CollapsibleSection
from .tk_containers import SegmentedBar
from .tk_select import FluentSelect
from .tk_widgets import FeedbackBanner, HairlineSeam, StatusPill

_STATUS_STYLE = {"ok": "CardCaptionOk.TLabel", "warning": "CardCaptionWarning.TLabel", "error": "CardCaptionError.TLabel", "neutral": "CardCaption.TLabel"}
_FIELD_TO_ENTRY = {"region": "hookup_region", "base_url": "hookup_base_url", "api_key": "hookup_api_key", "env_key": "hookup_env_key", "model": "hookup_custom_model"}


def build_hookup_target_switcher(dialog: Any, parent: tk.Misc, target: str, on_switch: Callable[[str], None]) -> tuple[FluentSelect, StatusPill]:
    """Build compact Row 1: equal-width '目标 CLI' label + 16px brand-icon FluentSelect + StatusPill."""
    app, px = dialog.app, dialog.app.px
    row = ttk.Frame(parent, style="Card.TFrame")
    row.columnconfigure(0, minsize=px(108))
    row.columnconfigure(1, weight=1)
    row.grid(row=0, column=0, sticky="ew", pady=(0, px(2)))
    ttk.Label(row, text="目标 CLI", style="CardFieldLabel.TLabel").grid(row=0, column=0, sticky="w", padx=(0, px(8)))
    specs = [HOOKUP_TARGETS[tid] for tid in HOOKUP_TARGET_ORDER]
    titles, icons = [s.display_name for s in specs], [s.brand_icon for s in specs]
    idx = HOOKUP_TARGET_ORDER.index(target) if target in HOOKUP_TARGET_ORDER else 0
    select = FluentSelect(row, app.colors, app.font_family, values=titles, textvariable=tk.StringVar(dialog.window, titles[idx]), state="readonly", icons=icons, icon_size=16, bg_key="card")
    select.current(idx)
    select.grid(row=0, column=1, sticky="ew")
    select.bind("<<ComboboxSelected>>", lambda _e: on_switch(HOOKUP_TARGET_ORDER[select.current()]) if 0 <= select.current() < len(HOOKUP_TARGET_ORDER) else None)
    pill = StatusPill(row, app.colors, app.font_family, bg_key="card", height=22)
    ctrl = getattr(app, "hookup_ctrl", None)
    pill.set_status(*(ctrl.target_status_badge(target) if ctrl is not None and hasattr(ctrl, "target_status_badge") else (("热加载", "info") if target == "openclaw" else ("本地配置", "neutral"))))
    pill.grid(row=0, column=2, sticky="e", padx=(px(10), 0))
    dialog.hookup_target_select, dialog.hookup_target_pill = select, pill
    return select, pill


class GenericHookupPanel:
    """Declarative capability-driven form panel for Hermes and OpenClaw on Windows Tk."""

    def __init__(self, dialog: Any, panel: ttk.Frame, target_id: str, provider: str, seed: dict[str, str], *, region: str = "") -> None:
        self.dialog, self.app, self.panel = dialog, dialog.app, panel
        self.target_id, self.target, self.provider, self.spec = target_id, get_hookup_target(target_id), provider, get_provider(provider)
        self.options = self.app.hookup_ctrl.effective_options(target_id, provider, base_url=seed.get("base_url", ""), api_mode=seed.get("api_mode", ""))
        px, row = self.app.px, 1
        ttk.Label(panel, text="模型与目录", style="CardSubhead.TLabel").grid(row=row, column=0, sticky="w", pady=(0, px(6)))
        ttk.Label(panel, text="目标模型", style="CardFieldLabel.TLabel").grid(row=row + 1, column=0, sticky="w", pady=(0, px(4)))
        row += 2
        mbar = ttk.Frame(panel, style="Card.TFrame")
        mbar.columnconfigure(0, weight=1)
        mbar.grid(row=row, column=0, sticky="ew")
        self.model_var = tk.StringVar(dialog.window, seed["model"])
        self.model_combo = FluentSelect(mbar, self.app.colors, self.app.font_family, textvariable=self.model_var, state="readonly", values=[o.id for o in self.options], icon_resolver=model_brand_icon, bg_key="card")
        self.model_combo.grid(row=0, column=0, sticky="ew")
        self.refresh_btn = ttk.Button(mbar, text="刷新模型", style="CardSecondary.TButton", command=lambda: self.app.hookup_ctrl.refresh_models(self.target_id, self.provider))
        self.refresh_btn.grid(row=0, column=1, padx=(px(8), 0))
        self.set_refreshing(self.provider in self.app.hookup_ctrl._state_for(self.target_id).catalog_inflight)
        st_text, st_tone = self.app.hookup_ctrl.catalog_status_for(self.target_id, self.provider, base_url=seed.get("base_url", ""), api_mode=seed.get("api_mode", ""))
        self.catalog_status_label = ttk.Label(panel, text=st_text, style=_STATUS_STYLE.get(st_tone, "CardCaption.TLabel"), wraplength=px(440), justify="left")
        self.catalog_status_label.grid(row=row + 1, column=0, sticky="w", pady=(px(4), px(6)))
        row += 2

        HairlineSeam(panel, self.app.colors).grid(row=row, column=0, sticky="ew", pady=(px(10), px(8)))
        ttk.Label(panel, text="端点与认证", style="CardSubhead.TLabel").grid(row=row + 1, column=0, sticky="w", pady=(0, px(4)))
        row += 2
        self.plan_var, self.plan_combo = None, None
        if presets := _PLAN_PRESETS.get(self.provider):
            ttk.Label(panel, text="套餐端点预设", style="CardFieldLabel.TLabel").grid(row=row, column=0, sticky="w", pady=(px(4), px(4)))
            self.plan_var = tk.StringVar(dialog.window)
            picon = provider_brand_icon(self.provider)
            self.plan_combo = FluentSelect(panel, self.app.colors, self.app.font_family, textvariable=self.plan_var, state="readonly", values=[t for t, _ in presets], icons=[picon if k else None for _, k in presets], bg_key="card")
            sel_p = next((i for i, (_, pk) in enumerate(presets) if pk and seed["base_url"] and seed["base_url"] == self.spec.default_hookup_base_url(region or self.spec.default_region, api_mode=seed["api_mode"], plan_type=pk)), 0)
            self.plan_combo.current(sel_p)
            self.plan_combo.bind("<<ComboboxSelected>>", self._on_plan_preset_change)
            self.plan_combo.grid(row=row + 1, column=0, sticky="ew", pady=(0, px(8)))
            row += 2
        dialog._entry(panel, "hookup_base_url", "接口 Base URL", seed["base_url"], row, style="Mono.TEntry")
        row += 3
        key_hint = "已保存，留空保持不变" if self.app.hookup_ctrl.stored_inference_key(self.target_id, self.provider) else f"必填{self.spec.inference_key_hint}"
        dialog._entry(panel, "hookup_api_key", "推理 API Key", "", row, secret=True, style="Mono.TEntry", hint=key_hint)
        row += 4

        # --- L2 高级选项（默认折叠）-----------------------------------------
        adv_tags: list[str] = []
        if seed["custom_model"]:
            adv_tags.append("自定义模型")
        if seed["api_mode"] and seed["api_mode"] != self.target.default_api_mode:
            adv_tags.append(seed["api_mode"])
        if seed["reasoning_effort"]:
            adv_tags.append(seed["reasoning_effort"])
        if seed["auth_style"] != self.target.default_auth_style:
            adv_tags.append(seed["auth_style"])
        adv_sec = CollapsibleSection(
            panel, self.app.colors, self.app.font_family, "高级选项",
            summary=" · ".join(adv_tags) if adv_tags else "默认",
            summary_tone="info" if adv_tags else "default",
            section_key=f"hookup:{target_id}:advanced",
            state_store=getattr(dialog, "_section_expanded_state", None),
            scroll_body=getattr(dialog, "body", None),
            bg_key="card", px=px,
        )
        adv_sec.grid(row=row, column=0, sticky="ew", pady=(px(6), 0))
        self.advanced_section = adv_sec
        adv = adv_sec.body
        adv_r = 0
        dialog._entry(adv, "hookup_custom_model", "自定义模型 ID", seed["custom_model"], adv_r, style="Mono.TEntry", hint="填写后优先于上方选择")
        adv_r += 4
        dialog._entry(adv, "hookup_region", "地域覆盖", region or self.spec.default_region, adv_r, style="Mono.TEntry", hint="Region，例如 cn-beijing")
        adv_r += 4
        meta = ttk.Frame(adv, style="Card.TFrame")
        meta.columnconfigure(0, weight=1)
        if self.target.supports_reasoning_effort:
            meta.columnconfigure(1, weight=1)
        meta.grid(row=adv_r, column=0, sticky="ew", pady=(px(6), px(8)))
        ttk.Label(meta, text="API 协议模式", style="CardFieldLabel.TLabel").grid(row=0, column=0, sticky="w")
        self._mode_label_to_id = {lbl: mid for mid, lbl in self.target.api_modes}
        self._mode_id_to_label = {mid: lbl for mid, lbl in self.target.api_modes}
        mode_labels = [lbl for _, lbl in self.target.api_modes]
        cur_m = seed["api_mode"] if seed["api_mode"] in self._mode_id_to_label else self.target.default_api_mode
        self.api_mode_var = tk.StringVar(dialog.window, self._mode_id_to_label.get(cur_m, mode_labels[0]))
        self.api_mode_combo = FluentSelect(meta, self.app.colors, self.app.font_family, textvariable=self.api_mode_var, state="readonly", values=mode_labels, bg_key="card")
        self.api_mode_combo.bind("<<ComboboxSelected>>", self._on_api_mode_change)
        self.api_mode_combo.grid(row=1, column=0, sticky="ew", pady=(px(4), 0))
        self.effort_var, self.effort_combo = None, None
        if self.target.supports_reasoning_effort:
            ttk.Label(meta, text="推理强度", style="CardFieldLabel.TLabel").grid(row=0, column=1, sticky="w", padx=(px(8), 0))
            self.effort_var = tk.StringVar(dialog.window, seed["reasoning_effort"] or "默认")
            self.effort_combo = FluentSelect(meta, self.app.colors, self.app.font_family, textvariable=self.effort_var, state="readonly", values=["默认", "low", "medium", "high"], bg_key="card")
            self.effort_combo.grid(row=1, column=1, sticky="ew", padx=(px(8), 0), pady=(px(4), 0))
        adv_r += 1
        ttk.Label(adv, text="认证方式", style="CardFieldLabel.TLabel").grid(row=adv_r, column=0, sticky="w", pady=(px(4), px(2)))
        self.auth_style_var = tk.StringVar(dialog.window, seed["auth_style"])
        self.auth_seg = SegmentedBar(adv, self.app.colors, self.app.font_family, self.target.auth_styles, selected_key=seed["auth_style"], on_select=self._sync_auth_fields, variant="compact", bg_key="card", variable=self.auth_style_var, proportional=True)
        self.auth_seg.grid(row=adv_r + 1, column=0, sticky="w", pady=(0, px(6)))
        dialog._entry(adv, "hookup_env_key", "环境变量名", seed["env_key"], adv_r + 2, style="Mono.TEntry", hint="例如 ARK_API_KEY / DASHSCOPE_API_KEY")
        adv_r += 6
        if self.target.supports_local_proxy:
            pbar = ttk.Frame(adv, style="Card.TFrame")
            pbar.grid(row=adv_r, column=0, sticky="ew", pady=(px(6), 0))
            self.proxy_btn = ttk.Button(pbar, text="通过本地计量代理路由", style="CardSecondary.TButton", command=lambda: self.app.hookup_ctrl.fill_metered_proxy(self.target_id, self.provider))
            self.proxy_btn.pack(side="left")
            adv_r += 1
        self.path_preview_label = ttk.Label(adv, text=f"目标路径：{self.app.hookup_ctrl.display_path(self.target_id)}", style="CardCaption.TLabel", wraplength=px(420), justify="left")
        self.path_preview_label.grid(row=adv_r, column=0, sticky="w", pady=(px(6), px(2)))
        adv_r += 1
        if self.target.reload_hint:
            self.reload_hint_label = ttk.Label(adv, text=self.target.reload_hint, style="CardCaption.TLabel", wraplength=px(420), justify="left")
            self.reload_hint_label.grid(row=adv_r, column=0, sticky="w", pady=(0, px(4)))
        adv_sec.register_fields(dialog, "hookup_custom_model", "hookup_region", "hookup_env_key")
        row += 1

        HairlineSeam(panel, self.app.colors).grid(row=row, column=0, sticky="ew", pady=(px(10), px(8)))
        row += 1
        bbar = ttk.Frame(panel, style="Card.TFrame")
        bbar.grid(row=row, column=0, sticky="ew", pady=(0, px(4)))
        self.apply_btn = ttk.Button(bbar, text=self.target.apply_button_title, style="CardPrimary.TButton", command=lambda: self.app.hookup_ctrl.apply_config(self.target_id, self.provider))
        self.apply_btn.pack(side="left")
        self.restore_btn = ttk.Button(bbar, text=self.target.restore_button_title, style="CardDanger.TButton", command=lambda: self.app.hookup_ctrl.restore_default(self.target_id))
        self.restore_btn.pack(side="right")
        self.feedback_row = row + 1
        self.feedback_box = FeedbackBanner(panel, self.app.colors, self.app.font_family, px(420), px(10), px(6), tone="neutral")
        self.feedback_label = self.feedback_box.label
        self._sync_auth_fields(seed["auth_style"])

    def selected_api_mode(self) -> str:
        return self._mode_label_to_id.get(self.api_mode_var.get().strip(), self.target.default_api_mode)

    def _set_url_and_refresh_opts(self, url: str, mode: str) -> None:
        if url and "hookup_base_url" in self.dialog.entries:
            e = self.dialog.entries["hookup_base_url"]
            e.delete(0, "end")
            e.insert(0, url)
        self.apply_catalog_options(self.app.hookup_ctrl.effective_options(self.target_id, self.provider, base_url=url, api_mode=mode))

    def _on_api_mode_change(self, _event: Any = None) -> None:
        mode = self.selected_api_mode()
        reg = self.dialog.entries["hookup_region"].get() if "hookup_region" in self.dialog.entries else self.spec.default_region
        active_aid = active_hookup_account_id(self.dialog, self.provider)
        pt = resolve_active_plan_type(
            self.provider, plan_states_from_app(self.app), account_id=active_aid,
            explicit_plan_type=getattr(self.dialog, "_active_hookup_plan_type", ""),
        )
        if not pt and (presets := _PLAN_PRESETS.get(self.provider)) and self.plan_combo is not None:
            idx = self.plan_combo.current()
            if 0 <= idx < len(presets):
                pt = presets[idx][1]
        self._set_url_and_refresh_opts(self.spec.default_hookup_base_url(reg, api_mode=mode, plan_type=pt), mode)

    def _on_plan_preset_change(self, _event: Any = None) -> None:
        presets = _PLAN_PRESETS.get(self.provider)
        if not presets or self.plan_combo is None or not 0 <= self.plan_combo.current() < len(presets) or not presets[self.plan_combo.current()][1]:
            return
        reg = self.dialog.entries["hookup_region"].get() if "hookup_region" in self.dialog.entries else self.spec.default_region
        mode = self.selected_api_mode()
        self._set_url_and_refresh_opts(self.spec.default_hookup_base_url(reg, api_mode=mode, plan_type=presets[self.plan_combo.current()][1]), mode)

    def apply_catalog_options(self, opts: Any) -> None:
        self.options = opts
        if self.model_combo.winfo_exists():
            names, cur = [o.id for o in opts], self.model_var.get().strip()
            self.model_combo.configure(values=names)
            self.model_var.set(cur if cur and cur in names else (names[0] if names else ""))

    def _sync_auth_fields(self, style: str | None = None) -> None:
        is_key = (style or self.auth_style_var.get()) == "api_key"
        for k, active in (("hookup_api_key", is_key), ("hookup_env_key", not is_key)):
            if (entry := self.dialog.entries.get(k)) is not None and entry.winfo_exists():
                entry.configure(state="normal" if active else "disabled")

    def set_refreshing(self, busy: bool) -> None:
        if self.refresh_btn.winfo_exists():
            self.refresh_btn.configure(state="disabled" if busy else "normal", text="刷新中…" if busy else "刷新模型")

    def set_status(self, text: str, tone: str) -> None:
        if self.catalog_status_label.winfo_exists():
            self.catalog_status_label.configure(text=text, style=_STATUS_STYLE.get(tone, "CardCaption.TLabel"))

    def form_values(self) -> tuple[str, str, str, str, str, str, str, GenericHookupPrefs]:
        e = self.dialog.entries
        pm, cm = self.model_var.get().strip(), (e["hookup_custom_model"].get().strip() if "hookup_custom_model" in e else "")
        bu, am = (e["hookup_base_url"].get().strip() if "hookup_base_url" in e else ""), self.selected_api_mode()
        auth = self.auth_style_var.get().strip() or self.target.default_auth_style
        ak, ek = (e["hookup_api_key"].get() if "hookup_api_key" in e else ""), (e["hookup_env_key"].get().strip() if "hookup_env_key" in e else "")
        eff = "" if (re := self.effort_var.get().strip() if self.effort_var is not None else "") in ("", "默认") else re
        return pm, cm, bu, am, auth, ak, ek, GenericHookupPrefs(model="" if cm else pm, custom_model=cm, base_url=bu, api_mode=am, auth_style=auth, env_key=ek, reasoning_effort=eff)


def build_hookup_section(dialog: Any, target_id: str, provider: str) -> None:
    app, target = dialog.app, get_hookup_target(target_id)
    provider = provider if provider in target.supported_providers else target.supported_providers[0]
    spec = get_provider(provider)
    dialog.hookup_provider[target_id] = provider
    dialog.hookup_provider_var.set(spec.label)
    active_aid = active_hookup_account_id(dialog, provider)
    try:
        app.hookup_inference_key = load_inference_key_cached(dialog, app.storage, provider, account_id=active_aid)
    except QueryError as exc:
        app.hookup_inference_key, dialog.messages["claude"] = None, (exc.message, "error")
    panel = dialog._panel("claude", f"{target.display_name} 服务商", subtitle="支持火山方舟、百炼、小米 MiMo 与自定义 HTTPS / 本地代理")
    dialog._provider_selector(panel, dialog.hookup_provider_var, "hookup", providers=HOOKUP_PROVIDERS)
    reg = resolve_account_region(dialog.settings, provider, account_id=active_aid)
    reg_val = dialog.hookup_regions.get((target_id, provider), reg)
    seed = app.hookup_ctrl.seed(target_id, provider)
    if not seed["base_url"]:
        pt = resolve_active_plan_type(
            provider, plan_states_from_app(app), account_id=active_aid,
            explicit_plan_type=getattr(dialog, "_active_hookup_plan_type", ""),
        )
        seed["base_url"] = spec.default_hookup_base_url(reg_val, api_mode=seed["api_mode"], plan_type=pt)
    dialog.hookup_panel = GenericHookupPanel(dialog, dialog._panel("claude", f"{target.display_name} 接入", subtitle=target.subtitle), target_id, provider, seed, region=reg_val)
    if (bar := getattr(dialog, "hookup_source_bar", None)) is not None and (url_e := dialog.entries.get("hookup_base_url")) is not None:
        bar.sync_base_url(url_e.get().strip())
        url_e.bind("<KeyRelease>", lambda _e, b=bar, ent=url_e: b.sync_base_url(ent.get()), add="+")
        url_e.bind("<FocusOut>", lambda _e, b=bar, ent=url_e: b.sync_base_url(ent.get()), add="+")


def handle_hookup_provider_change(dialog: Any) -> None:
    tid = getattr(dialog, "hookup_target", "claude")
    if tid not in GENERIC_HOOKUP_TARGET_IDS or dialog.hookup_provider_var is None:
        return
    prov, cur = dialog._label_to_id.get(dialog.hookup_provider_var.get()), dialog.hookup_provider.get(tid, "")
    if not prov or prov == cur:
        return
    dialog.app.hookup_ctrl.stash_draft(tid, cur)
    if "hookup_region" in dialog.entries:
        dialog.hookup_regions[(tid, cur)] = dialog.entries["hookup_region"].get()
    reset_hookup_source_state(dialog)
    dialog.hookup_provider[tid] = prov
    dialog.messages.pop("claude", None)
    dialog._build_claude(prov)
    if getattr(dialog, "page", "") == "claude":
        dialog.app.hookup_ctrl.maybe_auto_fetch(tid, prov)


def show_hookup_feedback(dialog: Any, text: str, tone: str = "error") -> None:
    if dialog.window is None or not dialog.window.winfo_exists():
        return
    panel = getattr(dialog, "hookup_panel", None)
    if panel is None or not panel.feedback_box.winfo_exists():
        dialog.show_form_message(text, tone)
        return
    if text:
        panel.feedback_box.set_tone(tone)
        panel.feedback_label.configure(text=text)
        panel.feedback_box.grid(row=panel.feedback_row, column=0, sticky="ew", pady=(dialog.app.px(6), 0))
        if dialog.body is not None:
            dialog.body.canvas.yview_moveto(1.0)
    else:
        panel.feedback_label.configure(text="")
        panel.feedback_box.grid_remove()


def _plan_and_apply(target_id: str, resolved: Path | OpenClawPaths, request: HermesApplyRequest | OpenClawApplyRequest, *, execute: bool = False, digest: str | None = None) -> tuple[str, str, tuple[str, ...], tuple[Path, ...]]:
    if target_id == "hermes":
        assert isinstance(resolved, Path) and isinstance(request, HermesApplyRequest)
        if not execute:
            _, txt, dig = hermes_cli.read_hermes_document(resolved)
            return str(resolved), dig, hermes_cli.plan_hermes_patch(txt, request)[1], ()
        res_h = hermes_cli.apply_hermes_config(resolved, request, expected_version=digest)
        return str(resolved), res_h.written_digest, (), (res_h.backup_path,) if res_h.backup_path else ()
    assert isinstance(resolved, OpenClawPaths) and isinstance(request, OpenClawApplyRequest)
    if not execute:
        cfg, dig, adoc, mdoc = openclaw_cli.read_openclaw_config(resolved)
        return str(resolved.config_path), dig, openclaw_cli.plan_openclaw_patch(cfg, adoc, mdoc, request)[3], ()
    res_o = openclaw_cli.apply_openclaw_config(resolved, request, expected_version=digest)
    return str(resolved.config_path), res_o.written_digest, (), res_o.backup_paths


def apply_hookup_config(dialog: Any, app: Any, target_id: str, provider: str) -> None:
    if getattr(app, "_applying_hookup", False) or getattr(dialog, "hookup_panel", None) is None:
        return
    if clear_keys := tuple(k for k in _FIELD_TO_ENTRY.values() if k in dialog.entries):
        dialog._clear_errors(clear_keys)
    pm, cm, bu, am, auth, ak, ek, prefs = dialog.hookup_panel.form_values()
    reg = dialog.entries["hookup_region"].get() if "hookup_region" in dialog.entries else ""
    active_aid = active_hookup_account_id(dialog, provider)
    bar = getattr(dialog, "hookup_source_bar", None)
    reused_key, reuse_line = (bar.resolve_mimo_reuse(bu, provider=provider) if (bar is not None and not ak.strip() and auth == "api_key") else (None, ""))
    existing_key = reused_key or app.hookup_ctrl.stored_inference_key(target_id, provider)
    try:
        req = validate_generic_hookup_form(target_id, provider, reg, pm, cm, bu, am, auth, ak, existing_key, ek, prefs.reasoning_effort)
    except FieldValidationError as exc:
        ek_key = _FIELD_TO_ENTRY.get(exc.field)
        dialog._show_validation_error(exc.message, ek_key if ek_key in dialog.entries else None)
        return
    target, state, resolved = get_hookup_target(target_id), app.hookup_ctrl._state_for(target_id), app.hookup_ctrl.resolve_path(target_id)
    port, rtok = app.hookup_ctrl._running_proxy_info()
    own_proxy = is_own_local_proxy_url(req.base_url, port)
    app._applying_hookup = True
    try:
        label, digest, changes, _ = _plan_and_apply(target_id, resolved, req)
        lines = [f"目标文件：{label}", *([reuse_line] if reuse_line else []), *(["注意：当前 Base URL 为非官方 HTTPS 域名，请确认地址可信后再写入！"] if not req.base_url_verified and not own_proxy else []), *changes]
        if not app.hookup_ctrl.confirm_write(lines, title=f"写入 {target.display_name} 配置？"):
            show_hookup_feedback(dialog, "已取消写入", "neutral")
            return
        if dialog.window is None or not dialog.window.winfo_exists():
            return
        _, _, _, backups = _plan_and_apply(target_id, resolved, req, execute=True, digest=digest)
        is_ephemeral = bool(rtok and req.api_key == rtok and own_proxy) or bool(reused_key)
        try:
            if req.auth_style == "api_key" and req.api_key and not is_ephemeral:
                if load_inference_key_cached(dialog, app.storage, provider, account_id=active_aid) != req.api_key:
                    save_inference_key_scoped(app.storage, req.api_key, provider, account_id=active_aid)
                set_inference_key_cached(dialog, provider, req.api_key, account_id=active_aid)
                app.hookup_inference_key = req.api_key
            state.key_drafts.pop((target_id, provider), None)
            app.storage.save_hookup_prefs(replace(prefs, base_url=req.base_url), target_id, provider)
        except QueryError as exc:
            show_hookup_feedback(dialog, f"配置已写入，但保存本地偏好/密钥失败：{exc.message}", "warning")
            return
        state.drafts.pop((target_id, provider), None)
        if "hookup_api_key" in dialog.entries and dialog.entries["hookup_api_key"].winfo_exists():
            dialog.entries["hookup_api_key"].delete(0, "end")
        msg = f"已写入 {target.display_name} 配置" + (f"（已备份 {backups[0].name}）" if backups else "") + (" · 默认热加载，若未切换请新建会话或重载 Gateway" if target_id == "openclaw" else "")
        show_hookup_feedback(dialog, msg, "ok")
        if getattr(dialog, "hookup_target_pill", None) is not None:
            dialog.hookup_target_pill.set_status(*app.hookup_ctrl.target_status_badge(target_id))
    except (HermesConfigError, OpenClawConfigError, QueryError) as exc:
        show_hookup_feedback(dialog, exc.message, "error")
    finally:
        app._applying_hookup = False


def restore_hookup_default(dialog: Any, app: Any, target_id: str) -> None:
    if getattr(app, "_applying_hookup", False):
        return
    target, resolved = get_hookup_target(target_id), app.hookup_ctrl.resolve_path(target_id)
    app._applying_hookup = True
    try:
        label = str(resolved.config_path if isinstance(resolved, OpenClawPaths) else resolved)
        if not app.hookup_ctrl.confirm_write([f"目标文件：{label}", "仅移除 Token Plan Monitor 写入的 tpm-* 托管配置，保留其他用户设置与 OAuth 凭据。"], title=f"恢复 {target.display_name} 默认？"):
            show_hookup_feedback(dialog, "已取消恢复", "neutral")
            return
        if target_id == "hermes":
            assert isinstance(resolved, Path)
            res_h = hermes_cli.restore_hermes_default(resolved)
            backups: tuple[Path, ...] = (res_h.backup_path,) if res_h.backup_path else ()
        else:
            assert isinstance(resolved, OpenClawPaths)
            backups = openclaw_cli.restore_openclaw_default(resolved).backup_paths
        show_hookup_feedback(dialog, f"已恢复 {target.display_name} 默认配置" + (f"（已备份 {backups[0].name}）" if backups else ""), "ok")
        if getattr(dialog, "hookup_target_pill", None) is not None:
            dialog.hookup_target_pill.set_status(*app.hookup_ctrl.target_status_badge(target_id))
    except (HermesConfigError, OpenClawConfigError, QueryError) as exc:
        show_hookup_feedback(dialog, exc.message, "error")
    finally:
        app._applying_hookup = False
