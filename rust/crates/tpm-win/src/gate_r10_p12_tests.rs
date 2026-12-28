#![forbid(unsafe_code)]

//! Wave R10A-4 `P1-2` assertions for 4-row compact `DesktopCard` stacked plans
//! (extracted from `gate_r10_extra_tests.rs` to keep every `.rs <= 600 LOC`).

use tiny_skia::Pixmap;
use tpm_core::presentation::DARK_PALETTE;

use crate::state::{CardPlanMode, CardTabMode, ViewState};
use crate::surfaces::card_render::card_render_metered::stacked_plan_row_geom_adaptive;
use crate::surfaces::card_render::draw_card_body_centered;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dwrite::TextRole;

pub(super) fn assert_stacked_plans_4row_no_truncation(
    st: &ViewState,
    renderer: &SharedRenderer,
) -> Result<(), String> {
    let mk_acc =
        |id: &str, name: &str, brand: &str, w1: (&str, f64, &str), w2: Option<(&str, f64)>| {
            let mut a = st.accounts[0].clone();
            a.id = id.into();
            a.name = name.into();
            a.brand_id = brand.into();
            a.last_error = None;
            a.is_stale = false;
            a.windows.truncate(1);
            a.windows[0].label = w1.0.into();
            a.windows[0].used_percent = w1.1;
            a.windows[0].reset_label = w1.2.into();
            if let Some((l2, u2)) = w2 {
                let mut c = a.windows[0].clone();
                c.label = l2.into();
                c.used_percent = u2;
                c.reset_label.clear();
                a.windows.push(c);
            }
            a
        };
    let mut st4n = st.clone();
    st4n.card_tab_mode = CardTabMode::Plans;
    st4n.card_plan_mode = CardPlanMode::Stacked;
    st4n.accounts = vec![
        mk_acc(
            "n1",
            "Volc",
            "volcengine",
            ("5h", 64.0, ""),
            Some(("周", 82.0)),
        ),
        mk_acc("n2", "Bailian", "bailian", ("月", 31.0, "12d"), None),
        mk_acc("n3", "Kimi", "kimi", ("5h", 93.0, "28m"), None),
        mk_acc("n4", "MiniMax", "minimax", ("5h", 46.0, "1h40m"), None),
    ];
    let mut pm4 = Pixmap::new(320, 214).ok_or("pm4")?;
    let (mut t4, mut m4, mut h4) = (Vec::new(), 0u64, Vec::new());
    draw_card_body_centered(
        &mut pm4.as_mut(),
        &mut t4,
        &mut m4,
        &mut h4,
        &st4n,
        renderer,
        &DARK_PALETTE,
        true,
        320.0,
        214.0,
        1.0,
    );
    let num4: Vec<&str> = t4
        .iter()
        .filter(|r| r.4 == TextRole::Numeric)
        .map(|r| r.0.as_str())
        .collect();
    assert_eq!(
        num4,
        vec![
            "5h 36% · 周 18%",
            "月 69% · 12d",
            "5h 7% · 28m",
            "5h 54% · 1h40m"
        ]
    );
    let mut st4a = st4n;
    st4a.accounts = vec![
        mk_acc(
            "a1",
            "Antigravity",
            "antigravity",
            ("5h", 62.0, ""),
            Some(("周", 84.0)),
        ),
        mk_acc(
            "a2",
            "OpenClaw",
            "openclaw",
            ("5h", 62.0, ""),
            Some(("周", 84.0)),
        ),
        mk_acc(
            "a3",
            "OpenCode",
            "opencode",
            ("5h", 62.0, ""),
            Some(("周", 84.0)),
        ),
        mk_acc(
            "a4",
            "OpenAI 兼容",
            "openai_compatible",
            ("5h", 62.0, ""),
            Some(("周", 84.0)),
        ),
    ];
    let mut pm4a = Pixmap::new(480, 310).ok_or("pm4a")?;
    let (mut t4a, mut m4a, mut h4a) = (Vec::new(), 0u64, Vec::new());
    draw_card_body_centered(
        &mut pm4a.as_mut(),
        &mut t4a,
        &mut m4a,
        &mut h4a,
        &st4a,
        renderer,
        &DARK_PALETTE,
        true,
        384.0,
        248.0,
        1.25,
    );
    let nums_a: Vec<&str> = t4a
        .iter()
        .filter(|r| r.4 == TextRole::Numeric)
        .map(|r| r.0.as_str())
        .collect();
    assert_eq!(nums_a.len(), 4);
    assert!(nums_a
        .iter()
        .all(|s| *s == "5h 38% · 周 16%" && !s.contains('…')));
    let names_a: Vec<&str> = t4a
        .iter()
        .filter(|r| r.4 == TextRole::BodyBold && r.2 > 45.0)
        .map(|r| r.0.as_str())
        .collect();
    assert_eq!(
        names_a,
        vec!["Antigravity", "OpenClaw", "OpenCode", "OpenAI 兼容"]
    );
    let (anx, anw, abar, _) = stacked_plan_row_geom_adaptive(360.0, 12.0, 108.0, Some(80.0));
    let (abx, abw) = abar.ok_or("missing ag bar")?;
    assert!(anw <= 96.0 && abw >= 36.0 && abx - (anx + anw) <= 10.0);
    Ok(())
}
