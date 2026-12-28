#![forbid(unsafe_code)]

//! Strictly in-memory multi-CLI batch selection, rollback journal lifecycle,
//! honest 3-state banner state, and inline confirm scroll-well routing (`D-29`, `D-40`).

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::path::{Path, PathBuf};

use tpm_core::hookup::batch::{BatchRollbackJournal, BATCH_CLI_ORDER};
use tpm_core::hookup::zcode_probe::probe_zcode_running;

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

/// Explicit per-CLI overrides configured inside Zone 2 inline `"微调/还原"` drawer.
/// Unset fields ALWAYS inherit Zone 1 unified plan/model/endpoint (`FR-R10-11`).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CliDrawerOverride {
    pub model_override: Option<String>,
    pub api_mode: Option<String>,
    pub auth_style: Option<String>,
    pub env_key: Option<String>,
    pub reasoning_effort: Option<String>,
    pub subagent_model: Option<String>,
    pub auto_mode_model: Option<String>,
    pub openclaw_agent_id: Option<String>,
}

impl CliDrawerOverride {
    pub fn is_active(&self) -> bool {
        self.model_override.is_some()
            || self.api_mode.is_some()
            || self.auth_style.is_some()
            || self.env_key.is_some()
            || self.reasoning_effort.is_some()
            || self.subagent_model.is_some()
            || self.auto_mode_model.is_some()
            || self.openclaw_agent_id.is_some()
    }
}

/// Pure in-memory batch UI state (only `selected_clis` persists in `hookup_prefs.json`).
#[derive(Debug, Default)]
pub struct HookupBatchUiState {
    pub selected_clis: BTreeSet<String>,
    pub expanded_uninstalled: HashSet<String>,
    pub expanded_drawer_cli: Option<String>,
    pub cli_overrides: BTreeMap<String, CliDrawerOverride>,
    pub zcode_running: bool,
    pub account_dropdown_open: bool,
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

    pub fn select_installed_only(&mut self) {
        self.selected_clis.clear();
        if let Some(probes) = self.cli_probes.as_deref() {
            for p in probes {
                if p.installed && BATCH_CLI_ORDER.contains(&p.cli_id) {
                    self.selected_clis.insert(p.cli_id.to_string());
                }
            }
        }
        self.selection_initialized = true;
    }

    pub fn select_all(&mut self) {
        self.selected_clis.clear();
        for &id in BATCH_CLI_ORDER {
            self.selected_clis.insert(id.to_string());
        }
        self.selection_initialized = true;
    }

    pub fn clear_all(&mut self) {
        self.selected_clis.clear();
        self.selection_initialized = true;
    }

    pub fn clear_overrides(&mut self) {
        self.cli_overrides.clear();
    }

    pub fn toggle_drawer(&mut self, cli_id: &str) {
        if !BATCH_CLI_ORDER.contains(&cli_id) {
            return;
        }
        if self.expanded_drawer_cli.as_deref() == Some(cli_id) {
            self.expanded_drawer_cli = None;
        } else {
            self.expanded_drawer_cli = Some(cli_id.to_string());
        }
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
        self.refresh_batch_cli_probes_with_zcode(home_override, None);
    }

    pub fn refresh_batch_cli_probes_with_zcode(
        &mut self,
        home_override: Option<&Path>,
        zcode_running_override: Option<bool>,
    ) {
        let env = HookupEnv::for_home(home_override);
        let home = resolve_home(home_override);
        let probes = probe_all_batch_clis_with_env(&home, &env);
        let zcode_path = env.zcode_config_path(&home);
        self.hookup_batch.zcode_running = match zcode_running_override {
            Some(v) => v,
            None if cfg!(test)
                || cfg!(feature = "ui-snapshot")
                || crate::win32_sys::window::no_activate_test_mode() =>
            {
                false
            }
            None => probe_zcode_running(Some(&zcode_path))
                .map_or(true, |r| r.running || r.lock_dir_present),
        };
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
