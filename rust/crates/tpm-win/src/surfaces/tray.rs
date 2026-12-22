#![forbid(unsafe_code)]

//! System Tray micro-surface: dynamic `tiny-skia` -> 32bpp RGBA `HICON`,
//! `NIF_INFO` toast/balloon dedup queue (`<= 8`), and `TaskbarCreated` recovery.

use std::collections::VecDeque;

use tiny_skia::{Color, Pixmap};

use crate::render::canvas::{fill_circle, fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::stroke_line;
use crate::state::ViewState;
use crate::win32_sys::tray_sys::{create_hicon_from_rgba, Win32TrayHandle};
use crate::win32_sys::window::Win32Window;

#[allow(dead_code)]
const MAX_ALERT_QUEUE: usize = 8;

#[derive(Debug, Clone, PartialEq, Eq)]
struct PendingAlert {
    dedup_key: String,
    title: String,
    body: String,
    warning: bool,
}

/// System tray icon + balloon notification manager with strict `DestroyIcon` cleanup.
pub struct TraySurface {
    handle: Win32TrayHandle,
    last_tone: String,
    last_agent_badge: u8,
    #[allow(dead_code)]
    pending_alerts: VecDeque<PendingAlert>,
    update_count: u64,
}

impl TraySurface {
    pub fn new(host: &Win32Window, uid: u32) -> Self {
        Self {
            handle: Win32TrayHandle::new(host.hwnd(), uid),
            last_tone: String::new(),
            last_agent_badge: 0,
            pending_alerts: VecDeque::new(),
            update_count: 0,
        }
    }

    #[allow(dead_code)]
    pub fn update_count(&self) -> u64 {
        self.update_count
    }

    /// Re-render and apply the 32x32 dynamic tray icon when visual state changed (or `force`).
    pub fn sync(&mut self, state: &ViewState, tip: &str, force: bool) -> Result<(), String> {
        let tone = state.worst_quota_tone();
        let agent_badge = if state.has_waiting_approval() {
            2u8
        } else if state.has_pulsing_agent() {
            1u8
        } else {
            0u8
        };
        if !force && self.last_tone == tone && self.last_agent_badge == agent_badge {
            return Ok(());
        }
        let pm = render_tray_icon_pixmap(tone, agent_badge)?;
        let hicon = create_hicon_from_rgba(pm.data(), pm.width(), pm.height())?;
        self.handle.add_or_update(hicon, tip)?;
        self.last_tone = tone.to_string();
        self.last_agent_badge = agent_badge;
        self.update_count = self.update_count.saturating_add(1);
        Ok(())
    }

    /// Enqueue a deduplicated alert (`<= 8`) and deliver immediately via `NIF_INFO`.
    #[allow(dead_code)]
    pub fn push_alert(
        &mut self,
        dedup_key: &str,
        title: &str,
        body: &str,
        warning: bool,
    ) -> Result<(), String> {
        if let Some(pos) = self
            .pending_alerts
            .iter()
            .position(|a| a.dedup_key == dedup_key)
        {
            self.pending_alerts.remove(pos);
        }
        while self.pending_alerts.len() >= MAX_ALERT_QUEUE {
            self.pending_alerts.pop_front();
        }
        let alert = PendingAlert {
            dedup_key: dedup_key.to_string(),
            title: title.to_string(),
            body: body.to_string(),
            warning,
        };
        self.handle
            .show_balloon(&alert.title, &alert.body, alert.warning)?;
        self.pending_alerts.push_back(alert);
        Ok(())
    }

    /// Handle Explorer `TaskbarCreated` broadcast by re-adding the tray icon.
    pub fn on_taskbar_created(&mut self, state: &ViewState, tip: &str) -> Result<(), String> {
        self.handle.mark_taskbar_recreated();
        self.sync(state, tip, true)
    }

    pub fn remove(&mut self) {
        self.handle.remove();
        self.last_tone.clear();
    }
}

/// Render 32x32 premultiplied RGBA tray icon matching `core/assets.py`:
/// rounded `#007AFF` tile + open ring + `T` + bottom-right status badge + top-left Agent dot.
pub fn render_tray_icon_pixmap(tone: &str, agent_badge: u8) -> Result<Pixmap, String> {
    let mut pm = Pixmap::new(32, 32).ok_or_else(|| "tray Pixmap::new failed".to_string())?;
    let mut view = pm.as_mut();

    // Base rounded blue tile.
    fill_rounded_rect(
        &mut view,
        2.0,
        2.0,
        28.0,
        28.0,
        7.0,
        Color::from_rgba8(0, 122, 255, 255),
    );
    // Inner subtle highlight border.
    stroke_rounded_rect(
        &mut view,
        2.5,
        2.5,
        27.0,
        27.0,
        6.5,
        1.0,
        Color::from_rgba8(85, 178, 255, 180),
    );
    // Open ring halo + crisp `T` glyph.
    stroke_rounded_rect(
        &mut view,
        7.5,
        7.5,
        17.0,
        17.0,
        8.5,
        2.2,
        Color::from_rgba8(255, 255, 255, 210),
    );
    stroke_line(
        &mut view,
        &[(11.5, 12.0), (20.5, 12.0)],
        2.3,
        Color::from_rgba8(255, 255, 255, 255),
    );
    stroke_line(
        &mut view,
        &[(16.0, 12.0), (16.0, 21.0)],
        2.3,
        Color::from_rgba8(255, 255, 255, 255),
    );

    // Bottom-right quota status badge with white isolation ring.
    let badge_color = match tone {
        "ok" => Color::from_rgba8(52, 199, 89, 255),
        "warning" => Color::from_rgba8(255, 159, 10, 255),
        "error" => Color::from_rgba8(255, 59, 48, 255),
        _ => Color::from_rgba8(142, 142, 147, 255),
    };
    fill_circle(
        &mut view,
        25.0,
        25.0,
        6.2,
        Color::from_rgba8(255, 255, 255, 255),
    );
    fill_circle(&mut view, 25.0, 25.0, 4.8, badge_color);

    // Optional top-left Agent activity dot (approval orange takes precedence over running blue).
    if agent_badge > 0 {
        let dot_color = if agent_badge == 2 {
            Color::from_rgba8(255, 159, 10, 255)
        } else {
            Color::from_rgba8(10, 132, 255, 255)
        };
        fill_circle(
            &mut view,
            6.5,
            6.5,
            4.8,
            Color::from_rgba8(255, 255, 255, 255),
        );
        fill_circle(&mut view, 6.5, 6.5, 3.6, dot_color);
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
}
