#![forbid(unsafe_code)]

//! Shared dual-end fixed-column geometry for Dynamic Island (`392dp`, 5 cols) and
//! Main Window Overview (`704dp` / `380dp` `sub_wrap`, 6 cols). Pure `Copy` math, `+0 GDI`.

pub const ELAPSED_COL_W_DP: f32 = 42.0;
pub const ELAPSED_MIN_GAP_DP: f32 = 6.0;
pub const ISLAND_STATUS_W_DP: f32 = 52.0;
pub const OVERVIEW_STATUS_W_DP: f32 = 56.0;
#[allow(dead_code)]
pub const ISLAND_ACTION_MIN_W_DP: f32 = 96.0;
pub const OVERVIEW_SUB_PHASE_CX_OFF_DP: f32 = 57.5;
pub const OVERVIEW_RAIL_END_OFF_DP: f32 = 50.25;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct IslandRowCols {
    pub row_x: f32,
    pub phase_cx: f32,
    pub brand_x: f32,
    pub rail_x: Option<f32>,
    pub col3_x: f32,
    pub col3_right_x: f32,
    pub status_x: f32,
    pub time_x: f32,
    pub time_right_x: f32,
}

impl IslandRowCols {
    pub fn compute(wf: f32, outer_pad: f32, is_nested_sub: bool) -> Self {
        let time_right_x = wf - outer_pad - ELAPSED_MIN_GAP_DP;
        let time_x = time_right_x - ELAPSED_COL_W_DP;
        let status_x = time_x - ELAPSED_MIN_GAP_DP - ISLAND_STATUS_W_DP;
        let col3_base = outer_pad + 50.0;
        let (rail_x, col3_x) = if is_nested_sub {
            (Some(col3_base), col3_base + 12.0)
        } else {
            (None, col3_base)
        };
        Self {
            row_x: outer_pad,
            phase_cx: outer_pad + 12.0,
            brand_x: outer_pad + 27.0,
            rail_x,
            col3_x,
            col3_right_x: status_x - ELAPSED_MIN_GAP_DP,
            status_x,
            time_x,
            time_right_x,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct OverviewRowCols {
    pub phase_cx: f32,
    pub brand_x: f32,
    pub brand_size: f32,
    pub role_x: f32,
    pub title_x: f32,
    pub col4_right_x: f32,
    pub status_x: f32,
    pub time_x: f32,
    pub time_right_x: f32,
}

impl OverviewRowCols {
    pub fn compute(origin_x: f32, content_w: f32, is_nested_sub: bool) -> Self {
        let time_right_x = origin_x + content_w - 14.0;
        let time_x = time_right_x - ELAPSED_COL_W_DP;
        let status_x = time_x - 8.0 - OVERVIEW_STATUS_W_DP;
        let (phase_cx, brand_x, brand_size, role_x, title_x) = if !is_nested_sub {
            (
                origin_x + 34.0,
                origin_x + 45.0,
                16.0,
                origin_x + 69.0,
                origin_x + 125.0,
            )
        } else {
            (
                origin_x + OVERVIEW_SUB_PHASE_CX_OFF_DP,
                origin_x + 68.0,
                14.0,
                origin_x + 90.0,
                origin_x + 146.0,
            )
        };
        Self {
            phase_cx,
            brand_x,
            brand_size,
            role_x,
            title_x,
            col4_right_x: status_x - 8.0,
            status_x,
            time_x,
            time_right_x,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grid_alignment_and_rail_clearance() {
        let ip = IslandRowCols::compute(392.0, 12.0, false);
        let is = IslandRowCols::compute(392.0, 12.0, true);
        assert_eq!(
            (ip.brand_x, ip.status_x, ip.time_x),
            (is.brand_x, is.status_x, is.time_x)
        );
        let op = OverviewRowCols::compute(16.0, 380.0, false);
        let os = OverviewRowCols::compute(16.0, 380.0, true);
        assert_eq!((op.status_x, op.time_x), (os.status_x, os.time_x));
        assert!(op.time_x - (op.status_x + OVERVIEW_STATUS_W_DP) >= ELAPSED_MIN_GAP_DP);
        assert!(os.phase_cx - (16.0 + OVERVIEW_RAIL_END_OFF_DP) >= 4.5);
    }
}
