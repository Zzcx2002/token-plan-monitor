use super::*;
use crate::surfaces::menu::MenuAlign;
use crate::surfaces::menu_render::compute_menu_pos;

#[test]
fn mixed_dpi_menu_geometry_reclamps_within_work_area() {
    let work = (1920, 0, 3840, 1080);
    let anchor = (3830, 1060);
    let p1 = compute_menu_pos(anchor, (260, 380), work, MenuAlign::RightAbove);
    let p2 = compute_menu_pos(anchor, (520, 760), work, MenuAlign::RightAbove);
    assert_eq!(p1, (3570, 674));
    assert!(p2.0 + 520 <= work.2 - 6 && p2.1 + 760 <= work.3 - 6 && p2.1 >= work.1 + 6);
}

#[test]
fn menu_keyboard_nav_and_outer_ring_close() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut state = (*crate::state::fixture_view_state(true, false)).clone();
    state.is_refreshing = true;
    let mut menu = FluentMenuSurface::new(true)?;
    assert!(!menu.backing_allocated());
    menu.show_at(
        (400, 600),
        (0, 0, 1920, 1040),
        &state,
        true,
        true,
        &renderer,
        false,
        MenuAlign::RightAbove,
    )?;
    assert!(menu.is_visible());
    assert!(menu.backing_allocated());
    assert_eq!(menu.outer_ring_max_alpha(), Some(0));
    assert!(menu.shadow_pad_px() >= 10);
    assert!(menu.content_size_px().0 > 200);
    assert!((200.0..=280.0).contains(&menu.width_dp()));
    assert_eq!(menu.selected_action(), Some(MenuAction::SelectPlan(0)));
    menu.on_key(VK_END, &state, &renderer);
    assert_eq!(menu.selected_action(), Some(MenuAction::Exit));
    menu.on_key(VK_HOME, &state, &renderer);
    let act = menu.on_key(VK_SPACE, &state, &renderer);
    assert_eq!(act, Some(MenuAction::SelectPlan(0)));
    assert!(!menu.is_visible());
    assert!(!menu.backing_allocated());
    // G5: clicking outer shadow ring closes FluentMenu.
    menu.show_at(
        (400, 600),
        (0, 0, 1920, 1040),
        &state,
        true,
        true,
        &renderer,
        false,
        MenuAlign::RightAbove,
    )?;
    let _ = menu.on_click(1, 1);
    assert!(!menu.is_visible());
    Ok(())
}

#[test]
fn menu_fade_dpi_reanchor_mouse_leave_and_system_fallback() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut state = (*crate::state::fixture_view_state(false, false)).clone();
    state.theme_pref = "auto".to_string();
    let extra = state.accounts[0].clone();
    while state.accounts.len() < 5 {
        state.accounts.push(extra.clone());
    }
    let mut menu = FluentMenuSurface::new(false)?;
    menu.set_test_allow_motion(true);
    let rect = (400, 600, 420, 620);
    menu.show_at_rect(
        rect,
        (0, 0, 1920, 1040),
        &state,
        true,
        true,
        &renderer,
        false,
        MenuAlign::RightAbove,
    )?;
    assert_eq!(menu.last_anchor_rect(), rect);
    assert!(menu.anim_timer_armed());
    assert!(menu.items.iter().any(|e| matches!(
        e,
        MenuEntry::Item {
            action: MenuAction::SelectPlan(4),
            ..
        }
    )));
    assert!(menu.items.iter().any(|e| matches!(
        e,
        MenuEntry::Item {
            action: MenuAction::SetThemeSystem,
            indicator: crate::surfaces::menu::MenuIndicator::Radio(true),
            ..
        }
    )));
    menu.on_anim_timer();
    assert!(menu.fade_alpha() > 0.06);
    menu.on_dpi_changed(144, &state, &renderer);
    menu.on_mouse_leave(&state, &renderer);
    assert!(menu.selected_idx.is_none());
    menu.on_kill_focus();
    assert!(menu.is_fading_out());
    for _ in 0..12 {
        menu.on_anim_timer();
    }
    assert!(!menu.is_visible() && !menu.anim_timer_armed());
    Ok(())
}
