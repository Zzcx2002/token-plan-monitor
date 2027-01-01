#![forbid(unsafe_code)]

//! Wave H2 C3 unit tests covering `HIG-20`, `HIG-24..28`, `M7`, `M8`, and `D4-P1-13`.

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

use rust_decimal::Decimal;
use tiny_skia::Pixmap;
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::hookup::matrix::{
    BAILIAN_CODING_ENDPOINT_INTL, BAILIAN_CODING_HOST_CN, BAILIAN_CODING_HOST_INTL,
    BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT,
};
use tpm_core::presentation::{DARK_PALETTE, LIGHT_PALETTE};
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::vault::SecretBackend;

use crate::main_window::bento_heatmap::render_bento_heatmap_with_currency;
use crate::main_window::bento_plan_card::{bento_plan_card_height, render_bento_plan_card};
use crate::main_window::bento_tokens::render_bento_tokens;
use crate::main_window::controls::{estimate_text_width_dp, HitAction};
use crate::main_window::settings::components::{
    draw_collapsible_header, draw_vault_edit_field, BadgeTone, VaultEditMeta,
};
use crate::main_window::settings::hookup_prefs_io::{
    hydrate_hookup_prefs, select_bailian_coding_endpoint,
};
use crate::main_window::settings::page_hookup_banners::metered_key_placeholder;
use crate::main_window::settings::page_prefs::render_prefs_page;
use crate::main_window::settings::SettingsState;
use crate::main_window::sidebar_layout::{footer_version_rect, ShellLayout};
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::PaletteFrameGuard;
use crate::state::{fixture_m3_view_state, PlanAccountView, WindowQuotaView};
use crate::state_dashboard::{HeatmapDayCell, HeatmapTier, PaletteId};
use crate::state_m3::MainTab;
use crate::surfaces::card_chrome::card_chrome_layout;

#[derive(Default)]
struct FailingBackend;

impl SecretBackend for FailingBackend {
    fn get_password(&self, _key: &str) -> CoreResult<Option<String>> {
        Err(CoreError::Vault("WinCred denied".to_string()))
    }
    fn set_password(&self, _key: &str, _secret: &str) -> CoreResult<()> {
        Err(CoreError::Vault("WinCred denied".to_string()))
    }
    fn delete_password(&self, _key: &str) -> CoreResult<bool> {
        Err(CoreError::Vault("WinCred denied".to_string()))
    }
}

#[test]
fn hig24_collapsible_header_never_overlaps_at_narrow_640() -> Result<(), String> {
    let mut pm = Pixmap::new(640, 80).ok_or("pm")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _ = draw_collapsible_header(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        "h2_narrow_sec",
        40.0,
        10.0,
        560.0,
        "非常长的折叠标题用于验证窄屏自右向左预算分配不重叠",
        Some("当前摘要很长也很详细 · 12 项已启用"),
        Some(("已启用", BadgeTone::Success)),
        false,
        1.0,
        &LIGHT_PALETTE,
    );
    let title = texts
        .iter()
        .find(|t| t.x <= 70.0)
        .ok_or("missing title text")?;
    let sum = texts
        .iter()
        .find(|t| t.x > 100.0 && t.text.contains("摘要"))
        .ok_or("missing summary text")?;
    let title_right = title.x + estimate_text_width_dp(&title.text, title.font_dp).min(title.max_w);
    assert!(
        title_right <= sum.x - 7.5,
        "overlap: title_right={title_right:.1} sum.x={:.1}",
        sum.x
    );
    Ok(())
}

#[test]
fn hig25_prefs_palette_grid_wraps_below_swatches_at_narrow_640() -> Result<(), String> {
    let mut pm = Pixmap::new(640, 800).ok_or("pm")?;
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let st = SettingsState::default();
    let vs = fixture_m3_view_state(false);
    render_prefs_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        &st,
        &vs,
        14.0,
        10.0,
        560.0,
        0.0,
        800.0,
        1.0,
        &LIGHT_PALETTE,
    );
    let lbl = texts
        .iter()
        .find(|t| t.text == "配色主题")
        .ok_or("missing 配色主题")?;
    let first_btn = hits
        .iter()
        .find(|h| matches!(h.action, HitAction::SelectColorPalette(_)))
        .ok_or("missing palette button")?;
    assert!(
        first_btn.y >= lbl.y + 20.0,
        "palette button y={} overlaps swatch row y={}",
        first_btn.y,
        lbl.y
    );
    Ok(())
}

