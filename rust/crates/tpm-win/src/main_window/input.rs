#![forbid(unsafe_code)]

//! Unified keyboard & focus FSM for Wave R9 (`main_window/input.rs`).
//! Mouse handlers stay in `body_clip.rs` (zero thin wrappers).

use crate::main_window::MainWindowSurface;
use crate::state_m3::MainTab;
use crate::win32_sys::edit_host::{is_ctrl_down, is_shift_down};

pub(crate) const VK_TAB: u16 = 0x09;
pub(crate) const VK_RETURN: u16 = 0x0D;
pub(crate) const VK_ESCAPE: u16 = 0x1B;
pub(crate) const VK_SPACE: u16 = 0x20;
pub(crate) const VK_END: u16 = 0x23;
pub(crate) const VK_HOME: u16 = 0x24;
pub(crate) const VK_UP: u16 = 0x26;
pub(crate) const VK_DOWN: u16 = 0x28;
pub(crate) const VK_B: u16 = 0x42;
pub(crate) const VK_R: u16 = 0x52;
pub(crate) const VK_F5: u16 = 0x74;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum FocusZone {
    None,
    Sidebar,
    Content(usize),
    Edit(usize),
}

/// Resolve the content-area `HitRegion` index to highlight with a focus ring.
/// Strictly returns `None` when focus is in `Edit` or any native Win32 `EDIT` is focused (`P1-WIN-02`).
pub(crate) fn active_content_focus_hit_idx(
    focus_zone: FocusZone,
    focused_edit_id: Option<u16>,
    hits: &[crate::main_window::controls::HitRegion],
) -> Option<usize> {
    if focused_edit_id.is_some() {
        return None;
    }
    match focus_zone {
        FocusZone::Content(idx) => content_focusable_hit_indices(hits).get(idx).copied(),
        FocusZone::None | FocusZone::Sidebar | FocusZone::Edit(_) => None,
    }
}

/// Indices of interactive content-area hit regions (excludes chrome, sidebar, and scrollbar).
pub(crate) fn content_focusable_hit_indices(
    hits: &[crate::main_window::controls::HitRegion],
) -> Vec<usize> {
    use crate::main_window::controls::HitAction as A;
    hits.iter()
        .enumerate()
        .filter(|(_, h)| {
            h.w > 1.0
                && h.h > 1.0
                && !matches!(
                    h.action,
                    A::None
                        | A::ChromeMinimize
                        | A::ChromeMaximize
                        | A::ChromeClose
                        | A::ChromeTheme
                        | A::ToggleSidebar
                        | A::OpenAboutPrefs
                        | A::SwitchTab(_)
                        | A::ScrollbarTrack
                )
        })
        .map(|(i, _)| i)
        .collect()
}

/// Number of keyboard-focusable sidebar slots (`0..=4` nav, `5` toggle, `6` refresh, `7` theme, `8` version).
pub(crate) const fn sidebar_slot_count(collapsed: bool) -> u8 {
    if collapsed {
        8
    } else {
        9
    }
}

fn active_tab_slot(tab: MainTab) -> u8 {
    MainTab::ALL.iter().position(|t| *t == tab).unwrap_or(0) as u8
}

fn focus_parent_for_sidebar(mw: &mut MainWindowSurface) {
    if !crate::win32_sys::window::no_activate_test_mode() {
        mw.win.focus();
    }
}

fn try_focus_edit_at(mw: &mut MainWindowSurface, target_idx: usize) -> bool {
    if !matches!(mw.active_tab, MainTab::Settings | MainTab::Hookup) {
        return false;
    }
    let Some(target) = mw.edits_buf.get(target_idx).map(|s| (s.id, s.visible)) else {
        return false;
    };
    let (id, visible) = target;
    if mw.edit_host.focus_field(id) {
        mw.focus_zone = FocusZone::Edit(target_idx);
        return true;
    }
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    let vp_top = mw.shell_layout().clip_top;
    if mw.scroll_edit_into_view(id, vp_top, scale) || visible {
        mw.settings.pending_focus_field = Some(id);
        mw.focus_zone = FocusZone::Edit(target_idx);
        return true;
    }
    false
}

fn try_focus_edge_edit(mw: &mut MainWindowSurface, backwards: bool) -> bool {
    if mw.edits_buf.is_empty() {
        return false;
    }
    let idx = if backwards { mw.edits_buf.len() - 1 } else { 0 };
    try_focus_edit_at(mw, idx)
}

