#![forbid(unsafe_code)]

//! Wave R12A diff-only snapshot registry, Gate #7 opaque alpha, Pass-2 Tooltip, and Gate #9 text checks.

use std::collections::HashSet;

use crate::gate9_display_text_tests::check_display_text;
use crate::main_window::chrome::layout_hover_tooltip;
use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::build_snapshot_scenes;
use crate::ui_snapshot_scenes_r12a::{R12A_TOOLTIP_ANCHOR, R12A_TOOLTIP_LINES};
use crate::win32_sys::dwrite::{begin_test_text_capture, take_test_text_capture};

const EXPECTED_R12A_IDS: &[&str] = &[
    "main/overview_r12a_bento/light/100pct",
    "main/overview_r12a_bento/dark/100pct",
    "main/overview_r12a_ultrawide_1440/dark/100pct",
    "main/tokens_r12a_bento_wide_1280/light/100pct",
    "main/tokens_r12a_bento_wide_1280/dark/100pct",
    "main/tokens_r12a_narrow_700/dark/100pct",
    "main/palette_r12a_indigo/light/100pct",
    "main/palette_r12a_teal/light/100pct",
    "main/palette_r12a_hc/light/100pct",
    "main/palette_r12a_hc/dark/100pct",
    "island/island_r12a_collapsed_bare/dark/100pct",
    "island/island_r12a_expanded_stripped/dark/100pct",
    "card/card_r12a_tier_and_wc/dark/100pct",
    "main/overview_r12a_hover_tooltip/dark/100pct",
];

fn px_rgba(f: &RawSurfaceFrame, x: u32, y: u32) -> (u8, u8, u8, u8) {
    let i = ((y * f.width + x) * 4) as usize;
    (f.bgra[i + 2], f.bgra[i + 1], f.bgra[i], f.bgra[i + 3])
}

#[test]
fn r12a_14_scenes_167_total_gate7_alpha_tooltip_and_gate9_text() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let scenes = build_snapshot_scenes();
    assert_eq!(scenes.len(), 167, "expected 167 total snapshot scenes");

    let all_ids: HashSet<&str> = scenes.iter().map(|s| s.id.as_str()).collect();
    assert_eq!(all_ids.len(), 167, "duplicate scene IDs");
    for &id in EXPECTED_R12A_IDS {
        assert!(all_ids.contains(id), "missing R12A scene {id}");
    }

    let renderer = SharedRenderer::new();
    let mut violations = Vec::new();
    for scene in scenes {
        if !EXPECTED_R12A_IDS.contains(&scene.id.as_str()) {
            continue;
        }
        let is_tip = scene.variant == "overview_r12a_hover_tooltip";
        begin_test_text_capture();
        let (_, _, frame) = (scene.render)(&renderer)?;
        let texts = take_test_text_capture();
        if scene.surface == "main" || scene.surface == "card" {
            assert!(frame.opaque);
            assert!(frame.bgra.as_chunks::<4>().0.iter().all(|p| p[3] == 255));
        } else {
            assert!(!frame.opaque);
            for x in 0..frame.width {
                assert_eq!(px_rgba(&frame, x, 0).3, 0);
                assert_eq!(px_rgba(&frame, x, frame.height - 1).3, 0);
            }
        }
        if is_tip {
            let lines: Vec<String> = R12A_TOOLTIP_LINES
                .iter()
                .map(|s| (*s).to_string())
                .collect();
            let spec = layout_hover_tooltip(
                &lines,
                R12A_TOOLTIP_ANCHOR.0,
                R12A_TOOLTIP_ANCHOR.1,
                920.0,
                640.0,
            )
            .ok_or("R12A tooltip layout missing")?;
            let [tx, ty, tw, th] = spec.rect;
            assert!(tx >= 0.0 && ty >= 0.0 && tx + tw <= 920.0 && ty + th <= 640.0);
            let (r, g, b, a) = px_rgba(&frame, (tx + tw * 0.5) as u32, (ty + 3.0) as u32);
            assert_eq!(a, 255);
            assert_eq!((r, g, b), (42, 46, 56), "expected BLUE_DARK card_elevated");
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
