"""Codex CLI hookup settings section builder and apply orchestration for SettingsDialog."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..core import codex_cli
from ..core.codex_cli import CodexConfigError
from ..core.hookup_presets import resolve_account_region, resolve_active_plan_type
from ..core.model_catalog import is_own_local_proxy_url
from ..core.models import QueryError
from ..core.settings_rules import FieldValidationError, validate_codex_configuration
from ..providers import CODEX_PROVIDERS, get_provider
from .codex_panel import CodexPanel
from .hookup_source_bar import active_hookup_account_id, plan_states_from_app, reset_hookup_source_state
from .settings_account_state import (
    load_inference_key_cached,
    save_inference_key_scoped,
    set_inference_key_cached,
)

_CODEX_FIELD_TO_ENTRY = {
    "region": "codex_region",
    "base_url": "codex_base_url",
    "api_key": "codex_api_key",
    "env_key": "codex_env_key",
    "model": "codex_custom_model",
}


def build_codex_section(dialog: Any, provider: str) -> None:
    app = dialog.app
    if not get_provider(provider).supports_codex_hookup:
        provider = CODEX_PROVIDERS[0].id
    spec = get_provider(provider)
    dialog.codex_provider = provider
    dialog.codex_provider_var.set(spec.label)
    active_aid = active_hookup_account_id(dialog, provider)
    try:
        app.codex_inference_key = load_inference_key_cached(dialog, app.storage, provider, account_id=active_aid)
    except QueryError as exc:
        app.codex_inference_key = None
        dialog.messages["claude"] = (exc.message, "error")

    panel = dialog._panel("claude", "Codex CLI 服务商", subtitle="支持官方兼容端点与国内编码套餐（不含 Gemini）")
    dialog._provider_selector(panel, dialog.codex_provider_var, "codex", providers=CODEX_PROVIDERS)
    region = resolve_account_region(dialog.settings, provider, account_id=active_aid)
    region_val = dialog.codex_regions.get(provider, region)
    seed = app.codex_ctrl.codex_seed(provider)
    if not seed["codex_base_url"]:
        pt = resolve_active_plan_type(
            provider, plan_states_from_app(app), account_id=active_aid,
            explicit_plan_type=getattr(dialog, "_active_hookup_plan_type", ""),
        )
        seed["codex_base_url"] = spec.default_codex_base_url(region_val, pt)
        if pt:
            seed["codex_wire_api"] = spec.default_codex_wire_api(pt)
    dialog.codex_panel = CodexPanel(
        dialog,
        dialog._panel("claude", "Codex CLI 接入", subtitle="写入 config.toml，不修改 ~/.codex/auth.json"),
        seed,
        region=region_val,
    )
    if (bar := getattr(dialog, "hookup_source_bar", None)) is not None and (url_e := dialog.entries.get("codex_base_url")) is not None:
        bar.sync_base_url(url_e.get().strip())
        url_e.bind("<KeyRelease>", lambda _e, b=bar, ent=url_e: b.sync_base_url(ent.get()), add="+")
        url_e.bind("<FocusOut>", lambda _e, b=bar, ent=url_e: b.sync_base_url(ent.get()), add="+")


def handle_codex_provider_change(dialog: Any) -> None:
    if getattr(dialog, "hookup_target", "claude") != "codex" or dialog.codex_provider_var is None:
        return
    provider = dialog._label_to_id.get(dialog.codex_provider_var.get())
    if not provider or provider == dialog.codex_provider:
        return
    dialog.app.codex_ctrl.stash_codex_draft(dialog.codex_provider)
    if "codex_region" in dialog.entries:
        dialog.codex_regions[dialog.codex_provider] = dialog.entries["codex_region"].get()
    reset_hookup_source_state(dialog)
    dialog.messages.pop("claude", None)
    dialog._build_claude(provider)
    if getattr(dialog, "page", "") == "claude":
        dialog.app.codex_ctrl.maybe_auto_fetch_codex(provider)


def show_codex_feedback(dialog: Any, text: str, tone: str = "error") -> None:
    if dialog.window is None or not dialog.window.winfo_exists():
        return
    panel = getattr(dialog, "codex_panel", None)
    if panel is not None and panel.feedback_label.winfo_exists():
        box = getattr(panel, "feedback_box", None)
        if box is not None and box.winfo_exists():
            if text:
                box.set_tone(tone)
                panel.feedback_label.configure(text=text)
                box.grid(row=panel.feedback_row, column=0, sticky="ew", pady=(dialog.app.px(6), 0))
                if dialog.body is not None:
                    dialog.body.canvas.yview_moveto(1.0)
            else:
                panel.feedback_label.configure(text="")
                box.grid_remove()
            return
        style = {"ok": "CardSuccess.TLabel", "warning": "CardWarning.TLabel", "neutral": "CardMuted.TLabel"}.get(
            tone, "CardError.TLabel"
        )
        if text:
            panel.feedback_label.configure(text=text, style=style)
            panel.feedback_label.grid(row=panel.feedback_row, column=0, sticky="w", pady=(dialog.app.px(4), 0))
            if dialog.body is not None:
                dialog.body.canvas.yview_moveto(1.0)
        else:
            panel.feedback_label.configure(text="")
            panel.feedback_label.grid_remove()
    else:
        dialog.show_form_message(text, tone)


def apply_codex_config(dialog: Any, app: Any, provider: str) -> None:
    if getattr(app, "_applying_codex", False) or dialog.codex_panel is None:
        return
    clear_keys = tuple(k for k in _CODEX_FIELD_TO_ENTRY.values() if k in dialog.entries)
    if clear_keys:
        dialog._clear_errors(clear_keys)
    popup_model, custom_model, base_url, wire_api, auth_style, api_key, env_key, prefs = (
        dialog.codex_panel.form_values()
    )
    region_text = dialog.entries["codex_region"].get() if "codex_region" in dialog.entries else ""
    active_aid = active_hookup_account_id(dialog, provider)
    bar = getattr(dialog, "hookup_source_bar", None)
    reused_key, reuse_line = (
        bar.resolve_mimo_reuse(base_url, provider=provider) if (bar is not None and not api_key.strip() and auth_style == "bearer") else (None, "")
    )
    existing_key = reused_key or app.codex_ctrl.stored_codex_inference_key(provider)
    try:
        request = validate_codex_configuration(
            provider,
            region_text,
            popup_model,
            custom_model,
            base_url,
            wire_api,
            auth_style,
            api_key,
            existing_key,
            env_key,
            prefs.reasoning_effort,
        )
    except FieldValidationError as exc:
        entry_key = _CODEX_FIELD_TO_ENTRY.get(exc.field)
        dialog._show_validation_error(exc.message, entry_key if entry_key in dialog.entries else None)
        return

    config_path = app.codex_ctrl.resolve_codex_path()
    codex_state = app.runtime.codex_state
    claude_state = getattr(app.runtime, "claude_state", None)
    app._applying_codex = True
    try:
        doc, _, digest = codex_cli.read_codex_document_version(config_path)
        pending = codex_state.pending_writes.get(provider)
        if (
            pending is not None
            and pending[0] == request
            and pending[1].config_path == config_path
            and pending[1].written_digest == digest
        ):
            result = pending[1]
        else:
            lines = [f"目标文件：{config_path}", *([reuse_line] if reuse_line else []), *codex_cli.describe_codex_changes(doc, request)]
            if not app.codex_ctrl.confirm_codex_write(list(lines)):
                if dialog.window is not None and dialog.window.winfo_exists():
                    show_codex_feedback(dialog, "已取消写入", "neutral")
                return
            if dialog.window is None or not dialog.window.winfo_exists():
                return
            result = codex_cli.apply_codex_request(config_path, request, expected_version=digest)
            codex_state.pending_writes[provider] = (request, result)

        saved_prefs = replace(prefs, base_url=request.base_url)
        proxy_port, running_token = app.codex_ctrl._running_proxy_info()
        is_ephemeral_proxy_token = bool(
            running_token
            and request.api_key == running_token
            and is_own_local_proxy_url(request.base_url, proxy_port)
        )
        try:
            if request.auth_style == "bearer" and request.api_key and not is_ephemeral_proxy_token and not reused_key:
                if load_inference_key_cached(dialog, app.storage, provider, account_id=active_aid) != request.api_key:
                    save_inference_key_scoped(app.storage, request.api_key, provider, account_id=active_aid)
                set_inference_key_cached(dialog, provider, request.api_key, account_id=active_aid)
                app.codex_inference_key = request.api_key
                codex_state.key_drafts.pop(provider, None)
                if claude_state is not None:
                    claude_state.key_drafts.pop(provider, None)
            elif is_ephemeral_proxy_token or reused_key:
                codex_state.key_drafts.pop(provider, None)
            app.storage.save_codex_prefs(saved_prefs, provider)
        except QueryError as exc:
            backup_note = f"（已备份 {result.backup_path.name}）" if result.backup_path else ""
            show_codex_feedback(
                dialog,
                f"已写入 {config_path.name}{backup_note}，但保存本地偏好/密钥失败：{exc.message}；可再次点击重试。",
                "warning",
            )
            return

        codex_state.pending_writes.pop(provider, None)
        codex_state.drafts.pop(provider, None)
        if "codex_api_key" in dialog.entries and dialog.entries["codex_api_key"].winfo_exists():
            dialog.entries["codex_api_key"].delete(0, "end")
        msg = f"已写入 {config_path.name}"
        if result.backup_path is not None:
            msg += f"（已备份 {result.backup_path.name}）"
        if request.auth_style == "env_key":
            msg += f" · 请在终端设置 {request.env_key}"
        show_codex_feedback(dialog, msg, "ok")
        if getattr(dialog, "hookup_target_pill", None) is not None and hasattr(app, "hookup_ctrl"):
            dialog.hookup_target_pill.set_status(*app.hookup_ctrl.target_status_badge("codex"))
    except (CodexConfigError, QueryError) as exc:
        show_codex_feedback(dialog, exc.message, "error")
    finally:
        app._applying_codex = False
        if dialog.window is not None and dialog.window.winfo_exists():
            dialog._flush_rebuild()


def restore_codex_default(dialog: Any, app: Any) -> None:
    if getattr(app, "_applying_codex", False):
        return
    config_path = app.codex_ctrl.resolve_codex_path()
    app._applying_codex = True
    try:
        doc, _, digest = codex_cli.read_codex_document_version(config_path)
        if "model_provider" not in doc:
            show_codex_feedback(dialog, "当前已是 OpenAI 默认配置", "neutral")
            return
        if not app.codex_ctrl.confirm_codex_write(
            [
                f"目标文件：{config_path}",
                f"移除顶层 model_provider = {doc.get('model_provider')}",
                "保留所有 [model_providers.*]、notify 与 ~/.codex/auth.json",
            ],
            title="恢复 Codex OpenAI 默认？",
        ):
            if dialog.window is not None and dialog.window.winfo_exists():
                show_codex_feedback(dialog, "已取消恢复", "neutral")
            return
        if dialog.window is None or not dialog.window.winfo_exists():
            return
        result = codex_cli.restore_codex_openai_default(config_path, expected_version=digest)
        msg = "已恢复 OpenAI 默认"
        if result.backup_path is not None:
            msg += f"（已备份 {result.backup_path.name}）"
        show_codex_feedback(dialog, msg, "ok")
        if getattr(dialog, "hookup_target_pill", None) is not None and hasattr(app, "hookup_ctrl"):
            dialog.hookup_target_pill.set_status(*app.hookup_ctrl.target_status_badge("codex"))
    except (CodexConfigError, QueryError) as exc:
        show_codex_feedback(dialog, exc.message, "error")
    finally:
        app._applying_codex = False
        if dialog.window is not None and dialog.window.winfo_exists():
            dialog._flush_rebuild()
