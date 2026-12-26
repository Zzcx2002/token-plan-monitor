#![forbid(unsafe_code)]

//! Wave R9 Stage `R9-1b` Lane `1B-1` unit tests:
//! - Motion `#8` (`ToggleSwitch` `170ms` `EaseKind::Move` + `0ms` snap + pixel parity)
//! - Motion `#9` (section chevron rotation + `EditHost` defer across all 7 `EDIT`-hosting accordions)
//! - Motion `#10` (`frame_refresh_pulse` RAII bridge)
//! - `badge_pill_width` parity/non-collision & `settings/` static hygiene checks.

use std::collections::BTreeMap;
use std::path::Path;

use tiny_skia::Pixmap;
use tpm_core::presentation::{DARK_PALETTE, LIGHT_PALETTE};
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::anim::{hit_action_key, AnimFrameGuard, MainAnimState};
use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::components::{
    badge_pill_width, draw_badge_pill, draw_collapsible_header, draw_edit_field,
    draw_toggle_switch, BadgeTone,
};
use crate::main_window::settings::dispatch::{dispatch_settings_hit, settings_toggle_state};
use crate::main_window::settings::hookup_probe::cli_capabilities;
use crate::main_window::settings::page_account::render_account_page;
use crate::main_window::settings::page_account_adv::render_account_advanced_section;
use crate::main_window::settings::page_agents::render_agents_page;
use crate::main_window::settings::page_hookup_adv::render_hookup_advanced_section;
use crate::main_window::settings::page_metered_adv::render_metered_advanced_sections;
use crate::main_window::settings::page_prefs::render_prefs_page;
use crate::main_window::settings::{
    SettingsState, EDIT_ACC_BASE_URL, EDIT_ACC_KEY, EDIT_AGENT_COOLDOWN, EDIT_AGENT_KEYWORDS,
    EDIT_HOOK_ENV_KEY, EDIT_MET_BUDGET_DAY, EDIT_MET_PORT, EDIT_PREFS_RETENTION,
};
use crate::main_window::sidebar_anim::SidebarState;
use crate::main_window::tokens_share::{
    frame_refresh_pulse, frame_section_open_t, section_anim_key, set_frame_refresh_pulse,
    FrameRefreshPulseGuard, SidebarAnimFrameGuard,
};
use crate::state::fixture_view_state;
use crate::win32_sys::edit_host::EditFieldSpec;

type SectionDrawFn<'a> =
    &'a dyn Fn(&mut Pixmap, &mut Vec<TextBufItem>, &mut Vec<HitRegion>, &mut Vec<EditFieldSpec>);

fn new_pixmap(w: u32, h: u32) -> Result<Pixmap, &'static str> {
    Pixmap::new(w, h).ok_or("Pixmap::new failed")
}

#[test]
fn motion8_toggle_switch_transitions_and_snaps_instant() -> Result<(), &'static str> {
    assert!(std::mem::size_of::<MainAnimState>() <= 120);
    let mut st = SettingsState::default();
    let actions = [
        HitAction::SettingsToggleAccountNotify,
        HitAction::SettingsToggleProxy,
        HitAction::SettingsToggleMeteredIncludeUsage,
        HitAction::SettingsToggleMeteredUnauthPassthrough,
        HitAction::SettingsToggleMeteredFxEnabled,
        HitAction::SettingsToggleMeteredAlert,
        HitAction::SettingsToggleStartup,
        HitAction::SettingsToggleDefaultCard,
        HitAction::SettingsToggleAgentMaster,
        HitAction::SettingsToggleAgentIsland,
        HitAction::SettingsToggleAgentOnCard,
        HitAction::SettingsToggleAgentIdleIsland,
        HitAction::SettingsToggleAgentNotifyComplete,
        HitAction::SettingsToggleAgentNotifySubagent,
        HitAction::SettingsToggleAgentNotifyApproval,
        HitAction::SettingsToggleAgentOrca,
    ];
    for act in &actions {
        let before = settings_toggle_state(&st, act).ok_or("missing toggle mapping")?;
        if matches!(act, HitAction::SettingsToggleStartup) {
            continue;
        }
        assert!(dispatch_settings_hit(&mut st, act, None, std::ptr::null_mut()).is_some());
        let after = settings_toggle_state(&st, act).ok_or("missing toggle mapping")?;
        assert_ne!(before, after, "action {act:?} did not flip state");
    }

    let key = hit_action_key(&HitAction::SettingsToggleProxy);
    let mut anim = MainAnimState::new(false);
    assert!(anim.set_toggle(key, true, false) && anim.step(0.050) && anim.step(0.035));
    let mid_t = anim.toggle_t(key, true);
    assert!(mid_t > 0.2 && mid_t < 0.95, "unexpected mid_t={mid_t}");
    assert!(anim.set_toggle(key, false, false) && anim.step(0.035));
    let rev_t = anim.toggle_t(key, false);
    assert!(rev_t > 0.05 && rev_t < 0.95, "unexpected rev_t={rev_t}");
    assert!(anim.set_toggle(key, true, true));
    assert!(!anim.is_active() && anim.toggle_t(key, true) == 1.0);

    let render_switch = |snap: MainAnimState, checked: bool| -> Result<Pixmap, &'static str> {
        let mut pm = new_pixmap(120, 32)?;
        let mut texts = Vec::new();
        let mut hits = Vec::new();
        let _g = AnimFrameGuard::enter(snap);
        draw_toggle_switch(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            4.0,
            2.0,
            112.0,
            "代理",
            checked,
            HitAction::SettingsToggleProxy,
            1.0,
            &DARK_PALETTE,
        );
        Ok(pm)
    };
    let mut mid_anim = MainAnimState::new(false);
    mid_anim.set_toggle(key, true, false);
    mid_anim.step(0.085);
    let pm_off = render_switch(MainAnimState::new(false), false)?;
    let pm_mid = render_switch(mid_anim, true)?;
    let pm_on = render_switch(MainAnimState::new(false), true)?;
    assert!(pm_mid.data() != pm_off.data() && pm_mid.data() != pm_on.data());
    Ok(())
}

