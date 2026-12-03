"""Reusable AppKit pixel, focus, layout, and screenshot helpers for smoke checks."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from token_plan_monitor.core.history_chart import Y_AXIS_WIDTH
from token_plan_monitor.macos import theme as T
from token_plan_monitor.macos.quota_bar import QuotaBar
from token_plan_monitor.macos.ui import status_presentation


def collect_texts(view):
    """Every NSTextField string under `view`, recursively."""
    found = [str(child.stringValue()) for child in view.subviews()
             if isinstance(child, A.NSTextField)]
    for child in view.subviews():
        found += collect_texts(child)
    return found


def edge_profile(bitmap, scale, well, root):
    """Colors down a well's left edge, in content-view space."""
    frame = well.convertRect_toView_(well.bounds(), root)
    x = int(round((frame.origin.x + 1) * scale))
    out = []
    for y_pt in range(int(frame.origin.y + 5), int(frame.origin.y + frame.size.height - 5)):
        y = int(y_pt * scale)
        if not (0 <= y < bitmap.pixelsHigh() and 0 <= x < bitmap.pixelsWide()):
            continue
        c = bitmap.colorAtX_y_(x, y).colorUsingColorSpace_(A.NSColorSpace.sRGBColorSpace())
        out.append((c.redComponent(), c.greenComponent(), c.blueComponent()))
    return out


def profile_delta(a, b):
    """Largest per-pixel channel difference between two edge profiles."""
    if len(a) != len(b):
        return float("inf")
    if not a:
        return 0.0
    return max(max(abs(x - y) for x, y in zip(pa, pb)) for pa, pb in zip(a, b))


def settings_bitmap(ui):
    root = ui.settings.contentView()
    bitmap = root.bitmapImageRepForCachingDisplayInRect_(root.bounds())
    root.cacheDisplayInRect_toBitmapImageRep_(root.bounds(), bitmap)
    return root, bitmap, bitmap.pixelsWide() / root.bounds().size.width


def assert_centered_field(ui, key, sample, *, scrolls=False):
    field, well = ui.fields[key], ui.field_wells[key]
    root = ui.settings_body
    original = field.stringValue()
    ui.settings.makeFirstResponder_(ui.settings_tabs)
    field.setStringValue_(sample)
    ui.reveal_setting(well)
    well_bounds = well.convertRect_toView_(well.bounds(), root)
    display_line = field.convertRect_toView_(
        field.cell().drawingRectForBounds_(field.bounds()), root)
    middle = F.NSMidY(well_bounds)
    assert abs(F.NSMidY(display_line) - middle) <= 1, (key, display_line, well_bounds)

    parent = well.superview()
    padding = well.convertPoint_toView_(F.NSMakePoint(30, 4), parent.superview())
    assert parent.hitTest_(padding) == well, key
    well.mouseDown_(None)
    editor = field.currentEditor()
    assert editor is not None and ui.settings.firstResponder() == editor, key
    layout = editor.layoutManager()
    layout.ensureLayoutForTextContainer_(editor.textContainer())
    if sample:
        line, _ = layout.lineFragmentRectForGlyphAtIndex_effectiveRange_(0, None)
    else:
        line = layout.extraLineFragmentRect()
    line.origin.y += editor.textContainerOrigin().y
    edit_line = editor.convertRect_toView_(line, root)
    assert abs(F.NSMidY(edit_line) - middle) <= 1, (key, edit_line, well_bounds)
    assert abs(F.NSMidY(edit_line) - F.NSMidY(display_line)) <= 1, (key, edit_line, display_line)
    if scrolls:
        end = F.NSMakeRange(len(sample), 0)
        editor.setSelectedRange_(end)
        editor.scrollRangeToVisible_(end)
        assert editor.visibleRect().origin.x > 0, (key, editor.visibleRect())
    ui.settings.makeFirstResponder_(ui.settings_tabs)
    field.setStringValue_(original)


