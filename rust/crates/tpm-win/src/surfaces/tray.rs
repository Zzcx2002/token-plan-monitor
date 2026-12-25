#![forbid(unsafe_code)]

//! System Tray micro-surface: dynamic `tiny-skia` -> 32bpp RGBA `HICON`,
//! `NIF_INFO` toast/balloon dedup queue (`<= 8`), and `TaskbarCreated` recovery.

use tiny_skia::{Color, Pixmap};

use crate::render::canvas::{fill_circle, fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::stroke_line;
use crate::state::ViewState;
use crate::win32_sys::tray_sys::{create_hicon_from_rgba, small_icon_size_px, Win32TrayHandle};
use crate::win32_sys::window::Win32Window;

/// Build a dynamic UTF-16-safe (`<= 127` chars) tray tooltip covering plans and active Agents.
pub fn format_tray_tooltip(state: &ViewState) -> String {
    let mut parts: Vec<String> = Vec::new();
    if state.accounts.is_empty() {
        parts.push("Token Plan Monitor · 未配置".to_string());
    } else {
        for acc in state.accounts.iter().take(2) {
            let pct = acc
                .windows
                .first()
                .map(|w| format!("{:.0}%", (100.0 - w.used_percent).clamp(0.0, 100.0)))
                .unwrap_or_else(|| "—".to_string());
            parts.push(format!("{} {pct}", acc.name));
        }
        if state.accounts.len() > 2 {
            parts.push(format!("+{}", state.accounts.len() - 2));
        }
    }
    let active_agents = state
        .agents
        .iter()
        .filter(|a| !matches!(a.phase, crate::state::AgentPhase::Idle))
        .count()
        + state.agent_overflow;
    if state.agent_enabled && active_agents > 0 {
        parts.push(format!("Agent {active_agents}"));
    }
    let joined = parts.join(" · ");
    let mut out = String::new();
    let mut units = 0usize;
    for ch in joined.chars() {
        let len = ch.len_utf16();
        if units + len > 127 {
            break;
        }
        out.push(ch);
        units += len;
    }
    out
}

/// System tray icon + balloon notification manager with strict `DestroyIcon` cleanup.
pub struct TraySurface {
    handle: Win32TrayHandle,
    last_tone: String,
    last_agent_badge: u8,
    last_tip: String,
    last_size_px: u32,
    update_count: u64,
}

impl TraySurface {
    pub fn new(host: &Win32Window, uid: u32) -> Self {
        Self {
            handle: Win32TrayHandle::new(host.hwnd(), uid),
            last_tone: String::new(),
            last_agent_badge: 0,
            last_tip: String::new(),
            last_size_px: 0,
            update_count: 0,
        }
    }

    #[allow(dead_code)]
    pub fn update_count(&self) -> u64 {
        self.update_count
    }

    /// Re-render and apply the DPI-sized dynamic tray icon when visual state changed (or `force`).
    /// When only `tip` changed, refreshes `NIF_TIP` without rebuilding the `HICON`.
    pub fn sync(&mut self, state: &ViewState, tip: &str, force: bool) -> Result<(), String> {
        let tone = state.worst_quota_tone();
        let agent_badge = if state.has_waiting_approval() {
            2u8
        } else if state.has_pulsing_agent() {
            1u8
        } else {
            0u8
        };
        let size_px = small_icon_size_px();
        let icon_dirty = force
            || self.last_tone != tone
            || self.last_agent_badge != agent_badge
            || self.last_size_px != size_px;
        if !icon_dirty {
            if self.last_tip != tip {
                self.handle.update_tip(tip)?;
                self.last_tip = tip.to_string();
            }
            return Ok(());
        }
        let pm = render_tray_icon_pixmap_sized(tone, agent_badge, size_px)?;
        let hicon = create_hicon_from_rgba(pm.data(), pm.width(), pm.height())?;
        let newly_added = self.handle.add_or_update(hicon, tip)?;
        if newly_added {
            crate::logging::log_info(
                "tray",
                &format!(
                    "tray registered uid={} size_px={size_px}",
                    self.handle.uid()
                ),
            );
        }
        self.last_tone = tone.to_string();
        self.last_agent_badge = agent_badge;
        self.last_tip = tip.to_string();
        self.last_size_px = size_px;
        self.update_count = self.update_count.saturating_add(1);
        Ok(())
    }

    /// Deliver a notification immediately via `NIF_INFO` (dedup handled by `AlertMailbox`).
    pub fn push_alert(
        &mut self,
        _dedup_key: &str,
        title: &str,
        body: &str,
        warning: bool,
    ) -> Result<(), String> {
        self.handle.show_balloon(title, body, warning)
    }

    /// Handle Explorer `TaskbarCreated` broadcast by re-adding the tray icon.
    pub fn on_taskbar_created(&mut self, state: &ViewState, tip: &str) -> Result<(), String> {
        self.handle.mark_taskbar_recreated();
        self.sync(state, tip, true)
    }

    pub fn remove(&mut self) {
        self.handle.remove();
        self.last_tone.clear();
        self.last_tip.clear();
        self.last_size_px = 0;
    }
}

/// Render 32x32 premultiplied RGBA tray icon matching `core/assets.py`.
#[allow(dead_code)]
pub fn render_tray_icon_pixmap(tone: &str, agent_badge: u8) -> Result<Pixmap, String> {
    render_tray_icon_pixmap_sized(tone, agent_badge, 32)
}

/// Render DPI-sized premultiplied RGBA tray icon with dual-encoded status glyphs (`!`/`×`/`—`).
pub fn render_tray_icon_pixmap_sized(
    tone: &str,
    agent_badge: u8,
    size_px: u32,
) -> Result<Pixmap, String> {
    let sz = size_px.clamp(16, 64);
    let mut pm = Pixmap::new(sz, sz).ok_or_else(|| "tray Pixmap::new failed".to_string())?;
    let mut view = pm.as_mut();
    let k = sz as f32 / 32.0;

    // Base rounded blue tile.
    fill_rounded_rect(
        &mut view,
        2.0 * k,
        2.0 * k,
        28.0 * k,
        28.0 * k,
        7.0 * k,
        Color::from_rgba8(0, 122, 255, 255),
    );
    // Inner subtle highlight border.
    stroke_rounded_rect(
        &mut view,
        2.5 * k,
        2.5 * k,
        27.0 * k,
        27.0 * k,
        6.5 * k,
        (1.0 * k).max(0.8),
        Color::from_rgba8(85, 178, 255, 180),
    );
    // Open ring halo + crisp `T` glyph.
    stroke_rounded_rect(
        &mut view,
        7.5 * k,
        7.5 * k,
        17.0 * k,
        17.0 * k,
        8.5 * k,
        (2.2 * k).max(1.2),
        Color::from_rgba8(255, 255, 255, 210),
    );
    stroke_line(
        &mut view,
        &[(11.5 * k, 12.0 * k), (20.5 * k, 12.0 * k)],
        (2.3 * k).max(1.2),
        Color::from_rgba8(255, 255, 255, 255),
    );
    stroke_line(
        &mut view,
        &[(16.0 * k, 12.0 * k), (16.0 * k, 21.0 * k)],
        (2.3 * k).max(1.2),
        Color::from_rgba8(255, 255, 255, 255),
    );

    // Bottom-right quota status badge with white isolation ring + dual-encoded glyph.
    let badge_color = match tone {
        "ok" => Color::from_rgba8(52, 199, 89, 255),
        "warning" => Color::from_rgba8(255, 159, 10, 255),
        "error" => Color::from_rgba8(255, 59, 48, 255),
        _ => Color::from_rgba8(107, 114, 128, 255),
    };
    let (bx, by) = (24.5 * k, 24.5 * k);
    fill_circle(
        &mut view,
        bx,
        by,
        6.6 * k,
        Color::from_rgba8(255, 255, 255, 255),
    );
    fill_circle(&mut view, bx, by, 5.2 * k, badge_color);
    let fg = Color::from_rgba8(255, 255, 255, 255);
    let gw = (1.3 * k).max(0.9);
    match tone {
        "warning" => {
            // `!` glyph
            stroke_line(&mut view, &[(bx, by - 3.0 * k), (bx, by + 0.6 * k)], gw, fg);
            fill_circle(&mut view, bx, by + 2.6 * k, (0.85 * k).max(0.7), fg);
        }
        "error" => {
            // `×` glyph
            stroke_line(
                &mut view,
                &[(bx - 2.3 * k, by - 2.3 * k), (bx + 2.3 * k, by + 2.3 * k)],
                gw,
                fg,
            );
            stroke_line(
                &mut view,
                &[(bx + 2.3 * k, by - 2.3 * k), (bx - 2.3 * k, by + 2.3 * k)],
                gw,
                fg,
            );
        }
        "ok" => {}
        _ => {
            // `—` glyph (unconfigured / unknown)
            stroke_line(&mut view, &[(bx - 2.5 * k, by), (bx + 2.5 * k, by)], gw, fg);
        }
    }

    // Optional top-left Agent activity dot (approval orange takes precedence over running blue).
    if agent_badge > 0 {
        let dot_color = if agent_badge == 2 {
            Color::from_rgba8(255, 159, 10, 255)
        } else {
            Color::from_rgba8(10, 132, 255, 255)
        };
        fill_circle(
            &mut view,
            6.5 * k,
            6.5 * k,
            4.8 * k,
            Color::from_rgba8(255, 255, 255, 255),
        );
        fill_circle(&mut view, 6.5 * k, 6.5 * k, 3.6 * k, dot_color);
    }

    Ok(pm)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::win32_sys::metrics::collect_process_metrics;
    use crate::win32_sys::tray_sys::copy_utf16_truncated;

    #[test]
    fn tray_hicon_cycle_leaks_zero_gdi_and_user_objects() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let pm = render_tray_icon_pixmap("warning", 2)?;
        assert_eq!((pm.width(), pm.height()), (32, 32));
        // Warm up DLL/cache once.
        let warm = create_hicon_from_rgba(pm.data(), 32, 32)?;
        drop(warm);
        let pre = collect_process_metrics();
        for tone in ["ok", "warning", "error", "unconfigured"] {
            let p = render_tray_icon_pixmap(tone, 1)?;
            let icon = create_hicon_from_rgba(p.data(), 32, 32)?;
            drop(icon);
        }
        let post = collect_process_metrics();
        assert_eq!(post.gdi_objects as i64 - pre.gdi_objects as i64, 0);
        assert_eq!(post.user_objects as i64 - pre.user_objects as i64, 0);
        Ok(())
    }

    #[test]
    fn utf16_truncation_keeps_nul_and_never_splits_surrogates() {
        let mut buf = [0u16; 8];
        copy_utf16_truncated(&mut buf, "abcdef🚀z");
        assert_eq!(buf[7], 0);
        let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        assert_eq!(len, 6);
        assert!(String::from_utf16(&buf[..len]).is_ok());
    }

    #[test]
    fn tray_unconfigured_badge_uses_high_contrast_slate() -> Result<(), String> {
        let pm = render_tray_icon_pixmap_sized("unconfigured", 0, 32)?;
        // Sample inside unconfigured badge below the horizontal `—` bar (x=24, y=27).
        let px = pm.pixel(24, 27).ok_or("missing badge pixel")?;
        assert_eq!(
            (px.red(), px.green(), px.blue(), px.alpha()),
            (107, 114, 128, 255)
        );
        Ok(())
    }
}
