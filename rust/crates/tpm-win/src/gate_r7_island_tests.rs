#![forbid(unsafe_code)]

//! Wave R7 automated gates (`G-R7-7a..f`, `G-R7-8a..c`, and Section 1/2 wiring contracts).

use std::time::Instant;

use crate::app_drag::{clamp_island_pos, persist_island_pos_opt};
use crate::live_hwnd_tray_tests::get_foreground_hwnd;
use crate::main_window::settings::apply::save_agents_action;
use crate::main_window::settings::SettingsState;
use crate::main_window::tokens_legends::fold_three_dims;
use crate::main_window::MainWindowSurface;
use crate::state::{fixture_view_state, AgentPhase, AgentRowView, AppPersistence};
use crate::state_load::{merge_wake_view_state, update_agents_file_locked};
use crate::state_m3::TokenDims;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::island_menu::{
    apply_island_menu_action_with_persist, persist_island_show_idle, IslandMenuAction,
};
use crate::surfaces::{SharedRenderer, SurfaceBacking};
use crate::tray_ctrl::handle_display_change;
use crate::win32_sys::window::no_activate_test_mode;
use crate::win32_sys::window_class::should_forward_edit_keydown;
use crate::win32_sys::window_proc_nc::{hit_test_resize_border, HTCLIENT};

const WS_EX_TOPMOST: isize = 0x0000_0008;
const WS_EX_NOACTIVATE: isize = 0x0800_0000;

fn temp_dir(tag: &str) -> std::path::PathBuf {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    let dir = std::env::temp_dir().join(format!("tpm-r7-{tag}-{}-{nanos}", std::process::id()));
    let _ = std::fs::create_dir_all(&dir);
    dir
}

fn bot_agent(phase: AgentPhase) -> AgentRowView {
    AgentRowView {
        title: "Orca Bot · 值班".to_string(),
        brand_id: "openclaw".to_string(),
        phase,
        status_text: if phase == AgentPhase::Idle {
            "空闲".to_string()
        } else {
            "执行中".to_string()
        },
        is_subagent: false,
        is_last_child: false,
        elapsed_label: "0m12s".to_string(),
        subagent_count: 0,
        subagent_kind: String::new(),
        elapsed_base_secs: Some(12),
        is_orca: true,
        is_bot: true,
        source: "orca_session".to_string(),
        workspace: None,
        remote_host: None,
    }
}

#[test]
fn gate_r7_7a_present_layered_guards_and_external_hide_self_heal() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let fg_before = get_foreground_hwnd();
    let renderer = SharedRenderer::new();
    let mut state = (*fixture_view_state(true, false)).clone();
    state.agent_enabled = true;
    state.agent_show_island = true;
    state.agent_island_show_idle = true;

    let mut island = IslandSurface::new(100, 100, true, false)?;
    let backing = SurfaceBacking::new();
    assert!(backing
        .present_layered(island.window(), (100, 100), 255)
        .is_err());
    assert!(backing
        .present_layered(island.window(), (100, 100), 0)
        .is_err());

    island.show(&state, &renderer)?;
    assert!(island.is_visible());
    // Simulate external SW_HIDE behind IslandSurface's back.
    island.window().hide();
    island.reconcile_visibility(&state, &renderer);
    assert!(
        island.is_visible(),
        "reconcile_visibility must heal external hide"
    );
    assert_eq!(island.window().ex_style() & WS_EX_TOPMOST, WS_EX_TOPMOST);
    assert_eq!(
        island.window().ex_style() & WS_EX_NOACTIVATE,
        WS_EX_NOACTIVATE
    );
    assert_eq!(get_foreground_hwnd(), fg_before);
    island.hide();
    Ok(())
}

