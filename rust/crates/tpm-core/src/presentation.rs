#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};

/// 4-tier visual headroom spectrum shared across Windows and future macOS FFI clients.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HeadroomLevel {
    Abundant,
    Steady,
    Tight,
    Critical,
}

impl HeadroomLevel {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Abundant => "abundant",
            Self::Steady => "steady",
            Self::Tight => "tight",
            Self::Critical => "critical",
        }
    }
}

/// Clamp remaining percent to `[0.0, 100.0]` for display surfaces (matches Python `display_remaining`).
pub fn display_remaining(used_percent: f64) -> f64 {
    (100.0 - used_percent).clamp(0.0, 100.0)
}

/// Classify remaining quota into the 4-tier visual headroom spectrum
/// (exact mirror of `core/presentation.py::headroom_level`).
pub fn headroom_level(
    used_percent: f64,
    tone: &str,
    risk: &str,
    threshold_percent: f64,
) -> HeadroomLevel {
    let raw_remaining = 100.0 - used_percent;
    let remaining = display_remaining(used_percent);
    if tone == "error" || remaining <= 0.0 {
        return HeadroomLevel::Critical;
    }
    if raw_remaining < threshold_percent || (tone == "warning" && risk == "偏低") {
        return HeadroomLevel::Critical;
    }
    if risk == "重置待确认" || remaining < 30.0 {
        return HeadroomLevel::Tight;
    }
    if remaining < 60.0 {
        return HeadroomLevel::Steady;
    }
    HeadroomLevel::Abundant
}

/// Semantic color palette tokens (Track 2 solid surfaces, zero UI dependency).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SemanticPalette {
    pub name: &'static str,
    pub surface: &'static str,
    pub card: &'static str,
    pub border: &'static str,
    pub field: &'static str,
    pub text: &'static str,
    pub muted: &'static str,
    pub accent: &'static str,
    pub chrome_close_hover: &'static str,
    pub headroom_abundant: &'static str,
    pub headroom_steady: &'static str,
    pub headroom_tight: &'static str,
    pub headroom_critical: &'static str,
    pub status_ok_dot: &'static str,
    pub status_warning_dot: &'static str,
    pub status_error_dot: &'static str,
}

pub const LIGHT_PALETTE: SemanticPalette = SemanticPalette {
    name: "light",
    surface: "#F3F4F6",
    card: "#FFFFFF",
    border: "#D8DCE3",
    field: "#F8FAFC",
    text: "#14171F",
    muted: "#5E6675",
    accent: "#007AFF",
    chrome_close_hover: "#C42B1C",
    headroom_abundant: "#34C759",
    headroom_steady: "#3B9BFF",
    headroom_tight: "#F59E0B",
    headroom_critical: "#F97316",
    status_ok_dot: "#248A3D",
    status_warning_dot: "#D97706",
    status_error_dot: "#DC2626",
};

pub const DARK_PALETTE: SemanticPalette = SemanticPalette {
    name: "dark",
    surface: "#1C1E24",
    card: "#252830",
    border: "#313540",
    field: "#1F2229",
    text: "#F5F7FA",
    muted: "#939BA9",
    accent: "#409CFF",
    chrome_close_hover: "#C42B1C",
    headroom_abundant: "#4ADE80",
    headroom_steady: "#68B5FF",
    headroom_tight: "#FCD34D",
    headroom_critical: "#FB923C",
    status_ok_dot: "#34D399",
    status_warning_dot: "#FBBF24",
    status_error_dot: "#F87171",
};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn headroom_tiers_match_python_thresholds() {
        assert_eq!(
            headroom_level(20.0, "ok", "", 10.0),
            HeadroomLevel::Abundant
        );
        assert_eq!(headroom_level(50.0, "ok", "", 10.0), HeadroomLevel::Steady);
        assert_eq!(headroom_level(75.0, "ok", "", 10.0), HeadroomLevel::Tight);
        assert_eq!(
            headroom_level(92.0, "ok", "", 10.0),
            HeadroomLevel::Critical
        );
        assert_eq!(
            headroom_level(105.0, "ok", "", 10.0),
            HeadroomLevel::Critical
        );
        assert_eq!(
            headroom_level(10.0, "ok", "重置待确认", 10.0),
            HeadroomLevel::Tight
        );
        assert_eq!(
            headroom_level(10.0, "error", "", 10.0),
            HeadroomLevel::Critical
        );
        assert_eq!(LIGHT_PALETTE.surface, "#F3F4F6");
        assert_eq!(DARK_PALETTE.surface, "#1C1E24");
    }
}
