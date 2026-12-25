#![deny(unsafe_op_in_unsafe_fn)]

//! Isolated Win32 / DWM / DIB / pure `dwrite.dll` FFI boundary for `tpm-win`.
//!
//! All GUI DLLs (`gdi32.dll`, `user32.dll`, `dwmapi.dll`, `dwrite.dll`) are
//! resolved lazily at runtime via `LoadLibraryW` / `GetProcAddress`, so the
//! zero-GUI `agent-hook` and `--self-check` fast paths never load them into
//! the process address space and never trigger static PE imports.

#[cfg(windows)]
pub mod clipboard;
#[cfg(windows)]
pub mod confirm_dialog;
#[cfg(windows)]
pub mod dib;
#[cfg(windows)]
mod dib_fallback;
#[cfg(windows)]
pub mod dwm;
#[cfg(windows)]
pub mod dwrite;
#[cfg(windows)]
mod dwrite_cache;
#[cfg(windows)]
pub mod dwrite_com;
#[cfg(windows)]
mod dwrite_grayscale;
#[cfg(windows)]
pub mod dwrite_renderer;
#[cfg(all(test, windows))]
mod dwrite_tests;
#[cfg(windows)]
pub mod dynload;
#[cfg(windows)]
pub mod dynload_ui;
#[cfg(windows)]
pub mod edit_host;
mod edit_host_util;
#[cfg(windows)]
pub mod events;
#[cfg(windows)]
pub mod file_dialog;
#[cfg(windows)]
pub mod metrics;
#[cfg(windows)]
pub mod startup;
#[cfg(windows)]
pub(crate) mod tray_extra;
#[cfg(windows)]
pub mod tray_sys;
#[cfg(windows)]
pub mod window;
#[cfg(windows)]
pub(crate) mod window_class;
#[cfg(windows)]
mod window_ops;
#[cfg(windows)]
mod window_proc;
#[cfg(windows)]
pub(crate) mod window_proc_nc;
#[cfg(windows)]
pub(crate) mod window_proc_paint;

#[cfg(windows)]
pub(crate) fn to_wide_nul(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// Convert `(r, g, b)` to Win32 `COLORREF` (`0x00BBGGRR`).
#[cfg(windows)]
pub const fn rgb_to_colorref(rgb: (u8, u8, u8)) -> u32 {
    (rgb.0 as u32) | ((rgb.1 as u32) << 8) | ((rgb.2 as u32) << 16)
}
