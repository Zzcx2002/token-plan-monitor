"""Shared AppKit widgets, window subclasses, and layout helpers for macOS."""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz  # registers CGColor / CALayer bridge metadata

from ..core.presentation import quota_display
from . import theme as T
from .controls import (
    AccentButton,
    CardRefreshButton,
    FieldWell,
    FlippedView,
    FocusButton,
    KeyboardSegments,
    StatusPill,
)
from .layout import (
    CUSTOM_MODEL_MARKER,
    model_popup_restore,
    model_popup_value,
)
from .window_views import CardPanel, CardView, DetailsWindow

# Provider-neutral app title; window titles that show quota data are prefixed
# with the active provider instead (see MonitorUI.app_title).
TITLE = "Token Plan 用量监控"
# Text colors are dynamic catalog colors, so labels assigned with these stay
# correct across an appearance switch without being rebuilt. Status *tones*
# cannot be constants (see theme's rule 3), so callers ask theme.tone().
TEXT = T.TEXT
SECONDARY = T.SECONDARY
# Card window level/behaviors, exported so the offline smoke asserts against
# the production values instead of re-inventing its own copy of the bitmasks.
DESKTOP_CARD_LEVEL = Quartz.CGWindowLevelForKey(Quartz.kCGDesktopIconWindowLevelKey) + 1
DESKTOP_CARD_BEHAVIOR = (A.NSWindowCollectionBehaviorCanJoinAllSpaces
                         | A.NSWindowCollectionBehaviorStationary
                         | A.NSWindowCollectionBehaviorIgnoresCycle
                         | A.NSWindowCollectionBehaviorFullScreenNone)
FLOATING_CARD_BEHAVIOR = A.NSWindowCollectionBehaviorMoveToActiveSpace


def status_tone_role(state, display=None):
    """Return ``(text, role)`` where ``role`` is ok|warning|error|info|muted."""
    display = display or quota_display(state)
    if state.status == "error":
        tone = "error"
    elif state.status == "stale" or state.snapshot_from_cache or display.status == "周期待核验":
        tone = "warning"
    elif state.is_refreshing:
        tone = "info"
    elif state.status == "ok":
        tone = "ok"
    else:
        tone = "muted"
    return display.status, tone


def status_presentation(state, display=None):
    """Status line text plus its tone color (a dynamic color, so it follows the
    system appearance wherever it is assigned)."""
    text, tone = status_tone_role(state, display)
    return text, (SECONDARY if tone == "muted" else T.tone(tone))


def rect(x, y, w, h):
    return F.NSMakeRect(x, y, w, h)


def center_view_at_y(view, x, y, width, height):
    view.setFrame_(rect(x, y - height / 2, width, height))


def alert(message, title=TITLE):
    panel = A.NSAlert.alloc().init()
    panel.setMessageText_(title)
    panel.setInformativeText_(message)
    panel.addButtonWithTitle_("好")
    A.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    panel.runModal()


def show_already_running():
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    alert("程序已在运行，请从菜单栏打开用量窗口。")


def text_label(parent, text, x, y, width, size=None, *, bold=False, color=None,
               role=None, numeric=False):
    """A wrapping label, self-measured so the y-cursor layout knows its height.

    ``role`` selects a type-ramp entry from :mod:`theme`; ``size`` is still
    accepted because height is computed from the point size and most call sites
    read better written that way. ``bold`` now means *semibold*: true bold is
    heavier than any text on an Apple surface, and that heaviness was a large
    part of why the windows looked generic. ``numeric`` switches to tabular
    figures so percentages stop resizing themselves between refreshes.
    """
    size = T.role_size(role) if role is not None else (
        size if size is not None else T.role_size("body"))
    view = A.NSTextField.wrappingLabelWithString_(text)
    font = T.label_font(size, role, bold, numeric)
    view.setFont_(font)
    view.setTextColor_(color or TEXT)
    bounds = view.attributedStringValue().boundingRectWithSize_options_(
        F.NSMakeSize(width, 100000),
        A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading,
    )
    height = max(size + 6, bounds.size.height + 6)
    view.setFrame_(rect(x, y, width, height))
    parent.addSubview_(view)
    return view