def assert_ring_drawn(ui, key):
    """Lighting a well changes exactly that well's edge, and nothing else."""
    wells = {name: well for name, well in ui.field_wells.items() if well.superview() == ui.settings_body}
    for well in wells.values():
        well.set_focused(False)
    root, bitmap, scale = settings_bitmap(ui)
    before = {name: edge_profile(bitmap, scale, well, root) for name, well in wells.items()}

    wells[key].set_focused(True)
    root, bitmap, scale = settings_bitmap(ui)
    after = {name: edge_profile(bitmap, scale, well, root) for name, well in wells.items()}
    try:
        assert len(after[key]) > 15, ("row is off screen", key, len(after[key]))
        delta = profile_delta(before[key], after[key])
        assert delta > 0.10, ("lighting the well changed nothing", key, delta)
        checked = 0
        for name in wells:
            if name == key or not before[name]:
                continue
            checked += 1
            other = profile_delta(before[name], after[name])
            assert other < 0.02, ("neighbour ring changed", name, other)
        assert checked >= 2, ("too many rows off screen to compare", checked)
    finally:
        wells[key].set_focused(False)


def assert_focus_matches_key_state(ui):
    """The lit rows match the rule for the window's actual key state."""
    ui.refresh_field_focus()
    key = ui.settings.isKeyWindow()
    responder = ui.settings.firstResponder() if key else None
    expected = sorted(name for name, field in ui.fields.items()
                      if responder is not None and responder is field.currentEditor())
    lit = sorted(name for name, well in ui.field_wells.items() if well.focused)
    assert lit == expected, (lit, expected)
    if not key:
        assert lit == [], lit
    return "key" if key else "inactive"


def srgb(color):
    """Comparable RGB triple for any color, dynamic or not."""
    c = color.colorUsingColorSpace_(A.NSColorSpace.sRGBColorSpace())
    return tuple(round(v, 3) for v in (c.redComponent(), c.greenComponent(),
                                       c.blueComponent(), c.alphaComponent()))


def assert_status_tone(ui, state, name):
    """The status line actually carries the tone the state implies."""
    _, expected = status_presentation(state)
    assert srgb(ui.header_status.textColor()) == srgb(expected), (
        name, "details status tone", srgb(ui.header_status.textColor()), srgb(expected))
    if not ui.card_status_pill.isHidden():
        assert srgb(ui.card_status.textColor()) == srgb(expected), (name, "card status tone")
    if state.status == "error":
        assert srgb(ui.header_reason.textColor()) == srgb(expected), (
            name, "reason tone follows the failing state")


def capture(window, path):
    view = window.contentView()
    bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
    data = bitmap.representationUsingType_properties_(A.NSBitmapImageFileTypePNG, {})
    if not data.writeToFile_atomically_(str(path), True):
        raise RuntimeError(f"Could not save {path}")


def key_event(window, key, code):
    return A.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        A.NSEventTypeKeyDown, F.NSMakePoint(0, 0), 0, 0, window.windowNumber(), None, key, key, False, code)


class FakeMouseEvent:
    def __init__(self, location):
        self.location = location

    def modifierFlags(self):
        return 0

    def locationInWindow(self):
        return self.location


def assert_details_width(ui):
    document = ui.details_scroll.documentView()
    expected_width = max(1, ui.details_scroll.contentView().bounds().size.width - 24)
    assert abs(document.frame().size.width - expected_width) < 0.01
    content_width = max(1, expected_width - 48)
    for view in document.subviews():
        frame = view.frame()
        assert frame.origin.x >= 0 and F.NSMaxX(frame) <= expected_width + 0.01
        if isinstance(view, QuotaBar):
            assert abs(view.frame().size.width - content_width) < 0.01


def assert_history_width(ui):
    """The history document mirrors the details width contract."""
    document = ui.history_scroll.documentView()
    expected_width = max(1, ui.history_scroll.contentView().bounds().size.width - 24)
    assert abs(document.frame().size.width - expected_width) < 0.01
    content_width = max(1, expected_width - 48)
    for kind, chart in ui._history_charts.items():
        assert abs(chart.frame().size.width - content_width) < 0.01
        assert abs(chart.frame().origin.x - (T.PAGE_INSET + T.GUTTER)) < 0.01
        geometry = ui._history_geometries[kind]
        assert abs(geometry.plot_width - (content_width - Y_AXIS_WIDTH)) < 0.01


def layer_names(chart):
    return [str(layer.name()) for layer in chart.chart_layers()]


def history_table_view(ui, kind):
    """The expanded 数据列表 table for one window, or None when collapsed."""
    for child in ui.history_scroll.documentView().subviews():
        if isinstance(child, A.NSScrollView):
            document = child.documentView()
            if (isinstance(document, A.NSTableView)
                    and str(document.identifier()) == f"history-table-{kind}"):
                return document
    return None