pub(crate) fn handle_tab_key(mw: &mut MainWindowSurface, backwards: bool) -> bool {
    let count = sidebar_slot_count(mw.sidebar.effective_collapsed());
    let last_slot = count.saturating_sub(1);
    let has_edit_tab = matches!(mw.active_tab, MainTab::Settings | MainTab::Hookup);
    let content_hits = content_focusable_hit_indices(&mw.hits);

    if has_edit_tab && !mw.edits_buf.is_empty() {
        let focused_id = mw.edit_host.focused_field_id();
        let edit_pos = focused_id
            .and_then(|id| mw.edits_buf.iter().position(|s| s.id == id))
            .or_else(|| match mw.focus_zone {
                FocusZone::Edit(p) => Some(p.min(mw.edits_buf.len() - 1)),
                _ => None,
            });
        if let Some(pos) = edit_pos {
            if backwards {
                if pos > 0 && try_focus_edit_at(mw, pos - 1) {
                    return true;
                }
                focus_parent_for_sidebar(mw);
                if !content_hits.is_empty() {
                    mw.focus_zone = FocusZone::Content(content_hits.len() - 1);
                } else {
                    mw.focus_zone = FocusZone::Sidebar;
                    mw.sidebar.focus_slot = last_slot;
                }
                return true;
            }
            if pos + 1 < mw.edits_buf.len() && try_focus_edit_at(mw, pos + 1) {
                return true;
            }
            focus_parent_for_sidebar(mw);
            mw.focus_zone = FocusZone::Sidebar;
            mw.sidebar.focus_slot = 0;
            return true;
        }
    }

    match mw.focus_zone {
        FocusZone::None => {
            mw.focus_zone = FocusZone::Sidebar;
            mw.sidebar.focus_slot = if backwards {
                last_slot
            } else {
                active_tab_slot(mw.active_tab)
            };
            true
        }
        FocusZone::Sidebar => {
            let slot = mw.sidebar.focus_slot.min(last_slot);
            if backwards {
                if slot == 0 {
                    if !try_focus_edge_edit(mw, true) {
                        if !content_hits.is_empty() {
                            mw.focus_zone = FocusZone::Content(content_hits.len() - 1);
                        } else {
                            mw.sidebar.focus_slot = last_slot;
                        }
                    }
                } else {
                    mw.sidebar.focus_slot = slot - 1;
                }
            } else if slot >= last_slot {
                if !content_hits.is_empty() {
                    mw.focus_zone = FocusZone::Content(0);
                } else if !try_focus_edge_edit(mw, false) {
                    mw.sidebar.focus_slot = 0;
                }
            } else {
                mw.sidebar.focus_slot = slot + 1;
            }
            true
        }
        FocusZone::Content(idx) => {
            if backwards {
                if idx > 0 && !content_hits.is_empty() {
                    mw.focus_zone = FocusZone::Content((idx - 1).min(content_hits.len() - 1));
                } else {
                    mw.focus_zone = FocusZone::Sidebar;
                    mw.sidebar.focus_slot = last_slot;
                }
            } else if idx + 1 < content_hits.len() {
                mw.focus_zone = FocusZone::Content(idx + 1);
            } else if !try_focus_edge_edit(mw, false) {
                mw.focus_zone = FocusZone::Sidebar;
                mw.sidebar.focus_slot = 0;
            }
            true
        }
        FocusZone::Edit(_) => {
            focus_parent_for_sidebar(mw);
            if !content_hits.is_empty() {
                mw.focus_zone =
                    FocusZone::Content(if backwards { content_hits.len() - 1 } else { 0 });
            } else {
                mw.focus_zone = FocusZone::Sidebar;
                mw.sidebar.focus_slot = active_tab_slot(mw.active_tab);
            }
            true
        }
    }
}

fn activate_sidebar_slot(mw: &mut MainWindowSurface) -> bool {
    let count = sidebar_slot_count(mw.sidebar.effective_collapsed());
    let slot = mw.sidebar.focus_slot.min(count.saturating_sub(1));
    match slot {
        0..=4 => {
            if let Some(&tab) = MainTab::ALL.get(slot as usize) {
                mw.pending_hotkey_tab = Some(tab);
            }
        }
        5 => {
            mw.toggle_sidebar_user();
        }
        6 => {
            mw.pending_hotkey_refresh = true;
        }
        7 => {
            mw.pending_hotkey_toggle_theme = true;
        }
        8 => {
            mw.settings.active_subtab = 2;
            mw.pending_scroll_to_bottom = true;
            mw.pending_hotkey_tab = Some(MainTab::Settings);
        }
        _ => return false,
    }
    true
}

