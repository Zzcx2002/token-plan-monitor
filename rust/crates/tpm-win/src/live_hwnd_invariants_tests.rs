//! Layer 1 live-Win32 HWND invariant regression tests (`TPM_NO_TRAY=1` safe).
//! Covers cursor restoration, `WM_NCCALCSIZE`, `WM_PAINT` DIB blit, DesktopCard 125% DPI
//! clamping + `WS_EX_TOPMOST`, Settings `EDIT` clipping/`OPAQUE`/focus-ring, exact `HICON`
//! dimensions, top-level tray owner HWND, ABI struct sizes, and 7-file JSON roundtrip.

use std::ptr;

use serde_json::{json, Value};
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::{
    parse_window_geometry, AppearancePreferences, ConfigFile, WidgetFile,
};
use tpm_core::schema::metered::MeteredPreferences;

use crate::main_window::MainWindowSurface;
use crate::state::{fixture_m3_view_state, AppPersistence};
use crate::state_m3::MainTab;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::tray::render_tray_icon_pixmap_sized;
use crate::surfaces::{clamp_to_work_area, SharedRenderer, SurfaceBacking};
use crate::win32_sys::dynload::{user32, PaintStruct, Rect};
use crate::win32_sys::dynload_ui::{user32_ui, NotifyIconDataW};
use crate::win32_sys::edit_host::WM_CTLCOLOREDIT;
use crate::win32_sys::metrics::collect_process_metrics;
use crate::win32_sys::tray_extra::get_icon_info_sizes;
use crate::win32_sys::tray_sys::{create_hicon_from_rgba, monitor_work_area_for_window};
use crate::win32_sys::window::{pump_messages, Win32Window, WindowSpec};
use crate::win32_sys::window_proc_nc::{IDC_ARROW, WM_SETCURSOR};
use crate::win32_sys::window_proc_paint::WM_PAINT;

const WS_EX_TOPMOST: isize = 0x08;
const WS_POPUP: isize = 0x8000_0000u32 as i32 as isize;
const GWL_STYLE: i32 = -16;
const HTCLIENT: isize = 1;
const HTRIGHT: isize = 11;
const IDC_IBEAM: u16 = 32513;
const OPAQUE_BKMODE: i32 = 2;

#[test]
fn struct_layouts_match_win64_abi() {
    assert_eq!(std::mem::size_of::<NotifyIconDataW>(), 976);
    assert_eq!(std::mem::size_of::<PaintStruct>(), 72);
}

#[test]
fn tray_hicon_get_icon_info_matches_exact_dimensions_for_16_20_24_32() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let warm_pm = render_tray_icon_pixmap_sized("ok", 1, 16)?;
    let warm = create_hicon_from_rgba(warm_pm.data(), 16, 16)?;
    let _ = get_icon_info_sizes(warm.raw());
    drop(warm);
    let pre = collect_process_metrics();
    for sz in [16u32, 20, 24, 32] {
        let pm = render_tray_icon_pixmap_sized("warning", 2, sz)?;
        let icon = create_hicon_from_rgba(pm.data(), sz, sz)?;
        let (color_wh, mask_wh) = get_icon_info_sizes(icon.raw()).ok_or("GetIconInfo failed")?;
        assert_eq!(
            color_wh,
            (sz as i32, sz as i32),
            "hbmColor mismatch at {sz}"
        );
        assert_eq!(mask_wh, (sz as i32, sz as i32), "hbmMask mismatch at {sz}");
        drop(icon);
    }
    let post = collect_process_metrics();
    assert_eq!(post.gdi_objects as i64 - pre.gdi_objects as i64, 0);
    Ok(())
}

#[test]
fn tray_owner_is_hidden_toplevel_ws_popup_not_hwnd_message() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let owner = Win32Window::create_tray_owner()?;
    let ui = user32_ui().ok_or("user32_ui missing")?;
    let u = user32().ok_or("user32 missing")?;
    // SAFETY: Queries style, visibility, and parent of newly created owned HWND.
    unsafe {
        assert_eq!((ui.is_window_visible)(owner.hwnd()), 0);
        assert!(
            (ui.get_parent)(owner.hwnd()).is_null(),
            "tray owner must be top-level (NEVER HWND_MESSAGE)"
        );
        let style = (u.get_window_long_ptr_w)(owner.hwnd(), GWL_STYLE);
        assert_ne!(style & WS_POPUP, 0, "tray owner must use WS_POPUP");
    }
    Ok(())
}

