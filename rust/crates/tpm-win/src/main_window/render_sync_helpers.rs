#![forbid(unsafe_code)]

//! Hide, Drop, L0 canvas, caption hit-zone, and segmented-thumb helpers extracted from
//! `render_sync.rs` to keep every `.rs` file well below `600 LOC`.

use crate::main_window::input::FocusZone;
use crate::main_window::MainWindowSurface;
use crate::render::palette_presets::{
    active_frame_palette, resolve_l0_bottom, resolve_soft_main_tokens,
};
use crate::render::surface_tokens::{rgb_tuple, rgba_color};
use crate::surfaces::hex_rgb;

impl MainWindowSurface {
    /// Hide Main Window, stop all timers (`0x3041..0x3046`), and release backing buffers.
    pub fn hide(&mut self) {
        self.visible = false;
        self.scroll_anim.snap(self.scroll_y);
        self.quota_anim.snap_all();
        self.overlay_anim.snap_all();
        if self.scroll_dragging {
            self.scroll_dragging = false;
            crate::win32_sys::tray_sys::release_mouse_capture();
        }
        for id in [
            crate::main_window::MAIN_COPY_TIMER_ID,
            crate::main_window::MAIN_SHAKE_TIMER_ID,
            crate::main_window::MAIN_TOAST_TIMER_ID,
        ] {
            self.win.kill_timer(id);
        }
        self.kill_agent_clock_timer();
        self.kill_agent_phase_timer();
        self.kill_anim_timer();
        self.is_resizing = false;
        self.phase_slots.clear();
        self.last_overlay_rects_len = 0;
        self.anim.snap_all();
        self.sidebar.on_hide();
        self.tooltip_warmup_until = None;
        self.focus_zone = FocusZone::None;
        self.pending_scroll_to_bottom = false;
        self.pending_hotkey_toggle_theme = false;
        self.last_anim_tick = None;
        self.settings.on_window_hide();
        self.settings.reset_hookup_dd_scroll();
        self.edit_host.destroy_all();
        self.win.hide();
        self.backing.release();
        self.hits.clear();
        self.texts.clear();
        self.overlay_texts.clear();
        self.overlay_popup_scroll = 0.0;
        self.last_overlay_popup_rect = None;
        self.last_overlay_popup_max_scroll = 0.0;
        self.edits_buf.clear();
    }
}

impl Drop for MainWindowSurface {
    fn drop(&mut self) {
        self.win.kill_timer(crate::main_window::MAIN_COPY_TIMER_ID);
        self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        self.win.kill_timer(crate::main_window::MAIN_TOAST_TIMER_ID);
        self.kill_agent_clock_timer();
        self.kill_agent_phase_timer();
        self.kill_anim_timer();
    }
}

/// Exact `§2.1` `2.0dp` concentric focus ring colors (`+2.0dp` outset).
pub(crate) const fn content_focus_ring_hex(is_dark: bool, is_hc: bool) -> &'static str {
    match (is_dark, is_hc) {
        (false, false) => "#0060D1",
        (true, false) => "#60A5FA",
        (false, true) => "#083EA0",
        (true, true) => "#78C8FF",
    }
}

/// Draw a real `2.0dp * scale` concentric `+2.0dp` rounded focus ring on the active `HitRegion`.
pub(crate) fn draw_content_focus_ring(
    pm: &mut tiny_skia::PixmapMut<'_>,
    rect: [f32; 4],
    scale: f32,
    is_dark: bool,
    is_hc: bool,
) {
    let [x, y, w, h] = rect;
    let color = crate::render::canvas::hex_color(content_focus_ring_hex(is_dark, is_hc), 255);
    crate::render::canvas::stroke_rounded_rect(
        pm,
        (x - 2.0) * scale,
        (y - 2.0) * scale,
        (w + 4.0) * scale,
        (h + 4.0) * scale,
        8.0 * scale,
        2.0 * scale,
        color,
    );
}

pub(crate) fn l0_bottom_color(is_dark: bool) -> tiny_skia::Color {
    rgba_color(resolve_l0_bottom(is_dark, active_frame_palette()))
}

/// D-37 L0 canvas: lock `y < 32dp` strictly to `pal.surface`, fade `y >= 32dp` to L0 bottom.
pub(crate) fn fill_main_l0_canvas(
    pm: &mut tiny_skia::PixmapMut<'_>,
    w_px: u32,
    h_px: u32,
    scale: f32,
    is_dark: bool,
    pal: &tpm_core::presentation::SemanticPalette,
) {
    let top_rgb = hex_rgb(pal.surface);
    let lock_px = (32.0 * scale).ceil().clamp(1.0, h_px as f32) as u32;
    crate::surfaces::fill_active_rect(pm, w_px, lock_px, top_rgb);
    if h_px > lock_px {
        let bot_rgb = rgb_tuple(resolve_l0_bottom(is_dark, active_frame_palette()));
        crate::surfaces::fill_v_grad_rows(pm, w_px, lock_px, h_px, top_rgb, bot_rgb);
    }
}

pub(in crate::main_window) fn is_titlebar_dblclk_zone(
    mw: &MainWindowSurface,
    x_px: i32,
    y_px: i32,
) -> bool {
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    mw.shell_layout()
        .is_caption_dblclk_zone(x_px as f32 / scale, y_px as f32 / scale)
}

pub(in crate::main_window) fn is_titlebar_drag_zone(
    mw: &MainWindowSurface,
    x_px: i32,
    y_px: i32,
) -> bool {
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    mw.shell_layout().is_caption_drag_zone(
        x_px as f32 / scale,
        y_px as f32 / scale,
        mw.win.is_maximized(),
    )
}

#[allow(clippy::too_many_arguments)]
pub(in crate::main_window) fn draw_seg_thumb(
    pm: &mut tiny_skia::PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    r: f32,
    press_t: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    let is_dark = palette.name == "dark";
    let soft = resolve_soft_main_tokens(is_dark, active_frame_palette());
    let inset = crate::main_window::anim::press_inset_px(press_t, scale);
    let (tx, ty) = (x * scale + inset, y * scale + inset);
    let (tw, th) = (
        (w * scale - inset * 2.0).max(2.0),
        (h * scale - inset * 2.0).max(2.0),
    );
    let tr = (r * scale - inset).max(3.0);
    if !is_dark && soft.seg_thumb_shadow[3] > 0 {
        crate::render::canvas::fill_rounded_rect(
            pm,
            tx,
            ty + 1.0 * scale,
            tw,
            th,
            tr,
            rgba_color(soft.seg_thumb_shadow),
        );
    }
    let thumb_bg = rgba_color(soft.seg_thumb_bg);
    let thumb_bd = rgba_color(soft.seg_thumb_border);
    crate::render::gradients::draw_soft_card(
        pm,
        [tx, ty, tw, th, tr],
        [thumb_bg, thumb_bg],
        [thumb_bd, thumb_bd],
        true,
    );
    if is_dark {
        crate::render::canvas_chrome::stroke_soft_top_rim(
            pm,
            tx,
            ty + 1.0,
            tw,
            tr,
            rgba_color(soft.card_top_rim),
        );
    }
}
