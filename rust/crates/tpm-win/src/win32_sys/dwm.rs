//! Win11 DWM chrome (`DWMWCP_ROUND`, border color, dark mode, shadow margins)
//! and PerMonitorV2 DPI / animation preference queries.

use std::ffi::c_void;
use std::sync::OnceLock;

use super::dynload::{dwmapi, user32, Hwnd, Margins};
use super::rgb_to_colorref;

const DWMWA_NCRENDERING_POLICY: u32 = 2;
const DWMWA_USE_IMMERSIVE_DARK_MODE: u32 = 20;
const DWMWA_WINDOW_CORNER_PREFERENCE: u32 = 33;
const DWMWA_BORDER_COLOR: u32 = 34;
pub const DWMWA_CAPTION_COLOR: u32 = 35;

const DWMNCRP_ENABLED: u32 = 2;
const DWMWCP_ROUND: u32 = 2;
const DWMWCP_ROUNDSMALL: u32 = 3;

const SPI_GETHIGHCONTRAST: u32 = 0x0042;
const HCF_HIGHCONTRASTON: u32 = 0x0000_0001;
const SPI_GETCLIENTAREAANIMATION: u32 = 0x1042;
const DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2: isize = -4;

#[repr(C)]
struct HighContrastW {
    cb_size: u32,
    dw_flags: u32,
    lpsz_default_scheme: *mut u16,
}

#[repr(C)]
struct RtlOsVersionInfoW {
    dw_os_version_info_size: u32,
    dw_major_version: u32,
    dw_minor_version: u32,
    dw_build_number: u32,
    dw_platform_id: u32,
    sz_csd_version: [u16; 128],
}

#[link(name = "ntdll")]
extern "system" {
    fn RtlGetVersion(lp_version_information: *mut RtlOsVersionInfoW) -> i32;
}

static IS_WIN11: OnceLock<bool> = OnceLock::new();

/// True when running on Windows 11 (build >= 22000).
pub fn is_windows_11() -> bool {
    *IS_WIN11.get_or_init(|| {
        // SAFETY: `RtlOsVersionInfoW` is plain-old-data and zeroed with exact struct size.
        let mut info = unsafe { std::mem::zeroed::<RtlOsVersionInfoW>() };
        info.dw_os_version_info_size = std::mem::size_of::<RtlOsVersionInfoW>() as u32;
        // SAFETY: `info` points to a valid initialized `RtlOsVersionInfoW`.
        let status = unsafe { RtlGetVersion(&mut info) };
        status >= 0 && info.dw_major_version >= 10 && info.dw_build_number >= 22000
    })
}