def label(parent, text, x, y, width, size=13, *, bold=False, color=None,
          role=None, numeric=False):
    return text_label(parent, text, x, y, width, size, bold=bold, color=color,
                      role=role, numeric=numeric).frame().size.height


# Settings window metrics. SETTINGS_WIDTH is also the *minimum* width: every
# wrapped label's height is measured at that width, so the window may grow wider
# but must never shrink below it, or text would clip without a re-measure.
SETTINGS_WIDTH = 500
SETTINGS_MIN_HEIGHT = 480
SETTINGS_MAX_HEIGHT = 640
SETTINGS_HEADER_HEIGHT = 52
SETTINGS_FOOTER_HEIGHT = 58
SETTINGS_FEEDBACK_MAX_HEIGHT = 108
# History window: 600 is also the minimum width -- the 90-day x-axis labels
# are measured at this width, the same rule the settings form follows.
HISTORY_WIDTH = 600
HISTORY_HEIGHT = 500
HISTORY_MIN_HEIGHT = 400
HISTORY_HEADER_HEIGHT = 104
HISTORY_FOOTER_HEIGHT = 58
HISTORY_TABLE_ROW_HEIGHT = 20
HISTORY_TABLE_MAX_HEIGHT = 264
SETTINGS_PAGES = ("account", "metered", "preferences", "agents", "claude")


def _stretch(view):
    """Keep both side margins fixed; the view absorbs horizontal growth."""
    view.setAutoresizingMask_(A.NSViewWidthSizable)
    return view


def _pin_left(view):
    """Stay at its x; the flexible margin is on its right."""
    view.setAutoresizingMask_(A.NSViewMaxXMargin)
    return view


def _pin_right(view):
    """Ride the trailing edge; the flexible margin is on its left."""
    view.setAutoresizingMask_(A.NSViewMinXMargin)
    return view


def stretch_label(parent, text, y, width, size=13, *, bold=False, color=None,
                  role=None, numeric=False):
    """`label()` for views that must widen with the window. Returns its height."""
    return _stretch(text_label(parent, text, T.PAGE_INSET, y, width, size,
                               bold=bold, color=color, role=role,
                               numeric=numeric)).frame().size.height


def button(parent, title, x, y, width, target, command, *, key=None, view_type=None,
           bezel="rounded", height=T.BUTTON_HEIGHT, accent=False):
    """A native push button.

    ``bezel="recessed"`` is the soft gray pill that highlights on hover, which is
    what Apple uses for in-place actions; the default rounded bezel stays for the
    footer's primary/secondary commands. Primary CTAs pass ``accent=True`` which
    uses :class:`AccentButton` so the accent fill renders reliably both live and
    offscreen with >=4.5:1 white text contrast.
    """
    cls = AccentButton if accent and view_type is None else (view_type or FocusButton)
    view = cls.buttonWithTitle_target_action_(title, target, "menuAction:")
    view.setFrame_(rect(x, y, width, height))
    if not accent:
        view.setBezelStyle_(A.NSBezelStyleRecessed if bezel == "recessed"
                            else A.NSBezelStyleRounded)
    else:
        view.setTitle_(title)
    view.setIdentifier_(command)
    if key is not None:
        view.setKeyEquivalent_(key)
    parent.addSubview_(view)
    return view


def icon_button(parent, symbol_name, accessibility_label, x, y, size, target, command, *,
                point_size=12, weight=A.NSFontWeightMedium, view_type=None,
                bezel="recessed", tool_tip=None):
    view = button(parent, "", x, y, size, target, command,
                  view_type=view_type, bezel=bezel, height=size)
    image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
        symbol_name, accessibility_label)
    if image is not None:
        config = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(point_size, weight)
        view.setImage_(image.imageWithSymbolConfiguration_(config))
    view.setImagePosition_(A.NSImageOnly)
    view.setAccessibilityLabel_(accessibility_label)
    if tool_tip or accessibility_label:
        view.setToolTip_(tool_tip or accessibility_label)
    return view


def disclosure_image(expanded, size=11):
    name = "chevron.down" if expanded else "chevron.right"
    image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    configuration = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        size, A.NSFontWeightSemibold)
    return image.imageWithSymbolConfiguration_(configuration)


