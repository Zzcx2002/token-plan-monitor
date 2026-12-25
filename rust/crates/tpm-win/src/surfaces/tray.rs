#![forbid(unsafe_code)]

//! System Tray micro-surface: dynamic `tiny-skia` -> 32bpp RGBA `HICON`,
//! `NIF_INFO` toast/balloon dedup queue (`<= 8`), and `TaskbarCreated` recovery.

use tiny_skia::Pixmap;

use crate::render::app_icon::{draw_app_icon, AppIconStatus};
use crate::state::ViewState;
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::tray_extra::small_icon_size_px_for_tray;
use crate::win32_sys::tray_sys::{create_hicon_from_rgba, Win32TrayHandle};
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
    owner_hwnd: Hwnd,
    uid: u32,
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
            owner_hwnd: host.hwnd(),
            uid,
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
        let size_px = small_icon_size_px_for_tray(self.owner_hwnd, self.uid);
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

/// Priority for the single 6 o'clock status dot:
/// `error` > `warning || WaitingApproval(2)` > `Running(1)` > `unconfigured` > `ok`.
pub(crate) fn tray_icon_status(tone: &str, agent_badge: u8) -> AppIconStatus {
    if tone == "error" {
        AppIconStatus::Error
    } else if tone == "warning" || agent_badge == 2 {
        AppIconStatus::Warning
    } else if agent_badge == 1 {
        AppIconStatus::Active
    } else if tone == "ok" {
        AppIconStatus::Ok
    } else {
        AppIconStatus::Muted
    }
}

/// Render 32x32 premultiplied RGBA tray icon using the shared Obsidian Gauge renderer.
#[allow(dead_code)]
pub fn render_tray_icon_pixmap(tone: &str, agent_badge: u8) -> Result<Pixmap, String> {
    render_tray_icon_pixmap_sized(tone, agent_badge, 32)
}

/// Render DPI-sized premultiplied RGBA tray icon with single 6 o'clock status dot.
pub fn render_tray_icon_pixmap_sized(
    tone: &str,
    agent_badge: u8,
    size_px: u32,
) -> Result<Pixmap, String> {
    let sz = size_px.clamp(16, 64);
    let mut pm = Pixmap::new(sz, sz).ok_or_else(|| "tray Pixmap::new failed".to_string())?;
    draw_app_icon(
        &mut pm.as_mut(),
        0.0,
        0.0,
        sz as f32,
        tray_icon_status(tone, agent_badge),
    );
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
    fn tray_icon_status_priority_matrix_is_exact() {
        for badge in [0u8, 1, 2] {
            assert_eq!(tray_icon_status("error", badge), AppIconStatus::Error);
            assert_eq!(tray_icon_status("warning", badge), AppIconStatus::Warning);
        }
        assert_eq!(tray_icon_status("ok", 2), AppIconStatus::Warning);
        assert_eq!(tray_icon_status("unconfigured", 2), AppIconStatus::Warning);
        assert_eq!(tray_icon_status("ok", 1), AppIconStatus::Active);
        assert_eq!(tray_icon_status("unconfigured", 1), AppIconStatus::Active);
        assert_eq!(tray_icon_status("unconfigured", 0), AppIconStatus::Muted);
        assert_eq!(tray_icon_status("ok", 0), AppIconStatus::Ok);
    }

    #[test]
    fn tray_dot_encodes_status_without_occluding_t() -> Result<(), String> {
        let cases = [
            ("error", 2u8, (0xFFu8, 0x45u8, 0x3Au8)),
            ("warning", 1u8, (0xFF, 0x9F, 0x0A)),
            ("ok", 2u8, (0xFF, 0x9F, 0x0A)),
            ("ok", 1u8, (0x38, 0x98, 0xFF)),
            ("unconfigured", 0u8, (0x8E, 0x8E, 0x93)),
            ("ok", 0u8, (0x30, 0xD1, 0x58)),
        ];
        for sz in [16u32, 32u32] {
            let mut ref_t: Option<(u8, u8, u8)> = None;
            for (tone, badge, exp) in cases {
                let pm = render_tray_icon_pixmap_sized(tone, badge, sz)?;
                let (tx, ty, dx, dy) = if sz <= 26 {
                    let u = sz as f32 / 16.0;
                    (
                        (8.0 * u) as u32,
                        (8.0 * u) as u32,
                        (8.0 * u) as u32,
                        (12.1 * u) as u32,
                    )
                } else {
                    let u = sz as f32 / 1024.0;
                    (
                        (512.0 * u) as u32,
                        (520.0 * u) as u32,
                        (512.0 * u) as u32,
                        (748.0 * u) as u32,
                    )
                };
                let t = pm.pixel(tx, ty).ok_or("missing T pixel")?;
                let t_rgb = (t.red(), t.green(), t.blue());
                if sz <= 26 {
                    assert!(t_rgb.0 >= 190 && t_rgb.1 >= 190 && t_rgb.2 >= 190);
                } else {
                    assert_eq!(t_rgb, (0xF8, 0xFA, 0xFC));
                }
                if let Some(prev) = ref_t {
                    assert_eq!(t_rgb, prev);
                } else {
                    ref_t = Some(t_rgb);
                }
                let d = pm.pixel(dx, dy).ok_or("missing dot pixel")?;
                assert!(
                    (i16::from(d.red()) - i16::from(exp.0)).abs() <= 20
                        && (i16::from(d.green()) - i16::from(exp.1)).abs() <= 20
                        && (i16::from(d.blue()) - i16::from(exp.2)).abs() <= 20,
                    "sz={sz} tone={tone} badge={badge} got=({},{},{}) exp~={exp:?}",
                    d.red(),
                    d.green(),
                    d.blue()
                );
            }
        }
        Ok(())
    }
}
