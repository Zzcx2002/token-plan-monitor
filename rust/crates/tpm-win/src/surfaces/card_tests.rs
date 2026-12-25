#![forbid(unsafe_code)]

use super::*;
use crate::state::{fixture_view_state, CardPlanMode, CardStyle, CardTabMode};

#[test]
fn card_chrome_alignment_no_ghost_footer_and_hover_reset() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut card = DesktopCardSurface::new(80, 80, 384, 168, true, true)?;
    let mut state = (*fixture_view_state(true, false)).clone();
    card.show(&state, &renderer)?;
    assert!(card.backing_allocated() && card.has_live_pager() == (state.accounts.len() > 1));
    state.card_style = CardStyle::Ring;
    card.render(&state, &renderer)?;
    state.card_plan_mode = CardPlanMode::Stacked;
    card.render(&state, &renderer)?;
    assert!(!card.has_live_pager());
    state.card_tab_mode = CardTabMode::Metered;
    card.render(&state, &renderer)?;
    let (s, sc) = (card.scale, card.scale);
    let px = move |v: f64| (v * sc).round() as i32;
    let g = card_chrome_layout(card.width_dp, card.height_dp, s);
    let h = |x, y| card.hit_test(px(x), px(y));
    assert_eq!(h(g.theme_left + 4.0, 14.0), CardHitAction::ThemeToggle);
    assert_eq!(h(14.0, 14.0), CardHitAction::Refresh);
    assert_eq!(h(card.width_dp - 2.0, 12.0), CardHitAction::None);
    assert_eq!(h(card.width_dp - 8.0, 12.0), CardHitAction::ThemeToggle);
    assert!(card.set_hover(px(14.0), px(14.0)) && card.clear_hover());
    card.on_size(px(280.0), px(140.0), &state, &renderer);
    assert!((card.width_dp - 280.0).abs() < 2.0);
    card.on_size(px(620.0), px(260.0), &state, &renderer);
    assert!(card.width_dp > 400.0 && card.height_dp > 180.0);
    state.agents.clear();
    card.render(&state, &renderer)?;
    assert_ne!(
        card.hit_test(px(60.0), px(g.footer_top + 6.0)),
        CardHitAction::AgentFooter
    );
    card.hide();
    assert!(!card.is_visible() && !card.backing_allocated());
    assert!(card.min_track_cache.get().is_none());
    let _ = card.sync_min_track_for_state(&state);
    let old = card.min_track_cache.get().map(|c| c.2);
    if let Some((m, a, _, mw, mh, w)) = card.min_track_cache.get() {
        let stale = 2.0_f64.to_bits();
        card.min_track_cache.set(Some((m, a, stale, mw, mh, w)));
    }
    let _ = card.sync_min_track_for_state(&state);
    assert_eq!(card.min_track_cache.get().map(|c| c.2), old);
    card.invalidate_min_track_cache();
    assert!(card.min_track_cache.get().is_none());
    Ok(())
}
