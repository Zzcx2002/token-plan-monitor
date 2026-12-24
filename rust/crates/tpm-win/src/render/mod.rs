#![forbid(unsafe_code)]

//! Pure CPU anti-aliased rendering layer (`tiny-skia` + 33 zero-GDI brand icons).
//! Zero `unsafe`, zero GPU DLLs, zero GDI objects.

pub mod brand_icons;
mod brand_icons_scale;
pub mod canvas;
pub mod icons;
pub mod layout_kit;
mod layout_kit_draw;
pub mod menu_icons;
