from PIL import ImageColor

from token_plan_monitor.core.appearance import RING_ACTION_HEIGHT, adaptive_ring_card_layout
from token_plan_monitor.ui_tk.tk_surfaces import quota_ring_image


def test_ring_image_fills_clockwise_from_the_top_and_has_a_clear_center():
    track, fill = "#53595E", "#007AFF"
    quadrants = [(45, 10), (45, 45), (10, 45), (10, 10)]
    track_rgb, fill_rgb = ImageColor.getrgb(track), ImageColor.getrgb(fill)

    for percent, filled_quadrants in ((0, 0), (25, 1), (100, 4)):
        ring = quota_ring_image(56, 4, percent, track, fill)
        assert ring.getpixel((28, 28))[3] == 0
        for index, point in enumerate(quadrants):
            expected = fill_rgb if index < filled_quadrants else track_rgb
            actual = ring.getpixel(point)[:3]
            assert all(abs(left - right) <= 4 for left, right in zip(actual, expected)), (percent, point, actual)


def test_card_keeps_ring_columns_together_and_reserves_the_action_row():
    compact = adaptive_ring_card_layout(320, 168, 3, has_footer=True, show_agents=False, has_any_risk=False)
    assert compact.centers[1] == 160.0
    assert compact.centers[0] - compact.diameter / 2 >= 16
    assert compact.slot_top + compact.diameter + compact.label_height <= compact.footer_center - RING_ACTION_HEIGHT / 2

    wide = adaptive_ring_card_layout(560, 210, 2, has_footer=True, show_agents=False, has_any_risk=False)
    assert len(wide.centers) == 2
    assert wide.centers[0] < 280 < wide.centers[1]
    assert adaptive_ring_card_layout(560, 210, 1, has_footer=True, show_agents=False, has_any_risk=False).centers == (280.0,)


def test_ring_image_renders_gradient_threshold_and_depleted_track():
    solid = quota_ring_image(66, 4, 75, "#353942", "#22C55E")
    grad = quota_ring_image(
        66, 4, 75, "#353942", "#22C55E",
        end_color="#4ADE80", threshold=15, show_ticks=True, show_tip=True,
    )
    assert grad.getpixel((33, 33))[3] == 0
    assert grad.tobytes() != solid.tobytes()

    empty_plain = quota_ring_image(66, 4, 0, "#353942", "#EF4444")
    empty_depleted = quota_ring_image(66, 4, 0, "#353942", "#EF4444", depleted_track="#4A262A")
    assert empty_depleted.tobytes() != empty_plain.tobytes()