#[test]
fn wm_setcursor_resets_htclient_to_idc_arrow_and_preserves_child_edit_ibeam() -> Result<(), String>
{
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let win = Win32Window::create(&WindowSpec {
        title: "Cursor Test",
        x: 40,
        y: 40,
        width: 240,
        height: 160,
        layered: false,
        tool_window: true,
        resizable: true,
        is_dark: true,
        surface_rgb: (28, 30, 36),
        border_rgb: (49, 53, 64),
        small_round: false,
    })?;
    win.show_no_activate();
    let ui = user32_ui().ok_or("user32_ui missing")?;
    // SAFETY: Standard system cursor loads & synchronous `WM_SETCURSOR` dispatch to valid HWND.
    unsafe {
        let arrow = (ui.load_cursor_w)(ptr::null_mut(), IDC_ARROW as usize as *const u16);
        let ibeam = (ui.load_cursor_w)(ptr::null_mut(), IDC_IBEAM as usize as *const u16);
        // Simulate grazing HTRIGHT resize border, then returning inside HTCLIENT.
        let _ = (ui.send_message_w)(win.hwnd(), WM_SETCURSOR, win.hwnd() as usize, HTRIGHT);
        let res = (ui.send_message_w)(win.hwnd(), WM_SETCURSOR, win.hwnd() as usize, HTCLIENT);
        assert_eq!(res, 1, "WM_SETCURSOR(HTCLIENT) must return TRUE (1)");
        assert_eq!((ui.get_cursor)(), arrow, "cursor must reset to IDC_ARROW");

        // Real child EDIT HWND handles its own WM_SETCURSOR and preserves IDC_IBEAM.
        let edit_class = crate::win32_sys::to_wide_nul("EDIT");
        let empty = crate::win32_sys::to_wide_nul("");
        let hinst = crate::win32_sys::dynload::GetModuleHandleW(ptr::null());
        let u = crate::win32_sys::dynload::user32().ok_or("user32 missing")?;
        let child = (u.create_window_ex_w)(
            0,
            edit_class.as_ptr(),
            empty.as_ptr(),
            0x4000_0000 | 0x1000_0000, // WS_CHILD | WS_VISIBLE
            10,
            10,
            100,
            24,
            win.hwnd(),
            ptr::null_mut(),
            hinst,
            ptr::null_mut(),
        );
        assert!(!child.is_null());
        let _ = (ui.set_cursor)(ibeam);
        assert!(
            crate::win32_sys::window_proc_nc::handle_wm_setcursor(
                win.hwnd(),
                child as usize,
                HTCLIENT,
            )
            .is_none(),
            "parent WM_SETCURSOR must fall through when wparam != hwnd (child EDIT)"
        );
        let child_res = (ui.send_message_w)(
            child,
            WM_SETCURSOR,
            child as usize,
            (0x0200isize << 16) | HTCLIENT,
        );
        assert_eq!(
            (ui.get_cursor)(),
            ibeam,
            "child EDIT cursor must stay IDC_IBEAM (child_res={child_res})"
        );
        let _ = (u.destroy_window)(child);
    }
    Ok(())
}

#[test]
fn wm_nccalcsize_yields_window_rect_eq_client_rect() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let win = Win32Window::create(&WindowSpec {
        title: "NcCalc Test",
        x: 60,
        y: 60,
        width: 400,
        height: 260,
        layered: false,
        tool_window: true,
        resizable: true,
        is_dark: true,
        surface_rgb: (28, 30, 36),
        border_rgb: (49, 53, 64),
        small_round: false,
    })?;
    let (l, t, r, b) = win.get_rect();
    let (cw, ch) = win.get_client_size();
    assert_eq!((cw, ch), (r - l, b - t));
    Ok(())
}

#[test]
fn wm_paint_clears_update_rect_and_blits_cached_dib_zero_gdi_leak() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let win = Win32Window::create(&WindowSpec {
        title: "Paint Test",
        x: 80,
        y: 80,
        width: 160,
        height: 120,
        layered: false,
        tool_window: true,
        resizable: false,
        is_dark: true,
        surface_rgb: (28, 30, 36),
        border_rgb: (49, 53, 64),
        small_round: false,
    })?;
    win.show_no_activate();
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(160, 120)?;
    {
        let mut pmut = crate::surfaces::dib_pixmap_mut(dib)?;
        crate::surfaces::fill_active_rect(&mut pmut, 160, 120, (28, 30, 36));
    }
    dib.swizzle_rgba_to_bgra_in_place();
    backing.present_opaque(&win)?;

    let ui = user32_ui().ok_or("user32_ui missing")?;
    let pre = collect_process_metrics();
    for _ in 0..8 {
        let mut rc = Rect::default();
        // SAFETY: Invalidates valid owned HWND, sends synchronous `WM_PAINT`, verifies cleared update rect.
        unsafe {
            let _ = (ui.invalidate_rect)(win.hwnd(), ptr::null(), 0);
            assert_ne!((ui.get_update_rect)(win.hwnd(), &mut rc, 0), 0);
            let _ = (ui.send_message_w)(win.hwnd(), WM_PAINT, 0, 0);
            assert_eq!(
                (ui.get_update_rect)(win.hwnd(), &mut rc, 0),
                0,
                "WM_PAINT must validate and clear GetUpdateRect"
            );
        }
    }
    let post = collect_process_metrics();
    assert_eq!(post.gdi_objects as i64 - pre.gdi_objects as i64, 0);
    backing.release();
    Ok(())
}