def card_surface(parent, y, width, height, x=T.CARD_INSET, *, border=None,
                 corner=T.RADIUS_BENTO):
    """The raised rounded panel a card's content sits on, using tonal elevation without strokes."""
    return T.surface(parent, x, y, width, height, fill="card",
                     corner=corner, border=border, border_width=0.0)


def group_title(parent, text, y, width):
    return y + stretch_label(parent, text, y, width, role="group") + T.LABEL_GAP


def end_group(parent, card_start, y, width):
    """Draw the card behind the rows just laid out, and step past the group.

    The card stretches with the window: the settings window is resizable and the
    rows inside it already do, so a fixed-width card would leave every field
    spilling past its own group -- with no strokes left anywhere, the card edge
    is the only thing that says "these rows belong together".
    """
    _stretch(card_surface(parent, card_start, width - 2 * T.CARD_INSET,
                          y - T.ROW_GAP + T.GUTTER - card_start))
    return y - T.ROW_GAP + T.GUTTER + T.GROUP_GAP


def disambiguate_titles(titles, hints=None) -> list[str]:
    """Ensure duplicate popup titles are visually distinct while keeping 1:1 indices."""
    raw = [str(t) for t in titles]
    counts: dict[str, int] = {}
    for title in raw:
        counts[title] = counts.get(title, 0) + 1
    hint_list = list(hints) if hints is not None else []
    step1 = [
        f"{title} ({hint_list[i]})" if counts[title] > 1 and i < len(hint_list) and hint_list[i] else title
        for i, title in enumerate(raw)
    ]
    seen: dict[str, int] = {}
    result: list[str] = []
    for cand in step1:
        n = seen.get(cand, 0) + 1
        seen[cand] = n
        if n == 1:
            result.append(cand)
        else:
            out = f"{cand} #{n}"
            while out in seen:
                n += 1
                out = f"{cand} #{n}"
            seen[out] = 1
            result.append(out)
    return result


def set_popup_titles(popup, titles) -> None:
    """Populate an NSPopUpButton preserving 1:1 indices even for duplicate titles."""
    popup.removeAllItems()
    menu = popup.menu() if hasattr(popup, "menu") else None
    if menu is not None and hasattr(menu, "addItemWithTitle_action_keyEquivalent_"):
        for title in titles:
            menu.addItemWithTitle_action_keyEquivalent_(str(title), None, "")
    else:
        popup.addItemsWithTitles_([str(title) for title in titles])


def popup_row(parent, title, y, width, items, index, accessibility=None):
    """Label plus a stock pop-up.

    Pop-ups keep their native bezel -- they already have soft corners and their
    own affordance, and wrapping them in an input well would stack chrome.
    """
    height = stretch_label(parent, title, y, width, 13)
    y += height + T.LABEL_GAP
    popup = _stretch(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
        rect(T.PAGE_INSET, y, width, T.FIELD_HEIGHT), False))
    set_popup_titles(popup, items)
    if items and 0 <= index < len(items):
        popup.selectItemAtIndex_(index)
    popup.setFont_(T.font("body"))
    popup.setAccessibilityLabel_(accessibility or title)
    parent.addSubview_(popup)
    return y + T.FIELD_HEIGHT, popup


def popup_kv_row(parent, title, y, width, items, index, *,
                 accessibility=None, popup_width=196, x=T.PAGE_INSET):
    """System-Settings style row: label on left, compact pop-up on trailing right."""
    popup_w = min(popup_width, max(120, width - 120))
    label_w = max(1, width - popup_w - T.GUTTER)
    caption = text_label(parent, title, x, y + 6, label_w, role="body")
    caption.setAutoresizingMask_(A.NSViewWidthSizable)
    row_h = max(T.FIELD_HEIGHT, F.NSMaxY(caption.frame()) - y)
    popup = _pin_right(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
        rect(x + width - popup_w, y + (row_h - T.FIELD_HEIGHT) / 2, popup_w, T.FIELD_HEIGHT),
        False))
    set_popup_titles(popup, items)
    if items and 0 <= index < len(items):
        popup.selectItemAtIndex_(index)
    popup.setFont_(T.font("body"))
    popup.setAccessibilityLabel_(accessibility or title)
    parent.addSubview_(popup)
    return y + row_h, popup


