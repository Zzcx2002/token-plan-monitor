#![forbid(unsafe_code)]

use super::*;

#[test]
fn shell_layout_and_hit_zones_match_frozen_spec() {
    assert_eq!(SIDE_NAV_SPEC.expanded_w, 184.0);
    assert_eq!(SIDE_NAV_SPEC.rail_w, 56.0);
    assert_eq!(SIDE_NAV_SPEC.auto_collapse_w, 800.0);
    assert_eq!(SIDE_NAV_SPEC.auto_restore_w, 840.0);
    let exp = ShellLayout::compute(920.0, 640.0, 184.0, 184.0, MainTab::Overview);
    assert_eq!(
        (exp.content_x, exp.content_w, exp.body_y, exp.clip_top),
        (200.0, 704.0, 32.0, 32.0)
    );
    let cb = exp.collapse_btn.unwrap_or([0.0; 4]);
    assert!(!exp.is_caption_dblclk_zone(cb[0] + 4.0, cb[1] + 4.0));
    assert!(!exp.is_caption_drag_zone(cb[0] + 4.0, cb[1] + 4.0, false));
    assert!(exp.is_caption_drag_zone(exp.pane_x + 40.0, 16.0, false));
    assert!(!exp.is_caption_drag_zone(exp.pane_x + 40.0, 16.0, true));
    assert!(!exp.is_caption_dblclk_zone(exp.caption_buttons_left() + 4.0, 16.0));
    assert_eq!(
        exp.hit_chrome_button(920.0 - 10.0, 16.0, 1.0),
        Some(HitAction::ChromeClose)
    );
    assert_eq!(
        exp.hit_chrome_button(920.0 - 60.0, 16.0, 1.0),
        Some(HitAction::ChromeMaximize)
    );
    assert_eq!(
        exp.hit_chrome_button(920.0 - 110.0, 16.0, 1.0),
        Some(HitAction::ChromeMinimize)
    );
    assert_eq!(exp.hit_chrome_button(920.0 - 160.0, 16.0, 1.0), None);

    let hk = ShellLayout::compute(640.0, 340.0, 56.0, 56.0, MainTab::Hookup);
    let st = ShellLayout::compute(640.0, 340.0, 56.0, 56.0, MainTab::Settings);
    assert_eq!(
        (hk.clip_top, st.clip_top, hk.content_w),
        (32.0, 78.0, 552.0)
    );
    assert!(nav_item_y(4, false) + SIDE_NAV_SPEC.item_h < footer_divider_y(340.0, false));
    assert!(nav_item_y(4, true) + SIDE_NAV_SPEC.item_h < footer_divider_y(340.0, true));
    for slot in 0..8u8 {
        if let Some(r) = focus_slot_rect(&hk, slot) {
            assert!(r[0] >= 8.0, "rail slot {slot} left edge {} < 8dp", r[0]);
        }
    }
    assert!(focus_slot_rect(&hk, 8).is_none());
    let narrow = ShellLayout::compute(420.0, 340.0, 56.0, 56.0, MainTab::Overview);
    assert!(narrow.caption_buttons_left() >= narrow.sidebar_w);
}

#[test]
fn rail_tooltip_width_has_bold_cjk_headroom() -> Result<(), &'static str> {
    use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
    use crate::main_window::sidebar_anim::SidebarState;
    use tpm_core::presentation::LIGHT_PALETTE;

    assert!(RAIL_LABELS.contains(&"Agent 接入"));
    assert!(RAIL_LABELS.contains(&"Token Plan Monitor"));
    for label in RAIL_LABELS {
        let est = estimate_text_width_dp(label, 11.0);
        let tw = rail_tooltip_width_dp(label, 348.0);
        let text_w = (tw - 14.0).max(20.0);
        assert!(
            (44.0..=348.0).contains(&tw),
            "{label}: tw={tw} out of bounds"
        );
        assert!(
            text_w >= est * 1.15 + 6.0,
            "{label}: text_w={text_w} < est*1.15+6 ({})",
            est * 1.15 + 6.0
        );
        assert_eq!(fit_dp(label, text_w, 11.0), label);
    }

    let mut pm = tiny_skia::Pixmap::new(760, 620).ok_or("Pixmap::new failed")?;
    let layout = ShellLayout::compute(760.0, 620.0, 56.0, 56.0, MainTab::Tokens);
    for idx in [3u8, 5u8] {
        let label = RAIL_LABELS[idx as usize];
        let est = estimate_text_width_dp(label, 11.0);
        let mut sb = SidebarState::new(true, 760.0);
        sb.on_rail_hover_enter(idx, false, true);
        let mut texts = Vec::new();
        let rt = crate::main_window::overlay::layout_rail_tooltip(&layout, &sb)
            .ok_or("missing rail tooltip layout")?;
        draw_rail_tooltip(&mut pm.as_mut(), &mut texts, &rt, 1.0, &LIGHT_PALETTE);
        let item = texts.first().ok_or("missing tooltip text item")?;
        assert_eq!(item.text, label);
        assert!(item.centered);
        assert!(
            item.max_w >= est * 1.15 + 6.0,
            "{label}: max_w={} < {}",
            item.max_w,
            est * 1.15 + 6.0
        );
    }
    Ok(())
}

#[test]
fn sidebar_size_snap_vs_discrete_spring_and_responsive_columns() {
    use crate::main_window::sidebar_anim::SidebarState;
    assert!(std::mem::size_of::<SidebarState>() <= 48);

    // Mid-spring discrete animation keeps animated width_dp; active resize snaps to target_w.
    let anim =
        ShellLayout::compute_with_resize(880.0, 640.0, 120.0, 184.0, MainTab::Overview, false);
    assert_eq!(anim.sidebar_w, 120.0);
    let snap =
        ShellLayout::compute_with_resize(880.0, 640.0, 120.0, 184.0, MainTab::Overview, true);
    assert_eq!(snap.sidebar_w, 184.0);
    assert_eq!(snap.content_x, 200.0);

    // Verify 920dp (cw=704) keeps 0px shift; 1280dp (cw=1064) and 1440dp (cw=1224) center cleanly.
    let cases = [
        (920.0_f32, 704.0_f32),
        (1280.0_f32, 1064.0_f32),
        (1440.0_f32, 1224.0_f32),
    ];
    for (win_w, cw) in cases {
        let sh = ShellLayout::compute(win_w, 640.0, 184.0, 184.0, MainTab::Settings);
        assert_eq!(sh.content_w, cw);
        let (sx, sw) = responsive_column(sh.content_x, sh.content_w, SETTINGS_MAX_W_DP);
        let (hx, hw) = responsive_column(sh.content_x, sh.content_w, HOOKUP_MAX_W_DP);
        let (dx, dw) = responsive_column(sh.content_x, sh.content_w, DASHBOARD_MAX_W_DP);
        if win_w == 920.0 {
            assert_eq!((sx, sw), (sh.content_x, 704.0));
            assert_eq!((hx, hw), (sh.content_x, 704.0));
            assert_eq!((dx, dw), (sh.content_x, 704.0));
        } else {
            assert_eq!(sw, SETTINGS_MAX_W_DP);
            assert!(((sx - sh.content_x) - (cw - SETTINGS_MAX_W_DP) * 0.5).abs() < 0.01);
            assert_eq!(hw, HOOKUP_MAX_W_DP);
            assert!(((hx - sh.content_x) - (cw - HOOKUP_MAX_W_DP) * 0.5).abs() < 0.01);
            assert_eq!(dw, cw.min(DASHBOARD_MAX_W_DP));
            assert_eq!(dx, sh.content_x);
        }
    }
}
