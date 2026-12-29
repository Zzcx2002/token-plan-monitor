#![cfg_attr(not(any(test, feature = "bench-harness")), allow(dead_code))]
//! Lazy runtime DLL loader keeping zero GUI DLLs in the PE static import table.

use std::ffi::{c_char, c_void};
use std::sync::OnceLock;

use super::to_wide_nul;

pub type Bool = i32;
pub type Hresult = i32;
pub type Handle = *mut c_void;
pub type Hwnd = *mut c_void;
pub type Hdc = *mut c_void;
pub type Hbitmap = *mut c_void;
pub type Hgdiobj = *mut c_void;
pub type Hfont = *mut c_void;
pub type Hbrush = *mut c_void;
pub type Hcursor = *mut c_void;
pub type Hicon = *mut c_void;
pub type Hinstance = *mut c_void;
pub type Hmenu = *mut c_void;
pub type Hmodule = *mut c_void;
pub type Atom = u16;
pub type Lresult = isize;
pub type Wparam = usize;
pub type Lparam = isize;
pub type WndProc =
    unsafe extern "system" fn(hwnd: Hwnd, msg: u32, wparam: Wparam, lparam: Lparam) -> Lresult;

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Point {
    pub x: i32,
    pub y: i32,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Size {
    pub cx: i32,
    pub cy: i32,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Rect {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct PaintStruct {
    pub hdc: Hdc,
    pub f_erase: Bool,
    pub rc_paint: Rect,
    pub f_restore: Bool,
    pub f_inc_update: Bool,
    pub rgb_reserved: [u8; 32],
}

impl Default for PaintStruct {
    fn default() -> Self {
        Self {
            hdc: std::ptr::null_mut(),
            f_erase: 0,
            rc_paint: Rect::default(),
            f_restore: 0,
            f_inc_update: 0,
            rgb_reserved: [0u8; 32],
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Margins {
    pub cx_left_width: i32,
    pub cx_right_width: i32,
    pub cy_top_height: i32,
    pub cy_bottom_height: i32,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct BlendFunction {
    pub blend_op: u8,
    pub blend_flags: u8,
    pub source_constant_alpha: u8,
    pub alpha_format: u8,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct UpdateLayeredWindowInfo {
    pub cb_size: u32,
    pub hdc_dst: Hdc,
    pub ppt_dst: *const Point,
    pub psize: *const Size,
    pub hdc_src: Hdc,
    pub ppt_src: *const Point,
    pub cr_key: u32,
    pub pblend: *const BlendFunction,
    pub dw_flags: u32,
    pub prc_dirty: *const Rect,
}

#[cfg(target_pointer_width = "64")]
const _: () = assert!(std::mem::size_of::<UpdateLayeredWindowInfo>() == 80);
#[cfg(target_pointer_width = "32")]
const _: () = assert!(std::mem::size_of::<UpdateLayeredWindowInfo>() == 40);

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct BitmapInfoHeader {
    pub bi_size: u32,
    pub bi_width: i32,
    pub bi_height: i32,
    pub bi_planes: u16,
    pub bi_bit_count: u16,
    pub bi_compression: u32,
    pub bi_size_image: u32,
    pub bi_x_pels_per_meter: i32,
    pub bi_y_pels_per_meter: i32,
    pub bi_clr_used: u32,
    pub bi_clr_important: u32,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct RgbQuad {
    pub rgb_blue: u8,
    pub rgb_green: u8,
    pub rgb_red: u8,
    pub rgb_reserved: u8,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct BitmapInfo {
    pub bmi_header: BitmapInfoHeader,
    pub bmi_colors: [RgbQuad; 1],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct WndClassExW {
    pub cb_size: u32,
    pub style: u32,
    pub lpfn_wnd_proc: Option<WndProc>,
    pub cb_cls_extra: i32,
    pub cb_wnd_extra: i32,
    pub h_instance: Hinstance,
    pub h_icon: Hicon,
    pub h_cursor: Hcursor,
    pub hbr_background: Hbrush,
    pub lpsz_menu_name: *const u16,
    pub lpsz_class_name: *const u16,
    pub h_icon_sm: Hicon,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Msg {
    pub hwnd: Hwnd,
    pub message: u32,
    pub wparam: Wparam,
    pub lparam: Lparam,
    pub time: u32,
    pub pt: Point,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Guid {
    pub data1: u32,
    pub data2: u16,
    pub data3: u16,
    pub data4: [u8; 8],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct ProcessMemoryCountersEx {
    pub cb: u32,
    pub page_fault_count: u32,
    pub peak_working_set_size: usize,
    pub working_set_size: usize,
    pub quota_peak_paged_pool_usage: usize,
    pub quota_paged_pool_usage: usize,
    pub quota_peak_non_paged_pool_usage: usize,
    pub quota_non_paged_pool_usage: usize,
    pub pagefile_usage: usize,
    pub peak_pagefile_usage: usize,
    pub private_usage: usize,
}

#[link(name = "kernel32")]
extern "system" {
    pub fn LoadLibraryW(lp_lib_file_name: *const u16) -> Hmodule;
    pub fn GetProcAddress(h_module: Hmodule, lp_proc_name: *const c_char) -> *mut c_void;
    pub fn GetModuleHandleW(lp_module_name: *const u16) -> Hmodule;
    pub fn GetCurrentProcess() -> Handle;
    pub fn K32GetProcessMemoryInfo(
        process: Handle,
        ppsmem_counters: *mut ProcessMemoryCountersEx,
        cb: u32,
    ) -> Bool;
    pub fn K32EnumProcessModules(
        h_process: Handle,
        lph_module: *mut Hmodule,
        cb: u32,
        lpcb_needed: *mut u32,
    ) -> Bool;
    pub fn K32GetModuleBaseNameW(
        h_process: Handle,
        h_module: Hmodule,
        lp_base_name: *mut u16,
        n_size: u32,
    ) -> u32;
}

/// Resolve an exported symbol from an already-loaded module handle.
///
/// # Safety
/// `module` must be a valid module handle from `LoadLibraryW`/`GetModuleHandleW`,
/// `name` must be a NUL-terminated ASCII symbol name, and `T` must match the
/// target function pointer ABI exactly.
pub(super) unsafe fn load_sym<T: Copy>(module: Hmodule, name: &[u8]) -> Option<T> {
    // SAFETY: Caller guarantees `module` is valid and `name` is NUL-terminated ASCII.
    let ptr = unsafe { GetProcAddress(module, name.as_ptr().cast::<c_char>()) };
    if ptr.is_null() {
        return None;
    }
    // SAFETY: Caller guarantees `T` matches the exported function pointer signature.
    Some(unsafe { std::mem::transmute_copy::<*mut c_void, T>(&ptr) })
}

pub(super) fn load_lib(name: &str) -> Option<Hmodule> {
    let wide = to_wide_nul(name);
    // SAFETY: `wide` is a valid NUL-terminated UTF-16 DLL name.
    let module = unsafe { LoadLibraryW(wide.as_ptr()) };
    if module.is_null() {
        None
    } else {
        Some(module)
    }
}

pub struct Gdi32 {
    pub create_compatible_dc: unsafe extern "system" fn(Hdc) -> Hdc,
    pub delete_dc: unsafe extern "system" fn(Hdc) -> Bool,
    pub select_object: unsafe extern "system" fn(Hdc, Hgdiobj) -> Hgdiobj,
    pub delete_object: unsafe extern "system" fn(Hgdiobj) -> Bool,
    pub create_dib_section: unsafe extern "system" fn(
        Hdc,
        *const BitmapInfo,
        u32,
        *mut *mut c_void,
        Handle,
        u32,
    ) -> Hbitmap,
    pub bit_blt: unsafe extern "system" fn(Hdc, i32, i32, i32, i32, Hdc, i32, i32, u32) -> Bool,
    pub create_solid_brush: unsafe extern "system" fn(u32) -> Hbrush,
    pub get_stock_object: unsafe extern "system" fn(i32) -> Hgdiobj,
    pub set_dc_brush_color: unsafe extern "system" fn(Hdc, u32) -> u32,
    pub set_bk_mode: unsafe extern "system" fn(Hdc, i32) -> i32,
    pub set_text_color: unsafe extern "system" fn(Hdc, u32) -> u32,
    pub create_font_w: unsafe extern "system" fn(
        i32,
        i32,
        i32,
        i32,
        i32,
        u32,
        u32,
        u32,
        u32,
        u32,
        u32,
        u32,
        u32,
        *const u16,
    ) -> Hfont,
    pub text_out_w: unsafe extern "system" fn(Hdc, i32, i32, *const u16, i32) -> Bool,
    pub get_text_extent_point32_w:
        unsafe extern "system" fn(Hdc, *const u16, i32, *mut Size) -> Bool,
    pub gdi_flush: unsafe extern "system" fn() -> Bool,
    pub save_dc: unsafe extern "system" fn(Hdc) -> i32,
    pub restore_dc: unsafe extern "system" fn(Hdc, i32) -> Bool,
    pub intersect_clip_rect: unsafe extern "system" fn(Hdc, i32, i32, i32, i32) -> i32,
}

static GDI32: OnceLock<Option<Gdi32>> = OnceLock::new();

pub fn gdi32() -> Option<&'static Gdi32> {
    GDI32
        .get_or_init(|| {
            let m = load_lib("gdi32.dll")?;
            // SAFETY: Exact Win32 `gdi32.dll` export signatures.
            unsafe {
                Some(Gdi32 {
                    create_compatible_dc: load_sym(m, b"CreateCompatibleDC\0")?,
                    delete_dc: load_sym(m, b"DeleteDC\0")?,
                    select_object: load_sym(m, b"SelectObject\0")?,
                    delete_object: load_sym(m, b"DeleteObject\0")?,
                    create_dib_section: load_sym(m, b"CreateDIBSection\0")?,
                    bit_blt: load_sym(m, b"BitBlt\0")?,
                    create_solid_brush: load_sym(m, b"CreateSolidBrush\0")?,
                    get_stock_object: load_sym(m, b"GetStockObject\0")?,
                    set_dc_brush_color: load_sym(m, b"SetDCBrushColor\0")?,
                    set_bk_mode: load_sym(m, b"SetBkMode\0")?,
                    set_text_color: load_sym(m, b"SetTextColor\0")?,
                    create_font_w: load_sym(m, b"CreateFontW\0")?,
                    text_out_w: load_sym(m, b"TextOutW\0")?,
                    get_text_extent_point32_w: load_sym(m, b"GetTextExtentPoint32W\0")?,
                    gdi_flush: load_sym(m, b"GdiFlush\0")?,
                    save_dc: load_sym(m, b"SaveDC\0")?,
                    restore_dc: load_sym(m, b"RestoreDC\0")?,
                    intersect_clip_rect: load_sym(m, b"IntersectClipRect\0")?,
                })
            }
        })
        .as_ref()
}

pub struct User32 {
    pub register_class_ex_w: unsafe extern "system" fn(*const WndClassExW) -> Atom,
    pub create_window_ex_w: unsafe extern "system" fn(
        u32,
        *const u16,
        *const u16,
        u32,
        i32,
        i32,
        i32,
        i32,
        Hwnd,
        Hmenu,
        Hinstance,
        *mut c_void,
    ) -> Hwnd,
    pub destroy_window: unsafe extern "system" fn(Hwnd) -> Bool,
    pub show_window: unsafe extern "system" fn(Hwnd, i32) -> Bool,
    pub set_window_pos: unsafe extern "system" fn(Hwnd, Hwnd, i32, i32, i32, i32, u32) -> Bool,
    pub get_client_rect: unsafe extern "system" fn(Hwnd, *mut Rect) -> Bool,
    pub get_window_rect: unsafe extern "system" fn(Hwnd, *mut Rect) -> Bool,
    pub get_dc: unsafe extern "system" fn(Hwnd) -> Hdc,
    pub release_dc: unsafe extern "system" fn(Hwnd, Hdc) -> i32,
    pub begin_paint: unsafe extern "system" fn(Hwnd, *mut PaintStruct) -> Hdc,
    pub end_paint: unsafe extern "system" fn(Hwnd, *const PaintStruct) -> Bool,
    pub update_layered_window: unsafe extern "system" fn(
        Hwnd,
        Hdc,
        *const Point,
        *const Size,
        Hdc,
        *const Point,
        u32,
        *const BlendFunction,
        u32,
    ) -> Bool,
    pub update_layered_window_indirect:
        Option<unsafe extern "system" fn(Hwnd, *const UpdateLayeredWindowInfo) -> Bool>,
    pub def_window_proc_w: unsafe extern "system" fn(Hwnd, u32, Wparam, Lparam) -> Lresult,
    pub fill_rect: unsafe extern "system" fn(Hdc, *const Rect, Hbrush) -> i32,
    pub peek_message_w: unsafe extern "system" fn(*mut Msg, Hwnd, u32, u32, u32) -> Bool,
    pub translate_message: unsafe extern "system" fn(*const Msg) -> Bool,
    pub dispatch_message_w: unsafe extern "system" fn(*const Msg) -> Lresult,
    pub get_window_long_ptr_w: unsafe extern "system" fn(Hwnd, i32) -> isize,
    pub set_window_long_ptr_w: unsafe extern "system" fn(Hwnd, i32, isize) -> isize,
    pub get_dpi_for_window: Option<unsafe extern "system" fn(Hwnd) -> u32>,
    pub system_parameters_info_w: unsafe extern "system" fn(u32, u32, *mut c_void, u32) -> Bool,
    pub set_process_dpi_awareness_context: Option<unsafe extern "system" fn(isize) -> Bool>,
}

static USER32: OnceLock<Option<User32>> = OnceLock::new();

pub fn user32() -> Option<&'static User32> {
    USER32
        .get_or_init(|| {
            let m = load_lib("user32.dll")?;
            // SAFETY: Exact Win32 `user32.dll` export signatures.
            unsafe {
                Some(User32 {
                    register_class_ex_w: load_sym(m, b"RegisterClassExW\0")?,
                    create_window_ex_w: load_sym(m, b"CreateWindowExW\0")?,
                    destroy_window: load_sym(m, b"DestroyWindow\0")?,
                    show_window: load_sym(m, b"ShowWindow\0")?,
                    set_window_pos: load_sym(m, b"SetWindowPos\0")?,
                    get_client_rect: load_sym(m, b"GetClientRect\0")?,
                    get_window_rect: load_sym(m, b"GetWindowRect\0")?,
                    get_dc: load_sym(m, b"GetDC\0")?,
                    release_dc: load_sym(m, b"ReleaseDC\0")?,
                    begin_paint: load_sym(m, b"BeginPaint\0")?,
                    end_paint: load_sym(m, b"EndPaint\0")?,
                    update_layered_window: load_sym(m, b"UpdateLayeredWindow\0")?,
                    update_layered_window_indirect: load_sym(m, b"UpdateLayeredWindowIndirect\0"),
                    def_window_proc_w: load_sym(m, b"DefWindowProcW\0")?,
                    fill_rect: load_sym(m, b"FillRect\0")?,
                    peek_message_w: load_sym(m, b"PeekMessageW\0")?,
                    translate_message: load_sym(m, b"TranslateMessage\0")?,
                    dispatch_message_w: load_sym(m, b"DispatchMessageW\0")?,
                    get_window_long_ptr_w: load_sym(m, b"GetWindowLongPtrW\0")?,
                    set_window_long_ptr_w: load_sym(m, b"SetWindowLongPtrW\0")?,
                    get_dpi_for_window: load_sym(m, b"GetDpiForWindow\0"),
                    system_parameters_info_w: load_sym(m, b"SystemParametersInfoW\0")?,
                    set_process_dpi_awareness_context: load_sym(
                        m,
                        b"SetProcessDpiAwarenessContext\0",
                    ),
                })
            }
        })
        .as_ref()
}

pub struct Dwmapi {
    pub set_window_attribute: unsafe extern "system" fn(Hwnd, u32, *const c_void, u32) -> Hresult,
    pub extend_frame_into_client_area: unsafe extern "system" fn(Hwnd, *const Margins) -> Hresult,
}

static DWMAPI: OnceLock<Option<Dwmapi>> = OnceLock::new();

pub fn dwmapi() -> Option<&'static Dwmapi> {
    DWMAPI
        .get_or_init(|| {
            let m = load_lib("dwmapi.dll")?;
            // SAFETY: Exact Win32 `dwmapi.dll` export signatures.
            unsafe {
                Some(Dwmapi {
                    set_window_attribute: load_sym(m, b"DwmSetWindowAttribute\0")?,
                    extend_frame_into_client_area: load_sym(m, b"DwmExtendFrameIntoClientArea\0")?,
                })
            }
        })
        .as_ref()
}

pub struct DWriteLib {
    pub create_factory: unsafe extern "system" fn(u32, *const Guid, *mut *mut c_void) -> Hresult,
}

static DWRITE_LIB: OnceLock<Option<DWriteLib>> = OnceLock::new();

pub fn dwrite_lib() -> Option<&'static DWriteLib> {
    DWRITE_LIB
        .get_or_init(|| {
            let m = load_lib("dwrite.dll")?;
            // SAFETY: Exact `dwrite.dll` `DWriteCreateFactory` export signature.
            unsafe {
                Some(DWriteLib {
                    create_factory: load_sym(m, b"DWriteCreateFactory\0")?,
                })
            }
        })
        .as_ref()
}

/// Optional helper returning already-loaded `user32.dll` handle without loading it.
pub fn user32_if_loaded() -> Option<unsafe extern "system" fn(Handle, u32) -> u32> {
    let wide = to_wide_nul("user32.dll");
    // SAFETY: `wide` is a valid NUL-terminated UTF-16 DLL name.
    let m = unsafe { GetModuleHandleW(wide.as_ptr()) };
    if m.is_null() {
        return None;
    }
    // SAFETY: Exact Win32 `GetGuiResources` signature.
    unsafe { load_sym(m, b"GetGuiResources\0") }
}
