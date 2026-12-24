#![forbid(unsafe_code)]

//! Independent Dynamic Island right-click context menu (`WS_EX_LAYERED`, zero idle HWND/GDI).
//! Actions: Pin / Expand / Show Idle / Hide. Creates its Win32 window lazily on open
//! and destroys it immediately on hide so idle `USER`/`GDI` handle counts stay unchanged.

use tiny_skia::PixmapMut;
use tpm_core::presentation::resolve_palette;

use super::island::IslandSurface;
use super::layered_shadow::{
    content_hit_pt, draw_layered_shadow, inside_content_rrect, pad_px as shadow_pad_px,
    popup_shadow_spec, window_pos_from_content, POPUP_SHADOW_PAD_DP,
};
use super::{
    clamp_to_work_area, clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba,
    SharedRenderer, SurfaceBacking, TextRow,
};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::draw_checkmark;
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::tray_sys::monitor_work_area_for_point;
use crate::win32_sys::window::{Win32Window, WindowSpec};

const MENU_W_DP: f64 = 168.0;
const ROW_H_DP: f64 = 28.0;
const PAD_DP: f64 = 6.0;
const RADIUS_DP: f64 = 8.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IslandMenuAction {
    TogglePin,
    ToggleExpand,
    DockTopCenter,
    ToggleShowIdle,
    Hide,
}

#[derive(Default)]
pub struct IslandMenuSurface {
    win: Option<Win32Window>,
    backing: SurfaceBacking,
    visible: bool,
    pos: (i32, i32),
    scale: f64,
    hover_idx: Option<usize>,
    items: Vec<(IslandMenuAction, String, bool)>,
}

impl IslandMenuSurface {
    pub const fn new() -> Self {
        Self {
            win: None,
            backing: SurfaceBacking::new(),
            visible: false,
            pos: (0, 0),
            scale: 1.0,
            hover_idx: None,
            items: Vec::new(),
        }
    }

    pub fn hwnd_key(&self) -> Option<usize> {
        self.win.as_ref().map(|w| w.hwnd_key())
    }

    pub fn show_at(
        &mut self,
        cursor: (i32, i32),
        island: &IslandSurface,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        self.items = vec![
            (
                IslandMenuAction::TogglePin,
                if island.is_pinned_pub() {
                    "取消固定".to_string()
                } else {
                    "固定展开".to_string()
                },
                island.is_pinned_pub(),
            ),
            (
                IslandMenuAction::ToggleExpand,
                if island.is_expanded() {
                    "收起灵动岛".to_string()
                } else {
                    "展开灵动岛".to_string()
                },
                false,
            ),
            (
                IslandMenuAction::DockTopCenter,
                "吸附到顶部中央".to_string(),
                false,
            ),
            (
                IslandMenuAction::ToggleShowIdle,
                "空闲时常显".to_string(),
                state.agent_island_show_idle,
            ),
            (IslandMenuAction::Hide, "隐藏灵动岛".to_string(), false),
        ];
        self.hover_idx = None;
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
        if self.win.is_none() {
            let w = Win32Window::create(&WindowSpec {
                title: "TPM Island Menu",
                x: cursor.0,
                y: cursor.1,
                width: MENU_W_DP.round() as i32,
                height: h_dp.round() as i32,
                layered: true,
                tool_window: true,
                resizable: false,
                is_dark,
                surface_rgb: hex_rgb(pal.card),
                border_rgb: hex_rgb(pal.border),
                small_round: false,
            })?;
            w.set_topmost(true);
            self.win = Some(w);
        }
        if let Some(ref w) = self.win {
            self.scale = w.dpi_scale().max(0.5);
            let wp = dp_to_px(MENU_W_DP, self.scale);
            let hp = dp_to_px(h_dp, self.scale);
            let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
            let work = monitor_work_area_for_point(cursor.0, cursor.1);
            self.pos = clamp_to_work_area(cursor.0, cursor.1, wp, hp, work, 0);
            let (wx, wy) = window_pos_from_content(self.pos, pad);
            w.set_position(wx, wy, wp + pad * 2, hp + pad * 2);
        }
        if self.win.is_some() {
            self.visible = true;
            self.render(state, renderer)?;
            if let Some(ref w) = self.win {
                w.show_activate();
                w.focus();
            }
        }
        Ok(())
    }

    pub fn hide(&mut self) {
        if let Some(w) = self.win.take() {
            self.backing.hide_surface(&w, &mut self.visible);
            drop(w);
        } else {
            self.backing.release();
            self.visible = false;
        }
        self.hover_idx = None;
    }