AUTO_MODEL_PLACEHOLDER = "不设置（保持现状）"
SUBAGENT_MODEL_PLACEHOLDER = "默认（保持现有值；为空时填入主模型）"


class ModelPopup:
    """One model popup's index<->id convention, in exactly one place.

    The main popup has no leading placeholder (offset 0); auto/subagent lead
    with "不设置"/"默认" (offset 1). All three end with the custom marker whose
    value lives in the paired text field. The index math itself is pure and
    unit-tested in layout (model_popup_index/value/restore); this wrapper only
    wires it to the Cocoa popup and field. The provider popup has a different
    convention and deliberately stays outside this class.
    """

    def __init__(self, popup, field_key, offset=0, placeholder=""):
        self.popup = popup
        self.field_key = field_key
        self.offset = offset
        self.placeholder = placeholder

    @staticmethod
    def titles(options, placeholder=""):
        labels = [option.label for option in options]
        if placeholder:
            labels = [placeholder] + labels
        return labels + [CUSTOM_MODEL_MARKER]

    def value(self, known):
        return model_popup_value(known, self.popup.indexOfSelectedItem(), self.offset)

    def repopulate(self, options, known, model_id, custom, fields):
        """Refresh the items in place, preserving (or demoting) the selection."""
        set_popup_titles(self.popup, self.titles(options, self.placeholder))
        index, demoted = model_popup_restore(known, model_id, custom, self.offset)
        if demoted:
            fields[self.field_key].setStringValue_(demoted)
        self.popup.selectItemAtIndex_(index)


def window_scaffold(window, width, header_height, footer_height):
    """The shared window shell: page root + flipped header + borderless scroll
    + seamed footer. Details and history differ only in header contents and
    footer buttons; the scaffolding itself is identical and lives here once.
    Returns (root, header, scroll, footer).
    """
    root = T.SurfaceView.alloc().initWithFrame_(window.contentView().bounds())
    root.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
    root.setWantsLayer_(True)
    root.fill = "page"
    window.setContentView_(root)
    height = window.contentView().bounds().size.height
    header = FlippedView.alloc().initWithFrame_(rect(0, 0, width, header_height))
    root.addSubview_(header)
    scroll = A.NSScrollView.alloc().initWithFrame_(
        rect(0, header_height, width, max(0, height - header_height - footer_height)))
    scroll.setHasVerticalScroller_(True)
    scroll.setBorderType_(A.NSNoBorder)
    scroll.setDrawsBackground_(False)
    root.addSubview_(scroll)
    footer = T.SurfaceView.alloc().initWithFrame_(
        rect(0, height - footer_height, width, footer_height))
    footer.setWantsLayer_(True)
    footer.fill = "page"
    root.addSubview_(footer)
    # The one line the shell still draws: a seam separating the fixed action
    # bar from scrolling content, the way a sheet separates its buttons.
    _stretch(T.surface(footer, 0, 0, width, T.SEAM_HEIGHT, fill="seam"))
    return root, header, scroll, footer


def document_begin(scroll):
    """Start a document rebuild: keep the scroll origin, derive the widths.

    Returns (content, origin, content_width, width): the flipped document view
    (viewport - 24) and the label width (content - 48) every row lays out
    against -- the width contract the smoke asserts.
    """
    origin = scroll.contentView().bounds().origin
    viewport_width = scroll.contentView().bounds().size.width
    content_width = max(1, viewport_width - 24)
    width = max(1, content_width - 48)
    content = FlippedView.alloc().initWithFrame_(rect(0, 0, content_width, 438))
    return content, origin, content_width, width


def document_end(scroll, content, content_width, y, origin):
    """Install the rebuilt document and restore the clamped scroll position."""
    content.setFrameSize_(F.NSMakeSize(content_width, y + 12))
    scroll.setDocumentView_(content)
    max_y = max(0, content.frame().size.height - scroll.contentView().bounds().size.height)
    scroll.contentView().scrollToPoint_(F.NSMakePoint(0, min(origin.y, max_y)))
    scroll.reflectScrolledClipView_(scroll.contentView())


