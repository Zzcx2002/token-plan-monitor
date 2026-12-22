"""Generic multi-CLI hookup (Hermes / OpenClaw) controller for macOS SettingsWindow."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..core import claude_code, codex_cli, hermes_cli, openclaw_cli
from ..core.brand_icons import model_brand_icon
from ..core.claude_code import ClaudeConfigError
from ..core.codex_cli import CodexConfigError
from ..core.hermes_cli import HERMES_MANAGED_PREFIX, HermesApplyRequest, HermesConfigError
from ..core.hookup_presets import metered_source_infos_from_state, resolve_active_plan_type, resolve_metered_proxy_fill
from ..core.hookup_state import AgentHookupState
from ..core.hookup_targets import GENERIC_HOOKUP_TARGET_IDS, HOOKUP_TARGET_ORDER, GenericHookupPrefs, get_hookup_target
from ..core.model_catalog import is_own_local_proxy_url, merge_model_options, volcengine_plan_catalog_action
from ..core.model_display import format_model_option_label
from ..core.models import QueryError
from ..core.openclaw_cli import OPENCLAW_MANAGED_PREFIX, OpenClawApplyRequest, OpenClawConfigError, OpenClawPaths
from ..core.settings_rules import FieldValidationError, validate_generic_hookup_form
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import CLAUDE_PROVIDERS, CODEX_PROVIDERS, HOOKUP_PROVIDERS, get_provider
from . import settings_cache as _sc
from . import theme as T
from .agent_hookup_page import HOOKUP_EFFORTS, HOOKUP_PLAN_PRESETS, build_generic_hookup_page, confirm_hookup_alert
from .controller_base import UiController, resolve_running_proxy_token
from .hookup_source_bar import (
    active_hookup_account_id,
    plan_states_from_ui,
    reset_hookup_source_state,
    resolve_mimo_reuse,
)
from .widgets import SECONDARY, rect, set_popup_titles


class GenericHookupSettingsController(UiController):
    """Coordinates Hermes & OpenClaw target switching, catalog refresh, and config writes on macOS."""

    def _state_for(self, target_id: str) -> AgentHookupState:
        states = getattr(getattr(self._ui, "runtime", None), "hookup_states", None)
        if isinstance(states, dict) and isinstance(states.get(target_id), AgentHookupState):
            ctrl = states[target_id]
        else:
            cache: dict[str, AgentHookupState] = getattr(self._ui, "_generic_hookup_states", {})
            if target_id not in cache:
                cache[target_id] = AgentHookupState(self._ui.storage, target_id)
                self._ui._generic_hookup_states = cache
            ctrl = cache[target_id]
        if isinstance(ov := getattr(self._ui, "hookup_path_overrides", None), dict) and target_id in ov:
            ctrl.set_path_override(target_id, ov[target_id])
        return ctrl

    def stored_inference_key(self, target_id: str, provider: str) -> str | None:
        if not active_hookup_account_id(self._ui, provider) and (key := self._state_for(target_id).key_drafts.get((target_id, provider))):
            return key
        return getattr(self._ui, "hookup_inference_key", None) if getattr(self._ui, "hookup_provider", {}).get(target_id) == provider else None

    def clear_settings_key_drafts(self) -> None:
        for tid in GENERIC_HOOKUP_TARGET_IDS:
            self._state_for(tid).key_drafts.clear()
        from .hookup_source_bar import clear_hookup_source_secrets
        clear_hookup_source_secrets(self._ui)

    def resolve_path(self, target_id: str) -> Path | OpenClawPaths:
        return self._state_for(target_id).resolve_path(target_id)

    def display_path(self, target_id: str) -> Path:
        return self._state_for(target_id).display_path(target_id)

    def _current_target_and_provider(self) -> tuple[str, str]:
        tid = getattr(self._ui, "hookup_target", "claude")
        return tid, getattr(self._ui, "hookup_provider", {}).get(tid, "") or HOOKUP_PROVIDERS[0].id

    def _running_proxy_info(self) -> tuple[int | None, str]:
        state = getattr(self._ui, "metered_state", None)
        running = getattr(state, "proxy_running", False)
        port = getattr(state, "proxy_port", None)
        if running is not True or isinstance(port, bool) or not isinstance(port, int) or port <= 0:
            return None, ""
        return port, resolve_running_proxy_token(self._ui).strip()

    def _modal_context_valid(self, target_id: str, provider: str) -> bool:
        settings = getattr(self._ui, "settings", None)
        if settings is not None and not bool(settings.isVisible()):
            return False
        return self._current_target_and_provider() == (target_id, provider)

    def _refresh_target_pill(self, target_id: str) -> None:
        pill = getattr(self._ui, "hookup_target_pill", None)
        if pill is None:
            return
        badge_text, badge_tone = self.target_status_badge(target_id)
        pill_w = float(pill.set_status(badge_text, badge_tone))
        old_frame = pill.frame()
        right_edge = float(old_frame.origin.x) + float(old_frame.size.width)
        superview = pill.superview() if hasattr(pill, "superview") else None
        if superview is not None and hasattr(superview, "bounds"):
            sv_w = float(superview.bounds().size.width)
            if sv_w > 2 * T.PAGE_INSET:
                right_edge = sv_w - T.PAGE_INSET
        pill.setFrame_(rect(right_edge - pill_w, float(old_frame.origin.y), pill_w, float(old_frame.size.height) or 20.0))
        popup = getattr(self._ui, "hookup_target_popup", None) or getattr(self._ui, "hookup_target_segments", None)
        if popup is not None and hasattr(popup, "frame") and hasattr(popup, "setFrame_"):
            pf = popup.frame()
            new_pw = max(140.0, (right_edge - pill_w - 10.0) - float(pf.origin.x))
            popup.setFrame_(rect(float(pf.origin.x), float(pf.origin.y), new_pw, float(pf.size.height)))

    def target_status_badge(self, target_id: str) -> tuple[str, str]:
        if target_id == "claude":
            try:
                sp = self._ui.claude_ctrl.resolve_claude_paths()[0]
                if sp.exists():
                    doc, _ = claude_code.read_document_at(sp)
                    env = doc.get("env") if isinstance(doc, dict) else None
                    if isinstance(env, dict) and str(env.get(claude_code.ENV_BASE_URL) or "").strip():
                        return ("已切源", "ok")
                    return ("原生默认", "neutral")
                return ("原生默认", "neutral") if sp.parent.exists() else ("未检测到", "neutral")
            except (ClaudeConfigError, QueryError, AttributeError):
                return ("未检测到", "neutral")
        if target_id == "codex":
            try:
                cp = self._ui.codex_ctrl._codex_ctrl().resolve_codex_path()
                if cp.exists():
                    doc, _, _ = codex_cli.read_codex_document_version(cp)
                    return ("已切源", "ok") if isinstance(doc, dict) and doc.get("model_provider") else ("原生默认", "neutral")
                return ("原生默认", "neutral") if cp.parent.exists() else ("未检测到", "neutral")
            except (CodexConfigError, QueryError, AttributeError):
                return ("未检测到", "neutral")
        try:
            resolved = self.resolve_path(target_id)
            if target_id == "hermes" and isinstance(resolved, Path):
                doc, _, _ = hermes_cli.read_hermes_document(resolved)
                prov = (doc.get("model") or {}).get("provider", "") if isinstance(doc.get("model"), dict) else ""
                return (f"已托管 · {prov}", "ok") if isinstance(prov, str) and prov.startswith(HERMES_MANAGED_PREFIX) else ("未写入", "neutral")
            if target_id == "openclaw" and isinstance(resolved, OpenClawPaths):
                cfg, _, _, _ = openclaw_cli.read_openclaw_config(resolved)
                defaults = (cfg.get("agents") or {}).get("defaults") if isinstance(cfg.get("agents"), dict) else {}
                primary = (defaults.get("model") or {}).get("primary", "") if isinstance(defaults, dict) and isinstance(defaults.get("model"), dict) else ""
                return ("已托管 · 热加载", "ok") if isinstance(primary, str) and primary.startswith(OPENCLAW_MANAGED_PREFIX) else ("热加载", "info")
        except (HermesConfigError, OpenClawConfigError, QueryError):
            return ("读取异常", "warning")
        return ("未写入", "neutral")

    def _selected_api_mode(self, target_id: str) -> str:
        t, p = get_hookup_target(target_id), getattr(self._ui, "hookup_api_mode_popup", None)
        idx = p.indexOfSelectedItem() if p is not None else 0
        return t.api_modes[idx][0] if 0 <= idx < len(t.api_modes) else t.default_api_mode

    def _fval(self, key: str, *, strip: bool = True) -> str:
        if key not in self._ui.fields:
            return ""
        val = str(self._ui.fields[key].stringValue())
        return val.strip() if strip else val

    def _read_form_fields(self, target_id: str) -> tuple[str, str, str, str, str, str, str, str, str]:
        opts, mp, ep = getattr(self._ui, "_hookup_options", ()), getattr(self._ui, "hookup_model_popup", None), getattr(self._ui, "hookup_effort_popup", None)
        seg = getattr(self._ui, "hookup_auth_segments", None)
        return (
            opts[mp.indexOfSelectedItem()].id if mp is not None and 0 <= mp.indexOfSelectedItem() < len(opts) else "",
            self._fval("hookup_model"), self._fval("hookup_base_url"), self._fval("hookup_region"),
            self._selected_api_mode(target_id), "env_key" if (seg is not None and seg.selectedSegment() == 1) else "api_key",
            self._fval("hookup_api_key", strip=False), self._fval("hookup_env_key"),
            HOOKUP_EFFORTS[ep.indexOfSelectedItem()] if ep is not None and 0 <= ep.indexOfSelectedItem() < len(HOOKUP_EFFORTS) else "",
        )

    def stash_draft(self, target_id: str, provider: str) -> None:
        if target_id not in GENERIC_HOOKUP_TARGET_IDS or "hookup_base_url" not in self._ui.fields:
            return
        pm, cm, bu, _, am, auth, key, ek, eff = self._read_form_fields(target_id)
        prefs = GenericHookupPrefs(model="" if cm else pm, custom_model=cm, base_url=bu, api_mode=am, auth_style=auth, env_key=ek, reasoning_effort=eff)
        st = self._state_for(target_id)
        st.drafts[(target_id, provider)] = prefs
        if key.strip() and not active_hookup_account_id(self._ui, provider):
            st.key_drafts[(target_id, provider)] = key.strip()
        try:
            self._ui.storage.save_hookup_prefs(prefs, target_id, provider)
        except QueryError:
            pass

    def handle_hookup_target_change(self) -> None:
        seg = getattr(self._ui, "hookup_target_segments", None)
        idx = seg.selectedSegment() if seg is not None else 0
        new_t, prev_t = (HOOKUP_TARGET_ORDER[idx] if 0 <= idx < len(HOOKUP_TARGET_ORDER) else "claude"), getattr(self._ui, "hookup_target", "claude")
        if new_t == prev_t:
            return
        if prev_t == "claude" and getattr(self._ui, "claude_provider", ""):
            self._ui.claude_ctrl.stash_claude_draft(self._ui.claude_provider)
            self._ui.claude_regions[self._ui.claude_provider] = self._fval("claude_region", strip=False)
        elif prev_t == "codex" and getattr(self._ui, "codex_provider", ""):
            self._ui.codex_ctrl.stash_codex_draft(self._ui.codex_provider)
            self._ui.codex_regions[self._ui.codex_provider] = self._fval("codex_region", strip=False)
        elif prev_t in GENERIC_HOOKUP_TARGET_IDS and (pp := getattr(self._ui, "hookup_provider", {}).get(prev_t, "")):
            self.stash_draft(prev_t, pp)
            self._ui.hookup_regions[(prev_t, pp)] = self._fval("hookup_region", strip=False)
        reset_hookup_source_state(self._ui)
        self._ui.hookup_target = new_t
        prov = (getattr(self._ui, "codex_provider", "") or CODEX_PROVIDERS[0].id if new_t == "codex" else (getattr(self._ui, "hookup_provider", {}).get(new_t, "") or HOOKUP_PROVIDERS[0].id if new_t in GENERIC_HOOKUP_TARGET_IDS else getattr(self._ui, "claude_provider", "") or CLAUDE_PROVIDERS[0].id))
        self._ui.claude_ctrl._build_claude_page(prov, self._ui.storage.load_settings())
        if self._ui.settings_page == "claude":
            self._ui.settings_ctrl.show_settings_page("claude")

    def handle_provider_change(self) -> None:
        tid, cur = self._current_target_and_provider()
        popup = getattr(self._ui, "hookup_provider_popup", None)
        if tid not in GENERIC_HOOKUP_TARGET_IDS or popup is None or not 0 <= popup.indexOfSelectedItem() < len(HOOKUP_PROVIDERS):
            return
        if (new_p := HOOKUP_PROVIDERS[popup.indexOfSelectedItem()].id) == cur:
            return
        self.stash_draft(tid, cur)
        self._ui.hookup_regions[(tid, cur)] = self._fval("hookup_region", strip=False)
        reset_hookup_source_state(self._ui)
        self._ui.hookup_provider[tid] = new_p
        self._ui.settings_messages.pop("claude", None)
        self._ui.claude_ctrl._build_claude_page(new_p, self._ui.storage.load_settings())
        if self._ui.settings_page == "claude":
            self._ui.settings_ctrl.show_settings_page("claude")

    def _build_hookup_page(self, target_id: str, provider: str, current: Any, body: Any, width: float, field_width: float, top_y: float) -> None:
        build_generic_hookup_page(self, target_id, provider, current, body, width, field_width, top_y)

    def sync_auth_style(self) -> None:
        seg = getattr(self._ui, "hookup_auth_segments", None)
        is_key = (seg.selectedSegment() if seg is not None else 0) == 0
        for k, en in (("hookup_api_key", is_key), ("hookup_env_key", not is_key)):
            if k in self._ui.fields:
                self._ui.fields[k].setEnabled_(en)

    def select_plan(self) -> None:
        tid, prov = self._current_target_and_provider()
        presets, popup = HOOKUP_PLAN_PRESETS.get(prov), getattr(self._ui, "hookup_plan_popup", None)
        if not presets or popup is None or not 0 <= popup.indexOfSelectedItem() < len(presets) or not presets[popup.indexOfSelectedItem()][1]:
            return
        reg = str(self._ui.fields["hookup_region"].stringValue()) if "hookup_region" in self._ui.fields else get_provider(prov).default_region
        url = get_provider(prov).default_hookup_base_url(reg, api_mode=self._selected_api_mode(tid), plan_type=presets[popup.indexOfSelectedItem()][1])
        if url and "hookup_base_url" in self._ui.fields:
            self._ui.fields["hookup_base_url"].setStringValue_(url)

    def select_api_mode(self) -> None:
        tid, prov = self._current_target_and_provider()
        if tid not in GENERIC_HOOKUP_TARGET_IDS:
            return
        reg = str(self._ui.fields["hookup_region"].stringValue()) if "hookup_region" in self._ui.fields else get_provider(prov).default_region
        mode = self._selected_api_mode(tid)
        active_aid = active_hookup_account_id(self._ui, prov)
        pt = resolve_active_plan_type(
            prov, plan_states_from_ui(self._ui), account_id=active_aid,
            explicit_plan_type=getattr(self._ui, "_active_hookup_plan_type", ""),
        )
        if not pt and (presets := HOOKUP_PLAN_PRESETS.get(prov)) and (pp := getattr(self._ui, "hookup_plan_popup", None)) is not None:
            idx = int(pp.indexOfSelectedItem())
            if 0 <= idx < len(presets):
                pt = presets[idx][1]
        url = get_provider(prov).default_hookup_base_url(reg, api_mode=mode, plan_type=pt)
        if url and "hookup_base_url" in self._ui.fields:
            self._ui.fields["hookup_base_url"].setStringValue_(url)
        self._apply_catalog_options(self._state_for(tid).effective_options(prov, base_url=url, api_mode=mode, target_id=tid))

    def _apply_catalog_options(self, options: Any) -> None:
        self._ui._hookup_options = options
        if (popup := getattr(self._ui, "hookup_model_popup", None)) is not None:
            set_popup_titles(popup, [format_model_option_label(o.id, o.label) for o in options] or ["（无内置模型）"], selected_index=0, icon_ids=[model_brand_icon(o.id) for o in options] or [None])

    def catalog_status_for(self, target_id: str, provider: str, *, base_url: str = "", api_mode: str = "") -> tuple[str, str]:
        st = self._state_for(target_id)
        st.sync_catalog_scope(api_mode, target_id=target_id)
        return st.catalog_status_for(provider, base_url=base_url)

    def _set_status(self, text: str, tone: str) -> None:
        if (lbl := getattr(self._ui, "hookup_status_label", None)) is not None:
            lbl.setStringValue_(text)
            lbl.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))

    def maybe_auto_fetch(self, target_id: str, provider: str) -> None:
        if target_id not in GENERIC_HOOKUP_TARGET_IDS or not provider:
            return
        st, mode, key = self._state_for(target_id), self._selected_api_mode(target_id), self.stored_inference_key(target_id, provider) or ""
        bu = str(self._ui.fields["hookup_base_url"].stringValue()).strip() if "hookup_base_url" in self._ui.fields else ""
        if not bu or not key:
            return
        try:
            _, is_off = st.check_catalog_origin(provider, bu, api_mode=mode, target_id=target_id)
        except QueryError:
            return
        st.sync_catalog_scope(mode, target_id=target_id)
        if is_off and st.should_auto_fetch(provider, bu):
            self._set_status("正在获取模型列表…", "neutral")
            st.start_model_fetch(provider, bu, key, manual=False)

    def refresh_models(self) -> None:
        tid, prov = self._current_target_and_provider()
        if tid not in GENERIC_HOOKUP_TARGET_IDS:
            return
        st = self._state_for(tid)
        _, _, bu, _, mode, auth, raw_key, env_key, _ = self._read_form_fields(tid)
        key = os.environ.get(env_key, "").strip() if auth == "env_key" else (raw_key.strip() or (self.stored_inference_key(tid, prov) or ""))
        port, ptok = self._running_proxy_info()
        own_proxy, volc_plan = is_own_local_proxy_url(bu, port), (prov == "volcengine" and volcengine_plan_catalog_action(bu) is not None)
        if not bu or (not key and not (own_proxy and ptok) and not volc_plan):
            self._set_status("请先填写 Base URL 与推理 API Key 再刷新模型", "warning")
            return
        try:
            origin, is_off = st.check_catalog_origin(prov, bu, api_mode=mode, target_id=tid)
        except QueryError as exc:
            self._set_status(exc.message, "warning")
            return
        if not own_proxy and not is_off:
            if not confirm_hookup_alert(self._ui, [f"将携带 API Key 访问非官方域名 {origin} 获取可用模型列表。"], title="向第三方接口获取模型？"):
                self._set_status("已取消在线刷新", "neutral")
                return
            if not self._modal_context_valid(tid, prov):
                return
        st.sync_catalog_scope(mode, target_id=tid)
        self._set_status("正在获取模型列表…", "neutral")
        st.start_model_fetch(prov, bu, key, manual=True, proxy_token=ptok if own_proxy else "")

    def drain_model_catalog(self) -> None:
        cur_t, cur_p = self._current_target_and_provider()
        for tid in GENERIC_HOOKUP_TARGET_IDS:
            st = self._state_for(tid)
            for prov, ids, error in st.drain_catalog_events():
                fetched_scope = st.last_fetched_scope.get(prov, st._catalog_scope)
                if tid != cur_t or prov != cur_p or getattr(self._ui, "_applying_hookup", False):
                    continue
                cur_mode = self._selected_api_mode(tid)
                cur_scope = get_hookup_target(tid).catalog_scope_for(cur_mode)
                if fetched_scope != cur_scope:
                    continue
                if error is not None or not ids:
                    self._set_status(error or "模型列表获取失败", "error")
                else:
                    spec = get_provider(prov)
                    static = spec.claude_models if cur_scope == "anthropic" else spec.codex_models
                    self._apply_catalog_options(merge_model_options(static, ids))
                    self._set_status(f"已获取 {len(ids)} 个在线模型", "ok")

    def fill_metered_proxy(self, *, preferred_account_id: str | None = None) -> None:
        tid, prov = self._current_target_and_provider()
        if tid not in GENERIC_HOOKUP_TARGET_IDS:
            return
        m_state = getattr(self._ui, "metered_state", None)
        port, tok = self._running_proxy_info()
        entered = self._fval("hookup_api_key")
        preset = resolve_metered_proxy_fill(
            tid, prov, metered_source_infos_from_state(m_state, excluded_ids=LOCAL_LOG_ACCOUNT_IDS),
            proxy_running=bool(port), proxy_port=port, proxy_token=tok,
            preferred_account_id=preferred_account_id, api_mode=self._selected_api_mode(tid),
            has_existing_key=bool(entered or self.stored_inference_key(tid, prov)),
        )
        if not preset.base_url:
            self._ui.claude_ctrl.show_claude_message(preset.feedback_message, preset.feedback_tone)
            return
        if "hookup_base_url" in self._ui.fields:
            self._ui.fields["hookup_base_url"].setStringValue_(preset.base_url)
        if preset.api_key and "hookup_api_key" in self._ui.fields:
            if getattr(self._ui, "hookup_auth_segments", None) is not None:
                self._ui.hookup_auth_segments.setSelectedSegment_(0)
                self.sync_auth_style()
            self._ui.fields["hookup_api_key"].setStringValue_(preset.api_key)
        self._ui.claude_ctrl.show_claude_message(preset.feedback_message, preset.feedback_tone)

    def apply_hookup_config(self) -> None:
        tid, prov = self._current_target_and_provider()
        if tid not in GENERIC_HOOKUP_TARGET_IDS or getattr(self._ui, "_applying_hookup", False):
            return
        pm, cm, bu, reg, am, auth, key, ek, eff = self._read_form_fields(tid)
        active_aid = active_hookup_account_id(self._ui, prov)
        reused_key, reuse_line = resolve_mimo_reuse(self._ui, bu, provider=prov) if (not key.strip() and auth == "api_key") else (None, "")
        try:
            req = validate_generic_hookup_form(tid, prov, reg, pm, cm, bu, am, auth, key, reused_key or self.stored_inference_key(tid, prov), ek, eff)
        except FieldValidationError as exc:
            self._ui.claude_ctrl.show_claude_message(exc.message, "error")
            return
        target, resolved = get_hookup_target(tid), self.resolve_path(tid)
        port, rtok = self._running_proxy_info()
        own_proxy = is_own_local_proxy_url(req.base_url, port)
        self._ui._applying_hookup = True
        try:
            if tid == "hermes":
                assert isinstance(resolved, Path) and isinstance(req, HermesApplyRequest)
                _, cur_t, digest = hermes_cli.read_hermes_document(resolved)
                label_p, changes = str(resolved), hermes_cli.plan_hermes_patch(cur_t, req)[1]
            else:
                assert isinstance(resolved, OpenClawPaths) and isinstance(req, OpenClawApplyRequest)
                cfg, digest, adoc, mdoc = openclaw_cli.read_openclaw_config(resolved)
                label_p, changes = str(resolved.config_path), openclaw_cli.plan_openclaw_patch(cfg, adoc, mdoc, req)[3]
            lines = [f"目标文件：{label_p}", *([reuse_line] if reuse_line else []), *(["注意：当前 Base URL 为非官方 HTTPS 域名，请确认地址可信后再写入！"] if not req.base_url_verified and not own_proxy else []), *changes]
            if not confirm_hookup_alert(self._ui, lines, title=f"写入 {target.display_name} 配置？"):
                self._ui.claude_ctrl.show_claude_message("已取消写入", "neutral")
                return
            if not self._modal_context_valid(tid, prov):
                return
            if tid == "hermes":
                assert isinstance(resolved, Path) and isinstance(req, HermesApplyRequest)
                res_h = hermes_cli.apply_hermes_config(resolved, req, expected_version=digest)
                backups: tuple[Path, ...] = (res_h.backup_path,) if res_h.backup_path else ()
            else:
                assert isinstance(resolved, OpenClawPaths) and isinstance(req, OpenClawApplyRequest)
                backups = openclaw_cli.apply_openclaw_config(resolved, req, expected_version=digest).backup_paths
            st = self._state_for(tid)
            if req.auth_style == "api_key" and req.api_key and not bool(rtok and req.api_key == rtok and own_proxy) and not reused_key:
                loader = getattr(_sc, "load_inference_key_scoped_cached", None)
                cur_k = loader(self._ui, prov, active_aid) if loader else _sc.cached_cred_get(self._ui, ("inference_key", prov), lambda: self._ui.storage.load_inference_key(prov))
                if cur_k != req.api_key:
                    saver = getattr(_sc, "save_inference_key_scoped", None)
                    if saver:
                        saver(self._ui, req.api_key, prov, active_aid)
                    else:
                        self._ui.storage.save_inference_key(req.api_key, prov)
                        _sc.cached_cred_set(self._ui, ("inference_key", prov), req.api_key)
                self._ui.hookup_inference_key = req.api_key
            st.key_drafts.pop((tid, prov), None)
            st.drafts.pop((tid, prov), None)
            self._ui.storage.save_hookup_prefs(GenericHookupPrefs(model="" if cm else pm, custom_model=cm, base_url=req.base_url, api_mode=am, auth_style=auth, env_key=ek, reasoning_effort=eff), tid, prov)
            if "hookup_api_key" in self._ui.fields:
                self._ui.fields["hookup_api_key"].setStringValue_("")
            self._refresh_target_pill(tid)
            self._ui.claude_ctrl.show_claude_message(f"已写入 {target.display_name} 配置" + (f"（已备份 {backups[0].name}）" if backups else "") + (" · 默认热加载，若未切换请新建会话或重载 Gateway" if tid == "openclaw" else ""), "ok")
        except (HermesConfigError, OpenClawConfigError, QueryError) as exc:
            self._ui.claude_ctrl.show_claude_message(exc.message, "error")
        finally:
            self._ui._applying_hookup = False

    def restore_hookup_default(self) -> None:
        tid, prov = self._current_target_and_provider()
        if tid not in GENERIC_HOOKUP_TARGET_IDS or getattr(self._ui, "_applying_hookup", False):
            return
        target, resolved = get_hookup_target(tid), self.resolve_path(tid)
        self._ui._applying_hookup = True
        try:
            label_p = str(resolved.config_path if isinstance(resolved, OpenClawPaths) else resolved)
            if not confirm_hookup_alert(self._ui, [f"目标文件：{label_p}", "仅移除 Token Plan Monitor 写入的 tpm-* 托管配置，保留其他用户设置与 OAuth 凭据。"], title=f"恢复 {target.display_name} 默认？"):
                self._ui.claude_ctrl.show_claude_message("已取消恢复", "neutral")
                return
            if not self._modal_context_valid(tid, prov):
                return
            backups = self._exec_restore(tid, resolved)
            self._refresh_target_pill(tid)
            self._ui.claude_ctrl.show_claude_message(f"已恢复 {target.display_name} 默认配置" + (f"（已备份 {backups[0].name}）" if backups else ""), "ok")
        except (HermesConfigError, OpenClawConfigError, QueryError) as exc:
            self._ui.claude_ctrl.show_claude_message(exc.message, "error")
        finally:
            self._ui._applying_hookup = False

    @staticmethod
    def _exec_restore(tid: str, resolved: Path | OpenClawPaths) -> tuple[Path, ...]:
        if tid == "hermes" and isinstance(resolved, Path):
            return (bp,) if (bp := hermes_cli.restore_hermes_default(resolved).backup_path) else ()
        assert isinstance(resolved, OpenClawPaths)
        return openclaw_cli.restore_openclaw_default(resolved).backup_paths