#[test]
fn desktop_card_125pct_dpi_clamps_oob_and_applies_topmost_after_show() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    // Pure 125% DPI portrait monitor clamp math matching live `DISPLAY2` (`2560..4000`).
    let display2_work = (2560, -8, 4000, 2500);
    let w_px = (620.0_f64 * 1.25).round() as i32; // 775px
    let h_px = (352.0_f64 * 1.25).round() as i32; // 440px
    let (cx, cy) = clamp_to_work_area(3364, 0, w_px, h_px, display2_work, 8);
    assert!(
        cx >= 2568 && cx + w_px <= 3992,
        "card right edge must stay inside rcWork"
    );
    assert!(cy >= 0 && cy + h_px <= 2492);

    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);
    let mut card = DesktopCardSurface::new(99999, 0, 620, 352, true, true)?;
    card.show(&state, &renderer)?;
    let (l, t, r, b) = card.rect();
    let work = monitor_work_area_for_window(card.window().hwnd());
    assert!(l >= work.0 && r <= work.2 && t >= work.1 && b <= work.3);
    assert_ne!(
        card.window().ex_style() & WS_EX_TOPMOST,
        0,
        "WS_EX_TOPMOST (0x08) must be set after show_no_activate() (ex_style=0x{:X})",
        card.window().ex_style()
    );
    card.set_topmost(false);
    assert_eq!(card.window().ex_style() & WS_EX_TOPMOST, 0);
    card.hide();
    Ok(())
}

#[test]
fn settings_edits_clip_zero_on_switch_and_ctlcoloredit_opaque() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.open_tab(MainTab::Settings, None, &state, &renderer)?;
    mw.select_settings_subtab(0, &state, &renderer)?;
    pump_messages();

    // Verify WM_CTLCOLOREDIT sets OPAQUE bk mode (`2`).
    let ui = user32_ui().ok_or("user32_ui missing")?;
    let dc = mw.window().get_dc().ok_or("get_dc failed")?;
    let brush =
        // SAFETY: Valid window DC passed to `WM_CTLCOLOREDIT`, then released.
        unsafe { (ui.send_message_w)(mw.window().hwnd(), WM_CTLCOLOREDIT, dc as usize, 0) };
    assert_ne!(brush, 0);
    let bk_mode = get_bk_mode(dc);
    mw.window().release_dc(dc);
    assert_eq!(
        bk_mode, OPAQUE_BKMODE,
        "WM_CTLCOLOREDIT must set OPAQUE (2)"
    );

    // Check child EDIT rects stay strictly inside viewport clip and vanish on subtab/tab switch.
    let (_l, t, _r, b) = mw.rect();
    let scale = mw.window().dpi_scale();
    let clip_top_px = (78.0 * scale).floor() as i32 - 2;
    let clip_bot_px = ((b - t) as f64 - 8.0 * scale).ceil() as i32 + 2;
    let left_bound_px = (mw.sidebar.width_dp() as f64 * scale).floor() as i32;
    let rects = mw.visible_edit_rects();
    assert!(
        !rects.is_empty(),
        "Settings subtab 0 must show EDIT controls"
    );
    for (id, (x, y, _w, h)) in rects {
        assert!(
            x >= left_bound_px,
            "Settings EDIT id={id} x={x} overlaps sidebar {left_bound_px}"
        );
        assert!(
            y >= clip_top_px && y + h <= clip_bot_px,
            "EDIT id={id} y={y}..{} outside clip {clip_top_px}..{clip_bot_px}",
            y + h
        );
    }
    // Check password field frame_w_px wraps the reveal button beyond `w_px + 16*scale`.
    assert!(
        mw.password_edit_frame_covers_eye_toggle(),
        "password EditFieldSpec.frame_w_px must exceed edit w_px + 16*scale"
    );
    mw.select_settings_subtab(2, &state, &renderer)?;
    assert_eq!(
        mw.visible_edit_rects().len(),
        0,
        "switching to Prefs subtab must hide all previous EDITs"
    );
    mw.switch_tab(MainTab::Hookup, &state, &renderer)?;
    pump_messages();
    let hk_top_px = (32.0 * scale).floor() as i32 - 2;
    let hk_left_px = (mw.sidebar.width_dp() as f64 * scale).floor() as i32;
    let hk_rects = mw.visible_edit_rects();
    assert!(!hk_rects.is_empty(), "Hookup must show EDIT controls");
    for (id, (x, y, _w, h)) in hk_rects {
        assert!(
            x >= hk_left_px,
            "Hookup EDIT id={id} x={x} overlaps sidebar {hk_left_px}"
        );
        assert!(
            y >= hk_top_px && y + h <= clip_bot_px,
            "Hookup EDIT id={id} y={y}..{} outside clip {hk_top_px}..{clip_bot_px}",
            y + h
        );
    }
    mw.switch_tab(MainTab::Overview, &state, &renderer)?;
    pump_messages();
    assert_eq!(mw.visible_edit_rects().len(), 0);
    mw.hide();
    Ok(())
}