#[test]
fn hig26_bento_tokens_usd_formats_kpi_table_and_heatmap_tooltip() -> Result<(), String> {
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let mut vs = (*fixture_m3_view_state(false)).clone();
    vs.metered.currency_symbol = "¥".to_string();
    vs.metered.usd_to_cny_rate = Some(Decimal::from(7));
    if let Some(m3) = vs.m3.as_mut() {
        std::sync::Arc::make_mut(m3).dashboard.heatmap[0] = HeatmapDayCell {
            ymd: (2026, 12, 30),
            tier: HeatmapTier::Level3,
            total_tokens: 120_000,
            requests: 12,
            cost_f64: 14.0,
        };
    }
    let mut ts = TokensTabState {
        currency_usd: true,
        heatmap_expanded: true,
        ..TokensTabState::default()
    };
    let mut pm = Pixmap::new(920, 1200).ok_or("pm")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let pool = BrandIconPool::global();
    render_bento_tokens(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &vs,
        &ts,
        pool,
        false,
        16.0,
        16.0,
        880.0,
        0.0,
        1200.0,
        1.0,
        &LIGHT_PALETTE,
    );
    assert!(
        texts.iter().any(|t| t.text.contains('$')),
        "KPI/table missing $"
    );
    ts.hover_heatmap_idx = Some(0);
    let mut hhits = Vec::new();
    let mut htexts = Vec::new();
    let dash = &vs.m3.as_ref().ok_or("m3")?.dashboard;
    render_bento_heatmap_with_currency(
        &mut pm.as_mut(),
        &mut htexts,
        &mut hhits,
        dash,
        true,
        Some(0),
        None,
        16.0,
        16.0,
        880.0,
        false,
        1.0,
        &LIGHT_PALETTE,
        "¥",
        true,
        Some(Decimal::from(7)),
    );
    let tip_hit = hhits
        .iter()
        .find(|h| {
            h.tooltip
                .as_ref()
                .is_some_and(|ls| ls.iter().any(|l| l.contains("Token")))
        })
        .ok_or("missing heatmap tooltip")?;
    let joined = tip_hit.tooltip.as_ref().ok_or("tip")?.join(" ");
    assert!(
        joined.contains('$') && !joined.contains('¥'),
        "tip={joined}"
    );
    Ok(())
}

#[test]
fn hig27_bento_plan_card_surfaces_last_error_and_honest_single_window() -> Result<(), String> {
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let vs = fixture_m3_view_state(true);
    let pool = BrandIconPool::global();
    let ov = OverviewTabState::default();
    let base_win = |used: f64, tone: &str| WindowQuotaView {
        label: "5h".to_string(),
        used_percent: used,
        threshold_percent: 90.0,
        tone: tone.to_string(),
        reset_label: String::new(),
        risk: String::new(),
        quota: None,
        used: None,
        burn_rate_pct_per_hour: None,
        eta_seconds: None,
        time_progress: None,
    };
    let cases = [
        (100.0, "error", "已耗尽"),
        (95.0, "warning", "余量偏紧"),
        (78.0, "normal", "需关注余量"),
        (20.0, "normal", "余量充沛"),
    ];
    for (used, tone, expect_zh) in cases {
        let acc = PlanAccountView {
            id: "a1".to_string(),
            name: "测试套餐".to_string(),
            brand_id: "volcengine".to_string(),
            tone: tone.to_string(),
            windows: vec![base_win(used, tone)],
            last_error: Some("鉴权失败：密钥已过期".to_string()),
            is_stale: false,
            stale_hint: None,
            updated_hint: None,
            plan_name: Some("Coding Plan".to_string()),
            plan_tier: Some("Pro".to_string()),
            plan_tier_source: None,
        };
        let h = bento_plan_card_height(&acc);
        let mut pm = Pixmap::new(420, (h + 20.0) as u32).ok_or("pm")?;
        let (mut texts, mut hits) = (Vec::new(), Vec::new());
        render_bento_plan_card(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &vs,
            &ov,
            pool,
            &acc,
            0,
            true,
            PaletteId::Blue,
            10.0,
            10.0,
            380.0,
            h,
            1.0,
            &DARK_PALETTE,
        );
        assert!(texts.iter().any(|t| t.text.contains("鉴权失败")));
        assert!(
            texts.iter().any(|t| t.text.contains(expect_zh)),
            "missing {expect_zh}"
        );
        assert!(!texts.iter().any(|t| t.text.contains("当前余量健康")));
    }
    Ok(())
}

#[test]
fn hig28_hit_targets_meet_24dp_floor() {
    let layout = ShellLayout::compute(920.0, 640.0, 180.0, 180.0, MainTab::Overview);
    let ver = footer_version_rect(&layout).unwrap_or([0.0; 4]);
    assert!(
        ver[2] >= 24.0 && ver[3] >= 24.0,
        "footer_version_rect={ver:?}"
    );
    let cg = card_chrome_layout(260.0, 140.0, 1.0);
    assert!(cg.pager_w >= 48.0, "narrow pager_w={} < 48", cg.pager_w);
    assert!(cg.pill_x + cg.pill_w + 6.0 + cg.style_w + 6.0 + cg.pager_w <= cg.theme_left - 3.5);
}

