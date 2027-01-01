#![forbid(unsafe_code)]

//! Wave H1 Stage 2 diff-only snapshot registry, Gate #7 alpha, and Gate #9 text checks (182 total).

use std::collections::HashSet;

use crate::gate9_display_text_tests::check_display_text;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::build_snapshot_scenes;
use crate::win32_sys::dwrite::{begin_test_text_capture, take_test_text_capture};

const EXPECTED_H1_IDS: &[&str] = &[
    "island/h1_island_expanded_orca/dark/100pct",
    "main/h1_hookup_key_pool_hint_and_401/light/100pct",
    "main/h1_hookup_key_pool_hint_and_401/dark/100pct",
    "main/h1_hookup_focus_ring_and_confirm/dark/100pct",
];

#[test]
fn h1_4_scenes_182_total_gate7_alpha_and_gate9_text() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let scenes = build_snapshot_scenes();
    assert_eq!(scenes.len(), 182, "expected 182 total snapshot scenes");

    let all_ids: HashSet<&str> = scenes.iter().map(|s| s.id.as_str()).collect();
    assert_eq!(all_ids.len(), 182, "duplicate scene IDs");
    for &id in EXPECTED_H1_IDS {
        assert!(all_ids.contains(id), "missing H1 scene {id}");
    }

    let renderer = SharedRenderer::new();
    let mut violations = Vec::new();
    for scene in scenes {
        if !EXPECTED_H1_IDS.contains(&scene.id.as_str()) {
            continue;
        }
        begin_test_text_capture();
        let (_, _, frame) = (scene.render)(&renderer)?;
        let texts = take_test_text_capture();

        if scene.surface == "main" {
            assert!(frame.opaque, "{}", scene.id);
            assert!(
                frame.bgra.as_chunks::<4>().0.iter().all(|p| p[3] == 255),
                "non-opaque pixel in {}",
                scene.id
            );
        } else {
            assert!(!frame.opaque, "{}", scene.id);
        }
        if scene.variant == "h1_hookup_key_pool_hint_and_401" {
            assert!(
                texts.iter().any(|t| t.contains("HTTP 401")),
                "{} missing 401 banner text; texts={texts:?}",
                scene.id
            );
        }
        if scene.variant == "h1_island_expanded_orca" {
            assert!(
                texts.iter().any(|t| t == "Orca"),
                "{} missing Orca pill text; texts={texts:?}",
                scene.id
            );
        }
        let allow_edit_url = scene.surface == "main";
        for txt in texts {
            if let Some(reason) = check_display_text(&txt, allow_edit_url) {
                violations.push(format!("[{}] {}", scene.id, reason));
            }
        }
    }
    assert!(violations.is_empty(), "Gate #9 violations: {violations:?}");
    Ok(())
}