#[test]
fn motion9_chevron_rotation_and_all_7_edit_sections_defer_until_settled() -> Result<(), &'static str>
{
    let keys = [
        "account:advanced",
        "metered:pipeline",
        "metered:budgets",
        "prefs:advanced",
        "agents:notif",
        "agents:extended",
        "hookup:advanced",
        "hookup:closed_ide",
    ];
    let hashed: Vec<u32> = keys.iter().map(|k| section_anim_key(k)).collect();
    for (i, &k) in hashed.iter().enumerate() {
        assert_ne!(k, 0);
        assert!(!hashed[..i].contains(&k), "collision for {}", keys[i]);
    }

    let mut sb = SidebarState::new(false, 920.0);
    let ak = section_anim_key("account:advanced");
    sb.trigger_section_anim(ak, true, false);
    let draw_hdr = |snap: SidebarState, exp: bool| -> Result<Pixmap, &'static str> {
        let mut pm = new_pixmap(240, 44)?;
        let mut texts = Vec::new();
        let mut hits = Vec::new();
        let _g = SidebarAnimFrameGuard::enter(snap);
        draw_collapsible_header(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            "account:advanced",
            0.0,
            2.0,
            240.0,
            "高级项",
            None,
            None,
            exp,
            1.0,
            &DARK_PALETTE,
        );
        Ok(pm)
    };
    let h0 = draw_hdr(SidebarState::new(false, 920.0), false)?;
    sb.step(0.05, 50);
    let mid_open = {
        let _g = SidebarAnimFrameGuard::enter(sb);
        frame_section_open_t("account:advanced", true)
    };
    assert!(mid_open > 0.1 && mid_open < 0.99);
    let hm = draw_hdr(sb, true)?;
    let h1 = draw_hdr(SidebarState::new(false, 920.0), true)?;
    assert!(h0.data() != hm.data() && hm.data() != h1.data());
    for _ in 0..4 {
        sb.step(0.05, 50);
    }
    assert!(sb.is_section_settled(ak));
    sb.trigger_section_anim(ak, false, true);
    assert!(sb.is_section_settled(ak));

    let check_section = |sec_key: &str,
                         expected_edit_id: u16,
                         expected_preview: &str,
                         draw: SectionDrawFn<'_>|
     -> Result<(), &'static str> {
        let mut anim_sb = SidebarState::new(false, 920.0);
        anim_sb.trigger_section_anim(section_anim_key(sec_key), true, false);
        assert!(!anim_sb.is_section_settled(section_anim_key(sec_key)));
        let (mut pm, mut texts, mut hits, mut edits) =
            (new_pixmap(760, 1200)?, Vec::new(), Vec::new(), Vec::new());
        {
            let _g = SidebarAnimFrameGuard::enter(anim_sb);
            draw(&mut pm, &mut texts, &mut hits, &mut edits);
        }
        let spec = edits
            .iter()
            .find(|e| e.id == expected_edit_id)
            .ok_or("missing expected edit field")?;
        assert!(
            !spec.visible,
            "{sec_key}: EDIT {expected_edit_id} must be deferred while animating"
        );
        assert!(
            texts.iter().any(|t| t.text.contains(expected_preview)),
            "{sec_key}: missing static preview '{expected_preview}' while deferred"
        );
        for _ in 0..4 {
            anim_sb.step(0.05, 50);
        }
        assert!(anim_sb.is_section_settled(section_anim_key(sec_key)));
        let (mut pm2, mut t2, mut h2, mut e2) =
            (new_pixmap(760, 1200)?, Vec::new(), Vec::new(), Vec::new());
        {
            let _g = SidebarAnimFrameGuard::enter(anim_sb);
            draw(&mut pm2, &mut t2, &mut h2, &mut e2);
        }
        let spec2 = e2
            .iter()
            .find(|e| e.id == expected_edit_id)
            .ok_or("missing expected edit field after settle")?;
        assert!(
            spec2.visible,
            "{sec_key}: EDIT {expected_edit_id} must mount once settled"
        );
        Ok(())
    };

    let mut st = SettingsState::default();
    st.expanded_sections.insert("account:advanced".to_string());
    st.acc_base_url = "https://example.test".to_string();
    check_section(
        "account:advanced",
        EDIT_ACC_BASE_URL,
        "https://example.test",
        &|pm, texts, hits, edits| {
            render_account_advanced_section(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
            draw_edit_field(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                EDIT_ACC_KEY,
                "Outside",
                "k",
                "",
                16.0,
                420.0,
                200.0,
                false,
                false,
                None,
                0.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
            assert!(edits.iter().any(|e| e.id == EDIT_ACC_KEY && e.visible));
        },
    )?;

    st.expanded_sections.insert("metered:pipeline".to_string());
    st.met_proxy_port = "18765".to_string();
    check_section(
        "metered:pipeline",
        EDIT_MET_PORT,
        "18765",
        &|pm, texts, hits, edits| {
            render_metered_advanced_sections(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                None,
                None,
                false,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
        },
    )?;

    st.expanded_sections.insert("metered:budgets".to_string());
    st.met_daily_budget = "42".to_string();
    check_section(
        "metered:budgets",
        EDIT_MET_BUDGET_DAY,
        "42",
        &|pm, texts, hits, edits| {
            render_metered_advanced_sections(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                None,
                None,
                false,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
        },
    )?;

    let vs = fixture_view_state(true, false);
    st.expanded_sections.insert("prefs:advanced".to_string());
    st.prefs_retention_days = "90".to_string();
    check_section(
        "prefs:advanced",
        EDIT_PREFS_RETENTION,
        "90",
        &|pm, texts, hits, edits| {
            render_prefs_page(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                &vs,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
        },
    )?;

    st.expanded_sections.insert("agents:notif".to_string());
    st.agent_cooldown_secs = "60".to_string();
    check_section(
        "agents:notif",
        EDIT_AGENT_COOLDOWN,
        "60",
        &|pm, texts, hits, edits| {
            render_agents_page(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                &vs.agents,
                None,
                false,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
        },
    )?;

    st.expanded_sections.insert("agents:extended".to_string());
    st.agent_custom_keywords = "aider".to_string();
    check_section(
        "agents:extended",
        EDIT_AGENT_KEYWORDS,
        "aider",
        &|pm, texts, hits, edits| {
            render_agents_page(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                &vs.agents,
                None,
                false,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
        },
    )?;

    st.hookup_cli = "hermes".to_string();
    st.expanded_sections.insert("hookup:advanced".to_string());
    st.hookup_env_key = "MY_API_KEY".to_string();
    check_section(
        "hookup:advanced",
        EDIT_HOOK_ENV_KEY,
        "MY_API_KEY",
        &|pm, texts, hits, edits| {
            let caps = cli_capabilities("hermes");
            render_hookup_advanced_section(
                &mut pm.as_mut(),
                texts,
                hits,
                edits,
                &st,
                &caps,
                16.0,
                0.0,
                640.0,
                0.0,
                1200.0,
                1.0,
                &DARK_PALETTE,
            );
        },
    )?;
    Ok(())
}

#[test]
fn motion10_frame_refresh_pulse_bridge_clamps_and_resets() {
    assert_eq!(frame_refresh_pulse(), 0.0);
    set_frame_refresh_pulse(1.7);
    assert_eq!(frame_refresh_pulse(), 1.0);
    set_frame_refresh_pulse(-0.4);
    assert_eq!(frame_refresh_pulse(), 0.0);
    {
        let _outer = FrameRefreshPulseGuard::enter(0.65);
        assert!((frame_refresh_pulse() - 0.65).abs() < 1e-6);
        {
            let _inner = FrameRefreshPulseGuard::enter(0.25);
            assert!((frame_refresh_pulse() - 0.25).abs() < 1e-6);
        }
        assert!((frame_refresh_pulse() - 0.65).abs() < 1e-6);
    }
    assert_eq!(frame_refresh_pulse(), 0.0);
}

#[test]
fn badge_pill_width_parity_non_collision_and_settings_hygiene() -> Result<(), &'static str> {
    let mut pm = new_pixmap(760, 400)?;
    for lbl in ["已启用", "已停用", "代理启动失败", "OK", "1.25x"] {
        let mut texts = Vec::new();
        let expected = badge_pill_width(lbl);
        let drawn = draw_badge_pill(
            &mut pm.as_mut(),
            &mut texts,
            10.0,
            10.0,
            lbl,
            BadgeTone::Info,
            1.0,
            &LIGHT_PALETTE,
        );
        assert!((expected - drawn).abs() < f32::EPSILON);
    }

    let mut st = SettingsState::default();
    st.plan_accounts.push(PlanAccountConfig {
        account_id: "a1".to_string(),
        provider: "volcengine".to_string(),
        label: "Work".to_string(),
        region: "cn-beijing".to_string(),
        plan_scope: "coding_plan".to_string(),
        enabled: true,
        extra: BTreeMap::new(),
    });
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    render_account_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        &st,
        None,
        false,
        16.0,
        0.0,
        552.0,
        0.0,
        400.0,
        1.0,
        &LIGHT_PALETTE,
    );
    let badge_t = texts
        .iter()
        .find(|t| t.text == "已启用")
        .ok_or("missing status badge text")?;
    let btn_hit = hits
        .iter()
        .find(|h| matches!(h.action, HitAction::SettingsPushPlanToHookup(0)))
        .ok_or("missing apply-to-CLI hit")?;
    assert!(
        badge_t.x + badge_t.max_w <= btn_hit.x + 1e-3,
        "badge overlaps button: {} > {}",
        badge_t.x + badge_t.max_w,
        btn_hit.x
    );

    let mut ht = Vec::new();
    let mut hh = Vec::new();
    draw_collapsible_header(
        &mut pm.as_mut(),
        &mut ht,
        &mut hh,
        "metered:pipeline",
        16.0,
        0.0,
        552.0,
        "数据采集管道",
        None,
        Some(("代理启动失败", BadgeTone::Warning)),
        false,
        1.0,
        &DARK_PALETTE,
    );
    let hdr_badge = ht
        .iter()
        .find(|t| t.text == "代理启动失败")
        .ok_or("missing header badge")?;
    assert!(hdr_badge.x >= 16.0 && hdr_badge.x + hdr_badge.max_w <= 16.0 + 552.0 - 8.0 + 1e-3);

    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/main_window/settings");
    let entries = std::fs::read_dir(&dir).map_err(|_| "read_dir settings failed")?;
    for entry in entries.flatten() {
        let p = entry.path();
        if p.extension().and_then(|e| e.to_str()) != Some("rs") {
            continue;
        }
        let name = p
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default()
            .to_string();
        if name.ends_with("_tests.rs") {
            continue;
        }
        let src = std::fs::read_to_string(&p).map_err(|_| "read settings file failed")?;
        assert!(
            !src.contains("Color::from_rgba8"),
            "{name}: hardcoded Color::from_rgba8"
        );
        assert!(
            !src.contains("RadialGradient"),
            "{name}: RadialGradient forbidden"
        );
        let lines: Vec<&str> = src.lines().collect();
        for (idx, line) in lines.iter().enumerate() {
            if let Some(pos) = line.find("TextRole::") {
                let tail = &line[pos..];
                let next = lines.get(idx + 1).copied().unwrap_or("");
                let window = format!("{tail} {next}");
                assert!(
                    !window.contains(".5,") && !window.contains(".5)"),
                    "{name}:{}: fractional font literal near TextRole: {window}",
                    idx + 1
                );
            }
        }
    }
    Ok(())
}