/// Complete keyboard & focus FSM for `MainWindowSurface`.
pub(crate) fn handle_key_down(mw: &mut MainWindowSurface, vk: u16) -> bool {
    // Layered Esc priority: Vault confirm bar -> Hookup confirm card -> Hookup drawer ->
    // Hookup model dropdown -> generic dropdown -> hide window.
    if vk == VK_ESCAPE {
        if mw.settings.vault_status.pending_clear_slot.is_some() {
            mw.settings.vault_status.cancel_clear();
            return true;
        }
        if mw.settings.hookup_confirm.is_some() {
            mw.settings.hookup_confirm = None;
            mw.settings.hookup_feedback = Some(("已取消操作".to_string(), false));
            return true;
        }
        if mw.settings.hookup_batch.expanded_drawer_cli.is_some() {
            mw.settings.hookup_batch.expanded_drawer_cli = None;
            return true;
        }
        if mw.settings.hookup_model_dropdown_open {
            mw.settings.set_hookup_model_dropdown(false);
            mw.settings.reset_hookup_dd_scroll();
            return true;
        }
        if mw.close_any_dropdown() {
            return true;
        }
        mw.hide();
        return false;
    }

    let ctrl_down = is_ctrl_down();
    if vk == VK_F5 || (ctrl_down && vk == VK_R) {
        mw.pending_hotkey_refresh = true;
        return true;
    }
    if ctrl_down && vk == VK_B {
        mw.toggle_sidebar_user();
        return true;
    }
    if ctrl_down && (0x31..=0x35).contains(&vk) {
        let idx = (vk - 0x31) as usize;
        if let Some(&tab) = MainTab::ALL.get(idx) {
            mw.sidebar.focus_slot = idx as u8;
            mw.pending_hotkey_tab = Some(tab);
            return true;
        }
    }

    if vk == VK_TAB {
        return handle_tab_key(mw, is_shift_down());
    }

    if vk == VK_RETURN
        && mw.edit_host.focused_field_id() == Some(crate::main_window::settings::EDIT_HOOK_BASE_URL)
    {
        let _ = mw
            .settings
            .on_edit_blur(crate::main_window::settings::EDIT_HOOK_BASE_URL);
        return true;
    }

    if mw.edit_host.focused_field_id().is_none() {
        let count = sidebar_slot_count(mw.sidebar.effective_collapsed());
        let last_slot = count.saturating_sub(1);
        let in_content_or_edit =
            matches!(mw.focus_zone, FocusZone::Content(_) | FocusZone::Edit(_));
        match vk {
            VK_UP if !in_content_or_edit => {
                mw.focus_zone = FocusZone::Sidebar;
                let cur = mw.sidebar.focus_slot.min(last_slot);
                mw.sidebar.focus_slot = if cur == 0 { last_slot } else { cur - 1 };
                return true;
            }
            VK_DOWN if !in_content_or_edit => {
                mw.focus_zone = FocusZone::Sidebar;
                let cur = mw.sidebar.focus_slot.min(last_slot);
                mw.sidebar.focus_slot = if cur >= last_slot { 0 } else { cur + 1 };
                return true;
            }
            VK_HOME if !in_content_or_edit => {
                mw.focus_zone = FocusZone::Sidebar;
                mw.sidebar.focus_slot = 0;
                return true;
            }
            VK_END if !in_content_or_edit => {
                mw.focus_zone = FocusZone::Sidebar;
                mw.sidebar.focus_slot = last_slot;
                return true;
            }
            VK_RETURN | VK_SPACE if mw.focus_zone == FocusZone::Sidebar => {
                return activate_sidebar_slot(mw);
            }
            VK_RETURN | VK_SPACE => {
                if let FocusZone::Content(idx) = mw.focus_zone {
                    let indices = content_focusable_hit_indices(&mw.hits);
                    if let Some(&hit_i) = indices.get(idx) {
                        mw.pending_key_action = Some(mw.hits[hit_i].action.clone());
                        return true;
                    }
                }
            }
            _ => {}
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::settings::page_hookup_confirm::{
        HookupApplyConfirmState, HookupConfirmState,
    };
    use std::path::PathBuf;

    fn dummy_confirm() -> HookupConfirmState {
        HookupConfirmState::Apply(Box::new(HookupApplyConfirmState {
            cli_target: "claude",
            cli_label: "Claude Code",
            resolved_path: PathBuf::from("C:\\demo\\settings.json"),
            will_create: false,
            expected_digest: String::new(),
            expected_auth_digest: None,
            expected_models_digest: None,
            protocol_label: "Anthropic",
            canonical_base_url: "https://example.invalid".to_string(),
            billing_attribution: "套餐抵扣",
            old_model: None,
            new_model: "m".to_string(),
            masked_key: "sk-•••".to_string(),
            key_source_note: "",
            backup_policy: "",
            is_personal_data_auth: false,
            out_of_allowlist: false,
            base_url_verified: true,
            hard_blocked_reason: None,
            interactive_checked: false,
            out_of_allowlist_checked: false,
            unofficial_domain_checked: false,
            in_progress: false,
            eff_provider: String::new(),
            eff_api_mode: String::new(),
            eff_auth_style: String::new(),
            eff_env_key: String::new(),
            eff_reasoning_effort: String::new(),
            eff_subagent_model: String::new(),
            eff_auto_mode_model: String::new(),
            eff_openclaw_agent_id: String::new(),
            save_inference_key: false,
        }))
    }

    #[test]
    fn esc_priority_and_sidebar_keyboard_fsm() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut mw = MainWindowSurface::new(40, 40, None, true)?;
        mw.active_tab = MainTab::Hookup;
        mw.settings.hookup_confirm = Some(dummy_confirm());
        mw.settings.hookup_model_dropdown_open = true;
        mw.tokens.model_dropdown_open = true;

        assert!(handle_key_down(&mut mw, VK_ESCAPE));
        assert!(mw.settings.hookup_confirm.is_none());
        assert!(mw.settings.hookup_model_dropdown_open);
        assert!(handle_key_down(&mut mw, VK_ESCAPE));
        assert!(!mw.settings.hookup_model_dropdown_open);
        assert!(mw.tokens.model_dropdown_open);
        assert!(handle_key_down(&mut mw, VK_ESCAPE));
        assert!(!mw.tokens.model_dropdown_open);
        // Esc from a non-Hookup tab must also close `hookup_model_dropdown_open`.
        mw.active_tab = MainTab::Overview;
        mw.settings.hookup_model_dropdown_open = true;
        assert!(handle_key_down(&mut mw, VK_ESCAPE));
        assert!(!mw.settings.hookup_model_dropdown_open);
        assert!(!handle_key_down(&mut mw, VK_ESCAPE));

        // Arrows, Home, End, Enter/Space, and Tab cycling with zero traps.
        assert!(handle_key_down(&mut mw, VK_HOME));
        assert_eq!(
            (mw.focus_zone, mw.sidebar.focus_slot),
            (FocusZone::Sidebar, 0)
        );
        assert!(handle_key_down(&mut mw, VK_DOWN));
        assert_eq!(mw.sidebar.focus_slot, 1);
        assert!(handle_key_down(&mut mw, VK_END));
        assert_eq!(mw.sidebar.focus_slot, 8);
        assert!(handle_key_down(&mut mw, VK_RETURN));
        assert_eq!(mw.take_hotkey_tab(), Some(MainTab::Settings));
        assert_eq!(mw.settings.active_subtab, 2);
        assert!(mw.pending_scroll_to_bottom);
        mw.pending_scroll_to_bottom = false;

        mw.sidebar.focus_slot = 7;
        assert!(handle_key_down(&mut mw, VK_SPACE));
        assert!(mw.take_hotkey_toggle_theme());

        // Focus slot clamped cleanly when toggling from expanded (slot 8) to rail (max 7).
        mw.sidebar.focus_slot = 8;
        mw.toggle_sidebar_user();
        assert!(mw.sidebar.effective_collapsed());
        assert_eq!(mw.sidebar.focus_slot, 7);
        assert!(handle_key_down(&mut mw, VK_TAB));
        assert_eq!(mw.sidebar.focus_slot, 0);
        mw.hide();
        Ok(())
    }
}