#[test]
fn gate_r7_7b_display_clamp_negative_top_and_finish_drag_snap() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let fg_before = get_foreground_hwnd();
    let renderer = SharedRenderer::new();
    let mut state = (*fixture_view_state(true, false)).clone();
    state.agent_enabled = true;
    state.agent_show_island = true;
    state.agent_island_show_idle = true;

    let display2_neg = (2560, -8, 4480, 1440);
    let (cx, cy) = clamp_island_pos((Some(2700), Some(-40)), display2_neg, 1.0);
    assert_eq!((cx, cy), (2700, -8));

    let disconnected_work = (0, 0, 1920, 1040);
    let (dx, dy) = clamp_island_pos((Some(3200), Some(400)), disconnected_work, 1.0);
    assert!(dx < disconnected_work.2 && dy >= 0 && dy < disconnected_work.3);

    let mut island = IslandSurface::new(-5000, -5000, true, false)?;
    island.show(&state, &renderer)?;
    island.cancel_snap_anim();
    let (px, py) = island.finish_drag_snap(&state, &renderer);
    if let (Some(x), Some(y)) = (px, py) {
        assert!(x >= -32_000 && y >= -32_000 && x > -5000 && y > -5000);
    }
    let mut card = DesktopCardSurface::new(3200, 400, 384, 168, true, true)?;
    let mut mw = MainWindowSurface::new(3200, 400, None, true)?;
    handle_display_change(&mut card, &mut mw, &mut island, &state, &renderer);
    assert_eq!(island.window().ex_style() & WS_EX_TOPMOST, WS_EX_TOPMOST);
    assert_eq!(get_foreground_hwnd(), fg_before);
    island.hide();
    card.hide();
    mw.hide();
    Ok(())
}

#[test]
fn gate_r7_7c_drag_cancels_morph_and_corrupt_agents_fails_closed() -> Result<(), String> {
    let dir = temp_dir("locked-rmw");
    let path = dir.join("agents.json");
    let corrupt = b"{corrupt json!!!";
    std::fs::write(&path, corrupt).map_err(|e| e.to_string())?;

    assert!(update_agents_file_locked(&dir, |af| {
        af.agents.island_x = Some(123);
    })
    .is_err());
    persist_island_pos_opt(&dir, Some(456), Some(789));
    persist_island_show_idle(&dir, false);
    let mut cfg = SettingsState::default();
    assert!(!save_agents_action(&mut cfg, &dir));
    assert_eq!(std::fs::read(&path).map_err(|e| e.to_string())?, corrupt);
    let _ = std::fs::remove_dir_all(&dir);

    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let fg_before = get_foreground_hwnd();
    let renderer = SharedRenderer::new();
    let mut state = (*fixture_view_state(true, false)).clone();
    state.agent_enabled = true;
    state.agent_show_island = true;
    state.agent_island_show_idle = true;

    let mut island = IslandSurface::new(120, 120, true, false)?;
    island.set_allow_motion_in_test(true);
    island.show(&state, &renderer)?;
    let work = island.current_work_area();

    // M-1: active anchored morph cancelled cleanly on drag start (zero X-axis snap back).
    island.set_expanded(true, &state, &renderer)?;
    assert!(island.motion_timer_armed());
    assert!(island.has_morph_anchor_cx());
    island.on_drag_start();
    assert!(!island.motion_timer_armed());
    assert!(!island.snap_anim_armed());
    assert!(!island.has_morph_anchor_cx());
    island.move_with_snap(work.0 + 360, work.1 + 220, work, false);
    island.on_motion_timer(&state, &renderer);
    assert_eq!(island.pos(), (work.0 + 360, work.1 + 220));

    // M-1: active 0x506 dock slide cancelled cleanly on drag start.
    island.set_expanded(false, &state, &renderer)?;
    island.on_drag_start();
    let (cw, _) = island.content_size_px();
    let dock_x = (work.0 + work.2 - cw) / 2;
    island.move_with_snap(dock_x + 10, work.1 + 12, work, true);
    let _ = island.finish_drag_snap(&state, &renderer);
    assert!(island.motion_timer_armed());
    assert!(island.snap_anim_armed());
    island.on_drag_start();
    assert!(!island.motion_timer_armed());
    assert!(!island.snap_anim_armed());
    island.move_with_snap(work.0 + 410, work.1 + 260, work, false);
    island.on_motion_timer(&state, &renderer);
    assert_eq!(island.pos(), (work.0 + 410, work.1 + 260));
    assert_eq!(get_foreground_hwnd(), fg_before);
    island.hide();
    Ok(())
}