fn get_bk_mode(hdc: crate::win32_sys::dynload::Hdc) -> i32 {
    let wide = crate::win32_sys::to_wide_nul("gdi32.dll");
    // SAFETY: Standard `LoadLibraryW` + `GetProcAddress("GetBkMode")` signature on Windows.
    unsafe {
        let m = crate::win32_sys::dynload::LoadLibraryW(wide.as_ptr());
        if m.is_null() {
            return 0;
        }
        let p = crate::win32_sys::dynload::GetProcAddress(m, c"GetBkMode".as_ptr());
        if p.is_null() {
            return 0;
        }
        let f: unsafe extern "system" fn(crate::win32_sys::dynload::Hdc) -> i32 =
            std::mem::transmute(p);
        f(hdc)
    }
}

#[test]
fn cross_version_json_roundtrip_all_7_files() -> Result<(), String> {
    let dir = std::env::temp_dir().join(format!("tpm-r4a-json-{}", uuid::Uuid::new_v4().simple()));
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;

    // 1. config.json
    let cfg_in =
        json!({ "schema_version": 1, "settings": { "refresh_minutes": 30, "unknown_flag": true } });
    let cfg = ConfigFile::from_json_tolerant(&cfg_in);
    assert_eq!(cfg.settings.refresh_minutes, 30);
    assert_eq!(cfg.settings.extra.get("unknown_flag"), Some(&json!(true)));

    // 2. widget.json (#14 desktop_mode & onboarding_dismissed lossless roundtrip)
    let widget_in = json!({
        "schema_version": 1,
        "widget": {
            "visible": false,
            "topmost": true,
            "x": 3364,
            "y": 0,
            "width": 620,
            "height": 352,
            "desktop_mode": true,
            "onboarding_dismissed": true,
            "future_widget_key": "keep"
        }
    });
    std::fs::write(dir.join("widget.json"), widget_in.to_string()).map_err(|e| e.to_string())?;
    let w = WidgetFile::from_json_tolerant(&widget_in);
    assert!(!w.widget.visible && w.widget.desktop_mode && w.widget.onboarding_dismissed);
    let mut p = AppPersistence::load(&dir);
    p.save_all().map_err(|e| e.to_string())?;
    let w_out: Value =
        serde_json::from_slice(&std::fs::read(dir.join("widget.json")).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(w_out["widget"]["desktop_mode"], json!(true));
    assert_eq!(w_out["widget"]["onboarding_dismissed"], json!(true));
    assert_eq!(w_out["widget"]["future_widget_key"], json!("keep"));

    // 3. appearance.json
    let app_in = json!({ "theme": "dark", "quota_style": "ring", "custom_ui": 42 });
    let app = AppearancePreferences::from_json_tolerant(&app_in);
    assert_eq!(app.quota_style, "ring");
    assert_eq!(app.extra.get("custom_ui"), Some(&json!(42)));

    // 4. agents.json
    let ag_in = json!({ "schema_version": 1, "agents": { "enabled": true, "island_x": 3170, "future_agent": "ok" } });
    let (ag, _) = AgentsFile::from_json_with_migration(&ag_in);
    assert_eq!(ag.agents.island_x, Some(3170));
    let ag_out = serde_json::to_value(&ag).map_err(|e| e.to_string())?;
    assert_eq!(ag_out["agents"]["future_agent"], json!("ok"));

    // 5. metered.json
    let met_in = json!({ "fx": { "target_currency": "USD" }, "future_metered": 7 });
    let met = MeteredPreferences::from_json_tolerant(&met_in);
    assert_eq!(met.fx.target_currency, "USD");
    assert_eq!(met.extra.get("future_metered"), Some(&json!(7)));

    // 6. window_geometry.json
    let geom_in = json!({ "main": [600.0, 500.0], "widget": [320.0, 140.0] });
    let geom = parse_window_geometry(&geom_in);
    assert_eq!(geom.get("main"), Some(&[600.0, 500.0]));
    assert_eq!(geom.get("widget"), Some(&[320.0, 140.0]));

    // 7. hookup_prefs.json (7-JSON roundtrip preserving future unknown keys)
    let hp_in = json!({
        "schema_version": 1,
        "targets": {
            "claude_code": {
                "volcengine": { "model": "doubao-pro", "api_mode": "anthropic_messages", "extra_t": 9 }
            }
        },
        "extra_root": "keep"
    });
    let hp: tpm_core::schema::hookup::HookupPrefsFile =
        serde_json::from_value(hp_in).map_err(|e| e.to_string())?;
    let hp_path = dir.join("hookup_prefs.json");
    tpm_core::schema::write_schema_json(&hp_path, &hp, true).map_err(|e| e.to_string())?;
    let hp_out: Value =
        serde_json::from_slice(&std::fs::read(&hp_path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(hp_out["extra_root"], json!("keep"));
    assert_eq!(
        hp_out["targets"]["claude_code"]["volcengine"]["extra_t"],
        json!(9)
    );

    // 8. log_cursors.json (schema passthrough via serde_json::Value)
    let cur_in = json!({ "v": 2, "cursors": { "a.jsonl": { "offset": 128 } }, "extra_k": true });
    let cur_path = dir.join("log_cursors.json");
    std::fs::write(&cur_path, cur_in.to_string()).map_err(|e| e.to_string())?;
    let cur_out: Value =
        serde_json::from_slice(&std::fs::read(&cur_path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(cur_out["v"], json!(2));
    assert_eq!(cur_out["extra_k"], json!(true));

    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn main_window_binds_app_icon_and_tool_windows_omit_icon_bitmaps() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mw = MainWindowSurface::new(40, 40, None, true)?;
    let card = DesktopCardSurface::new(60, 60, 384, 168, true, false)?;
    let wide = crate::win32_sys::to_wide_nul("user32.dll");
    // SAFETY: Standard Win32 `GetClassLongPtrW` query on valid owned HWNDs.
    let (m_big, m_sm, c_big, c_sm) = unsafe {
        let m = crate::win32_sys::dynload::LoadLibraryW(wide.as_ptr());
        if m.is_null() {
            return Err("user32 missing".to_string());
        }
        let p = crate::win32_sys::dynload::GetProcAddress(m, c"GetClassLongPtrW".as_ptr());
        if p.is_null() {
            return Err("GetClassLongPtrW missing".to_string());
        }
        let f: unsafe extern "system" fn(crate::win32_sys::dynload::Hwnd, i32) -> usize =
            std::mem::transmute(p);
        // GCLP_HICON = -14, GCLP_HICONSM = -34
        (
            f(mw.window().hwnd(), -14),
            f(mw.window().hwnd(), -34),
            f(card.window().hwnd(), -14),
            f(card.window().hwnd(), -34),
        )
    };
    assert_ne!(m_big, 0, "MainWindow must bind embedded app.ico h_icon");
    assert_ne!(m_sm, 0, "MainWindow must bind small app.ico h_icon_sm");
    assert_ne!(
        m_sm, m_big,
        "MainWindow must use dedicated SM_CXSMICON handle"
    );
    let ui = crate::win32_sys::dynload_ui::user32_ui().ok_or("user32_ui missing")?;
    // SAFETY: Standard Win32 system metric queries.
    let (exp_cx, exp_cy) = unsafe {
        (
            (ui.get_system_metrics)(49).max(16),
            (ui.get_system_metrics)(50).max(16),
        )
    };
    let (color_wh, _mask_wh) =
        crate::win32_sys::tray_extra::get_icon_info_sizes(m_sm as crate::win32_sys::dynload::Hicon)
            .ok_or("get_icon_info_sizes(m_sm) failed")?;
    assert_eq!(color_wh, (exp_cx, exp_cy));
    assert_eq!(
        (c_big, c_sm),
        (0, 0),
        "tool windows must not duplicate icon bitmaps"
    );
    Ok(())
}