    pub fn on_mouse_move(
        &mut self,
        _x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        let next = self.hit_index(y_px);
        if next != self.hover_idx {
            self.hover_idx = next;
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_click(&mut self, x_px: i32, y_px: i32) -> Option<IslandMenuAction> {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
        let cw = dp_to_px(MENU_W_DP, self.scale);
        let ch = dp_to_px(h_dp, self.scale);
        if !inside_content_rrect(
            x_px,
            y_px,
            cw,
            ch,
            pad,
            RADIUS_DP as f32 * self.scale as f32,
        ) {
            self.hide();
            return None;
        }
        let idx = self.hit_index(y_px)?;
        let act = self.items.get(idx).map(|(a, _, _)| *a);
        self.hide();
        act
    }

    pub fn on_key(&mut self, vk: u16) -> Option<IslandMenuAction> {
        if vk == 0x1B {
            self.hide();
            return None;
        }
        if vk == 0x0D || vk == 0x20 {
            let idx = self.hover_idx?;
            let act = self.items.get(idx).map(|(a, _, _)| *a);
            self.hide();
            return act;
        }
        None
    }

    fn hit_index(&self, y_px: i32) -> Option<usize> {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (_, cy_px) = content_hit_pt((0, y_px), pad);
        let y_dp = cy_px as f64 / self.scale.max(0.5);
        if y_dp < PAD_DP {
            return None;
        }
        let idx = ((y_dp - PAD_DP) / ROW_H_DP).floor() as usize;
        (idx < self.items.len()).then_some(idx)
    }

    fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let Some(ref win) = self.win else {
            return Ok(());
        };
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
        let cw = dp_to_px(MENU_W_DP, self.scale) as u32;
        let ch = dp_to_px(h_dp, self.scale) as u32;
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let pf = pad as f32;
        let pdp = pf / s;
        let w = cw + (pad as u32) * 2;
        let h = ch + (pad as u32) * 2;
        self.backing.with_scratch(renderer, w, h, |dib, pm| {
            clear_active_rect(pm, w, h);
            let mut view: PixmapMut<'_> = pm.as_mut();
            draw_layered_shadow(
                &mut view,
                cw,
                ch,
                pad,
                RADIUS_DP as f32 * s,
                s,
                popup_shadow_spec(is_dark),
            );
            fill_rounded_rect(
                &mut view,
                pf,
                pf,
                cw as f32,
                ch as f32,
                RADIUS_DP as f32 * s,
                hex_rgba(pal.card, 255),
            );
            stroke_rounded_rect(
                &mut view,
                pf + 0.5,
                pf + 0.5,
                cw as f32 - 1.0,
                ch as f32 - 1.0,
                RADIUS_DP as f32 * s,
                1.0,
                hex_rgba(pal.border, 255),
            );
            let mut text_items: Vec<TextRow> = Vec::with_capacity(self.items.len());
            for (i, (_, label, checked)) in self.items.iter().enumerate() {
                let ry = (PAD_DP + i as f64 * ROW_H_DP) as f32;
                if self.hover_idx == Some(i) {
                    fill_rounded_rect(
                        &mut view,
                        pf + PAD_DP as f32 * s,
                        pf + ry * s,
                        (MENU_W_DP - PAD_DP * 2.0) as f32 * s,
                        ROW_H_DP as f32 * s,
                        6.0 * s,
                        hex_rgba(pal.hover, 255),
                    );
                }
                if *checked {
                    draw_checkmark(
                        &mut view,
                        pf + (MENU_W_DP as f32 - 18.0) * s,
                        pf + (ry + ROW_H_DP as f32 * 0.5) * s,
                        10.0 * s,
                        hex_rgba(pal.accent, 255),
                    );
                }
                text_items.push((
                    label.clone(),
                    pdp + 12.0,
                    pdp + ry + 6.0,
                    MENU_W_DP as f32 - 38.0,
                    TextRole::Body,
                    11.5,
                    hex_rgb(pal.text),
                ));
            }
            flush_text_rows_alpha(
                dib,
                pm,
                w,
                h,
                renderer.dwrite.as_ref(),
                &text_items,
                20.0,
                0,
                s,
            );
        })?;
        self.backing
            .present_layered(win, window_pos_from_content(self.pos, pad), 255)
    }
}

/// Persist `island_show_idle` atomically into `agents.json`, preserving unknown keys (`M-1`).
pub(crate) fn persist_island_show_idle(data_dir: &std::path::Path, show_idle: bool) {
    use tpm_core::schema::agents::AgentsFile;
    use tpm_core::schema::{read_json_value, write_schema_json};
    let path = data_dir.join("agents.json");
    let mut af = read_json_value(&path)
        .ok()
        .flatten()
        .map(|v| AgentsFile::from_json_with_migration(&v).0)
        .unwrap_or_default();
    af.agents.island_show_idle = show_idle;
    if let Err(err) = write_schema_json(&path, &af, true) {
        crate::logging::log_warn_rate_limited(
            "island_menu",
            "persist_show_idle",
            std::time::Duration::from_secs(60),
            &format!("failed to persist agents.json: {err}"),
        );
    }
}

/// Persist `island_pinned` / `island_expanded` atomically into `appearance.json` (`M-1`).
pub(crate) fn persist_island_ui_state(data_dir: &std::path::Path, pinned: bool, expanded: bool) {
    use tpm_core::schema::config::AppearancePreferences;
    use tpm_core::schema::{read_json_value, write_schema_json};
    let path = data_dir.join("appearance.json");
    let mut ap = read_json_value(&path)
        .ok()
        .flatten()
        .map(|v| AppearancePreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    ap.extra
        .insert("island_pinned".to_string(), serde_json::Value::Bool(pinned));
    ap.extra.insert(
        "island_expanded".to_string(),
        serde_json::Value::Bool(expanded),
    );
    if let Err(err) = write_schema_json(&path, &ap, true) {
        crate::logging::log_warn_rate_limited(
            "island_menu",
            "persist_ui_state",
            std::time::Duration::from_secs(60),
            &format!("failed to persist appearance.json: {err}"),
        );
    }
}

/// Apply an `IslandMenuAction` to `island`, `state`, `main_win`, and persist to disk (`M-1`).
pub(crate) fn apply_island_menu_action(
    act: IslandMenuAction,
    island: &mut IslandSurface,
    state: &mut std::sync::Arc<ViewState>,
    main_win: &mut crate::main_window::MainWindowSurface,
    data_dir: &std::path::Path,
    renderer: &SharedRenderer,
) {
    match act {
        IslandMenuAction::TogglePin => {
            island.toggle_pin();
            persist_island_ui_state(data_dir, island.is_pinned_pub(), island.is_expanded());
            let _ = island.render(state, renderer);
        }
        IslandMenuAction::ToggleExpand => {
            let _ = island.set_expanded(!island.is_expanded(), state, renderer);
            persist_island_ui_state(data_dir, island.is_pinned_pub(), island.is_expanded());
        }
        IslandMenuAction::DockTopCenter => {
            let (px, py) = island.dock_to_top_center(state, renderer);
            crate::app_drag::persist_island_pos_opt(data_dir, px, py);
        }
        IslandMenuAction::ToggleShowIdle => {
            let mut next = (**state).clone();
            next.agent_island_show_idle = !next.agent_island_show_idle;
            main_win.settings.agent_island_show_idle = next.agent_island_show_idle;
            persist_island_show_idle(data_dir, next.agent_island_show_idle);
            *state = std::sync::Arc::new(next);
            let _ = island.render(state, renderer);
        }
        IslandMenuAction::Hide => {
            island.set_manually_hidden(true);
            island.hide();
        }
    }
}

/// Dispatch an event targeting the lazy `IslandMenuSurface`; returns `true` if consumed.
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_island_menu_event(
    menu: &mut IslandMenuSurface,
    hwnd_key: usize,
    ev: &crate::win32_sys::events::WindowEvent,
    island: &mut IslandSurface,
    state: &mut std::sync::Arc<ViewState>,
    main_win: &mut crate::main_window::MainWindowSurface,
    data_dir: &std::path::Path,
    renderer: &SharedRenderer,
) -> bool {
    use crate::win32_sys::events::WindowEvent;
    if menu.hwnd_key() != Some(hwnd_key) {
        return false;
    }
    match ev {
        WindowEvent::KeyDown { vk } => {
            if let Some(a) = menu.on_key(*vk) {
                apply_island_menu_action(a, island, state, main_win, data_dir, renderer);
            }
            true
        }
        WindowEvent::MouseMove { x, y } => {
            menu.on_mouse_move(*x, *y, state, renderer);
            true
        }
        WindowEvent::LButtonUp { x, y } => {
            if let Some(a) = menu.on_click(*x, *y) {
                apply_island_menu_action(a, island, state, main_win, data_dir, renderer);
            }
            true
        }
        WindowEvent::Activate { active: false } => {
            menu.hide();
            true
        }
        _ => false,
    }
}