#[test]
fn m7_m8_hig20_and_d4_p1_13_contracts() -> Result<(), String> {
    assert!(!metered_key_placeholder("deepseek").contains("sk-..."));
    assert!(BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT.contains("北京"));

    let tmp = std::env::temp_dir().join(format!("tpm-h2-c3-{}", std::process::id()));
    let _ = fs::remove_dir_all(&tmp);
    fs::create_dir_all(&tmp).map_err(|e| e.to_string())?;
    let mut st = SettingsState {
        hookup_source_kind: "plan".to_string(),
        hookup_provider: "bailian".to_string(),
        hookup_cli: "claude".to_string(),
        hookup_plan_scope_override: "coding_plan".to_string(),
        plan_accounts: vec![PlanAccountConfig {
            account_id: "b1".to_string(),
            provider: "bailian".to_string(),
            region: "cn-beijing".to_string(),
            label: "百炼".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: BTreeMap::new(),
        }],
        ..SettingsState::default()
    };
    select_bailian_coding_endpoint(&mut st, BAILIAN_CODING_ENDPOINT_INTL, Some(&tmp));
    assert_eq!(st.hookup_bailian_coding_endpoint, "intl");
    assert!(
        crate::main_window::settings::hookup_drafts::derive_hookup_url_from_matrix(&st)
            .contains(BAILIAN_CODING_HOST_INTL)
    );
    assert!(!st.hookup_base_url.contains(BAILIAN_CODING_HOST_CN));
    let mut st2 = SettingsState::default();
    hydrate_hookup_prefs(&mut st2, &tmp);
    assert_eq!(st2.hookup_bailian_coding_endpoint, "intl");
    // Corrupt prefs file emits honest warning instead of silent None.
    fs::write(tmp.join("hookup_prefs.json"), b"{bad json").map_err(|e| e.to_string())?;
    hydrate_hookup_prefs(&mut st2, &tmp);
    assert!(st2.hookup_prefs_warning_zh.is_some());
    let _ = fs::remove_dir_all(&tmp);

    // D4-P1-13: Failing Vault backend surfaces honest read error, never "未保存".
    let fail = FailingBackend;
    st.vault_status.refresh_metered_account(&fail, Some("m1"));
    assert!(st.vault_status.metered_account.error_zh.is_some());
    let mut pm = Pixmap::new(640, 140).ok_or("pm")?;
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let meta = VaultEditMeta {
        saved: false,
        masked_hint: None,
        clear_slot_kind: None,
        clear_armed: false,
        vault_error_zh: st.vault_status.metered_account.error_zh.as_deref(),
    };
    let _ = draw_vault_edit_field(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        10,
        "API Key",
        "",
        "请输入 API Key",
        meta,
        12.0,
        12.0,
        520.0,
        false,
        None,
        0.0,
        0.0,
        200.0,
        1.0,
        &LIGHT_PALETTE,
    );
    assert!(texts.iter().any(|t| t.text.contains("凭据读取失败")));
    assert!(!texts.iter().any(|t| t.text == "未保存"));

    // M8: user-visible Windows strings use "悬浮胶囊" instead of "灵动岛".
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    for rel in [
        "src/main_window/settings/page_agents.rs",
        "src/surfaces/island_menu.rs",
        "src/surfaces/menu.rs",
        "src/surfaces/snapshot_hooks.rs",
        "src/bench_scenes.rs",
    ] {
        let s = fs::read_to_string(root.join(rel)).map_err(|e| e.to_string())?;
        assert!(!s.contains("灵动岛"), "{rel} still contains 灵动岛");
    }
    Ok(())
}

#[test]
fn hig26_kpi_card3_usd_savings_never_truncates_at_960dp() -> Result<(), String> {
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let mut vs = (*fixture_m3_view_state(false)).clone();
    vs.metered.currency_symbol = "¥".to_string();
    vs.metered.usd_to_cny_rate = Some(Decimal::from(7));
    if let Some(m3) = vs.m3.as_mut() {
        let m = std::sync::Arc::make_mut(m3);
        m.dashboard.windows[0].cache_saved_cost = Decimal::from(14);
        m.dashboard.windows[0].dims.cache_read = 845_000;
    }
    let ts = TokensTabState {
        currency_usd: true,
        ..TokensTabState::default()
    };
    let mut pm = Pixmap::new(800, 320).ok_or("pm")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_tokens(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &vs,
        &ts,
        BrandIconPool::global(),
        false,
        16.0,
        16.0,
        748.0,
        0.0,
        320.0,
        1.0,
        &LIGHT_PALETTE,
    );
    let sub = texts
        .iter()
        .find(|t| t.text.contains("读 ") && t.text.contains("省 "))
        .ok_or("missing KPI card 3 compact savings subtitle at 960dp")?;
    assert!(
        sub.text.contains('$') && !sub.text.contains("...") && !sub.text.contains('…'),
        "KPI card 3 USD savings truncated: {}",
        sub.text
    );
    assert_eq!(
        crate::main_window::bento_tokens_table::attribution_table_col_count(908.0),
        9
    );
    Ok(())
}
