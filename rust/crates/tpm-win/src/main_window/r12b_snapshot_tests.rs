#![forbid(unsafe_code)]

//! Wave R12B diff-only snapshot registry, Gate #7 opaque alpha, Pass-2 `远程主机` Tooltip,
//! and Gate #9 banned-text checks across all 11 new R12B scenes (178 total).

use std::collections::HashSet;

use crate::gate9_display_text_tests::check_display_text;
use crate::main_window::chrome::layout_hover_tooltip;
use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::build_snapshot_scenes;
use crate::ui_snapshot_scenes_r12b::R12B_REMOTE_TOOLTIP_MATCH;
use crate::win32_sys::dwrite::{begin_test_text_capture, take_test_text_capture};

const EXPECTED_R12B_IDS: &[&str] = &[
    "main/settings_r12b_agents_installed/light/100pct",
    "main/settings_r12b_agents_installed/dark/100pct",
    "main/settings_r12b_agents_narrow_640/dark/100pct",
    "main/settings_r12b_agents_hc/light/100pct",
    "main/settings_r12b_agents_hc/dark/100pct",
    "main/overview_r12b_remote_agent/light/100pct",
    "main/overview_r12b_remote_agent/dark/100pct",
    "island/island_r12b_expanded_remote/dark/100pct",
    "island/island_r12b_collapsed_remote/dark/100pct",
    "card/card_r12b_remote_and_new_agents/dark/100pct",
    "main/hookup_r12b_preselected_from_agents/dark/100pct",
];

fn px_rgba(f: &RawSurfaceFrame, x: u32, y: u32) -> (u8, u8, u8, u8) {
    let i = ((y * f.width + x) * 4) as usize;
    (f.bgra[i + 2], f.bgra[i + 1], f.bgra[i], f.bgra[i + 3])
}

#[test]
fn r12b_11_scenes_178_total_gate7_alpha_tooltip_and_gate9_text() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let scenes = build_snapshot_scenes();
    assert_eq!(scenes.len(), 178, "expected 178 total snapshot scenes");

    let all_ids: HashSet<&str> = scenes.iter().map(|s| s.id.as_str()).collect();
    assert_eq!(all_ids.len(), 178, "duplicate scene IDs");
    for &id in EXPECTED_R12B_IDS {
        assert!(all_ids.contains(id), "missing R12B scene {id}");
    }

    let renderer = SharedRenderer::new();
    let mut violations = Vec::new();
    for scene in scenes {
        if !EXPECTED_R12B_IDS.contains(&scene.id.as_str()) {
            continue;
        }
        begin_test_text_capture();
        let (_, _, frame) = (scene.render)(&renderer)?;
        let texts = take_test_text_capture();

        if scene.surface == "main" || scene.surface == "card" {
            assert!(frame.opaque, "{}", scene.id);
            assert!(
                frame.bgra.as_chunks::<4>().0.iter().all(|p| p[3] == 255),
                "non-opaque pixel in {}",
                scene.id
            );
        } else {
            assert!(!frame.opaque, "{}", scene.id);
            for x in 0..frame.width {
                assert_eq!(px_rgba(&frame, x, 0).3, 0);
                assert_eq!(px_rgba(&frame, x, frame.height - 1).3, 0);
            }
        }

        if scene.variant == "overview_r12b_remote_agent" {
            assert!(
                texts.iter().any(|t| t == "远程"),
                "{} missing pure-Chinese 远程 pill; texts={texts:?}",
                scene.id
            );
            assert!(
                texts.iter().any(|t| t.contains(R12B_REMOTE_TOOLTIP_MATCH)),
                "{} missing Pass-2 HoverTooltip '{R12B_REMOTE_TOOLTIP_MATCH}'; texts={texts:?}",
                scene.id
            );
            let spec = layout_hover_tooltip(
                &[R12B_REMOTE_TOOLTIP_MATCH.to_string()],
                260.0,
                260.0,
                920.0,
                640.0,
            )
            .ok_or("tooltip layout")?;
            assert!(spec.rect[2] > 60.0 && spec.rect[3] > 20.0);
        }
        if scene.variant == "island_r12b_collapsed_remote" {
            assert!(
                !texts.iter().any(|t| t.contains("MacBook-Air")),
                "collapsed island must never inline remote hostname"
            );
        }
        if scene.variant == "island_r12b_expanded_remote" {
            assert!(texts.iter().any(|t| t == "远程"));
        }
        if scene.variant == "settings_r12b_agents_installed"
            || scene.variant == "settings_r12b_agents_narrow_640"
            || scene.variant == "settings_r12b_agents_hc"
        {
            for must in [
                "监控的 Agent (8 已装)",
                "扫描已装",
                "检查更新",
                "保存监控设置",
                "有更新 v2.1.18",
                "仅本地",
                "一键带入 9-CLI 接入 (3)",
            ] {
                assert!(
                    texts.iter().any(|t| t.contains(must)),
                    "{} missing '{must}'; texts={texts:?}",
                    scene.id
                );
            }
        }

        for txt in texts {
            if let Some(reason) = check_display_text(&txt, false) {
                violations.push(format!("[{}] {}", scene.id, reason));
            }
        }
    }
    assert!(violations.is_empty(), "Gate #9 violations: {violations:?}");
    Ok(())
}