#[test]
fn gate_r7_7d_toggle_show_idle_and_settings_clear_manual_hide() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = temp_dir("toggle-idle");
    let renderer = SharedRenderer::new();
    let mut state = fixture_view_state(true, false);
    {
        let s = std::sync::Arc::make_mut(&mut state);
        s.agent_enabled = true;
        s.agent_show_island = true;
        s.agent_island_show_idle = true;
        s.agents.clear();
    }
    let mut island = IslandSurface::new(120, 120, true, false)?;
    let mut mw = MainWindowSurface::new(60, 60, None, true)?;
    island.reconcile_visibility(&state, &renderer);
    assert!(island.is_visible());

    let mut persisted = Vec::new();
    let mut persist = |p: bool, e: bool| persisted.push((p, e));
    apply_island_menu_action_with_persist(
        IslandMenuAction::ToggleShowIdle,
        &mut island,
        &mut state,
        &mut mw,
        &dir,
        &renderer,
        &mut persist,
    );
    assert!(!state.agent_island_show_idle);
    assert!(
        !island.is_visible(),
        "ToggleShowIdle off must hide idle island immediately"
    );

    island.set_manually_hidden(true);
    assert!(island.is_manually_hidden());
    island.clear_manual_hide_if_cfg_changed_with_idle(true, true, true);
    assert!(!island.is_manually_hidden());
    let _ = std::fs::remove_dir_all(&dir);
    island.hide();
    mw.hide();
    Ok(())
}

#[test]
fn gate_r7_7e_topmost_and_no_activate_survival_zero_steal() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(no_activate_test_mode());
    let fg_before = get_foreground_hwnd();
    let renderer = SharedRenderer::new();
    let mut state = (*fixture_view_state(true, false)).clone();
    state.agent_enabled = true;
    state.agent_show_island = true;
    state.agent_island_show_idle = true;

    let mut island = IslandSurface::new(120, 120, true, false)?;
    let mut card = DesktopCardSurface::new(140, 140, 384, 168, true, true)?;
    let mut mw = MainWindowSurface::new(60, 60, None, true)?;
    let mut hover = HoverPreviewSurface::new(true)?;

    island.show(&state, &renderer)?;
    // TaskbarCreated / DisplayChanged / PowerResume / SessionUnlock recovery path.
    handle_display_change(&mut card, &mut mw, &mut island, &state, &renderer);
    island.set_menu_open(true);
    island.set_menu_open(false);
    island.ensure_topmost_if_visible();
    hover.hide_and_restore_island(&island);

    let ex = island.window().ex_style();
    assert_eq!(ex & WS_EX_TOPMOST, WS_EX_TOPMOST);
    assert_eq!(ex & WS_EX_NOACTIVATE, WS_EX_NOACTIVATE);
    assert_eq!(get_foreground_hwnd(), fg_before);
    island.hide();
    card.hide();
    mw.hide();
    Ok(())
}

#[test]
fn gate_r7_7f_empty_data_dir_defaults_idle_island_visible() {
    assert!(
        crate::state_load::default_agents_file_windows()
            .agents
            .island_show_idle
    );
    let empty = temp_dir("empty-ac-di10");
    let st = crate::state_load::load_live_view_state(&empty, true);
    assert!(st.agent_island_show_idle);
    let _ = std::fs::remove_dir_all(&empty);
}

