#![forbid(unsafe_code)]

//! Wave R12A (`D-62` Option B) 4-mode HC icon color and cutout foreground table.
//! Split from `agent_phase_anim.rs` so every `.rs` file stays strictly `<= 600 LOC`.

use tpm_core::presentation::SemanticPalette;

use crate::state::AgentPhase;
use crate::state_dashboard::PaletteId;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum PhaseColorMode {
    StdLight = 0,
    StdDark = 1,
    HcLight = 2,
    HcDark = 3,
}

#[inline]
pub const fn resolve_phase_color_mode(is_dark: bool, is_hc: bool) -> PhaseColorMode {
    match (is_dark, is_hc) {
        (false, false) => PhaseColorMode::StdLight,
        (true, false) => PhaseColorMode::StdDark,
        (false, true) => PhaseColorMode::HcLight,
        (true, true) => PhaseColorMode::HcDark,
    }
}

#[inline]
pub fn phase_color_mode_for_palette(pal: &SemanticPalette) -> PhaseColorMode {
    let is_dark = pal.name == "dark";
    let is_hc = crate::render::palette_presets::active_frame_palette() == PaletteId::Hc
        || pal.border == "#5E626E"
        || pal.border == "#8E94A4";
    resolve_phase_color_mode(is_dark, is_hc)
}

/// 4-mode HC icon color table matching `wave-r12a-phase-icons-option-b.md` §2.
pub const fn phase_icon_rgb(phase: AgentPhase, mode: PhaseColorMode) -> [u8; 3] {
    match (phase, mode) {
        (AgentPhase::Running, PhaseColorMode::StdLight) => [0x00, 0x7A, 0xFF],
        (AgentPhase::Running, PhaseColorMode::StdDark) => [0x60, 0xA5, 0xFA],
        (AgentPhase::Running, PhaseColorMode::HcLight) => [0x08, 0x3E, 0xA0],
        (AgentPhase::Running, PhaseColorMode::HcDark) => [0x78, 0xC8, 0xFF],
        (AgentPhase::Waiting, PhaseColorMode::StdLight) => [0x5E, 0x67, 0x76],
        (AgentPhase::Waiting, PhaseColorMode::StdDark) => [0xA3, 0xAC, 0xBC],
        (AgentPhase::Waiting, PhaseColorMode::HcLight) => [0x35, 0x38, 0x40],
        (AgentPhase::Waiting, PhaseColorMode::HcDark) => [0xCB, 0xD2, 0xDF],
        (AgentPhase::WaitingApproval, PhaseColorMode::StdLight) => [0xC2, 0x60, 0x0A],
        (AgentPhase::WaitingApproval, PhaseColorMode::StdDark) => [0xFB, 0xBF, 0x24],
        (AgentPhase::WaitingApproval, PhaseColorMode::HcLight) => [0x96, 0x46, 0x00],
        (AgentPhase::WaitingApproval, PhaseColorMode::HcDark) => [0xFC, 0xD3, 0x4D],
        (AgentPhase::Completed, PhaseColorMode::StdLight) => [0x1E, 0x7A, 0x34],
        (AgentPhase::Completed, PhaseColorMode::StdDark) => [0x34, 0xD3, 0x99],
        (AgentPhase::Completed, PhaseColorMode::HcLight) => [0x11, 0x63, 0x29],
        (AgentPhase::Completed, PhaseColorMode::HcDark) => [0x4A, 0xDE, 0x80],
        (AgentPhase::Error, PhaseColorMode::StdLight) => [0xDC, 0x26, 0x26],
        (AgentPhase::Error, PhaseColorMode::StdDark) => [0xF8, 0x71, 0x71],
        (AgentPhase::Error, PhaseColorMode::HcLight) => [0xB9, 0x1C, 0x1C],
        (AgentPhase::Error, PhaseColorMode::HcDark) => [0xFF, 0x8A, 0x8A],
        (AgentPhase::Idle, PhaseColorMode::StdLight) => [0x64, 0x69, 0x75],
        (AgentPhase::Idle, PhaseColorMode::StdDark) => [0x8E, 0x96, 0xA6],
        (AgentPhase::Idle, PhaseColorMode::HcLight) => [0x35, 0x38, 0x40],
        (AgentPhase::Idle, PhaseColorMode::HcDark) => [0xCB, 0xD2, 0xDF],
    }
}

/// 4-mode cutout foreground table for `WaitingApproval` `!` and `Completed` checkmark.
pub const fn phase_cutout_rgb(mode: PhaseColorMode) -> [u8; 3] {
    match mode {
        PhaseColorMode::StdLight | PhaseColorMode::HcLight => [0xFF, 0xFF, 0xFF],
        PhaseColorMode::StdDark => [0x14, 0x16, 0x1B],
        PhaseColorMode::HcDark => [0x0E, 0x10, 0x15],
    }
}