def text_field(parent, value, secure, x, y, width, label_text, autoresize):
    well = T.surface(parent, x, y, width, T.FIELD_HEIGHT,
                     fill="field", behind=False, cls=FieldWell)
    well.setAccessibilityElement_(False)
    well.setAutoresizingMask_(autoresize)
    field = (A.NSSecureTextField if secure else A.NSTextField).alloc().initWithFrame_(
        rect(0, 0, 0, 0))
    field.setStringValue_(value)
    field.setFont_(T.font("body"))
    field.setTextColor_(TEXT)
    field.setBezeled_(False)
    field.setBordered_(False)
    field.setDrawsBackground_(False)
    field.setEditable_(True)
    field.setSelectable_(True)
    field.cell().setUsesSingleLineMode_(True)
    field.cell().setScrollable_(True)
    # AppKit positions a borderless cell's line from the top of its frame.
    # Center that native line and editor together within the visible well.
    line_height = field.intrinsicContentSize().height
    field.setFrame_(rect(x + T.WELL_PAD_X, y + (T.FIELD_HEIGHT - line_height) / 2,
                         width - 2 * T.WELL_PAD_X, line_height))
    # The well carries the focus cue, so the field's own ring would be a second,
    # square outline inside a rounded surface.
    field.setFocusRingType_(A.NSFocusRingTypeNone)
    field.setAccessibilityLabel_(label_text)
    field.setAutoresizingMask_(autoresize)
    parent.addSubview_(field)
    well.field = field
    return field, well


def checkbox(parent, title, on, y, width, *, subtitle=None, x=T.PAGE_INSET):
    """Native macOS NSSwitch row (visible in both Aqua and DarkAqua).

    Exposes ``.state()`` / ``.setState_()`` compatible with NSControlStateValueOn/Off.
    """
    switch = A.NSSwitch.alloc().initWithFrame_(rect(0, 0, 38, 22))
    switch.setControlSize_(A.NSControlSizeSmall)
    switch.setState_(A.NSControlStateValueOn if on else A.NSControlStateValueOff)
    switch.setAccessibilityLabel_(title)
    switch_size = switch.intrinsicContentSize()
    sw_w = max(38, switch_size.width)
    sw_h = max(22, switch_size.height)
    label_w = max(1, width - sw_w - T.GUTTER)
    caption = text_label(parent, title, x, y, label_w, role="body")
    caption.setAutoresizingMask_(A.NSViewWidthSizable)
    bottom = F.NSMaxY(caption.frame())
    if subtitle:
        sub = text_label(parent, subtitle, x, bottom + 2, label_w,
                         role="caption", color=SECONDARY)
        sub.setAutoresizingMask_(A.NSViewWidthSizable)
        bottom = F.NSMaxY(sub.frame())
    row_h = max(sw_h, bottom - y)
    switch.setFrame_(rect(x + width - sw_w, y + (row_h - sw_h) / 2, sw_w, sw_h))
    switch.setAutoresizingMask_(A.NSViewMinXMargin)
    parent.addSubview_(switch)
    return switch, y + row_h


