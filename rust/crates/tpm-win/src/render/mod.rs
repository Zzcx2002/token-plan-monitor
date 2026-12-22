#![forbid(unsafe_code)]

//! Pure CPU anti-aliased rendering layer (`tiny-skia` + `taffy` + 33 zero-GDI brand icons).
//! Zero `unsafe`, zero GPU DLLs, zero GDI objects.

pub mod brand_icons;
pub mod canvas;
pub mod icons;
pub mod menu_icons;