/// Enable `PerMonitorV2` DPI awareness dynamically (supplements embedded manifest).
pub fn enable_per_monitor_v2_dpi() {
    if let Some(u) = user32() {
        if let Some(set_ctx) = u.set_process_dpi_awareness_context {
            // SAFETY: Calling standard Win32 DPI awareness opt-in before creating windows.
            unsafe {
                let _ = set_ctx(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            }
        }
    }
}

/// Rate-limit log unexpected DWM HRESULTs while ignoring `S_OK` and `E_INVALIDARG` (Win10).
fn log_dwm_hr(key: &'static str, op: &str, hr: i32) {
    const E_INVALIDARG: i32 = 0x8007_0057u32 as i32;
    if hr != 0 && hr != E_INVALIDARG {
        crate::logging::log_warn_rate_limited(
            "dwm",
            key,
            std::time::Duration::from_secs(30),
            &format!("{op} failed: hr=0x{hr:08X}"),
        );
    }
}

/// Apply Track 2 DWM window chrome for opaque windows (never sets `SetWindowRgn` or `WS_EX_LAYERED`).
pub fn apply_window_chrome(
    hwnd: Hwnd,
    is_dark: bool,
    surface_rgb: (u8, u8, u8),
    border_rgb: (u8, u8, u8),
    small_round: bool,
) {
    let Some(dwm) = dwmapi() else {
        return;
    };
    let ncrp: u32 = DWMNCRP_ENABLED;
    let dark: i32 = i32::from(is_dark);
    // `MARGINS { 0, 0, 0, 1 }` avoids a 1px top DWM line while preserving Win11 `DWMWCP_ROUND`
    // four-sided soft drop shadow without breaking opaque `BitBlt`.
    let margins = Margins {
        cx_left_width: 0,
        cx_right_width: 0,
        cy_top_height: 0,
        cy_bottom_height: 1,
    };
    // SAFETY: All stack values outlive the synchronous `DwmSetWindowAttribute` /
    // `DwmExtendFrameIntoClientArea` calls on valid `hwnd`.
    unsafe {
        let _ = (dwm.set_window_attribute)(
            hwnd,
            DWMWA_NCRENDERING_POLICY,
            (&ncrp as *const u32).cast::<c_void>(),
            std::mem::size_of::<u32>() as u32,
        );
        let _ = (dwm.set_window_attribute)(
            hwnd,
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            (&dark as *const i32).cast::<c_void>(),
            std::mem::size_of::<i32>() as u32,
        );
        if is_windows_11() {
            let corner: u32 = if small_round {
                DWMWCP_ROUNDSMALL
            } else {
                DWMWCP_ROUND
            };
            let hr_corner = (dwm.set_window_attribute)(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                (&corner as *const u32).cast::<c_void>(),
                std::mem::size_of::<u32>() as u32,
            );
            log_dwm_hr(
                "corner_pref",
                "DwmSetWindowAttribute(DWMWCP_ROUND)",
                hr_corner,
            );
            let border = rgb_to_colorref(border_rgb);
            let hr_border = (dwm.set_window_attribute)(
                hwnd,
                DWMWA_BORDER_COLOR,
                (&border as *const u32).cast::<c_void>(),
                std::mem::size_of::<u32>() as u32,
            );
            log_dwm_hr(
                "border_color",
                "DwmSetWindowAttribute(DWMWA_BORDER_COLOR)",
                hr_border,
            );
            let _ = set_caption_color(hwnd, surface_rgb);
        }
        let hr_ext = (dwm.extend_frame_into_client_area)(hwnd, &margins);
        log_dwm_hr("extend_frame", "DwmExtendFrameIntoClientArea", hr_ext);
    }
}

/// Set write-only `DWMWA_CAPTION_COLOR (35)` on Win11 (`0x00BBGGRR`).
/// Gracefully ignores `E_INVALIDARG (0x80070057)` on older builds; logs any other error.
pub fn set_caption_color(hwnd: Hwnd, surface_rgb: (u8, u8, u8)) -> i32 {
    if !is_windows_11() {
        return 0;
    }
    let Some(dwm) = dwmapi() else {
        return 0;
    };
    let color = rgb_to_colorref(surface_rgb);
    // SAFETY: `color` outlives the synchronous `DwmSetWindowAttribute` call on valid `hwnd`.
    let hr = unsafe {
        (dwm.set_window_attribute)(
            hwnd,
            DWMWA_CAPTION_COLOR,
            (&color as *const u32).cast::<c_void>(),
            std::mem::size_of::<u32>() as u32,
        )
    };
    log_dwm_hr(
        "caption_color",
        "DwmSetWindowAttribute(DWMWA_CAPTION_COLOR)",
        hr,
    );
    hr
}

/// Dynamically update `DWMWA_BORDER_COLOR` (Win11 build >= 22000).
#[allow(dead_code)]
pub fn update_border_color(hwnd: Hwnd, border_rgb: (u8, u8, u8)) {
    if !is_windows_11() {
        return;
    }
    let Some(dwm) = dwmapi() else {
        return;
    };
    let color = rgb_to_colorref(border_rgb);
    // SAFETY: `color` is valid for the duration of `DwmSetWindowAttribute`.
    unsafe {
        let _ = (dwm.set_window_attribute)(
            hwnd,
            DWMWA_BORDER_COLOR,
            (&color as *const u32).cast::<c_void>(),
            std::mem::size_of::<u32>() as u32,
        );
    }
}

#[cfg(feature = "bench-harness")]
fn parse_sim_dpi(raw: Option<&str>) -> Option<u32> {
    raw.and_then(|s| s.trim().parse::<u32>().ok())
        .filter(|dpi| (48..=768).contains(dpi))
}

#[cfg(feature = "bench-harness")]
fn sim_dpi_override() -> Option<u32> {
    static SIM_DPI: std::sync::OnceLock<Option<u32>> = std::sync::OnceLock::new();
    *SIM_DPI.get_or_init(|| parse_sim_dpi(std::env::var("TPM_SIM_DPI").ok().as_deref()))
}

/// Query effective DPI for `hwnd` (`96` fallback).
pub fn dpi_for_window(hwnd: Hwnd) -> u32 {
    #[cfg(feature = "bench-harness")]
    if let Some(dpi) = sim_dpi_override() {
        return dpi;
    }
    if let Some(u) = user32() {
        if let Some(get_dpi) = u.get_dpi_for_window {
            // SAFETY: Valid `hwnd` passed to Win32 `GetDpiForWindow`.
            let dpi = unsafe { get_dpi(hwnd) };
            if dpi >= 48 {
                return dpi;
            }
        }
    }
    96
}

/// Return clamped DPI scale factor (`>= 0.75`).
pub fn dpi_scale_for_window(hwnd: Hwnd) -> f64 {
    (dpi_for_window(hwnd) as f64 / 96.0).max(0.75)
}

/// Query OS animation setting (`SPI_GETCLIENTAREAANIMATION = 0x1042`).
pub fn client_area_animations_enabled() -> bool {
    let Some(u) = user32() else {
        return true;
    };
    let mut enabled: i32 = 1;
    // SAFETY: `enabled` is a valid mutable `i32` output buffer for `SPI_GETCLIENTAREAANIMATION`.
    let ok = unsafe {
        (u.system_parameters_info_w)(
            SPI_GETCLIENTAREAANIMATION,
            0,
            (&mut enabled as *mut i32).cast::<c_void>(),
            0,
        )
    };
    if ok == 0 {
        true
    } else {
        enabled != 0
    }
}

/// Query OS high-contrast setting (`SPI_GETHIGHCONTRAST = 0x0042`).
pub fn os_high_contrast_enabled() -> bool {
    let Some(u) = user32() else {
        return false;
    };
    let mut hc = HighContrastW {
        cb_size: std::mem::size_of::<HighContrastW>() as u32,
        dw_flags: 0,
        lpsz_default_scheme: std::ptr::null_mut(),
    };
    // SAFETY: `hc` is initialized with exact `cb_size` for `SPI_GETHIGHCONTRAST`.
    let ok = unsafe {
        (u.system_parameters_info_w)(
            SPI_GETHIGHCONTRAST,
            hc.cb_size,
            (&mut hc as *mut HighContrastW).cast::<c_void>(),
            0,
        )
    };
    ok != 0 && (hc.dw_flags & HCF_HIGHCONTRASTON) != 0
}

/// Query OS transparency setting (`EnableTransparency` registry DWORD; defaults to `true`).
pub fn os_transparency_enabled() -> bool {
    super::tray_sys::read_system_transparency_enabled().unwrap_or(true)
}

/// Query effective DPI (`MDT_EFFECTIVE_DPI = 0`) of the monitor containing `(x, y)`.
pub fn monitor_dpi_for_point(x: i32, y: i32) -> u32 {
    type GetDpiForMonitorFn =
        unsafe extern "system" fn(*mut std::ffi::c_void, u32, *mut u32, *mut u32) -> i32;
    let Some(u) = super::dynload_ui::user32_ui() else {
        return 96;
    };
    // SAFETY: Standard nearest-monitor handle lookup (`MONITOR_DEFAULTTONEAREST = 2`).
    let hmon = unsafe { (u.monitor_from_point)(super::dynload::Point { x, y }, 2) };
    if hmon.is_null() {
        return 96;
    }
    if let Some(m) = super::dynload::load_lib("shcore.dll") {
        // SAFETY: Exact Win32 `shcore!GetDpiForMonitor` signature; falls back to `96`.
        let func: Option<GetDpiForMonitorFn> =
            unsafe { super::dynload::load_sym(m, b"GetDpiForMonitor\0") };
        if let Some(f) = func {
            let (mut dx, mut dy) = (0u32, 0u32);
            // SAFETY: Valid `hmon` and output pointers; `MDT_EFFECTIVE_DPI = 0`.
            if unsafe { f(hmon, 0, &mut dx, &mut dy) } == 0 && dx >= 48 {
                return dx;
            }
        }
    }
    96
}

#[cfg(test)]
mod hc_layout_tests {
    #[test]
    fn high_contrast_w_layout_and_safe_queries() {
        #[cfg(target_pointer_width = "64")]
        assert_eq!(std::mem::size_of::<super::HighContrastW>(), 16);
        let _ = super::os_high_contrast_enabled();
        let _ = super::os_transparency_enabled();
    }
}

#[cfg(all(test, feature = "bench-harness"))]
mod sim_dpi_tests {
    #[test]
    fn tpm_sim_dpi_parses_valid_range_only() {
        assert_eq!(super::parse_sim_dpi(Some("96")), Some(96));
        assert_eq!(super::parse_sim_dpi(Some("192")), Some(192));
        assert_eq!(super::parse_sim_dpi(Some(" 144 ")), Some(144));
        assert_eq!(super::parse_sim_dpi(Some("48")), Some(48));
        assert_eq!(super::parse_sim_dpi(Some("768")), Some(768));
        assert_eq!(super::parse_sim_dpi(Some("47")), None);
        assert_eq!(super::parse_sim_dpi(Some("769")), None);
        assert_eq!(super::parse_sim_dpi(Some("abc")), None);
        assert_eq!(super::parse_sim_dpi(Some("")), None);
        assert_eq!(super::parse_sim_dpi(None), None);
    }
}
