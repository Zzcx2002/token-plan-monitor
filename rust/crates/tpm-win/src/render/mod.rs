#![forbid(unsafe_code)]

//! Pure CPU anti-aliased rendering layer (`tiny-skia` + 48 zero-GDI brand icons).
//! Zero `unsafe`, zero GPU DLLs, zero GDI objects.

pub mod agent_phase_anim;
pub mod agent_row_grid;
pub mod app_icon;
pub mod brand_icons;
mod brand_icons_scale;
pub mod canvas;
pub(crate) mod canvas_card_fast;
pub mod canvas_chrome;
pub mod gradients;
// `icons::draw_branch_rail` is still used by `bench_scenes.rs` (`bench-harness`); keep `icons.rs` 0 diff.
#[cfg_attr(not(feature = "bench-harness"), allow(dead_code))]
pub mod icons;
pub mod layout_kit;
pub mod menu_icons;
pub mod palette_presets;
pub mod remote_pill;
pub mod surface_tokens;
pub mod tier_badge;
pub(crate) mod tiny_lowp;