#[test]
fn gate_r7_8_bot_dims_and_win32_wiring_contracts() {
    // D-35 / G-R7-8a: real card visibility predicates for active vs dormant Bot and subagent.
    let active_bot = bot_agent(AgentPhase::Running);
    let dormant_bot = bot_agent(AgentPhase::Idle);
    assert!(crate::surfaces::card_chips::is_visible_card_agent(
        &active_bot
    ));
    assert!(!crate::surfaces::card_chips::is_visible_card_agent(
        &dormant_bot
    ));
    let mut st_bot = (*fixture_view_state(true, false)).clone();
    st_bot.agent_show_on_card = true;
    st_bot.agents = vec![dormant_bot];
    assert!(!crate::surfaces::card_chips::card_has_agents(&st_bot));
    st_bot.agents = vec![active_bot];
    assert!(crate::surfaces::card_chips::card_has_agents(&st_bot));
    let mut sub = bot_agent(AgentPhase::Running);
    sub.is_subagent = true;
    sub.is_bot = false;
    assert!(!sub.is_bot && crate::surfaces::card_chips::is_visible_card_agent(&sub));

    // D-36: 3-dim token conservation (cache_write folds into input).
    let dims = TokenDims {
        input: 420,
        cache_read: 640,
        cache_write: 60,
        pure_output: 100,
        reasoning: 20,
    };
    let (inp, out, cr) = fold_three_dims(dims);
    assert_eq!((inp, out, cr), (480, 120, 640));
    assert_eq!(inp + out + cr, dims.total());

    // P1-2: 2px top/header-band resize hit-test lip.
    let rc = (100, 100, 500, 300);
    assert_eq!(hit_test_resize_border(200, 105, rc, 1.0), HTCLIENT);
    assert_ne!(hit_test_resize_border(200, 101, rc, 1.0), HTCLIENT);
    assert_eq!(hit_test_resize_border(496, 110, rc, 1.0), HTCLIENT);
    assert_ne!(hit_test_resize_border(499, 110, rc, 1.0), HTCLIENT);

    // P1-16 / R9-0C: EDIT forwards Tab/Esc/F5/Ctrl+R/Ctrl+B/Ctrl+1..5 (not Ctrl+6).
    assert!(should_forward_edit_keydown(0x1B, false));
    assert!(should_forward_edit_keydown(0x74, false));
    assert!(should_forward_edit_keydown(0x52, true));
    assert!(should_forward_edit_keydown(0x42, true));
    assert!(!should_forward_edit_keydown(0x42, false));
    assert!(should_forward_edit_keydown(0x31, true));
    assert!(should_forward_edit_keydown(0x34, true));
    assert!(should_forward_edit_keydown(0x35, true));
    assert!(!should_forward_edit_keydown(0x35, false));
    assert!(!should_forward_edit_keydown(0x36, true));
    assert!(!should_forward_edit_keydown(0x41, false));

    // P1-1: clean AppPersistence is not dirty.
    let dir = temp_dir("persist-clean");
    let persist = AppPersistence::load(&dir);
    assert!(!persist.is_dirty());
    let _ = std::fs::remove_dir_all(&dir);

    // P0-2: merge_wake_view_state preserves active_plan_index, live system_is_dark, dirty UI prefs.
    let mut cur = (*fixture_view_state(false, false)).clone();
    cur.active_plan_index = 1;
    cur.system_is_dark = false;
    cur.top_most = true;
    cur.card_style = crate::state::CardStyle::Ring;
    let mut next = (*fixture_view_state(true, false)).clone();
    next.active_plan_index = 0;
    next.system_is_dark = true;
    next.top_most = false;
    next.card_style = crate::state::CardStyle::Bar;
    let wake_dir = temp_dir("wake-dirty");
    let mut dirty = AppPersistence::load(&wake_dir);
    let _ = std::fs::remove_dir_all(&wake_dir);
    dirty.mark_dirty(Instant::now());
    let merged = merge_wake_view_state(&cur, next, false, dirty.is_dirty());
    assert_eq!(merged.active_plan_index, 1);
    assert!(!merged.system_is_dark);
    assert!(merged.top_most);
    assert_eq!(merged.card_style, crate::state::CardStyle::Ring);
}

#[test]
fn gate_r7_8c_edit_dark_theme_flag_and_hidden_focus_guard() -> Result<(), String> {
    use crate::win32_sys::edit_host::{EditFieldSpec, EditHost};
    use crate::win32_sys::window::Win32Window;

    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let fg_before = get_foreground_hwnd();
    let mut mw = MainWindowSurface::new(60, 60, None, false)?;
    assert!(!Win32Window::is_dark_edit_host(mw.window().hwnd()));
    mw.window()
        .set_edit_colors((0x1F, 0x22, 0x29), (0xF8, 0xFA, 0xFC));
    assert!(Win32Window::is_dark_edit_host(mw.window().hwnd()));
    mw.window()
        .set_edit_colors((0xF8, 0xFA, 0xFC), (0x11, 0x14, 0x1B));
    assert!(!Win32Window::is_dark_edit_host(mw.window().hwnd()));

    let mut host = EditHost::new();
    host.sync_fields(
        mw.window().hwnd(),
        &[EditFieldSpec {
            id: 101,
            x_px: 10,
            y_px: 10,
            w_px: 120,
            h_px: 24,
            frame_w_px: 120,
            value: String::new(),
            placeholder: "示例".to_string(),
            password: false,
            revealed: false,
            visible: true,
        }],
        1.0,
    );
    host.hide_all();
    assert!(!host.focus_field(101));
    host.destroy_all();
    mw.hide();
    assert_eq!(get_foreground_hwnd(), fg_before);
    Ok(())
}

