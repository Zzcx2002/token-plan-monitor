#![forbid(unsafe_code)]

//! Plan selector & hookup popup queue helpers extracted from `tab_overview.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::tab_overview::OverviewTabState;
use crate::render::brand_icons::BrandIconPool;
use crate::state::ViewState;

#[allow(clippy::too_many_arguments)]
pub(super) fn enqueue_overview_popups(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    use_plan_select: bool,
    eff_selected: Option<usize>,
    origin_x: f32,
    start_y: f32,
    plan_dd_y: f32,
    hookup_anchor_y: Option<f32>,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    if ov.plan_dropdown_open && use_plan_select {
        let opts: Vec<(String, bool, HitAction)> = state
            .accounts
            .iter()
            .enumerate()
            .map(|(i, acc)| {
                (
                    acc.name.clone(),
                    eff_selected == Some(i),
                    HitAction::SelectPlan(Some(i)),
                )
            })
            .collect();
        let brand_ids: Vec<&str> = state.accounts.iter().map(|a| a.brand_id.as_str()).collect();
        crate::main_window::overlay::enqueue_or_draw_select_popup(
            pm,
            texts,
            hits,
            origin_x + 82.0,
            plan_dd_y - 30.0,
            plan_dd_y,
            (content_w - 82.0).max(160.0),
            scale,
            &opts,
            Some((icons, is_dark, &brand_ids)),
            palette,
        );
    }

    if let Some(acc_idx) = ov.hookup_menu_for.filter(|&i| {
        state.accounts.get(i).is_some_and(|a| {
            !crate::main_window::settings::page_account::is_keyless_provider(&a.brand_id)
        })
    }) {
        let mut opts: Vec<(String, bool, HitAction)> = Vec::with_capacity(10);
        opts.push((
            "批量接入多个 Agent…".to_string(),
            false,
            HitAction::HookupMenuTarget(acc_idx, "batch".to_string()),
        ));
        for spec in tpm_core::hookup::targets::HOOKUP_TARGETS {
            opts.push((
                spec.display_name.to_string(),
                false,
                HitAction::HookupMenuTarget(acc_idx, spec.id.to_string()),
            ));
        }
        let anchor_y = hookup_anchor_y.unwrap_or(start_y + 32.0);
        crate::main_window::overlay::enqueue_or_draw_select_popup(
            pm,
            texts,
            hits,
            (origin_x + content_w - 178.0).max(origin_x),
            anchor_y - 26.0,
            anchor_y,
            176.0,
            scale,
            &opts,
            None,
            palette,
        );
    }
}
