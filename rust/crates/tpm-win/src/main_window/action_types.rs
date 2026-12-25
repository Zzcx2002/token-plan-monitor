#![forbid(unsafe_code)]

//! Redacted `MainWindowAction` enum + tooltip/crosshair hover update split from `actions.rs`.

use crate::main_window::MainWindowSurface;
use crate::state_m3::MainTab;

#[derive(Clone)]
pub enum MainWindowAction {
    None,
    Hide,
    ToggleTheme,
    SetTheme(String),
    ToggleCardStyle,
    ToggleTopmost,
    RefreshNow,
    HistoryAccountChanged(Option<String>),
    PrefsSaved {
        default_show_card: bool,
        retention_days: u32,
    },
    HookupMenu,
    FetchModelsAsync {
        gen: u64,
        req: Box<tpm_core::hookup::catalog::CatalogFetchRequest>,
    },
    ProbeAgentsAsync {
        gen: u64,
    },
    ExportReady {
        kind: String,
        contents: String,
    },
}

impl std::fmt::Debug for MainWindowAction {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::FetchModelsAsync { gen, req } => f
                .debug_struct("FetchModelsAsync")
                .field("gen", gen)
                .field("req", req)
                .finish(),
            Self::None => f.write_str("None"),
            Self::Hide => f.write_str("Hide"),
            Self::ToggleTheme => f.write_str("ToggleTheme"),
            Self::SetTheme(s) => f.debug_tuple("SetTheme").field(s).finish(),
            Self::ToggleCardStyle => f.write_str("ToggleCardStyle"),
            Self::ToggleTopmost => f.write_str("ToggleTopmost"),
            Self::RefreshNow => f.write_str("RefreshNow"),
            Self::HistoryAccountChanged(a) => {
                f.debug_tuple("HistoryAccountChanged").field(a).finish()
            }
            Self::PrefsSaved {
                default_show_card,
                retention_days,
            } => f
                .debug_struct("PrefsSaved")
                .field("default_show_card", default_show_card)
                .field("retention_days", retention_days)
                .finish(),
            Self::HookupMenu => f.write_str("HookupMenu"),
            Self::ProbeAgentsAsync { gen } => f
                .debug_struct("ProbeAgentsAsync")
                .field("gen", gen)
                .finish(),
            Self::ExportReady { kind, .. } => {
                f.debug_struct("ExportReady").field("kind", kind).finish()
            }
        }
    }
}

impl PartialEq for MainWindowAction {
    fn eq(&self, other: &Self) -> bool {
        use MainWindowAction as A;
        match (self, other) {
            (A::None, A::None)
            | (A::Hide, A::Hide)
            | (A::ToggleTheme, A::ToggleTheme)
            | (A::ToggleCardStyle, A::ToggleCardStyle)
            | (A::ToggleTopmost, A::ToggleTopmost)
            | (A::RefreshNow, A::RefreshNow)
            | (A::HookupMenu, A::HookupMenu) => true,
            (A::SetTheme(a), A::SetTheme(b)) => a == b,
            (A::HistoryAccountChanged(a), A::HistoryAccountChanged(b)) => a == b,
            (
                A::PrefsSaved {
                    default_show_card: d1,
                    retention_days: r1,
                },
                A::PrefsSaved {
                    default_show_card: d2,
                    retention_days: r2,
                },
            ) => d1 == d2 && r1 == r2,
            (
                A::FetchModelsAsync { gen: g1, req: r1 },
                A::FetchModelsAsync { gen: g2, req: r2 },
            ) => {
                g1 == g2
                    && r1.provider == r2.provider
                    && r1.cli_id == r2.cli_id
                    && r1.base_url == r2.base_url
            }
            (A::ProbeAgentsAsync { gen: g1 }, A::ProbeAgentsAsync { gen: g2 }) => g1 == g2,
            (
                A::ExportReady {
                    kind: k1,
                    contents: c1,
                },
                A::ExportReady {
                    kind: k2,
                    contents: c2,
                },
            ) => k1 == k2 && c1 == c2,
            _ => false,
        }
    }
}

impl Eq for MainWindowAction {}

/// Update tooltip & chart crosshair hover state; returns `true` when repaint is needed.
pub(super) fn update_hover_state(
    mw: &mut MainWindowSurface,
    x: f32,
    y: f32,
    prev_pos: Option<(f32, f32)>,
) -> bool {
    let prev_tip = prev_pos.and_then(|(px, py)| {
        mw.hits
            .iter()
            .rev()
            .find(|r| r.contains(px, py) && r.tooltip.is_some())
            .and_then(|r| r.tooltip.clone())
    });
    let next_tip = mw
        .hits
        .iter()
        .rev()
        .find(|r| r.contains(x, y) && r.tooltip.is_some())
        .and_then(|r| r.tooltip.clone());
    let chart_dirty = match mw.active_tab {
        MainTab::Tokens => {
            let prev = mw.tokens.hover_x_dp;
            mw.tokens.hover_x_dp = next_tip.as_ref().map(|_| x);
            prev != mw.tokens.hover_x_dp
        }
        MainTab::History => {
            let prev = mw.history.hover_x_dp;
            mw.history.hover_x_dp = next_tip.as_ref().map(|_| x);
            prev != mw.history.hover_x_dp
        }
        _ => false,
    };
    chart_dirty || prev_tip != next_tip
}