#[test]
fn gate_r7_live1_dark_edit_printwindow_placeholder_contrast_ge_5_5_and_zero_gdi_leak(
) -> Result<(), String> {
    use crate::win32_sys::dib::DibSurface;
    use crate::win32_sys::edit_host::{EditFieldSpec, EditHost};
    use crate::win32_sys::metrics::collect_process_metrics;
    use crate::win32_sys::window::pump_messages;

    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let fg_before = get_foreground_hwnd();

    let mut mw = MainWindowSurface::new(60, 60, None, true)?;
    mw.window()
        .set_edit_colors((0x1F, 0x22, 0x29), (0xF8, 0xFA, 0xFC));
    mw.window().show_no_activate();
    let mut host = EditHost::new();
    host.sync_fields(
        mw.window().hwnd(),
        &[EditFieldSpec {
            id: 201,
            x_px: 12,
            y_px: 12,
            w_px: 220,
            h_px: 26,
            frame_w_px: 220,
            value: String::new(),
            placeholder: "sk-输入 API Key".to_string(),
            password: false,
            revealed: false,
            visible: true,
        }],
        1.0,
    );
    let edit_hwnd = host.child_hwnd(201).ok_or("missing child EDIT HWND")?;
    pump_messages();

    let dib = DibSurface::new(220, 26)?;
    // Warmup cycle before sampling GDI baseline.
    crate::win32_sys::edit_host::test_capture_print_window(edit_hwnd, dib.hdc(), false)?;
    let gdi_pre = collect_process_metrics().gdi_objects;
    for _ in 0..8 {
        crate::win32_sys::edit_host::test_capture_print_window(edit_hwnd, dib.hdc(), true)?;
    }
    let gdi_post = collect_process_metrics().gdi_objects;
    let gdi_delta = gdi_post as i64 - gdi_pre as i64;
    assert_eq!(gdi_delta, 0, "Dark EDIT PrintWindow leaked GDI handles");

    let bg = (0x1Fu8, 0x22u8, 0x29u8);
    let rel_lum = |rgb: (u8, u8, u8)| -> f64 {
        let ch = |c: u8| {
            let s = f64::from(c) / 255.0;
            if s <= 0.03928 {
                s / 12.92
            } else {
                ((s + 0.055) / 1.055).powf(2.4)
            }
        };
        0.2126 * ch(rgb.0) + 0.7152 * ch(rgb.1) + 0.0722 * ch(rgb.2)
    };
    let cr_vs_bg = |rgb: (u8, u8, u8)| -> f64 {
        let (l1, l2) = (rel_lum(rgb), rel_lum(bg));
        (l1.max(l2) + 0.05) / (l1.min(l2) + 0.05)
    };
    let stride = dib.stride_bytes();
    let px = dib.pixels();
    let mut bg_count = 0usize;
    let mut glyph_lums: Vec<(f64, (u8, u8, u8))> = Vec::new();
    for y in 0..26usize {
        for x in 0..220usize {
            let off = y * stride + x * 4;
            let rgb = (px[off + 2], px[off + 1], px[off]);
            let d = rgb
                .0
                .abs_diff(bg.0)
                .max(rgb.1.abs_diff(bg.1))
                .max(rgb.2.abs_diff(bg.2));
            if d <= 2 {
                bg_count += 1;
            } else if d >= 24 {
                glyph_lums.push((cr_vs_bg(rgb), rgb));
            }
        }
    }
    assert!(
        bg_count > 1000,
        "expected #1F2229 background pixels, got {bg_count}"
    );
    assert!(
        glyph_lums.len() >= 20,
        "expected >= 20 Dark EDIT placeholder pixels, got {}",
        glyph_lums.len()
    );
    glyph_lums.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    let top_n = (glyph_lums.len() / 10).max(1);
    let top_cr = glyph_lums.iter().take(top_n).map(|x| x.0).sum::<f64>() / top_n as f64;
    let max_sample = glyph_lums[0];
    eprintln!(
        "QA-R7-LIVE-1 measured: top10%_cr={top_cr:.3}:1 max_cr={:.3}:1 max_rgb=#{:02X}{:02X}{:02X} glyph_px={} gdi_delta={gdi_delta}",
        max_sample.0, max_sample.1 .0, max_sample.1 .1, max_sample.1 .2, glyph_lums.len()
    );
    assert!(
        top_cr >= 5.5,
        "Dark EDIT placeholder contrast {top_cr:.3}:1 < 5.5:1"
    );

    host.destroy_all();
    mw.hide();
    pump_messages();
    assert_eq!(get_foreground_hwnd(), fg_before);
    Ok(())
}
