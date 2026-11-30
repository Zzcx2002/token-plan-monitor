from PIL import ImageColor

from token_plan_monitor.appearance import CARD_RING_SIZE, RING_ACTION_HEIGHT, ring_card_layout
from token_plan_monitor.ui_graphics import quota_ring_image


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
    compact = ring_card_layout(320, 168, 3)
    assert compact.centers[1] == 160
    assert compact.centers[0] - CARD_RING_SIZE / 2 >= 16
    assert compact.ring_top + CARD_RING_SIZE + 15 <= compact.footer_center - RING_ACTION_HEIGHT / 2

    wide = ring_card_layout(560, 210, 2)
    assert wide.column_width == 104
    assert wide.centers == (224, 336)
    assert ring_card_layout(560, 210, 1).centers == (280,)
