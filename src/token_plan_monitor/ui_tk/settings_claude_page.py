"""Claude Code settings tab builder and apply orchestration for SettingsDialog."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..core import claude_code
from ..core.claude_code import ClaudeConfigError
from ..core.hookup_presets import resolve_account_region, resolve_active_plan_type
from ..core.hookup_targets import GENERIC_HOOKUP_TARGET_IDS, HOOKUP_TARGET_ORDER
from ..core.model_catalog import is_own_local_proxy_url
from ..core.models import QueryError
from ..core.settings_rules import FieldValidationError, validate_claude_configuration
from ..providers import CLAUDE_PROVIDERS, CODEX_PROVIDERS, HOOKUP_PROVIDERS, get_provider
from .agent_hookup_page import build_hookup_section, build_hookup_target_switcher
from .claude_panel import ClaudePanel
from .hookup_source_bar import (
    HookupSourceBar,
    active_hookup_account_id,
    plan_states_from_app,
    reset_hookup_source_state,
)
from .settings_account_state import (
    load_inference_key_cached,
    save_inference_key_scoped,
    set_inference_key_cached,
)
from .settings_codex_page import build_codex_section

_CLAUDE_FIELD_TO_ENTRY = {
    "region": "claude_region",
    "base_url": "base_url",
    "api_key": "api_key",
    "model": "claude_model",
    "auto_model": "claude_auto_model",
    "subagent_model": "claude_subagent_model",
}


def build_claude_page(dialog: Any, provider: str) -> None:
    app = dialog.app
    for child in dialog.pages["claude"].winfo_children():
        child.destroy()
    dialog.claude_panel = None
    dialog.codex_panel = None
    dialog.hookup_panel = None
    for stale_key in (
        "claude_region",
        "base_url",
        "api_key",
        "claude_model",
        "claude_auto_model",
        "claude_subagent_model",
        "codex_region",
        "codex_base_url",
        "codex_api_key",
        "codex_env_key",
        "codex_custom_model",
        "hookup_region",
        "hookup_base_url",
        "hookup_api_key",
        "hookup_env_key",
        "hookup_custom_model",
    ):
        dialog.entries.pop(stale_key, None)
        dialog.errors.pop(stale_key, None)
        if isinstance(getattr(dialog, "_field_sections", None), dict):
            dialog._field_sections.pop(stale_key, None)

    switcher_wrap = dialog._panel("claude", "")
    target = getattr(dialog, "hookup_target", "claude")
    if target not in HOOKUP_TARGET_ORDER:
        target = "claude"
    dialog.hookup_target = target

    def _apply_source_preset(opt, preset) -> None:
        cur_t = getattr(dialog, "hookup_target", "claude")
        if opt.kind == "metered_proxy":
            if cur_t == "claude" and dialog.claude_panel is not None:
                dialog.claude_panel._fill_metered_proxy(preferred_account_id=opt.account_id)
            elif cur_t == "codex":
                app.codex_ctrl.fill_codex_metered_proxy(dialog.codex_provider, preferred_account_id=opt.account_id)
            elif cur_t in GENERIC_HOOKUP_TARGET_IDS:
                app.hookup_ctrl.fill_metered_proxy(cur_t, dialog.hookup_provider.get(cur_t, ""), preferred_account_id=opt.account_id)
            return
        cur_p = dialog.claude_provider if cur_t == "claude" else (dialog.codex_provider if cur_t == "codex" else dialog.hookup_provider.get(cur_t, ""))
        if opt.kind == "manual":
            if cur_p:
                build_claude_page(dialog, cur_p)
            return
        if opt.kind != "plan" or not preset.provider:
            return
        if cur_t == "claude":
            dialog.claude_regions[preset.provider] = preset.region
        elif cur_t == "codex":
            dialog.codex_regions[preset.provider] = preset.region
        else:
            dialog.hookup_regions[(cur_t, preset.provider)] = preset.region
        build_claude_page(dialog, preset.provider)
        url_key = "base_url" if cur_t == "claude" else ("codex_base_url" if cur_t == "codex" else "hookup_base_url")
        reg_key = "claude_region" if cur_t == "claude" else ("codex_region" if cur_t == "codex" else "hookup_region")
        api_key = "api_key" if cur_t == "claude" else ("codex_api_key" if cur_t == "codex" else "hookup_api_key")
        if preset.region and reg_key in dialog.entries and dialog.entries[reg_key].winfo_exists():
            dialog.entries[reg_key].delete(0, "end")
            dialog.entries[reg_key].insert(0, preset.region)
        if preset.base_url and url_key in dialog.entries and dialog.entries[url_key].winfo_exists():
            dialog.entries[url_key].delete(0, "end")
            dialog.entries[url_key].insert(0, preset.base_url)
        if cur_t == "codex" and preset.wire_api and getattr(dialog, "codex_panel", None) is not None:
            dialog.codex_panel.wire_var.set(preset.wire_api)
        if cur_t == "claude" and preset.base_url and getattr(dialog, "claude_panel", None) is not None:
            if (ap := getattr(dialog.claude_panel, "ark_plan_combo", None)) is not None and preset.provider == "volcengine":
                urls = ("", *claude_code.ARK_PLAN_URLS.values())
                ap.current(urls.index(preset.base_url) if preset.base_url in urls else 0)
            dialog.claude_panel.apply_catalog_options(app.claude_ctrl.effective_claude_options(preset.provider, base_url=preset.base_url))
            txt, tone = app.claude_ctrl.catalog_status_for(preset.provider, base_url=preset.base_url)
            app.claude_ctrl.set_catalog_status(preset.provider, txt, tone, base_url=preset.base_url)
        if (bar := getattr(dialog, "hookup_source_bar", None)) is not None:
            bar.sync_base_url(preset.base_url)
        scoped_aid = active_hookup_account_id(dialog, preset.provider)
        has_key = bool(
            load_inference_key_cached(dialog, app.storage, preset.provider, account_id=scoped_aid)
        )
        if preset.key_hint and not has_key and api_key in dialog.entries and dialog.entries[api_key].winfo_exists():
            dialog.entries[api_key].focus_set()

    def _on_switch_target(new_target: str) -> None:
        prev_target = getattr(dialog, "hookup_target", "claude")
        if new_target == prev_target:
            return
        if prev_target == "claude" and getattr(dialog, "claude_provider", ""):
            app.claude_ctrl.stash_claude_draft(dialog.claude_provider)
            if "claude_region" in dialog.entries:
                dialog.claude_regions[dialog.claude_provider] = dialog.entries["claude_region"].get()
        elif prev_target == "codex" and getattr(dialog, "codex_provider", ""):
            app.codex_ctrl.stash_codex_draft(dialog.codex_provider)
            if "codex_region" in dialog.entries:
                dialog.codex_regions[dialog.codex_provider] = dialog.entries["codex_region"].get()
        elif prev_target in GENERIC_HOOKUP_TARGET_IDS:
            prev_prov = dialog.hookup_provider.get(prev_target, "")
            if prev_prov:
                app.hookup_ctrl.stash_draft(prev_target, prev_prov)
                if "hookup_region" in dialog.entries:
                    dialog.hookup_regions[(prev_target, prev_prov)] = dialog.entries["hookup_region"].get()
        reset_hookup_source_state(dialog)
        dialog.hookup_target = new_target
        if new_target == "codex":
            next_prov = getattr(dialog, "codex_provider", "") or CODEX_PROVIDERS[0].id
        elif new_target in GENERIC_HOOKUP_TARGET_IDS:
            next_prov = dialog.hookup_provider.get(new_target, "") or HOOKUP_PROVIDERS[0].id
        else:
            next_prov = getattr(dialog, "claude_provider", "") or CLAUDE_PROVIDERS[0].id
        if dialog.window is not None and dialog.window.winfo_exists():
            def _finish_target_switch(p=next_prov, t=new_target):
                if dialog.window is not None and dialog.window.winfo_exists():
                    build_claude_page(dialog, p)
                    if getattr(dialog, "page", "") == "claude":
                        if t == "claude":
                            app.claude_ctrl.maybe_auto_fetch(p)
                        elif t == "codex":
                            app.codex_ctrl.maybe_auto_fetch_codex(p)
                        else:
                            app.hookup_ctrl.maybe_auto_fetch(t, p)

            dialog.window.after_idle(_finish_target_switch)

    build_hookup_target_switcher(dialog, switcher_wrap, target, _on_switch_target)
    dialog.hookup_source_bar = HookupSourceBar(
        dialog, switcher_wrap, target, label_minsize=app.px(108), on_apply=_apply_source_preset
    )

    if target == "codex":
        codex_prov = provider if get_provider(provider).supports_codex_hookup else (getattr(dialog, "codex_provider", "") or CODEX_PROVIDERS[0].id)
        build_codex_section(dialog, codex_prov)
        return
    if target in GENERIC_HOOKUP_TARGET_IDS:
        gen_prov = provider if get_provider(provider).supports_codex_hookup else (dialog.hookup_provider.get(target, "") or HOOKUP_PROVIDERS[0].id)
        build_hookup_section(dialog, target, gen_prov)
        return

    spec = get_provider(provider)
    dialog.claude_provider = provider
    dialog.claude_provider_var.set(spec.label)
    active_aid = active_hookup_account_id(dialog, provider)
    try:
        app.inference_key = load_inference_key_cached(dialog, app.storage, provider, account_id=active_aid)
    except QueryError as exc:
        app.inference_key = None
        dialog.messages["claude"] = (exc.message, "error")
    panel = dialog._panel("claude", "Claude Code 服务商")
    dialog._provider_selector(panel, dialog.claude_provider_var, "claude", providers=CLAUDE_PROVIDERS)
    region = resolve_account_region(dialog.settings, provider, account_id=active_aid)
    region_val = dialog.claude_regions.get(provider, region)
    seed = app.claude_ctrl.claude_seed(provider)
    if not seed["claude_base_url"]:
        pt = resolve_active_plan_type(
            provider, plan_states_from_app(app), account_id=active_aid,
            explicit_plan_type=getattr(dialog, "_active_hookup_plan_type", ""),
        )
        explicit_source = str(getattr(dialog, "_selected_hookup_source_id", "manual")).startswith("plan:")
        candidate = spec.default_claude_base_url(region_val, pt) if (pt or explicit_source) else ""
        if candidate and (explicit_source or candidate != spec.default_claude_base_url(region_val, "")):
            seed["claude_base_url"] = candidate
    dialog.claude_panel = ClaudePanel(
        dialog,
        dialog._panel("claude", "Claude Code 接入", subtitle="选择模型后写入 Claude Code 本地配置"),
        seed,
        region=region_val,
    )
    if (bar := getattr(dialog, "hookup_source_bar", None)) is not None and (url_e := dialog.entries.get("base_url")) is not None:
        bar.sync_base_url(url_e.get().strip())
        url_e.bind("<KeyRelease>", lambda _e, b=bar, ent=url_e: b.sync_base_url(ent.get()), add="+")
        url_e.bind("<FocusOut>", lambda _e, b=bar, ent=url_e: b.sync_base_url(ent.get()), add="+")


def claude_form_values(dialog: Any) -> tuple[str, str, str, str, Any]:
    return dialog.claude_panel.form_values()


def show_claude_feedback(
    dialog: Any,
    text: str,
    tone: str = "error",
) -> None:
    if dialog.window is None or not dialog.window.winfo_exists():
        return
    panel = dialog.claude_panel
    if panel is None:
        return
    label = panel.feedback
    box = getattr(panel, "feedback_box", None)
    if box is not None and box.winfo_exists():
        box.set_tone(tone)
        label.configure(text=text)
        if text:
            box.grid()
            dialog.window.update_idletasks()
            offset = box.winfo_rooty() - dialog.body.content.winfo_rooty()
            dialog.body.canvas.yview_moveto(max(0, offset / max(1, dialog.body.content.winfo_height())))
        else:
            box.grid_remove()
        return
    styles = {"error": "CardError.TLabel", "ok": "CardSuccess.TLabel",
              "warning": "CardWarning.TLabel", "neutral": "CardMuted.TLabel"}
    label.configure(text=text, style=styles[tone])
    if text:
        label.grid()
        dialog.window.update_idletasks()
        offset = label.winfo_rooty() - dialog.body.content.winfo_rooty()
        dialog.body.canvas.yview_moveto(max(0, offset / max(1, dialog.body.content.winfo_height())))
    else:
        label.grid_remove()


def apply_claude_config(dialog: Any) -> None:
    """Validate, confirm, then write provider + model into Claude Code."""
    app = dialog.app
    panel = dialog.claude_panel
    if app._applying_claude or panel is None:
        return
    app._applying_claude = True
    try:
        show_claude_feedback(dialog, "")
        dialog._clear_errors((*panel.entries, "claude_region"))
        provider = dialog.claude_provider
        popup, custom, base_url, key_text, prefs = panel.form_values()
        active_aid = active_hookup_account_id(dialog, provider)
        bar = getattr(dialog, "hookup_source_bar", None)
        reused_key, reuse_line = (
            bar.resolve_mimo_reuse(base_url, provider=provider) if (bar is not None and not key_text.strip()) else (None, "")
        )
        existing_key = reused_key or app.claude_ctrl.stored_inference_key(provider)
        settings_path, onboarding_path = app.claude_ctrl.resolve_claude_paths()
        try:
            request = validate_claude_configuration(
                provider, dialog.entries["claude_region"].get(),
                popup, custom, base_url, key_text, existing_key,
                prefs.auto_mode_model, prefs.auto_mode_custom_model,
                prefs.subagent_model, prefs.subagent_custom_model,
            )
        except FieldValidationError as exc:
            dialog._show_validation_error(
                exc.message, "claude_region" if exc.field == "region" else _CLAUDE_FIELD_TO_ENTRY[exc.field]
            )
            return
        except QueryError as exc:
            # ConfigurationError (vault failures) is a subclass.
            show_claude_feedback(dialog, exc.message, "error")
            return
        try:
            document, had_comments, digest = claude_code.read_document_version(settings_path)
        except ClaudeConfigError as exc:
            show_claude_feedback(dialog, 
                f"{exc.message}；原始文件未被修改，请先修复后重试。", "error"
            )
            return
        pending = app._pending_claude_writes.get(provider)
        if (
            pending
            and pending[0] == request
            and pending[1].settings_path == settings_path
            and pending[1].written_digest == digest
        ):
            result = pending[1]
        else:
            patch = claude_code.compute_env_patch(request, document)
            changes = claude_code.describe_changes(
                request, patch, document, settings_path, had_comments
            )
            if reuse_line:
                changes = [changes[0], reuse_line, *changes[1:]]
            confirmed = app.claude_ctrl.confirm_claude_write(changes)
            if dialog.window is None or not dialog.window.winfo_exists():
                return
            if not confirmed:
                show_claude_feedback(dialog, "已取消，未改动 Claude 配置。", "neutral")
                return
            try:
                result = claude_code.apply_request(
                    request, settings_path, expected_version=digest
                )
            except QueryError as exc:
                show_claude_feedback(dialog, f"配置文件写入失败。{exc.message}", "error")
                return
            app._pending_claude_writes[provider] = (request, result)

        notes = ["已新建配置" if result.created else "已更新配置"]
        if result.backup_path is not None:
            notes.append(f"原文件已备份为 {result.backup_path.name}")
        failures = []
        proxy_port, running_token = app.claude_ctrl._running_proxy_info()
        is_ephemeral_proxy_token = bool(
            running_token
            and request.api_key == running_token
            and is_own_local_proxy_url(request.base_url, proxy_port)
        )
        claude_state = app.runtime.claude_state
        codex_state = getattr(app.runtime, "codex_state", None)
        if is_ephemeral_proxy_token or reused_key:
            claude_state.key_drafts.pop(provider, None)
            panel.entries["api_key"].delete(0, "end")
            if is_ephemeral_proxy_token:
                notes.append("本地代理令牌已写入（未覆盖服务商钥匙串）")
        else:
            try:
                if load_inference_key_cached(dialog, app.storage, provider, account_id=active_aid) != request.api_key:
                    save_inference_key_scoped(app.storage, request.api_key, provider, account_id=active_aid)
                set_inference_key_cached(dialog, provider, request.api_key, account_id=active_aid)
                app.inference_key = request.api_key
                claude_state.key_drafts.pop(provider, None)
                if codex_state is not None:
                    codex_state.key_drafts.pop(provider, None)
                panel.entries["api_key"].delete(0, "end")
            except QueryError as exc:
                failures.append(f"{app.storage.credential_store_name}保存失败：{exc.message}")
        try:
            applied = replace(prefs, base_url=request.base_url)
            if app.storage.load_claude_prefs(provider) != applied:
                app.storage.save_claude_prefs(applied, provider)
        except QueryError as exc:
            failures.append(f"本地偏好保存失败：{exc.message}")
        if not claude_code.mark_onboarding_completed(onboarding_path):
            failures.append("未能合并 .claude.json 的引导标记（已跳过）")
        if failures:
            show_claude_feedback(dialog, 
                "；".join(notes + failures + ["再次点击写入可重试未完成的步骤。"]),
                "warning",
            )
        else:
            claude_state.pending_writes.pop(provider, None)
            claude_state.drafts.pop(provider, None)
            notes.append("请重开 Claude Code 会话以确认生效")
            show_claude_feedback(dialog, "；".join(notes), "ok")
            if getattr(dialog, "hookup_target_pill", None) is not None and hasattr(app, "hookup_ctrl"):
                dialog.hookup_target_pill.set_status(*app.hookup_ctrl.target_status_badge("claude"))
    finally:
        app._applying_claude = False
