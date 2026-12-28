#![forbid(unsafe_code)]

//! Pure CPU anti-aliased rendering layer (`tiny-skia` + 33 zero-GDI brand icons).
//! Zero `unsafe`, zero GPU DLLs, zero GDI objects.

pub mod agent_phase_anim;
pub mod agent_row_grid;
pub mod app_icon;
pub mod brand_icons;
mod brand_icons_scale;
pub mod canvas;
pub mod canvas_chrome;
pub mod gradients;
pub mod icons;
pub mod layout_kit;
pub mod menu_icons;
pub mod surface_tokens;
