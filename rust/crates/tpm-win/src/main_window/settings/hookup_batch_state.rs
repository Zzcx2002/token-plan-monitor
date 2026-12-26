#![forbid(unsafe_code)]

//! Strictly in-memory multi-CLI batch selection, rollback journal lifecycle,
//! honest 3-state banner state, and inline confirm scroll-well routing (`D-29`, `D-40`).

use std::collections::{BTreeSet, HashSet};
use std::path::{Path, PathBuf};

use tpm_core::hookup::batch::{BatchRollbackJournal, BATCH_CLI_ORDER};

use crate::main_window::settings::hookup_paths::{resolve_home, HookupEnv};
use crate::main_window::settings::hookup_probe::{
    probe_all_batch_clis_with_env, probe_cli_hookup_badge_with_env,
};
use crate::main_window::settings::page_hookup_confirm::HookupConfirmState;
use crate::main_window::settings::SettingsState;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BatchCliProbe {
    pub cli_id: &'static str,
    pub cli_label: &'static str,
    pub installed: bool,
    pub resolved_path: PathBuf,
    pub status_badge: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BatchRowOutcomeKind {
    Written,
    RolledBack,
    Failed,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BatchBannerRow {
    pub cli_target: &'static str,
    pub cli_label: &'static str,
    pub kind: BatchRowOutcomeKind,
    pub detail: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BatchBannerKind {
    Success {
        written_count: usize,
    },
    RolledBack {
        failed_cli_label: &'static str,
        reason: String,
        reverted_count: usize,
    },
    Error {
        message: String,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HookupBatchBanner {
    pub kind: BatchBannerKind,
    pub rows: Vec<BatchBannerRow>,
}

/// Pure in-memory batch UI state (NEVER serialized; zero plaintext secrets).
#[derive(Debug, Default)]
pub struct HookupBatchUiState {
    pub selected_clis: BTreeSet<String>,
    pub expanded_uninstalled: HashSet<String>,
    pub cli_probes: Option<Vec<BatchCliProbe>>,
    pub selection_initialized: bool,
    pub journal: Option<BatchRollbackJournal>,
    pub banner: Option<HookupBatchBanner>,
}

impl HookupBatchUiState {
    pub fn selected_ordered(&self) -> Vec<&'static str> {
        BATCH_CLI_ORDER
            .iter()
            .copied()
            .filter(|id| self.selected_clis.contains(*id))
            .collect()
    }

    pub fn toggle_cli(&mut self, cli_id: &str) {
        if !BATCH_CLI_ORDER.contains(&cli_id) {
            return;
        }
        if !self.selected_clis.remove(cli_id) {
            self.selected_clis.insert(cli_id.to_string());
        }
        self.selection_initialized = true;
    }

    pub fn toggle_expand_uninstalled(&mut self, cli_id: &str) {
        if !self.expanded_uninstalled.remove(cli_id) {
            self.expanded_uninstalled.insert(cli_id.to_string());
        }
    }

    /// Undo button visibility strictly requires a live journal covering >= 1 file.
    pub fn can_undo(&self) -> bool {
        self.journal.as_ref().is_some_and(|j| j.total_files() > 0)
    }

    pub fn clear_journal_and_banner(&mut self) {
        self.journal = None;
        self.banner = None;
    }

    /// Store fresh probe results; on first load, check ONLY installed CLIs (`D-40`).
    pub fn apply_probes(&mut self, probes: Vec<BatchCliProbe>) {
        if !self.selection_initialized {
            self.selected_clis.clear();
            for p in &probes {
                if p.installed {
                    self.selected_clis.insert(p.cli_id.to_string());
                }
            }
            self.selection_initialized = true;
        }
        self.cli_probes = Some(probes);
    }

    pub fn probe_for(&self, cli_id: &str) -> Option<&BatchCliProbe> {
        self.cli_probes
            .as_deref()
            .and_then(|list| list.iter().find(|p| p.cli_id == cli_id))
    }
}

impl SettingsState {
    pub fn refresh_batch_cli_probes(&mut self, home_override: Option<&Path>) {
        let env = HookupEnv::for_home(home_override);
        let home = resolve_home(home_override);
        let probes = probe_all_batch_clis_with_env(&home, &env);
        self.hookup_batch.apply_probes(probes);
        self.hookup_status_badge = probe_cli_hookup_badge_with_env(&self.hookup_cli, &home, &env);
    }

    /// Route mouse wheel strictly to the inline batch diff scroll well (`D-29` zero inertia).
    pub fn try_scroll_batch_confirm(
        &mut self,
        delta: i16,
        hover_pos: Option<(f32, f32)>,
        outer_max_scroll: f32,
    ) -> bool {
        let Some(HookupConfirmState::Batch(b)) = self.hookup_confirm.as_mut() else {
            return false;
        };
        let max_s = b.well_max_scroll_dp.get();
        if max_s <= 0.5 {
            return false;
        }
        let in_well =
            hover_pos
                .zip(b.well_rect_dp.get())
                .is_some_and(|((hx, hy), [x, y, w, h])| {
                    hx >= x && hx <= x + w && hy >= y && hy <= y + h
                });
        if in_well || outer_max_scroll <= 1.0 {
            b.scroll_y = (b.scroll_y - (delta as f32 / 120.0) * 44.0).clamp(0.0, max_s);
            return true;
        }
        false
    }
}