def kv_numeric_row(parent, title, value, y, width, *, unit=None, subtitle=None,
                   x=T.PAGE_INSET):
    """System-Settings style row: label on left, compact numeric well + unit on right."""
    unit_w = 0
    suffix = None
    if unit:
        suffix = A.NSTextField.labelWithString_(unit)
        suffix.setFont_(T.font("detail"))
        suffix.setTextColor_(SECONDARY)
        unit_size = suffix.intrinsicContentSize()
        unit_w = unit_size.width + 6
    well_w = T.NUMERIC_FIELD_WIDTH
    trailing_w = well_w + unit_w
    label_w = max(1, width - trailing_w - T.GUTTER)
    caption = text_label(parent, title, x, y + 6, label_w, role="body")
    caption.setAutoresizingMask_(A.NSViewWidthSizable)
    bottom = F.NSMaxY(caption.frame())
    if subtitle:
        sub = text_label(parent, subtitle, x, bottom + 2, label_w,
                         role="caption", color=SECONDARY)
        sub.setAutoresizingMask_(A.NSViewWidthSizable)
        bottom = F.NSMaxY(sub.frame())
    row_h = max(T.FIELD_HEIGHT, bottom - y)
    well_x = x + width - trailing_w
    well_y = y + (row_h - T.FIELD_HEIGHT) / 2
    ax_title = f"{title}，单位{unit}" if unit else title
    field, well = text_field(parent, value, False, well_x, well_y, well_w,
                             ax_title, A.NSViewMinXMargin)
    field.setAlignment_(A.NSTextAlignmentRight)
    field.setFont_(T.label_font(role="body", numeric=True))
    if suffix is not None:
        unit_size = suffix.intrinsicContentSize()
        suffix.setFrame_(rect(well_x + well_w + 6, y + (row_h - unit_size.height) / 2,
                              unit_size.width, unit_size.height))
        suffix.setAccessibilityElement_(False)
        suffix.setAutoresizingMask_(A.NSViewMinXMargin)
        parent.addSubview_(suffix)
    return y + row_h, field, well


def form_row(parent, title, value, secure, y, width, *, x=T.PAGE_INSET,
             autoresize=A.NSViewWidthSizable, unit=None):
    caption = text_label(parent, title, x, y, width, role="body")
    caption.setAutoresizingMask_(autoresize)
    y = F.NSMaxY(caption.frame()) + T.LABEL_GAP
    if unit:
        width = T.NUMERIC_FIELD_WIDTH
        suffix = A.NSTextField.labelWithString_(unit)
        suffix.setFont_(T.font("detail"))
        suffix.setTextColor_(SECONDARY)
        size = suffix.intrinsicContentSize()
        suffix.setFrame_(rect(x + width + T.ROW_GAP, y + (T.FIELD_HEIGHT - size.height) / 2,
                              size.width, size.height))
        suffix.setAccessibilityElement_(False)
        parent.addSubview_(suffix)
        title = f"{title}，单位{unit}"
        autoresize = A.NSViewMaxXMargin
    field, well = text_field(parent, value, secure, x, y, width, title, autoresize)
    return y + T.FIELD_HEIGHT, field, well


__all__ = [
    "AUTO_MODEL_PLACEHOLDER",
    "AccentButton",
    "CardPanel",
    "CardRefreshButton",
    "CardView",
    "CUSTOM_MODEL_MARKER",
    "DESKTOP_CARD_BEHAVIOR",
    "DESKTOP_CARD_LEVEL",
    "DetailsWindow",
    "FLOATING_CARD_BEHAVIOR",
    "FieldWell",
    "FlippedView",
    "FocusButton",
    "HISTORY_FOOTER_HEIGHT",
    "HISTORY_HEADER_HEIGHT",
    "HISTORY_HEIGHT",
    "HISTORY_MIN_HEIGHT",
    "HISTORY_TABLE_MAX_HEIGHT",
    "HISTORY_TABLE_ROW_HEIGHT",
    "HISTORY_WIDTH",
    "KeyboardSegments",
    "ModelPopup",
    "SECONDARY",
    "SETTINGS_FEEDBACK_MAX_HEIGHT",
    "SETTINGS_FOOTER_HEIGHT",
    "SETTINGS_HEADER_HEIGHT",
    "SETTINGS_MAX_HEIGHT",
    "SETTINGS_MIN_HEIGHT",
    "SETTINGS_PAGES",
    "SETTINGS_WIDTH",
    "SUBAGENT_MODEL_PLACEHOLDER",
    "StatusPill",
    "TEXT",
    "TITLE",
    "_pin_left",
    "_pin_right",
    "_stretch",
    "alert",
    "button",
    "card_surface",
    "center_view_at_y",
    "checkbox",
    "disambiguate_titles",
    "disclosure_image",
    "document_begin",
    "document_end",
    "end_group",
    "form_row",
    "group_title",
    "icon_button",
    "kv_numeric_row",
    "label",
    "popup_kv_row",
    "popup_row",
    "rect",
    "set_popup_titles",
    "show_already_running",
    "status_presentation",
    "status_tone_role",
    "stretch_label",
    "text_field",
    "text_label",
    "window_scaffold",
]
