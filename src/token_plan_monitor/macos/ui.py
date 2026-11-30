"""AppKit shell. All Cocoa objects are owned and mutated on the main thread."""
from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import replace
from datetime import UTC, datetime
from math import ceil
from pathlib import Path

import AppKit as A
import Foundation as F
import Quartz  # registers CGColor / CALayer bridge metadata
from objc import python_method, super

from .. import claude_code
from ..appearance import (
    CARD_RING_SIZE, DETAIL_RING_SIZE, QUOTA_STYLE_LABEL, QUOTA_STYLE_LABELS, QUOTA_STYLES,
    RING_ACTION_HEIGHT, RING_CARD_FONTS, RING_CARD_HEADER_CENTER, RING_CARD_MARGIN,
    RING_CARD_MIN_HEIGHT, RING_CARD_PERCENT_SIZE, RING_CARD_VALUE_WIDTH, RING_DETAIL_FONTS,
    RING_DETAIL_INFO_GAP, RING_DETAIL_INFO_MIN_WIDTH, RING_DETAIL_MAX_HEIGHT,
    RING_DETAIL_PERIOD_WIDTH, RING_DETAIL_ROW_HEIGHT, RING_DETAIL_VALUE_WIDTH, RING_GAP,
    ring_card_layout,
)
from ..assets import make_tray_icon
from ..claude_code import ClaudeConfigError
from ..model_catalog import catalog_origin, fetch_model_ids, merge_model_options, official_catalog
from ..models import (
    CARD_MIN_HEIGHT,
    CARD_MIN_WIDTH,
    ClaudeProviderPrefs,
    DEFAULT_PROVIDER,
    PROVIDER_REGIONS,
    QueryError,
    WINDOW_ORDER,
)
from ..history_chart import (
    PLOT_HEIGHT, RANGE_KEYS, X_AXIS_HEIGHT, Y_AXIS_WIDTH, build_chart,
)
from ..presentation import (
    HISTORY_RANGE_LABELS, HISTORY_TABLE_COLLAPSE, HISTORY_TABLE_HEADERS,
    HISTORY_TABLE_TITLE, HISTORY_WINDOW_TITLE, PLAN_LABELS, WINDOW_LABELS, card_title,
    display_remaining, format_datetime, format_number, history_absolute_header,
    history_chart_title, history_context_line, history_coverage, history_empty_text,
    history_plans, history_windows, hover_summary, menu_lines, quota_display, trend_line,
)
from ..providers import PROVIDERS, get_provider
from ..settings_rules import account_query_result, validate_preferences
from .layout import (
    CUSTOM_MODEL_MARKER,
    FieldValidationError,
    clamp_card,
    fit_card_size,
    model_popup_index,
    model_popup_restore,
    model_popup_value,
    resize_card_frame,
    resolve_claude_seed,
    validate_claude_configuration,
    validate_configuration,
)
from . import theme as T
from .chart import ChartView, HistoryTableDataSource
from .notifications import MacNotifier
from .quota_ring import QuotaRing

logger = logging.getLogger(__name__)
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


def status_presentation(state, display=None):
    """Status line text plus its tone color (a dynamic color, so it follows the
    system appearance wherever it is assigned)."""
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
        return display.status, SECONDARY
    return display.status, T.tone(tone)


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
HISTORY_HEADER_HEIGHT = 140
HISTORY_FOOTER_HEIGHT = 58
HISTORY_TABLE_ROW_HEIGHT = 20
HISTORY_TABLE_MAX_HEIGHT = 264
SETTINGS_PAGES = ("account", "preferences", "claude")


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
           bezel="rounded", height=T.BUTTON_HEIGHT):
    """A native push button.

    ``bezel="recessed"`` is the soft gray pill that highlights on hover, which is
    what Apple uses for in-place actions; the default rounded bezel stays for the
    footer's primary/secondary commands. Both are stock bezels, so focus, hover
    and dark mode come free.
    """
    view = (view_type or FocusButton).buttonWithTitle_target_action_(title, target, "menuAction:")
    view.setFrame_(rect(x, y, width, height))
    view.setBezelStyle_(A.NSBezelStyleRecessed if bezel == "recessed"
                        else A.NSBezelStyleRounded)
    view.setIdentifier_(command)
    if key is not None:
        view.setKeyEquivalent_(key)
    parent.addSubview_(view)
    return view


def disclosure_image(expanded, size=11):
    name = "chevron.down" if expanded else "chevron.right"
    image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    configuration = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        size, A.NSFontWeightSemibold)
    return image.imageWithSymbolConfiguration_(configuration)


def card_surface(parent, y, width, height, x=T.CARD_INSET):
    """The raised rounded panel a card's content sits on. No stroke by design.

    Depth is color elevation plus a continuous corner (see theme); the 0.5pt
    gray hairline this replaced was the main thing that read as non-native, and
    it could not be made to work in dark mode anyway.
    """
    return T.surface(parent, x, y, width, height, fill="card")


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


def popup_row(parent, title, y, width, items, index, accessibility=None):
    """Label plus a stock pop-up.

    Pop-ups keep their native bezel -- they already have soft corners and their
    own affordance, and wrapping them in an input well would stack chrome.
    """
    height = stretch_label(parent, title, y, width, 13)
    y += height + T.LABEL_GAP
    popup = _stretch(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
        rect(T.PAGE_INSET, y, width, T.FIELD_HEIGHT), False))
    popup.addItemsWithTitles_(items)
    popup.selectItemAtIndex_(index)
    popup.setFont_(T.font("body"))
    popup.setAccessibilityLabel_(accessibility or title)
    parent.addSubview_(popup)
    return y + T.FIELD_HEIGHT, popup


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
        self.popup.removeAllItems()
        self.popup.addItemsWithTitles_(self.titles(options, self.placeholder))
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


def checkbox(parent, title, on, y, width):
    box = A.NSButton.alloc().initWithFrame_(rect(T.PAGE_INSET, y, width, 22))
    box.setButtonType_(A.NSButtonTypeSwitch)
    box.setTitle_(title)
    box.setFont_(T.font("body"))
    box.setState_(A.NSControlStateValueOn if on else A.NSControlStateValueOff)
    box.setAccessibilityLabel_(title)
    parent.addSubview_(box)
    return box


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


class FlippedView(A.NSView):
    def isFlipped(self):
        return True


class FieldWell(T.SurfaceView):
    """The rounded well behind a borderless field. It owns the focus cue.

    A borderless field has no bezel to light up, and the stock focus ring only
    exists on a key window on a real display -- it is invisible to
    ``cacheDisplayInRect`` (the v0.1.0 baseline captured none either, so nothing
    here is being given up). The ring therefore lives on the well, appears
    exactly while its field is first responder and nowhere else, which is the
    same rule macOS uses, and is assertable by the smoke run.

    Neither editing notifications nor the field's own responder callbacks can
    drive this: ``NSControlTextDidBeginEditing`` never fires for a programmatic
    ``makeFirstResponder_`` (which is how the form focuses a field on open and
    after every validation failure), and a text field never sees
    ``resignFirstResponder`` because the *shared field editor* is the first
    responder, not the field -- a version wired that way measured three wells
    lit at once. So ``MonitorUI.refresh_field_focus`` compares each field's
    editor against the window's first responder, and requires the window to be
    key: AppKit leaves the editor in place when focus moves to another app, and
    a bright ring on an inactive window is not how macOS draws focus.
    """

    focused = False

    def mouseDown_(self, event):
        # Only padding reaches the well. AppKit handles clicks and selection
        # inside the text field itself.
        if self.field.isEnabled():
            self.window().makeFirstResponder_(self.field)

    def resetCursorRects(self):
        if self.field.isEnabled():
            self.addCursorRect_cursor_(self.bounds(), A.NSCursor.IBeamCursor())

    @python_method
    def set_focused(self, focused):
        if self.focused != focused:
            self.focused = focused
            self.setNeedsDisplay_(True)

    def updateLayer(self):
        T.SurfaceView.updateLayer(self)
        layer = self.layer()
        layer.setBorderWidth_(2.0 if self.focused else 0.5)
        layer.setBorderColor_((T.ACCENT if self.focused else T.FIELD_OUTLINE).CGColor())


class FocusButton(A.NSButton):
    def acceptsFirstResponder(self):
        return True

    def needsPanelToBecomeKey(self):
        return True

    def keyDown_(self, event):
        if event.charactersIgnoringModifiers() in ("\r", " "):
            self.performClick_(None)
        else:
            super().keyDown_(event)


class KeyboardSegments(A.NSSegmentedControl):
    def acceptsFirstResponder(self):
        return True

    def keyDown_(self, event):
        key = event.charactersIgnoringModifiers()
        if key not in (A.NSLeftArrowFunctionKey, A.NSRightArrowFunctionKey):
            super().keyDown_(event)
            return
        step = -1 if key == A.NSLeftArrowFunctionKey else 1
        index = max(0, min(self.segmentCount() - 1, self.selectedSegment() + step))
        self.setSelectedSegment_(index)
        self.sendAction_to_(self.action(), self.target())


class CardRefreshButton(FocusButton):
    def hitFrame(self):
        return self.frame()

    def toolTip(self):
        return getattr(self, "_compact_tool_tip", None)

    def setToolTip_(self, text):
        self._compact_tool_tip = text
        self.removeAllToolTips()
        if text:
            self.addToolTipRect_owner_userData_(self.bounds(), self, None)

    def view_stringForToolTip_point_userData_(self, view, tag, point, user_data):
        return self._compact_tool_tip


class CardPanel(A.NSPanel):
    def canBecomeKeyWindow(self):
        return True

    def cancelOperation_(self, sender):
        self.orderOut_(None)
        self.owner.hide_card()


class DetailsWindow(A.NSWindow):
    def cancelOperation_(self, sender):
        self.performClose_(sender)


class CardView(FlippedView):
    resize_margin = 8

    def hitTest_(self, point):
        # Buttons stay interactive, including while disabled; labels remain draggable.
        if not F.NSPointInRect(point, self.frame()):
            return None
        local_point = self.convertPoint_fromView_(point, self.superview())
        for child in reversed(list(self.subviews())):
            if not isinstance(child, A.NSButton) or child.isHidden():
                continue
            hit_frame = child.hitFrame() if isinstance(child, CardRefreshButton) else child.frame()
            if F.NSPointInRect(local_point, hit_frame):
                return child
        return self

    def acceptsFirstMouse_(self, event):
        return True

    def _mouse_location(self):
        return A.NSEvent.mouseLocation()

    def resizeSubviewsWithOldSize_(self, old_size):
        super().resizeSubviewsWithOldSize_(old_size)
        self.owner.layout_card()

    def _edges_at(self, point):
        size = self.bounds().size
        edges = set()
        if point.x <= self.resize_margin:
            edges.add("left")
        elif point.x >= size.width - self.resize_margin:
            edges.add("right")
        if point.y <= self.resize_margin:
            edges.add("top")
        elif point.y >= size.height - self.resize_margin:
            edges.add("bottom")
        return frozenset(edges)

    def resetCursorRects(self):
        super().resetCursorRects()
        size = self.bounds().size
        margin = self.resize_margin
        horizontal_height = max(0, size.height - margin * 2)
        vertical_width = max(0, size.width - margin * 2)
        self.addCursorRect_cursor_(rect(0, margin, margin, horizontal_height), A.NSCursor.resizeLeftRightCursor())
        self.addCursorRect_cursor_(rect(size.width - margin, margin, margin, horizontal_height), A.NSCursor.resizeLeftRightCursor())
        self.addCursorRect_cursor_(rect(margin, 0, vertical_width, margin), A.NSCursor.resizeUpDownCursor())
        self.addCursorRect_cursor_(rect(margin, size.height - margin, vertical_width, margin), A.NSCursor.resizeUpDownCursor())
        for corner in (
            rect(0, 0, margin, margin),
            rect(size.width - margin, 0, margin, margin),
            rect(0, size.height - margin, margin, margin),
            rect(size.width - margin, size.height - margin, margin, margin),
        ):
            self.addCursorRect_cursor_(corner, A.NSCursor.crosshairCursor())

    def mouseDown_(self, event):
        self.context_click = bool(event.modifierFlags() & A.NSEventModifierFlagControl)
        if self.context_click:
            self.rightMouseDown_(event)
            return
        self.press = self._mouse_location()
        frame = self.window().frame()
        self.origin = frame.origin
        self.initial_frame = (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        self.resize_edges = self._edges_at(point)
        self.dragged = False

    def mouseDragged_(self, event):
        if getattr(self, "context_click", False):
            return
        point = self._mouse_location()
        dx, dy = point.x - self.press.x, point.y - self.press.y
        if not self.dragged and dx * dx + dy * dy < 16:
            return
        self.dragged = True
        if self.resize_edges:
            native_screen = self.window().screen()
            screen = None
            if native_screen is not None:
                visible = native_screen.visibleFrame()
                screen = (visible.origin.x, visible.origin.y, visible.size.width, visible.size.height)
            frame = resize_card_frame(self.initial_frame, dx, dy, self.resize_edges, screen,
                                      min_height=self.owner.card_min_height)
            self.window().setFrame_display_(rect(*frame), True)
        else:
            self.window().setFrameOrigin_(F.NSMakePoint(self.origin.x + dx, self.origin.y + dy))

    def mouseUp_(self, event):
        if getattr(self, "context_click", False):
            return
        if getattr(self, "dragged", False):
            self.owner.clamp_and_save_card()
        self.resize_edges = frozenset()

    def rightMouseDown_(self, event):
        A.NSMenu.popUpContextMenu_withEvent_forView_(self.owner.make_menu(include_details=False), event, self)

    def otherMouseDown_(self, event):
        self.rightMouseDown_(event)


class Actions(F.NSObject):
    def statusClick_(self, sender):
        event = A.NSApplication.sharedApplication().currentEvent()
        if event.type() == A.NSEventTypeRightMouseUp or event.modifierFlags() & A.NSEventModifierFlagControl:
            # popUpStatusItemMenu_ is deprecated since 10.10; the context-menu
            # popup (same pattern as the card's right-click) keeps the exact
            # UX: left click opens details, right/ctrl click opens the menu.
            # Assigning statusItem.menu instead would open the menu on LEFT
            # click too, which is not this app's interaction.
            A.NSMenu.popUpContextMenu_withEvent_forView_(
                self.owner.make_menu(), event, self.owner.status_item.button())
        else:
            self.owner.show_details()

    def menuAction_(self, sender):
        command = sender.representedObject() if isinstance(sender, A.NSMenuItem) else sender.identifier()
        self.owner.command(str(command))

    def windowWillStartLiveResize_(self, notification):
        # A drag posts windowDidResize_ on every tick; rebuilding the document
        # each time (all labels re-measured, up to 3 fresh ChartViews) is a
        # redraw storm. During the drag only geometry is laid out.
        self.owner._live_resizing = True

    def windowDidEndLiveResize_(self, notification):
        self.owner._live_resizing = False
        # One rebuild at the final width.
        self.windowDidResize_(notification)

    def windowDidResize_(self, notification):
        live = getattr(self.owner, "_live_resizing", False)
        if notification.object() == self.owner.details:
            self.owner.layout_details()
            if not live:
                self.owner.render_details_document()
        elif notification.object() == getattr(self.owner, "settings", None):
            # Never rebuild the settings form here: that would discard typing.
            self.owner.layout_settings()
        elif notification.object() == getattr(self.owner, "history", None):
            # Safe to rebuild wholesale: the history window holds no typed input.
            self.owner.layout_history()
            if not live:
                self.owner.render_history_document()

    def tick_(self, timer):
        self.owner.drain_events()
        self.owner.refresh_display_clock()
        self.owner.flush_settings_rebuild()
        self.owner.drain_model_catalog()

    def wake_(self, notification):
        self.owner.monitor.refresh_if_due()
        self.owner.position_card()

    def screenChanged_(self, notification):
        self.owner.position_card()

    def accessibilityChanged_(self, notification):
        self.owner.apply_materials()

    def focusChanged_(self, notification):
        # This observer sees every window's updates (details, card, alerts); the
        # ring only exists in the settings form, so nothing else pays for it.
        if self.owner.settings is not None and self.owner.settings.isVisible():
            self.owner.refresh_field_focus()

    def themeChanged_(self, notification):
        # Surfaces and text re-resolve themselves; only the reduce-transparency
        # fallback holds a frozen CGColor, and this re-takes it.
        self.owner.apply_materials()

    def applicationShouldTerminateAfterLastWindowClosed_(self, application):
        return False

    def applicationShouldHandleReopen_hasVisibleWindows_(self, application, visible):
        self.owner.show_details()
        return True

    def applicationWillTerminate_(self, notification):
        self.owner.shutdown()

    def windowShouldClose_(self, window):
        if window == self.owner.settings:
            self.owner.close_settings()
        else:
            window.orderOut_(None)
        return False


class MonitorUI:
    def __init__(self, monitor, storage):
        self.monitor = monitor
        self.storage = storage
        self.app = A.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
        self.actions = Actions.alloc().init()
        self.actions.owner = self
        self.app.setDelegate_(self.actions)
        self.events = queue.SimpleQueue()
        self.monitor.on_state = self.events.put
        self.state = self.monitor.get_state()
        self.display = quota_display(self.state)
        self._display_second = None
        self.preferences = storage.load_widget_preferences()
        self.quota_style = storage.load_appearance().quota_style
        self.status_item = None
        self.details = None
        self.details_expanded = set()
        self.settings = None
        self.card = None
        self.history = None
        self.history_range = "24h"
        self.history_plan = None
        self.history_kind = None
        # Which charts have their 数据列表 twin expanded; survives document
        # rebuilds because it lives on the shell, not the discarded views.
        self.history_table_expanded = set()
        self._history_charts = {}
        self._history_geometries = {}
        self._history_table_sources = []
        self.timer = None
        self.closed = False
        # Set between windowWillStartLiveResize_ and windowDidEndLiveResize_;
        # resize ticks during a drag lay out geometry only.
        self._live_resizing = False
        self.materials = []
        self.status_image = None
        # tone -> NSImage. state_tone has only four discrete values, so the
        # Pillow draw + PNG encode + NSImage decode runs at most four times
        # instead of on every render.
        self._icon_cache = {}
        self.provider_popup = None
        self.settings_provider = DEFAULT_PROVIDER
        self.claude_provider = DEFAULT_PROVIDER
        self._settings_dirty = None
        self._account_query = None
        # Claude Code hookup: the model popup is read on apply, never observed.
        self.model_popup = None
        self.auto_popup = None
        self.subagent_popup = None
        # field key -> ModelPopup wrapper; populated by build_settings.
        self._model_popups = {}
        self.inference_key = None
        self._applying_claude = False
        self._pending_claude_writes = {}
        # Live model catalogue: the effective options the popups were built from,
        # a background-fetch result queue drained on the main tick, and per-provider
        # status copy. The fetch never blocks the dialog; failure keeps the static
        # catalogue. _claude_options is the single source for index<->id mapping so
        # build and read can never disagree after an in-place refresh.
        self._claude_options = ()
        self._catalog_events = queue.SimpleQueue()
        self._catalog_inflight = set()
        self._catalog_status = {}
        self.model_refresh_button = None
        self.model_status_label = None
        # Injectable transport so the offline smoke can stub the network call.
        self._fetch_model_ids = fetch_model_ids
        # Offline smoke hook; production leaves this None and shows a real alert.
        self._confirm_override = None
        # Offline smoke hook for the write target: (settings.json, .claude.json).
        self.claude_paths_override = None
        # Per-provider Claude form memory so switching providers never discards
        # what was typed. Non-secret fields also persist to claude.json; the
        # key drafts stay in memory only and are cleared on shutdown.
        self._claude_drafts = {}
        self._claude_key_drafts = {}
        # Quota alert delivery. The bundle guard inside MacNotifier makes this
        # safe in source runs and preview (it reports "unavailable" there);
        # clicks route back to the details window on the main thread.
        self.notifier = MacNotifier(on_click=self.show_details)
        if getattr(self.monitor, "notifier", None) is None:
            self.monitor.notifier = self.notifier.notify

    def run(self):
        self.setup()
        try:
            self.app.run()
        finally:
            self.shutdown()

    def setup(self):
        # An accessory app still needs a main menu for native text editing shortcuts.
        main = A.NSMenu.alloc().init()
        edit_item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("编辑", None, "")
        edit = A.NSMenu.alloc().initWithTitle_("编辑")
        for title, selector, key in (("撤销", "undo:", "z"), ("剪切", "cut:", "x"),
                                      ("复制", "copy:", "c"), ("粘贴", "paste:", "v"),
                                      ("全选", "selectAll:", "a")):
            edit.addItemWithTitle_action_keyEquivalent_(title, selector, key)
        edit_item.setSubmenu_(edit)
        main.addItem_(edit_item)
        self.app.setMainMenu_(main)
        self.status_item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        status_button = self.status_item.button()
        status_button.setTarget_(self.actions)
        status_button.setAction_("statusClick:")
        status_button.sendActionOn_(A.NSEventMaskLeftMouseUp | A.NSEventMaskRightMouseUp)
        center = F.NSNotificationCenter.defaultCenter()
        center.addObserver_selector_name_object_(self.actions, "screenChanged:", A.NSApplicationDidChangeScreenParametersNotification, None)
        # Focus can arrive by click, Tab or a programmatic makeFirstResponder_;
        # the window posts an update after all of them, so it is the one signal
        # that keeps exactly one input ring lit.
        center.addObserver_selector_name_object_(self.actions, "focusChanged:", A.NSWindowDidUpdateNotification, None)
        A.NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self.actions, "themeChanged:", "AppleInterfaceThemeChangedNotification", None)
        workspace = A.NSWorkspace.sharedWorkspace()
        workspace.notificationCenter().addObserver_selector_name_object_(
            self.actions, "wake:", A.NSWorkspaceDidWakeNotification, None)
        workspace.notificationCenter().addObserver_selector_name_object_(
            self.actions, "accessibilityChanged:", A.NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification, None)
        self.create_card()
        self.monitor.start()
        self.render(self.monitor.get_state())
        self.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self.actions, "tick:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, F.NSRunLoopCommonModes)
        if self.state.status == "unconfigured":
            self.open_settings()

    def window(self, title, width, height, *, window_type=A.NSWindow):
        style = A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable | A.NSWindowStyleMaskResizable
        window = window_type.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, width, height), style, A.NSBackingStoreBuffered, False)
        window.setTitle_(title)
        window.setReleasedWhenClosed_(False)
        window.setDelegate_(self.actions)
        # No setAppearance_ here on purpose: the shell's colors are dynamic
        # catalog or provider-backed pairs, so following the system is what
        # makes them resolve right. Pinning Aqua was the old forced-light rule.
        window.setMinSize_(F.NSMakeSize(width, min(height, 360)))
        window.center()
        # Escape is a standard Cancel action; closing hides the reusable window.
        return window

    def activate(self, window):
        self.app.activateIgnoringOtherApps_(True)
        window.makeKeyAndOrderFront_(None)

    @property
    def provider_spec(self):
        """Spec of the provider the current state was fetched from."""
        return get_provider(self.state.provider)

    def app_title(self):
        return f"{self.state.provider_label}用量监控"

    def make_menu(self, include_details=True):
        menu = A.NSMenu.alloc().initWithTitle_(TITLE)
        menu.setAutoenablesItems_(False)
        for line in menu_lines(self.state):
            item = menu.addItemWithTitle_action_keyEquivalent_(line, None, "")
            item.setEnabled_(False)
        menu.addItem_(A.NSMenuItem.separatorItem())
        entries = ((self.display.action, self.display.command), ("桌面卡片", "card"), ("显示模式", "display-mode"),
                   ("卡片置顶", "topmost"), ("设置…", "settings"), ("退出", "exit"))
        if include_details:
            entries = (("打开用量详情", "details"), ("用量历史", "history")) + entries
        for title, command in entries:
            item = menu.addItemWithTitle_action_keyEquivalent_(title, "menuAction:", "q" if command == "exit" else "")
            item.setTarget_(self.actions)
            item.setRepresentedObject_(command)
            if command == "display-mode":
                modes = A.NSMenu.alloc().initWithTitle_(title)
                modes.setAutoenablesItems_(False)
                for mode_title, mode_command, desktop in (
                    ("悬浮卡片", "floating-mode", False), ("桌面组件", "desktop-mode", True),
                ):
                    mode_item = modes.addItemWithTitle_action_keyEquivalent_(mode_title, "menuAction:", "")
                    mode_item.setTarget_(self.actions)
                    mode_item.setRepresentedObject_(mode_command)
                    mode_item.setState_(A.NSControlStateValueOn if self.preferences.desktop_mode == desktop else A.NSControlStateValueOff)
                item.setSubmenu_(modes)
            if command in ("card", "topmost"):
                checked = self.preferences.visible if command == "card" else self.preferences.topmost
                item.setState_(A.NSControlStateValueOn if checked else A.NSControlStateValueOff)
            if command == "topmost":
                item.setEnabled_(not self.preferences.desktop_mode)
            if command in ("refresh", "check-credentials"):
                item.setEnabled_(self.display.action_enabled)
        return menu

    def command(self, command):
        handlers = {"details": self.show_details, "refresh": self.monitor.request_refresh,
                    "card": self.toggle_card, "topmost": self.toggle_topmost,
                    "floating-mode": lambda: self.set_desktop_mode(False),
                    "desktop-mode": lambda: self.set_desktop_mode(True),
                    "settings": self.open_settings, "save": self.save_settings,
                    "check-credentials": self.check_credentials,
                    "credential-help": self.toggle_credential_help,
                    "claude-advanced": self.toggle_claude_advanced,
                    "provider": self.provider_changed,
                    "claude-provider": lambda: self.provider_changed("claude"),
                    "settings-page": lambda: self.show_settings_page(
                        SETTINGS_PAGES[self.settings_tabs.selectedSegment()]),
                    "apply-claude": self.apply_claude_config,
                    "refresh-models": self.refresh_models,
                    "ark-plan": self.select_ark_plan,
                    "cancel": self.close_settings,
                    "history": self.show_history,
                    "assign-history": self.assign_history_region,
                    "history-range": lambda: self.set_history_range(
                        RANGE_KEYS[self.history_range_control.selectedSegment()]),
                    "history-plan": self.select_history_plan,
                    "history-kind": self.select_history_kind,
                    "close-history": lambda: self.history.orderOut_(None),
                    "exit": lambda: self.app.terminate_(None)}
        if command.startswith("history-table:"):
            self.toggle_history_table(command.split(":", 1)[1])
        elif command.startswith("quota-detail:"):
            kind = command.split(":", 1)[1]
            self.details_expanded.symmetric_difference_update({kind})
            self.render_details_document(focus=command)
        elif command in handlers:
            handlers[command]()

    def check_credentials(self):
        self.open_settings("account")
        if self._account_query is None:
            self.focus_settings_field("ak")

    def drain_events(self):
        latest = None
        while True:
            try:
                latest = self.events.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            self.render(latest)

    def render(self, state):
        if (state.provider, state.region, state.revision) != (self.state.provider, self.state.region, self.state.revision):
            self.details_expanded.clear()
            self.history_plan = self.history_kind = None
            self.history_table_expanded.clear()
        self.state = state
        self.render_quota(quota_display(state))
        if self.history is not None and self.history.isVisible():
            self.render_history()
        self.update_account_query(state)

    def refresh_display_clock(self):
        now = datetime.now(UTC)
        second = int(now.timestamp())
        if second == self._display_second:
            return
        self._display_second = second
        display = quota_display(self.state, now)
        if display != self.display:
            self.render_quota(display)

    def render_quota(self, display):
        self.display = display
        if self.status_item is not None:
            tone = display.tone
            image = self._icon_cache.get(tone)
            if image is None:
                data = F.NSData.dataWithBytes_length_(*self.icon_data())
                image = A.NSImage.alloc().initWithData_(data)
                image.setSize_(F.NSMakeSize(20, 20))
                self._icon_cache[tone] = image
            if image is not self.status_image:
                self.status_image = image
                self.status_item.button().setImage_(image)
            self.status_item.button().setToolTip_(hover_summary(self.state, display))
        # Hidden windows must not render: an orderOut_'d details window used
        # to rebuild every NSTextField + measurement on each refresh, and the
        # card repainted even while hidden. The show paths (show_details,
        # show_history, sync_card_visibility) render explicitly before
        # ordering front, so nothing stale is ever presented.
        if self.card is not None and self.card.isVisible():
            self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def icon_data(self):
        import io
        output = io.BytesIO()
        make_tray_icon(self.display.tone).save(output, format="PNG")
        data = output.getvalue()
        return data, len(data)

    def show_details(self):
        first_open = self.details is None
        use_ring = self.quota_style == "ring"
        if first_open:
            height = RING_DETAIL_MAX_HEIGHT if use_ring else 650
            self.details = self.window(TITLE, 480, height, window_type=DetailsWindow)
        self.render_details()
        if first_open and use_ring:
            root_size = self.details_root.bounds().size
            desired = (self.details_header.frame().size.height + self.details_footer.frame().size.height
                       + self.details_scroll.documentView().frame().size.height)
            height = min(RING_DETAIL_MAX_HEIGHT, max(360, ceil(desired)))
            screen = self.details.screen() or A.NSScreen.mainScreen()
            if screen is not None:
                chrome_height = self.details.frame().size.height - root_size.height
                height = min(height, screen.visibleFrame().size.height - chrome_height)
            self.details.setContentSize_(F.NSMakeSize(root_size.width, height))
            self.details.center()
        self.activate(self.details)

    def create_details_shell(self):
        self.details.setAutorecalculatesKeyViewLoop_(False)
        root, header, scroll, footer = window_scaffold(self.details, 480, 66, 52)
        self.details_root = root
        self.details_header = header
        self.details_scroll = scroll
        self.details_footer = footer
        self.header_title = text_label(self.details_header, "", T.PAGE_INSET, 8, 432,
                                       role="title")
        self.header_status = text_label(self.details_header, "", T.PAGE_INSET, 40, 115,
                                        role="caption", bold=True)
        self.header_updated = text_label(self.details_header, "", T.PAGE_INSET, 40, 432,
                                         role="caption", color=SECONDARY, numeric=True)
        self.header_reason = text_label(self.details_header, "", T.PAGE_INSET, 61, 432,
                                        role="detail")
        for view in (self.header_title, self.header_status, self.header_updated, self.header_reason):
            view.setMaximumNumberOfLines_(1)
            view.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.details_history_button = button(self.details_footer, "用量历史", T.PAGE_INSET, 10, 96,
                                             self.actions, "history")
        self.settings_button = button(self.details_footer, "设置…", T.PAGE_INSET + 104, 10, 82,
                                      self.actions, "settings")
        self.primary_button = button(self.details_footer, "立即刷新", 332, 10, 124,
                                     self.actions, "refresh", key="\r")
        self.details_labels = (self.header_title, self.header_status, self.header_updated)
        self.details_buttons = (self.details_history_button, self.settings_button, self.primary_button)
        self.details_default_fonts = tuple(view.font() for view in (*self.details_labels, *self.details_buttons))
        self.layout_details()

    def layout_details(self):
        if not hasattr(self, "details_root"):
            return
        size = self.details_root.bounds().size
        use_ring = self.quota_style == "ring"
        metadata_y = 32 if use_ring else 40
        header_height = (58 if use_ring else 65) + (22 if self.header_reason.stringValue() else 0)
        self.details_header.setFrame_(rect(0, 0, size.width, header_height))
        self.details_scroll.setFrame_(rect(0, header_height, size.width, max(0, size.height - header_height - 52)))
        self.details_footer.setFrame_(rect(0, size.height - 52, size.width, 52))
        self.primary_button.setFrameOrigin_(F.NSMakePoint(
            size.width - T.PAGE_INSET - self.primary_button.frame().size.width, 10))
        updated_x = T.PAGE_INSET
        if self.header_status.stringValue():
            frame = self.header_status.frame()
            status_width = ceil(self.header_status.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width)
            self.header_status.setFrame_(rect(T.PAGE_INSET, metadata_y, status_width, frame.size.height))
            updated_x += status_width + T.GUTTER
        self.header_updated.setFrame_(rect(updated_x, metadata_y, size.width - updated_x - T.PAGE_INSET,
                                           self.header_updated.frame().size.height))
        self.header_title.setFrameSize_(F.NSMakeSize(size.width - 2 * T.PAGE_INSET,
                                                    self.header_title.frame().size.height))
        self.header_reason.setFrame_(rect(T.PAGE_INSET, metadata_y + 21, size.width - 2 * T.PAGE_INSET,
                                          self.header_reason.frame().size.height))

    def render_details(self):
        if not hasattr(self, "details_root"):
            self.create_details_shell()
        fonts = self.details_default_fonts
        if self.quota_style == "ring":
            sizes = RING_DETAIL_FONTS
            action_font = T.sized_font(sizes.action, "medium")
            fonts = (T.sized_font(sizes.title, "semibold"), T.sized_font(sizes.caption, "medium"),
                     T.metric_sized(sizes.caption, "regular"), action_font, action_font, action_font)
        for view, font in zip((*self.details_labels, *self.details_buttons), fonts):
            view.setFont_(font)
        self.details.setTitle_(self.app_title())
        title = card_title(self.state)
        self.header_title.setStringValue_(title)
        self.header_title.setToolTip_(title)
        display = self.display
        text, color = status_presentation(self.state, display)
        self.header_status.setStringValue_(text if text != "数据正常" else "")
        self.header_status.setTextColor_(color)
        snapshot = self.state.snapshot
        self.header_updated.setStringValue_(display.updated)
        self.header_updated.setToolTip_(format_datetime(snapshot.queried_at) if snapshot else None)
        reason = self.state.error or ""
        self.header_reason.setStringValue_(reason)
        self.header_reason.setTextColor_(
            T.tone("error") if self.state.status == "error"
            else T.tone("warning") if reason else SECONDARY)
        self.header_reason.setToolTip_(reason or None)
        self.layout_details()
        self.primary_button.setTitle_(display.action)
        self.primary_button.setIdentifier_(display.command)
        self.primary_button.setEnabled_(display.action_enabled)
        self.render_details_document()

    def render_details_document(self, focus=None):
        if not hasattr(self, "details_scroll"):
            return
        content, origin, content_width, width = document_begin(self.details_scroll)
        responder = self.details.firstResponder()
        if focus is None and isinstance(responder, A.NSButton):
            focus = responder.identifier()
        y = 8
        reason = self.header_reason.stringValue()
        disclosures = []
        if self.display.readings:
            start_y = y
            y += 4
            for index, row in enumerate(self.display.readings):
                if index:
                    T.surface(content, T.PAGE_INSET + T.GUTTER, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT
                y, disclosure = self.quota_row(content, y, width, row)
                disclosures.append(disclosure)
            y += 4
            card_surface(content, start_y, content_width - T.PAGE_INSET, y - start_y, x=T.PAGE_INSET)
            y += T.GUTTER
        else:
            # The empty window used to be one line of text floating in space,
            # which read as a broken layout. Carded like the data states, it is
            # the same "connect to see numbers" affordance the cards carry.
            start_y = y
            y += T.GUTTER
            text = "连接服务商账号后即可查看套餐余量。" if self.state.status == "unconfigured" else "正在查询套餐余量…" if self.state.is_refreshing else "尚未获取套餐余量。"
            y += label(content, text, T.PAGE_INSET + T.GUTTER, y, width,
                       role="body") + T.GUTTER
            card_surface(content, start_y, max(1, content_width - 24), y - T.GUTTER - start_y,
                       x=T.PAGE_INSET)
            y += T.GROUP_GAP
        # Long errors remain fully readable without expanding the fixed header.
        if len(reason) > 60 or "\n" in reason:
            start_y = y
            y += T.GUTTER
            y += label(content, "完整错误说明", T.PAGE_INSET + T.GUTTER, y, width,
                       role="kind", bold=True) + T.LABEL_GAP
            y += label(content, reason, T.PAGE_INSET + T.GUTTER, y, width,
                       role="detail", color=SECONDARY) + T.GUTTER
            card_surface(content, start_y, max(1, content_width - 24),
                         y - T.GUTTER - start_y, x=T.PAGE_INSET)
            y += T.GROUP_GAP
        document_end(self.details_scroll, content, content_width, y, origin)
        key_order = [*disclosures, self.details_history_button, self.settings_button, self.primary_button]
        for current, following in zip(key_order, key_order[1:] + key_order[:1]):
            current.setNextKeyView_(following)
        for disclosure in disclosures:
            if disclosure.identifier() == focus:
                self.details.makeFirstResponder_(disclosure)
                break

    def quota_row(self, content, y, width, row):
        x = T.PAGE_INSET + T.GUTTER
        kind = WINDOW_LABELS[row.kind]
        tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
        use_ring = self.quota_style == "ring"
        if use_ring:
            end_y = self.ring_quota_row(content, x, y, width, row, kind, tone)
        else:
            label(content, kind, x, y + 12, 57, role="kind")
            value = text_label(content, row.value, x + 60, y + 7, 92, role="metric",
                               color=tone, numeric=True)
            value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")
            summary = " · ".join(part for part in (row.risk, row.reset) if part)
            label(content, summary, x + 158, y + (6 if row.forecast else 12), width - 196,
                  role="caption", color=SECONDARY if row.tone == "neutral" else tone)
            if row.forecast:
                label(content, row.forecast, x + 158, y + 22, width - 196,
                      role="caption", color=T.tone("warning"))
            progress = A.NSProgressIndicator.alloc().initWithFrame_(rect(x, y + 41, width, 7))
            progress.setStyle_(A.NSProgressIndicatorStyleBar)
            progress.setControlSize_(A.NSControlSizeSmall)
            progress.setIndeterminate_(False)
            progress.setMaxValue_(100)
            progress.setDoubleValue_(display_remaining(row.window))
            progress.setAccessibilityLabel_(f"{kind}剩余容量")
            progress.setAccessibilityValueDescription_(f"剩余 {row.value}")
            content.addSubview_(progress)
            end_y = y + 56
        expanded = row.kind in self.details_expanded
        button_size = RING_ACTION_HEIGHT if use_ring else T.BUTTON_HEIGHT
        button_y = y + ((RING_DETAIL_ROW_HEIGHT - button_size) / 2 if use_ring else 4)
        disclosure = button(content, "", x + width - button_size, button_y, button_size,
                            self.actions, f"quota-detail:{row.kind}", bezel="recessed", height=button_size)
        disclosure.setImage_(disclosure_image(expanded, RING_DETAIL_FONTS.icon if use_ring else 11))
        disclosure.setImagePosition_(A.NSImageOnly)
        description = f"{'收起' if expanded else '展开'}{kind}详情"
        disclosure.setAccessibilityLabel_(description)
        disclosure.setAccessibilityExpanded_(expanded)
        disclosure.setToolTip_(description)
        if expanded:
            window = row.window
            unit = self.provider_spec.unit_label
            used = f"已用 {window.used_percent:.1f}%"
            if window.quota is not None and window.used is not None:
                used += f" · {format_number(window.used)} / {format_number(window.quota)} {unit}"
            end_y += label(content, used, x, end_y, width, role="detail", color=SECONDARY)
            reset = format_datetime(window.reset_at) if window.reset_at else "未知"
            end_y += label(content, f"记录中的重置时间 {reset}", x, end_y, width,
                           role="caption", color=SECONDARY)
            caption = trend_line(row.trend, window, unit)
            if caption:
                end_y += label(content, caption, x, end_y, width, role="caption", color=SECONDARY)
            end_y += 6
        return end_y, disclosure

    def ring_quota_row(self, content, x, y, width, row, kind, tone):
        fonts = RING_DETAIL_FONTS
        center_y = y + RING_DETAIL_ROW_HEIGHT / 2
        ring_x = x + RING_DETAIL_PERIOD_WIDTH + RING_GAP
        value_x = ring_x + DETAIL_RING_SIZE + RING_GAP
        period = text_label(content, kind, x, y, RING_DETAIL_PERIOD_WIDTH, size=fonts.period)
        period.setFont_(T.sized_font(fonts.period, "medium"))
        center_view_at_y(period, x, center_y + 2, RING_DETAIL_PERIOD_WIDTH, period.frame().size.height)
        ring = QuotaRing.alloc().initWithFrame_(rect(ring_x, center_y - DETAIL_RING_SIZE / 2,
                                                     DETAIL_RING_SIZE, DETAIL_RING_SIZE))
        ring.set_reading(row)
        content.addSubview_(ring)
        value = text_label(content, row.value, value_x, y, RING_DETAIL_VALUE_WIDTH,
                           size=fonts.value, bold=True, color=tone, numeric=True)
        center_view_at_y(value, value_x, center_y + 2.5, RING_DETAIL_VALUE_WIDTH, value.frame().size.height)
        value.setAccessibilityLabel_(f"{kind}剩余 {row.value}")

        info_x = value_x + RING_DETAIL_VALUE_WIDTH + RING_DETAIL_INFO_GAP
        info_width = x + width - RING_ACTION_HEIGHT - RING_DETAIL_INFO_GAP - info_x
        below = info_width < RING_DETAIL_INFO_MIN_WIDTH
        bottom = y + RING_DETAIL_ROW_HEIGHT
        summary = " · ".join(part for part in (row.risk, row.reset) if part)
        color = SECONDARY if row.tone == "neutral" else tone
        lines = [(text, fill) for text, fill in ((summary, color), (row.forecast, T.tone("warning"))) if text]
        if below:
            info_x, info_width = ring_x, width - (ring_x - x)
            for text, fill in lines:
                bottom += label(content, text, info_x, bottom, info_width, size=fonts.caption, color=fill)
        else:
            line_y = center_y - (len(lines) - 1) * 7
            for text, fill in lines:
                info = text_label(content, text, info_x, y, info_width, size=fonts.caption, color=fill)
                center_view_at_y(info, info_x, line_y + 2, info_width, info.frame().size.height)
                line_y += 14
        return bottom

    # --- History window ------------------------------------------------------

    def show_history(self):
        if self.history is None:
            self.history = self.window(
                f"{self.state.provider_label} · {HISTORY_WINDOW_TITLE}",
                HISTORY_WIDTH, HISTORY_HEIGHT)
            self.history.setContentMinSize_(
                F.NSMakeSize(HISTORY_WIDTH, HISTORY_MIN_HEIGHT))
        self.render_history()
        self.activate(self.history)

    def create_history_shell(self):
        root, header, scroll, footer = window_scaffold(
            self.history, HISTORY_WIDTH, HISTORY_HEADER_HEIGHT, HISTORY_FOOTER_HEIGHT)
        self.history_root = root
        self.history_header = header
        self.history_scroll = scroll
        self.history_footer = footer
        self.history_title = text_label(
            self.history_header, HISTORY_WINDOW_TITLE, T.PAGE_INSET, 14,
            HISTORY_WIDTH - 2 * T.PAGE_INSET, role="title", bold=True)
        self.history_context = text_label(
            self.history_header, "", T.PAGE_INSET, 46,
            HISTORY_WIDTH - 2 * T.PAGE_INSET, role="caption", color=SECONDARY,
            numeric=True)
        # One range selector above everything it scopes, pinned in the header
        # so it stays reachable while the charts scroll.
        self.history_range_control = KeyboardSegments.alloc().initWithFrame_(
            rect(T.PAGE_INSET, 68, 320, 32))
        self.history_range_control.setSegmentCount_(len(RANGE_KEYS))
        for index, key in enumerate(RANGE_KEYS):
            self.history_range_control.setLabel_forSegment_(HISTORY_RANGE_LABELS[key], index)
        self.history_range_control.setSelectedSegment_(RANGE_KEYS.index(self.history_range))
        self.history_range_control.setTarget_(self.actions)
        self.history_range_control.setAction_("menuAction:")
        self.history_range_control.setIdentifier_("history-range")
        self.history_range_control.setAccessibilityLabel_("历史时间范围")
        self.history_header.addSubview_(self.history_range_control)
        self.history_kind_control = KeyboardSegments.alloc().initWithFrame_(rect(T.PAGE_INSET, 102, 245, 32))
        self.history_kind_control.setTarget_(self.actions)
        self.history_kind_control.setAction_("menuAction:")
        self.history_kind_control.setIdentifier_("history-kind")
        self.history_kind_control.setAccessibilityLabel_("额度周期")
        self.history_header.addSubview_(self.history_kind_control)
        self.history_plan_control = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(360, 68, 216, 32), False)
        self.history_plan_control.setTarget_(self.actions)
        self.history_plan_control.setAction_("menuAction:")
        self.history_plan_control.setIdentifier_("history-plan")
        self.history_plan_control.setAccessibilityLabel_("历史套餐")
        self.history_header.addSubview_(self.history_plan_control)
        self.history_refresh_button = button(
            self.history_footer, "立即刷新", 18, 12, 124, self.actions, "refresh", key="\r")
        self.history_assign_button = button(self.history_footer, "", 150, 12, 220, self.actions, "assign-history")
        self.history_close_button = button(
            self.history_footer, "关闭", HISTORY_WIDTH - 126, 12, 108,
            self.actions, "close-history", key="\x1b")
        self.layout_history()

    def layout_history(self):
        if not hasattr(self, "history_root"):
            return
        size = self.history_root.bounds().size
        header_height = 106 if self.history_kind_control.isHidden() else HISTORY_HEADER_HEIGHT
        self.history_header.setFrame_(rect(0, 0, size.width, header_height))
        self.history_scroll.setFrame_(rect(
            0, header_height, size.width,
            max(0, size.height - header_height - HISTORY_FOOTER_HEIGHT)))
        self.history_footer.setFrame_(
            rect(0, size.height - HISTORY_FOOTER_HEIGHT, size.width, HISTORY_FOOTER_HEIGHT))
        self.history_close_button.setFrameOrigin_(F.NSMakePoint(size.width - 126, 12))
        for view in (self.history_title, self.history_context):
            view.setFrameSize_(F.NSMakeSize(
                size.width - 2 * T.PAGE_INSET, view.frame().size.height))

    def render_history(self):
        if not hasattr(self, "history_root"):
            self.create_history_shell()
        self.history.setTitle_(f"{self.state.provider_label} · {HISTORY_WINDOW_TITLE}")
        self.history_end = datetime.now(UTC)
        plans = history_plans(self.state)
        if plans != getattr(self, "history_plan_choices", None):
            self.history_plan_control.removeAllItems()
            self.history_plan_control.addItemsWithTitles_([PLAN_LABELS.get(plan, plan) for plan in plans])
        self.history_plan_choices = plans
        plan = self.history_plan if self.history_plan in plans else plans[0] if plans else None
        if plan:
            self.history_plan_control.selectItemAtIndex_(plans.index(plan))
        self.history_plan_control.setHidden_(len(plans) < 2)
        kinds = history_windows(self.state, plan)
        self.history_kind_choices = kinds
        if self.history_kind not in kinds:
            self.history_kind = kinds[0] if kinds else None
        self.history_kind_control.setSegmentCount_(len(kinds))
        for index, kind in enumerate(kinds):
            self.history_kind_control.setLabel_forSegment_(WINDOW_LABELS[kind], index)
            self.history_kind_control.setWidth_forSegment_(76, index)
        if self.history_kind:
            self.history_kind_control.setSelectedSegment_(kinds.index(self.history_kind))
        self.history_kind_control.setHidden_(len(kinds) < 2)
        self.history_context.setStringValue_(history_context_line(self.state, plan))
        count = self.state.unassigned_history
        self.history_assign_button.setTitle_(f"为 {count} 条旧记录指定地域…")
        self.history_assign_button.setHidden_(not count)
        self.history_refresh_button.setTitle_(self.display.action)
        self.history_refresh_button.setIdentifier_(self.display.command)
        self.history_refresh_button.setEnabled_(self.display.action_enabled)
        self.layout_history()
        self.render_history_document()

    def select_history_plan(self):
        index = self.history_plan_control.indexOfSelectedItem()
        if 0 <= index < len(self.history_plan_choices):
            self.history_plan = self.history_plan_choices[index]
            self.history_kind = None
            self.render_history()

    def select_history_kind(self):
        index = self.history_kind_control.selectedSegment()
        if 0 <= index < len(self.history_kind_choices):
            self.history_kind = self.history_kind_choices[index]
            self.render_history_document()

    def assign_history_region(self):
        state = self.state
        box = A.NSAlert.alloc().init()
        box.setMessageText_("旧历史属于哪个地域？")
        box.setInformativeText_(f"{state.provider_label}当前账号的 {state.unassigned_history} 条旧记录将一起归入所选地域。")
        choices = PROVIDER_REGIONS[state.provider]
        if choices:
            field = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(0, 0, 240, 28), False)
            field.addItemsWithTitles_(choices)
            field.selectItemWithTitle_(state.region)
        else:
            field = A.NSTextField.alloc().initWithFrame_(rect(0, 0, 240, 24))
            field.setStringValue_(state.region)
        field.setAccessibilityLabel_("旧记录所属地域")
        box.setAccessoryView_(field)
        box.addButtonWithTitle_("取消")
        box.addButtonWithTitle_("确认归入")
        if box.runModal() == A.NSAlertSecondButtonReturn:
            region = field.titleOfSelectedItem() if choices else field.stringValue()
            try:
                self.monitor.assign_legacy_history(str(region), state.revision)
            except QueryError as exc:
                alert(exc.message)

    def set_history_range(self, range_key):
        if range_key not in RANGE_KEYS:
            return
        self.history_range = range_key
        self.history_end = datetime.now(UTC)
        self.history_range_control.setSelectedSegment_(RANGE_KEYS.index(range_key))
        self.render_history_document()

    def toggle_history_table(self, kind):
        if kind in self.history_table_expanded:
            self.history_table_expanded.discard(kind)
        else:
            self.history_table_expanded.add(kind)
        self.render_history_document(focus=f"history-table:{kind}")

    def render_history_document(self, focus=None):
        if not hasattr(self, "history_scroll"):
            return
        content, origin, content_width, width = document_begin(self.history_scroll)
        old_table = getattr(self, "history_data_table", None)
        responder = self.history.firstResponder()
        selected_at = None
        table_scroll = None
        if old_table is not None:
            table_scroll = old_table.enclosingScrollView().contentView().bounds().origin
            index = old_table.selectedRow()
            if index >= 0:
                selected_at = self._history_table_sources[0]._rows[index].queried_at
        if focus is None and isinstance(responder, A.NSView):
            focus = responder.identifier()
        y = 12
        self._history_charts = {}
        self._history_geometries = {}
        self._history_table_sources = []
        self.history_data_table = None
        self.history_disclosure = None
        kind = self.history_kind
        plan = self.history_plan_choices[0] if self.history_plan not in self.history_plan_choices and self.history_plan_choices else self.history_plan
        if self.state.error and self.state.status in ("stale", "error"):
            y += label(content, f"最近查询失败：{self.state.error}", T.PAGE_INSET + T.GUTTER, y,
                       width, role="body", color=T.tone("warning")) + T.ROW_GAP
        if not kind:
            start_y = y
            y += T.GUTTER
            y += label(content, history_empty_text(self.state, "no_history"),
                       T.PAGE_INSET + T.GUTTER, y, width, role="body") + T.GUTTER
            card_surface(content, start_y, max(1, content_width - 24),
                         y - T.GUTTER - start_y, x=T.PAGE_INSET)
            y += T.GROUP_GAP
        else:
            geometry = build_chart(
                self.state.history, kind, now=self.history_end, range_key=self.history_range,
                plot_width=max(1.0, width - Y_AXIS_WIDTH),
                alert_threshold_percent=self.state.alert_threshold_percent, plan_type=plan)
            self._history_geometries[kind] = geometry
            y = self.history_panel(content, y, content_width, width, geometry)
        document_end(self.history_scroll, content, content_width, y, origin)
        table = self.history_data_table
        order = [self.history_range_control, self.history_plan_control, self.history_kind_control,
                 self.history_disclosure, table, self.history_refresh_button,
                 self.history_assign_button, self.history_close_button]
        order = [view for view in order if view is not None and not view.isHidden()]
        for current, following in zip(order, order[1:] + order[:1]):
            current.setNextKeyView_(following)
        if table is not None and old_table is not None and table.identifier() == old_table.identifier():
            if selected_at is not None:
                rows = self._history_table_sources[0]._rows
                match = next((i for i, row in enumerate(rows) if row.queried_at == selected_at), None)
                if match is not None:
                    table.selectRowIndexes_byExtendingSelection_(F.NSIndexSet.indexSetWithIndex_(match), False)
            scroll = table.enclosingScrollView()
            scroll.contentView().scrollToPoint_(table_scroll)
            scroll.reflectScrolledClipView_(scroll.contentView())
        if focus:
            target = next((view for view in (self.history_disclosure, table)
                           if view is not None and view.identifier() == focus), None)
            if target is not None:
                self.history.makeFirstResponder_(target)

    def history_panel(self, content, y, content_width, width, geometry):
        start = y
        x = T.PAGE_INSET + T.GUTTER
        kind = geometry.kind
        y += 9
        y += label(content, history_chart_title(kind), x, y, width, role="kind", bold=True)
        note = history_coverage(geometry) if self.state.history else history_empty_text(self.state, "no_history")
        y += label(content, note, x, y + 4, width, role="caption", color=SECONDARY) + 12
        if geometry.samples:
            chart = ChartView.alloc().initWithFrame_(rect(x, y, width, PLOT_HEIGHT + X_AXIS_HEIGHT))
            chart.set_chart(geometry, self.provider_spec.unit_label)
            chart.setIdentifier_(f"history-chart-{kind}")
            content.addSubview_(chart)
            self._history_charts[kind] = chart
            y += PLOT_HEIGHT + X_AXIS_HEIGHT + 6
            if geometry.empty_reason == "thin":
                y += label(content, history_empty_text(self.state, "thin"), x, y, width,
                           role="caption", color=SECONDARY)
            expanded = kind in self.history_table_expanded
            self.history_disclosure = button(
                content, HISTORY_TABLE_COLLAPSE if expanded else HISTORY_TABLE_TITLE,
                x, y, 150, self.actions, f"history-table:{kind}", view_type=FocusButton)
            y += T.BUTTON_HEIGHT + 4
            if expanded:
                y += self._history_table(content, geometry, kind, y, width) + 6
        card_surface(content, start, max(1, content_width - T.PAGE_INSET), y - start, x=T.PAGE_INSET)
        return y + 6

    def _history_table(self, content, geometry, kind, y, width):
        """Every recorded sample is reachable without hovering the plot."""
        unit = self.provider_spec.unit_label
        columns = [("time", HISTORY_TABLE_HEADERS["time"], 110.0),
                   ("remaining", HISTORY_TABLE_HEADERS["remaining"], 75.0),
                   ("percent", HISTORY_TABLE_HEADERS["percent"], 75.0)]
        if geometry.has_absolute:
            columns.append(("absolute", history_absolute_header(unit),
                            max(80.0, width - 260.0)))
        rows = tuple(reversed(geometry.samples))
        row_count = len(rows)
        table_height = max(1, row_count) * HISTORY_TABLE_ROW_HEIGHT
        scroll_height = min(HISTORY_TABLE_MAX_HEIGHT,
                            table_height + 24)  # + header band
        scroll = A.NSScrollView.alloc().initWithFrame_(
            rect(T.PAGE_INSET + T.GUTTER, y, width, scroll_height))
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(A.NSNoBorder)
        scroll.setDrawsBackground_(False)
        table = A.NSTableView.alloc().initWithFrame_(rect(0, 0, width, table_height))
        table.setIdentifier_(f"history-table-{kind}")
        table.setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}用量数据列表")
        table.setRowHeight_(HISTORY_TABLE_ROW_HEIGHT)
        table.setUsesAlternatingRowBackgroundColors_(True)
        header = A.NSTableHeaderView.alloc().initWithFrame_(rect(0, 0, width, 24))
        table.setHeaderView_(header)
        for key, title, column_width in columns:
            column = A.NSTableColumn.alloc().initWithIdentifier_(key)
            column.setTitle_(title)
            column.setWidth_(column_width)
            column.setMinWidth_(40)
            column.setDataCell_(A.NSTextFieldCell.alloc().init())
            table.addTableColumn_(column)
        source = HistoryTableDataSource.alloc().initWithRows_columns_(
            rows, tuple(key for key, _, _ in columns))
        # NSTableView does not retain its data source; the shell keeps it alive
        # for as long as the document view lives.
        self._history_table_sources.append(source)
        table.setDataSource_(source)
        scroll.setDocumentView_(table)
        content.addSubview_(scroll)
        self.history_data_table = table
        return scroll_height

    @property
    def card_min_height(self):
        return RING_CARD_MIN_HEIGHT if self.quota_style == "ring" else CARD_MIN_HEIGHT

    def create_card(self):
        saved_height = self.preferences.height
        self.card = CardPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, self.preferences.width, self.preferences.height),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered, False)
        self.card.owner = self
        self.card.setReleasedWhenClosed_(False)
        self.card.setOpaque_(False)
        self.card.setBackgroundColor_(A.NSColor.clearColor())
        self.card.setHasShadow_(True)
        self.card.setHidesOnDeactivate_(False)
        self.card.setBecomesKeyOnlyIfNeeded_(False)
        self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
        self.card_view = CardView.alloc().initWithFrame_(rect(0, 0, self.preferences.width, self.preferences.height))
        self.card_view.owner = self
        self.card.setContentView_(self.card_view)
        self.position_card()
        if self.preferences.height > saved_height:
            self.save_preferences()
        self.sync_card_visibility()

    def _set_quota_style(self, style):
        if self.quota_style == style:
            return
        self.quota_style = style
        if self.card is not None:
            height = self.card.frame().size.height
            self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
            if height < self.card_min_height:
                self.position_card()
                self.save_preferences()
            if self.card.isVisible():
                self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def layout_card(self):
        if not hasattr(self, "card_refresh_button"):
            return
        size = self.card_view.bounds().size
        if self.quota_style == "ring":
            self.layout_ring_card(size)
            return
        margin, gutter = 18, 8
        count = max(1, len(self.display.readings))
        column_width = max(1, (size.width - margin * 2 - gutter * (count - 1)) / count)
        status_width = max(1, self.card_status.cell().cellSizeForBounds_(
            F.NSMakeRect(0, 0, 10000, 10000)).width + 2)
        status_x = max(margin + 1, size.width - margin - status_width)
        title_height, status_height, caption_height, updated_height = self.card_default_heights
        self.card_status.setFrame_(rect(status_x, 14, status_width, status_height))
        self.card_title.setFrame_(rect(margin, 12, max(1, status_x - 10 - margin), title_height))
        for index, reading in enumerate(self.display.readings):
            kind = reading.kind
            x = margin + index * (column_width + gutter)
            self.card_titles[kind].setFrame_(rect(x, 38, column_width, caption_height))
            self.card_values[kind].setFrame_(rect(x, 54, column_width, self.card_metric_height))
            self.card_risks[kind].setFrame_(rect(x, 82, column_width, caption_height))
        self.card_empty.setFrame_(rect(margin, 57, size.width - 2 * margin, 20))
        button_width = 88 if self.card_refresh_button.title() else 32
        footer_width = max(1, size.width - margin * 2 - button_width - 8)
        self.card_updated.setFrame_(rect(margin, size.height - 25, footer_width, updated_height))
        self.card_refresh_button.setFrame_(rect(size.width - 12 - button_width, size.height - 44, button_width, 32))

    def layout_ring_card(self, size):
        readings = self.display.readings
        layout = ring_card_layout(size.width, size.height, len(readings))
        margin = RING_CARD_MARGIN
        status_width = ceil(self.card_status.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width)
        status_x = size.width - margin - status_width
        # Wrapping AppKit labels put the visible text above their frame center.
        header_y = RING_CARD_HEADER_CENTER + 2
        center_view_at_y(self.card_title, margin, header_y, max(1, status_x - margin - RING_GAP), 18)
        center_view_at_y(self.card_status, status_x, header_y, status_width, 16)
        for reading, center in zip(readings, layout.centers):
            kind = reading.kind
            x = center - layout.column_width / 2
            self.card_rings[kind].setFrame_(rect(center - CARD_RING_SIZE / 2, layout.ring_top,
                                                 CARD_RING_SIZE, CARD_RING_SIZE))
            center_view_at_y(self.card_titles[kind], x, layout.ring_top - RING_GAP + 2, layout.column_width, 16)
            center_view_at_y(self.card_values[kind], x, layout.ring_top + CARD_RING_SIZE / 2 + 2.5,
                             layout.column_width, 22)
            center_view_at_y(self.card_risks[kind], x, layout.ring_top + CARD_RING_SIZE + RING_GAP,
                             layout.column_width, 14)
        center_view_at_y(self.card_empty, margin, size.height / 2, size.width - 2 * margin, 20)
        button_width = 88 if self.card_refresh_button.title() else RING_ACTION_HEIGHT
        button_x = size.width - margin - button_width
        center_view_at_y(self.card_updated, margin, layout.footer_center + 2,
                         max(1, button_x - margin - RING_GAP), 16)
        center_view_at_y(self.card_refresh_button, button_x, layout.footer_center, button_width, RING_ACTION_HEIGHT)

    def ring_card_value(self, value, color):
        text = F.NSMutableAttributedString.alloc().initWithString_attributes_(value, {
            A.NSFontAttributeName: self.card_ring_font,
            A.NSForegroundColorAttributeName: color,
            A.NSParagraphStyleAttributeName: self.card_ring_alignment,
        })
        if value.endswith("%"):
            text.addAttribute_value_range_(A.NSFontAttributeName, self.card_percent_font,
                                           F.NSMakeRange(len(value) - 1, 1))
        return text

    def render_card(self):
        if self.card is None:
            return
        if not hasattr(self, "card_values"):
            effect = A.NSVisualEffectView.alloc().initWithFrame_(self.card_view.bounds())
            effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
            effect.setMaterial_(A.NSVisualEffectMaterialPopover)
            effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
            effect.setWantsLayer_(True)
            effect.layer().setCornerRadius_(16)
            effect.layer().setCornerCurve_(T.CORNER_CURVE)
            effect.layer().setMasksToBounds_(True)
            self.card_view.addSubview_(effect)
            self.materials = [effect]
            self.card_title = text_label(self.card_view, "", 18, 12, 92,
                                          role="kind", bold=True)
            self.card_title.setMaximumNumberOfLines_(1)
            self.card_title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self.card_status = text_label(self.card_view, "", 118, 14, 248, role="caption")
            self.card_titles, self.card_values, self.card_risks, self.card_rings = {}, {}, {}, {}
            for i, kind in enumerate(WINDOW_ORDER):
                x = 18 + i * 120
                self.card_titles[kind] = text_label(self.card_view, "", x, 46, 112,
                                                     role="caption", color=SECONDARY)
                ring = QuotaRing.alloc().initWithFrame_(rect(x, 51, CARD_RING_SIZE, CARD_RING_SIZE))
                ring.setHidden_(True)
                self.card_rings[kind] = ring
                self.card_view.addSubview_(ring)
                self.card_values[kind] = text_label(self.card_view, "—", x, 67, 112,
                                                    role="metric_large", bold=True,
                                                    numeric=True)
                self.card_values[kind].setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}剩余容量")
                self.card_risks[kind] = text_label(self.card_view, "", x, 82, 112, role="caption")
            metric = self.card_values[WINDOW_ORDER[0]]
            self.card_metric_font = metric.font()
            self.card_metric_height = metric.frame().size.height
            self.card_ring_font = T.metric_sized(RING_CARD_FONTS.value)
            self.card_percent_font = T.metric_sized(RING_CARD_PERCENT_SIZE)
            self.card_ring_alignment = A.NSMutableParagraphStyle.alloc().init()
            self.card_ring_alignment.setAlignment_(A.NSTextAlignmentCenter)
            while (self.ring_card_value("100.0%", TEXT).size().width > RING_CARD_VALUE_WIDTH
                   and self.card_ring_font.pointSize() > 1):
                self.card_ring_font = T.metric_sized(self.card_ring_font.pointSize() - 0.5)
            self.card_empty = text_label(self.card_view, "", 18, 57, 304, role="body", color=SECONDARY)
            self.card_updated = text_label(self.card_view, "", 18, 108, 304,
                                            role="caption", color=SECONDARY, numeric=True)
            self.card_refresh_button = button(
                self.card_view, "", 340, 116, 32, self.actions, "refresh",
                key="\r", view_type=CardRefreshButton,
            )
            self.card_refresh_image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                "arrow.clockwise", "立即刷新")
            icon = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
                RING_CARD_FONTS.icon, A.NSFontWeightMedium)
            self.card_ring_refresh_image = self.card_refresh_image.imageWithSymbolConfiguration_(icon)
            self.card_default_fonts = tuple(view.font() for view in (
                self.card_title, self.card_status, self.card_updated, self.card_refresh_button))
            self.card_default_heights = tuple(view.frame().size.height for view in (
                self.card_title, self.card_status, self.card_titles[WINDOW_ORDER[0]], self.card_updated))
            self.card_refresh_button.setImagePosition_(A.NSImageOnly)
            self.card_refresh_button.setAccessibilityLabel_("立即刷新")
            self.card_refresh_button.setToolTip_("立即刷新")
            self.card.setInitialFirstResponder_(self.card_refresh_button)
        display = self.display
        self.card_title.setStringValue_(card_title(self.state))
        text, color = status_presentation(self.state, display)
        self.card_status.setStringValue_(text if text != "数据正常" else "")
        self.card_status.setTextColor_(color)
        readings = {row.kind: row for row in display.readings}
        use_rings = self.quota_style == "ring"
        fonts = self.card_default_fonts
        period_font = caption_font = T.label_font(role="caption")
        if use_rings:
            sizes = RING_CARD_FONTS
            period_font = T.sized_font(sizes.period, "medium")
            caption_font = T.sized_font(sizes.caption)
            fonts = (T.sized_font(sizes.title, "medium"), caption_font,
                     T.metric_sized(sizes.caption, "regular"), T.sized_font(sizes.action, "medium"))
        for view, font in zip((self.card_title, self.card_status, self.card_updated, self.card_refresh_button), fonts):
            view.setFont_(font)
        alignment = A.NSTextAlignmentCenter if use_rings else A.NSTextAlignmentLeft
        for kind in WINDOW_ORDER:
            row = readings.get(kind)
            ring = self.card_rings[kind]
            ring.setHidden_(not use_rings or row is None)
            for view in (self.card_titles[kind], self.card_values[kind], self.card_risks[kind]):
                view.setHidden_(row is None)
                view.setAlignment_(alignment)
            if row is None:
                continue
            if use_rings:
                ring.set_reading(row)
            tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
            self.card_titles[kind].setStringValue_(WINDOW_LABELS[kind] + "剩余")
            self.card_titles[kind].setFont_(period_font)
            value = self.card_values[kind]
            if use_rings:
                value.setAttributedStringValue_(self.ring_card_value(row.value, tone))
            else:
                value.setFont_(self.card_metric_font)
                value.setStringValue_(row.value)
                value.setTextColor_(tone)
            value.setAccessibilityValue_("，".join(filter(None, (row.value, row.risk))))
            self.card_risks[kind].setStringValue_(row.risk)
            self.card_risks[kind].setFont_(caption_font)
            self.card_risks[kind].setTextColor_(tone)
        self.card_empty.setHidden_(bool(readings))
        self.card_empty.setStringValue_("连接账号后查看套餐余量" if self.state.status == "unconfigured" else "尚无套餐余量记录")
        self.card_updated.setStringValue_(display.updated)
        show_text = display.action in ("连接账号", "检查凭据", "重试")
        self.card_refresh_button.setTitle_(display.action if show_text else "")
        self.card_refresh_button.setImage_(self.card_ring_refresh_image if use_rings else self.card_refresh_image)
        self.card_refresh_button.setImagePosition_(A.NSNoImage if show_text else A.NSImageOnly)
        self.card_refresh_button.setIdentifier_(display.command)
        self.card_refresh_button.setEnabled_(display.action_enabled)
        self.card_refresh_button.setAccessibilityLabel_(display.action)
        self.card_refresh_button.setToolTip_(display.action)
        self.card_view.setToolTip_(hover_summary(self.state, display) + "\n拖动移动，边缘或角落调整大小")
        self.layout_card()
        self.apply_materials()

    def apply_materials(self):
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        for effect in self.materials:
            effect.setState_(A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive)
            color = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
            # A CGColor is a frozen snapshot, and this one sits under a material
            # that AppKit no longer tints: capture it inside the view's own
            # appearance or a light-mode white box survives the switch to dark.
            captured = []
            effect.effectiveAppearance().performAsCurrentDrawingAppearance_(
                lambda: captured.append(color.CGColor()))
            effect.layer().setBackgroundColor_(captured[0])

    def position_card(self):
        if not self.card:
            return
        screens = [(s.visibleFrame().origin.x, s.visibleFrame().origin.y,
                    s.visibleFrame().size.width, s.visibleFrame().size.height) for s in A.NSScreen.screens()]
        size = self.card.frame().size
        width, height = fit_card_size(
            self.preferences.x, self.preferences.y, size.width, size.height, screens,
            min_height=self.card_min_height,
        )
        x, y = clamp_card(self.preferences.x, self.preferences.y, width, height, screens)
        self.card.setFrame_display_(rect(x, y, width, height), True)
        self.preferences = replace(self.preferences, x=x, y=y, width=width, height=height)

    def clamp_and_save_card(self):
        frame = self.card.frame()
        self.preferences = replace(
            self.preferences,
            x=round(frame.origin.x),
            y=round(frame.origin.y),
            width=round(frame.size.width),
            height=round(frame.size.height),
        )
        self.position_card()
        self.save_preferences()

    def save_preferences(self):
        try:
            self.storage.save_widget_preferences(self.preferences)
        except QueryError as exc:
            alert(exc.message)

    def sync_card_visibility(self):
        if self.preferences.desktop_mode:
            level = DESKTOP_CARD_LEVEL
            behavior = DESKTOP_CARD_BEHAVIOR
        else:
            level = A.NSFloatingWindowLevel if self.preferences.topmost else A.NSNormalWindowLevel
            behavior = FLOATING_CARD_BEHAVIOR
        self.card.setLevel_(level)
        self.card.setCollectionBehavior_(behavior)
        if self.preferences.visible:
            self.card.orderFrontRegardless()
            # Catch up on any state published while the card was hidden.
            self.render_card()
        else:
            self.card.orderOut_(None)

    def hide_card(self):
        self.preferences = replace(self.preferences, visible=False)
        self.sync_card_visibility()
        self.save_preferences()

    def toggle_card(self):
        self.preferences = replace(self.preferences, visible=not self.preferences.visible)
        self.sync_card_visibility()
        self.save_preferences()

    def toggle_topmost(self):
        if self.preferences.desktop_mode:
            return
        self.preferences = replace(self.preferences, topmost=not self.preferences.topmost)
        self.sync_card_visibility()
        self.save_preferences()

    def set_desktop_mode(self, desktop_mode):
        self.preferences = replace(self.preferences, desktop_mode=desktop_mode)
        self.sync_card_visibility()
        self.save_preferences()

    def open_settings(self, page=None):
        if self.settings is not None and self.settings.isVisible():
            if page:
                self.show_settings_page(page)
            self.activate(self.settings)
            self.update_settings_key_order()
            return
        current = self.storage.load_settings()
        if self.settings is None:
            self.settings = self.window("设置 · " + TITLE, 500, 490)
        self._settings_dirty = None
        self._account_query = None
        self.build_settings(current, page or "account")
        self.activate(self.settings)
        # AppKit installs its default key loop when a rebuilt window is shown.
        self.update_settings_key_order()
        if self.settings_page == "account":
            self.focus_settings_field("sk" if self.existing else "ak")

    def close_settings(self):
        self._account_query = None
        self.account_drafts.clear()
        for key in ("sk", "api_key"):
            self.fields[key].setStringValue_("")
        self.settings.orderOut_(None)

    def claude_seed(self, provider):
        """Initial Claude section values for one provider: draft → live → prefs.

        The layering itself is the pure `resolve_claude_seed` (unit-tested);
        this only gathers the three sources. Falling back to the live file
        rather than to blank is what keeps a provider switch from wiping the
        base URL and model the user can see they had.
        """
        try:
            prefs = self.storage.load_claude_prefs(provider)
        except QueryError:
            prefs = ClaudeProviderPrefs()
        live_base_url = live_model = live_auto_model = live_subagent_model = ""
        try:
            document, _ = claude_code.read_document_at(self.resolve_claude_paths()[0])
        except (ClaudeConfigError, QueryError):
            document = None
        env = document.get("env") if isinstance(document, dict) else None
        if isinstance(env, dict):
            # Only the non-secret fields are echoed back; the token in the
            # live file is deliberately never surfaced into a text field.
            live_base_url = str(env.get("ANTHROPIC_BASE_URL") or "").strip()
            live_model = str(env.get("ANTHROPIC_MODEL") or "").strip()
            live_auto_model = str(env.get(claude_code.ENV_AUTO_MODE) or "").strip()
            live_subagent_model = str(env.get(claude_code.ENV_SUBAGENT) or "").strip()
        return resolve_claude_seed(get_provider(provider), self._claude_drafts.get(provider),
                                   prefs, live_base_url, live_model, live_auto_model,
                                   model_options=self._effective_claude_options(provider),
                                   live_subagent_model=live_subagent_model,
                                   restore_optional_draft=True)

    def _effective_claude_options(self, provider):
        """Static catalogue merged with any cached live models for this provider.

        The cache is the source of truth for what was fetched; an empty cache
        (offline / first run / fetch failed) keeps the static catalogue intact.
        """
        spec = get_provider(provider)
        try:
            fetched = self.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return merge_model_options(spec.claude_models, fetched)
        return spec.claude_models

    def stored_inference_key(self, provider):
        """Best-known inference key for "leave blank to keep" semantics."""
        return self._claude_key_drafts.get(provider) or (
            self.inference_key if provider == self.claude_provider else None)

    def stash_claude_draft(self, provider):
        """Remember this provider's Claude form so switching cannot lose it.

        The three non-secret fields go to claude.json; the inference key stays
        in memory only, for as long as this process shows the dialog.
        """
        if self.model_popup is None:
            return
        *_, key_text, prefs = self.claude_form_values()
        self._claude_drafts[provider] = prefs
        if key_text.strip():
            self._claude_key_drafts[provider] = key_text.strip()
        try:
            self.storage.save_claude_prefs(prefs, provider)
        except QueryError:
            pass

    def resolve_claude_paths(self):
        """Resolve both target paths from the real environment at call time.

        `claude_paths_override` exists so the offline smoke can point the whole
        write at a temp directory instead of a real `~/.claude`.
        """
        if self.claude_paths_override is not None:
            return self.claude_paths_override
        environ, home = dict(os.environ), Path.home()
        return (claude_code.resolve_settings_path(environ, home),
                claude_code.resolve_onboarding_path(environ, home))

    def provider_changed(self, page="account"):
        """Record the popup selection; the rebuild happens on the next tick.

        Never tear down the view hierarchy from inside the popup's own action
        dispatch: the control is still tracking the mouse when it fires.
        """
        self._settings_dirty = page

    def flush_settings_rebuild(self):
        if not self._settings_dirty:
            return
        # The confirm alert spins a nested modal loop, so the 0.1s tick keeps
        # firing while apply_claude_config still holds references to self.fields.
        # Rebuilding now would detach those views mid-write; keep the flag raised.
        if self._applying_claude:
            return
        page = self._settings_dirty
        self._settings_dirty = None
        if self.settings is None or not self.settings.isVisible():
            return
        popup = self.provider_popup if page == "account" else self.claude_provider_popup
        index = popup.indexOfSelectedItem()
        if not 0 <= index < len(PROVIDERS):
            return
        provider = PROVIDERS[index].id
        if page == "account" and provider != self.settings_provider and self._account_query is None:
            self.account_drafts[self.settings_provider] = tuple(
                str(self.fields[key].stringValue()) for key in ("ak", "sk", "region"))
            self.settings_messages.pop(page, None)
            self._build_account_page(provider, self.storage.load_settings())
        elif page == "claude" and provider != self.claude_provider:
            self.stash_claude_draft(self.claude_provider)
            self.claude_regions[self.claude_provider] = str(self.fields["claude_region"].stringValue())
            self.settings_messages.pop(page, None)
            self._build_claude_page(provider, self.storage.load_settings())
        else:
            return
        if page == self.settings_page:
            self.show_settings_page(page)

    def _alert_status_copy(self):
        status = self.notifier.authorization_status()
        if status == "authorized":
            return "系统通知已授权。", SECONDARY
        if getattr(self.notifier, "legacy_dead", False):
            # The compatibility fallback was removed by the system; without it
            # a denied/unavailable UN path cannot deliver at all. Do not fall
            # through to the "not packaged as .app" copy, which would mislead.
            return "系统通知组件不可用：告警可能无法送达。", T.tone("warning")
        if status == "legacy":
            return "系统通知可用（兼容模式）。", SECONDARY
        if status == "denied":
            return "系统通知被拒绝：请在 系统设置 → 通知 中允许本应用。", T.tone("warning")
        if status == "not_determined":
            return "首次告警时会请求系统通知权限。", SECONDARY
        return "当前运行方式不支持系统通知（打包为 .app 后可用）。", SECONDARY

    def _build_alert_group(self, body, y, field_width, width, enabled, threshold, reset):
        y = group_title(body, "通知", y, field_width)
        card_start = y
        y += T.GUTTER
        self.alert_enabled_button = checkbox(body, "启用系统通知", enabled, y, field_width)
        y += 22 + T.ROW_GAP
        y, self.fields["alert_threshold"], self.field_wells["alert_threshold"] = form_row(
            body, "低额度阈值（1–99）", threshold, False, y, field_width, unit="%")
        y += T.ROW_GAP
        self.alert_reset_button = checkbox(body, "窗口重置时提醒", reset, y, field_width)
        y += 22 + T.ROW_GAP
        y += stretch_label(body, "任一周期低于阈值时提醒一次，额度恢复或周期重置后可再次提醒。",
                           y, field_width, role="detail", color=SECONDARY) + T.LABEL_GAP
        text, color = self._alert_status_copy()
        self.alert_status_label = _stretch(text_label(
            body, text, T.PAGE_INSET, y, field_width, 12, color=color))
        self.alert_status_label.setAccessibilityLabel_("系统通知状态")
        y += self.alert_status_label.frame().size.height + T.ROW_GAP
        return end_group(body, card_start, y, width)

    def select_ark_plan(self):
        index = self.ark_plan_popup.indexOfSelectedItem()
        values = ("", *claude_code.ARK_PLAN_URLS.values())
        self.fields["base_url"].setStringValue_(values[index])

    def _build_claude_connection(self, body, width, field_width, provider, spec, region, base_url):
        card_start = group_title(body, "连接", T.GUTTER, field_width)
        row_top = card_start + T.GUTTER
        region_width = 132
        y, self.claude_provider_popup = self.settings_provider_popup(
            body, field_width - region_width - T.GUTTER, provider, "服务商", "claude-provider", row_top)
        region_bottom, self.fields["claude_region"], self.field_wells["claude_region"] = form_row(
            body, "地域（Region）", region, False, row_top, region_width,
            x=width - T.PAGE_INSET - region_width, autoresize=A.NSViewMinXMargin)
        y = max(y, region_bottom) + T.ROW_GAP
        key_views = [self.claude_provider_popup, self.fields["claude_region"]]
        if provider == "volcengine":
            if not base_url and self.state.provider == provider and self.state.snapshot:
                base_url = spec.default_claude_base_url("", self.state.snapshot.plan_type)
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            index = urls.index(base_url) if base_url in urls else 0
            y, self.ark_plan_popup = popup_row(
                body, "方舟套餐地址", y, field_width,
                ("自定义或选择套餐…", "Agent Plan", "Coding Plan"), index)
            self.ark_plan_popup.setTarget_(self.actions)
            self.ark_plan_popup.setAction_("menuAction:")
            self.ark_plan_popup.setIdentifier_("ark-plan")
            key_views.append(self.ark_plan_popup)
            y += T.ROW_GAP
        # A remembered key changes the label but is never echoed into the field.
        key_title = ("推理 API Key（已保存，留空保持不变）" if self.stored_inference_key(provider)
                     else f"推理 API Key（必填{spec.inference_key_hint}）")
        for key, title, value, secure in (
            ("base_url", ("Anthropic Base URL" if provider == "volcengine" else
                          "Anthropic Base URL（留空使用服务商默认地址）"), base_url, False),
            ("api_key", key_title, "", True),
        ):
            y, self.fields[key], self.field_wells[key] = form_row(
                body, title, value, secure, y, field_width)
            key_views.append(self.fields[key])
            y += T.ROW_GAP
        if not spec.claude_base_url_verified:
            y += stretch_label(body,
                               "⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。",
                               y, field_width, 12,
                               color=T.tone("warning")) + T.ROW_GAP
        return end_group(body, card_start, y, width), key_views

    def _build_model_rows(self, body, y, width, key, title, custom_title,
                          model_id, custom, placeholder=""):
        options = self._claude_options
        known = [option.id for option in options]
        offset = int(bool(placeholder))
        index = model_popup_index(known, model_id, custom if offset else "", offset,
                                  empty_index=0 if offset else len(known))
        y, popup = popup_row(body, title, y, width, ModelPopup.titles(options, placeholder), index)
        self._model_popups[key] = ModelPopup(popup, key, offset, placeholder)
        y, self.fields[key], self.field_wells[key] = form_row(
            body, custom_title, custom, False, y + T.ROW_GAP, width)
        return y + T.ROW_GAP, popup

    def _build_main_model(self, body, y, width, field_width, provider, seed):
        card_start = group_title(body, "主模型", y, field_width)
        y, self.model_popup = self._build_model_rows(
            body, card_start + T.GUTTER, field_width, "model", "模型",
            "自定义模型 ID（填写后优先）", seed["claude_model"], seed["claude_custom"])
        self.model_refresh_button = button(
            body, "刷新模型列表", T.PAGE_INSET, y, 106,
            self.actions, "refresh-models", bezel="recessed")
        self.model_refresh_button.setAccessibilityLabel_("在线刷新模型列表")
        status_text, status_tone = self._catalog_status_for(provider)
        status_color = SECONDARY if status_tone == "neutral" else T.tone(status_tone)
        status_x = 106 + T.GUTTER
        self.model_status_label = _stretch(text_label(
            body, status_text, T.PAGE_INSET + status_x, y + 4, field_width - status_x,
            role="detail", color=status_color))
        self.model_status_label.setFrameSize_(F.NSMakeSize(field_width - status_x, T.BUTTON_HEIGHT))
        self.model_status_label.setMaximumNumberOfLines_(2)
        self.model_status_label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.model_status_label.setToolTip_(status_text)
        self.model_status_label.setAccessibilityLabel_("模型列表状态")
        return end_group(body, card_start, y + T.BUTTON_HEIGHT + T.ROW_GAP, width)

    def _build_claude_advanced(self, body, y, width, field_width, seed):
        self.claude_advanced_button = button(
            body, "高级选项", T.PAGE_INSET, y, 98, self.actions, "claude-advanced", bezel="recessed")
        self.claude_advanced_button.setImagePosition_(A.NSImageLeft)
        self.claude_advanced_button.setButtonType_(A.NSButtonTypeOnOff)
        text_label(body, "Auto mode 和 Subagent", T.PAGE_INSET + 106, y + 6,
                   field_width - 106, role="detail", color=SECONDARY)
        y += T.BUTTON_HEIGHT + T.LABEL_GAP
        advanced = _stretch(FlippedView.alloc().initWithFrame_(rect(0, y, width, 1)))
        body.addSubview_(advanced)
        self.claude_advanced_body = advanced
        bottom, self.auto_popup = self._build_model_rows(
            advanced, T.GUTTER, field_width, "auto_model", "Auto mode 分类模型",
            "Auto mode 自定义模型 ID（填写后优先）", seed["claude_auto_model"],
            seed["claude_auto_custom"], AUTO_MODEL_PLACEHOLDER)
        bottom += stretch_label(
            advanced, "分类模型用于判断工具调用是否安全。选择轻量模型可减少判断超时。",
            bottom, field_width, role="detail", color=SECONDARY) + T.ROW_GAP
        bottom, self.subagent_popup = self._build_model_rows(
            advanced, bottom, field_width, "subagent_model", "Subagent 模型",
            "Subagent 自定义模型 ID（填写后优先）", seed["claude_subagent_model"],
            seed["claude_subagent_custom"], SUBAGENT_MODEL_PLACEHOLDER)
        # end_group includes the following section gap. This is the last group.
        end = end_group(advanced, 0, bottom, width) - T.GROUP_GAP
        advanced.setFrameSize_(F.NSMakeSize(width, end))

    def build_settings(self, current, page):
        # The explicit order spans the scrolling form and the pinned footer.
        self.settings.setAutorecalculatesKeyViewLoop_(False)
        width = max(SETTINGS_WIDTH, round(self.settings.contentView().bounds().size.width))
        root, header, scroll, footer = window_scaffold(
            self.settings, width, SETTINGS_HEADER_HEIGHT, SETTINGS_FOOTER_HEIGHT)
        self.settings_root, self.settings_header = root, header
        self.settings_scroll, self.settings_footer = scroll, footer
        self.settings_header_height = SETTINGS_HEADER_HEIGHT
        self.settings.setTitle_("设置 · " + TITLE)
        self.settings_pages = {}
        self.settings_key_order = {}
        self.settings_messages = {}
        self.account_drafts = {}
        self.claude_regions = {}
        self.claude_advanced_expanded = False
        self.fields, self.field_wells = {}, {}

        tabs = KeyboardSegments.alloc().initWithFrame_(rect(T.PAGE_INSET, 12, 306, 32))
        tabs.setSegmentCount_(len(SETTINGS_PAGES))
        for index, title in enumerate(("账号", "偏好", "Claude Code")):
            tabs.setLabel_forSegment_(title, index)
            tabs.setWidth_forSegment_(96, index)
        tabs.setAccessibilityLabel_("设置页面")
        tabs.setTarget_(self.actions)
        tabs.setAction_("menuAction:")
        tabs.setIdentifier_("settings-page")
        header.addSubview_(tabs)
        self.settings_tabs = tabs
        self.setting_error = _stretch(text_label(
            header, "", T.PAGE_INSET, 51, width - 2 * T.PAGE_INSET, role="detail"))
        self.cancel_button = button(footer, "取消", 0, 0, 86, self.actions, "cancel", key="\x1b")
        self.save_button = button(footer, "保存并查询", 0, 0, 112, self.actions, "save")
        feedback_width = width - 2 * T.PAGE_INSET
        self.claude_feedback_scroll = A.NSScrollView.alloc().initWithFrame_(
            rect(T.PAGE_INSET, 0, feedback_width, 0))
        self.claude_feedback_scroll.setDrawsBackground_(False)
        self.claude_feedback_scroll.setHasVerticalScroller_(True)
        self.claude_feedback_scroll.setAutohidesScrollers_(True)
        self.claude_feedback_scroll.setHidden_(True)
        footer.addSubview_(self.claude_feedback_scroll)
        feedback_body = FlippedView.alloc().initWithFrame_(rect(0, 0, feedback_width, 0))
        self.claude_feedback_scroll.setDocumentView_(feedback_body)
        self.claude_feedback = text_label(feedback_body, "", 0, 0, feedback_width, role="detail")
        self.claude_feedback.setSelectable_(True)
        self._build_account_page(current.provider, current)
        self._build_preferences_page(current)
        self._build_claude_page(current.provider, current)
        self.settings.setContentMinSize_(F.NSMakeSize(SETTINGS_WIDTH, SETTINGS_MIN_HEIGHT))
        self.show_settings_page(page)
        desired = self.settings_body.frame().size.height + self.settings_header_height + SETTINGS_FOOTER_HEIGHT
        self.settings.setContentSize_(F.NSMakeSize(
            width, min(SETTINGS_MAX_HEIGHT, max(SETTINGS_MIN_HEIGHT, desired))))
        self.layout_settings()

    def settings_document(self, page):
        width = self.settings_root.bounds().size.width
        body = FlippedView.alloc().initWithFrame_(rect(0, 0, width, 1))
        body.setAutoresizingMask_(A.NSViewWidthSizable)
        self.settings_pages[page] = body
        return body, width, width - 2 * T.PAGE_INSET

    def settings_provider_popup(self, body, width, provider, title, command, y):
        index = [spec.id for spec in PROVIDERS].index(provider)
        y, popup = popup_row(body, title, y, width, [spec.label for spec in PROVIDERS], index)
        popup.setTarget_(self.actions)
        popup.setAction_("menuAction:")
        popup.setIdentifier_(command)
        return y, popup

    def _build_account_page(self, provider, current):
        self.settings_provider = provider
        spec = get_provider(provider)
        try:
            self.existing = self.storage.load_credentials(provider)
        except QueryError as exc:
            self.existing = None
            self.settings_messages["account"] = (exc.message, "error")
        body, width, field_width = self.settings_document("account")
        card_start = group_title(body, "账号连接", T.GUTTER, field_width)
        y, self.provider_popup = self.settings_provider_popup(
            body, field_width, provider, "监控服务商", "provider", card_start + T.GUTTER)
        y += T.ROW_GAP
        ak = self.existing.access_key_id if self.existing else ""
        region = current.region if provider == current.provider else spec.default_region
        ak, secret, region = self.account_drafts.get(provider, (ak, "", region))
        sk_hint = "沿用原 AK 时可留空" if self.existing else "必填"
        for key, title, value, secure in (
            ("ak", spec.access_key_label, ak, False),
            ("sk", f"{spec.secret_key_label}（{sk_hint}）", secret, True),
            ("region", "地域（Region）", region, False),
        ):
            y, self.fields[key], self.field_wells[key] = form_row(body, title, value, secure, y, field_width)
            y += T.ROW_GAP
        y += stretch_label(body, spec.credential_note.format(store=self.storage.credential_store_name),
                           y, field_width, role="detail", color=SECONDARY)
        self.help_expanded = False
        self.help_button = button(body, "如何获取 AK/SK", T.PAGE_INSET, y, 144,
                                  self.actions, "credential-help", bezel="recessed")
        self.help_button.setImage_(disclosure_image(False))
        self.help_button.setImagePosition_(A.NSImageLeft)
        self.help_button.setButtonType_(A.NSButtonTypeOnOff)
        self.help_button.setAccessibilityLabel_("展开凭据说明")
        self.help_button.setAccessibilityExpanded_(False)
        y += T.BUTTON_HEIGHT
        self.help_text = _stretch(text_label(body, spec.help_text, T.PAGE_INSET, y + T.LABEL_GAP,
                                             field_width, role="detail", color=SECONDARY))
        self.help_text.setHidden_(True)
        self.credential_card = _stretch(card_surface(
            body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.GUTTER))
        body.setFrameSize_(F.NSMakeSize(width, y + T.GUTTER + T.GROUP_GAP))
        self.settings_key_order["account"] = [
            self.provider_popup, *(self.fields[key] for key in ("ak", "sk", "region")), self.help_button]

    def _build_preferences_page(self, current):
        body, width, field_width = self.settings_document("preferences")
        y = group_title(body, "外观", T.GUTTER, field_width)
        start = y
        y, self.quota_style_popup = popup_row(
            body, QUOTA_STYLE_LABEL, y + T.GUTTER, field_width, list(QUOTA_STYLE_LABELS.values()),
            QUOTA_STYLES.index(self.quota_style))
        y = end_group(body, start, y + T.ROW_GAP, width)
        y = group_title(body, "自动刷新", y, field_width)
        start = y
        y, self.fields["interval"], self.field_wells["interval"] = form_row(
            body, "刷新间隔（5–1440）", str(current.refresh_minutes),
            False, y + T.GUTTER, field_width, unit="分钟")
        y = end_group(body, start, y + T.ROW_GAP, width)
        alerts = current.alert
        y = self._build_alert_group(body, y, field_width, width,
                                    alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset)
        body.setFrameSize_(F.NSMakeSize(width, y))
        self.settings_key_order["preferences"] = [
            self.quota_style_popup, self.fields["interval"], self.alert_enabled_button,
            self.fields["alert_threshold"], self.alert_reset_button]

    def _build_claude_page(self, provider, current):
        self.claude_provider = provider
        spec = get_provider(provider)
        try:
            self.inference_key = self.storage.load_inference_key(provider)
        except QueryError as exc:
            self.inference_key = None
            self.settings_messages["claude"] = (exc.message, "error")
        body, width, field_width = self.settings_document("claude")
        region = self.claude_regions.get(provider, current.region if current.provider == provider else spec.default_region)
        seed = self.claude_seed(provider)
        self._claude_options = self._effective_claude_options(provider)
        y, connection_views = self._build_claude_connection(
            body, width, field_width, provider, spec, region, seed["claude_base_url"])
        y = self._build_main_model(body, y, width, field_width, provider, seed)
        self._build_claude_advanced(body, y, width, field_width, seed)
        self.settings_key_order["claude"] = [
            *connection_views, self.model_popup, self.fields["model"],
            self.model_refresh_button, self.claude_advanced_button]
        self.claude_feedback.setStringValue_("")
        self._layout_claude_advanced()

    def show_settings_page(self, page):
        self.settings.makeFirstResponder_(self.settings_tabs)
        self.settings_page = page
        self.settings_tabs.setSelectedSegment_(SETTINGS_PAGES.index(page))
        self.settings_body = self.settings_pages[page]
        self.settings_scroll.setDocumentView_(self.settings_body)
        self.cancel_button.setTitle_("关闭" if page == "claude" else "取消")
        self.update_settings_save_button()
        self.render_settings_message()
        self.update_settings_key_order()
        self.refresh_field_focus()
        if page == "claude":
            self._maybe_auto_fetch(self.claude_provider)

    def update_settings_key_order(self):
        order = [self.settings_tabs, *self.settings_key_order[self.settings_page]]
        if self.settings_page == "claude":
            if self.claude_advanced_expanded:
                order.extend((self.auto_popup, self.fields["auto_model"],
                              self.subagent_popup, self.fields["subagent_model"]))
            if self.claude_feedback.stringValue():
                order.append(self.claude_feedback)
        order.extend((self.cancel_button, self.save_button))
        for current, following in zip(order, order[1:] + order[:1]):
            current.setNextKeyView_(following)

    def update_settings_save_button(self):
        claude = self.settings_page == "claude"
        account = self.settings_page == "account"
        pending = account and self._account_query is not None
        if claude:
            title = "写入 Claude 配置"
        elif account:
            title = "正在查询…" if pending else "保存并查询"
        else:
            title = "保存偏好"
        self.save_button.setTitle_(title)
        self.save_button.setIdentifier_("apply-claude" if claude else "save")
        self.save_button.setAccessibilityLabel_("写入 Claude Code 配置" if claude else title)
        self.save_button.setKeyEquivalent_("" if claude else "\r")
        self.save_button.setBezelColor_(T.ACCENT if claude else None)
        self.save_button.setEnabled_(not pending)

    def reveal_setting(self, view):
        frame = view.convertRect_toView_(view.bounds(), self.settings_body)
        self.settings_body.scrollRectToVisible_(F.NSInsetRect(frame, 0, -T.ROW_GAP))

    def focus_settings_field(self, key):
        if (self.settings_page == "claude" and not self.claude_advanced_expanded
                and key in ("auto_model", "subagent_model")):
            self.claude_advanced_expanded = True
            self._layout_claude_advanced()
            self.update_settings_key_order()
        self.reveal_setting(self.field_wells[key])
        self.settings.makeFirstResponder_(self.fields[key])
        self.refresh_field_focus()

    def refresh_field_focus(self):
        """Light the ring on the row actually being edited, and only that one.

        Two conditions, matching how macOS draws focus: the field must own the
        shared field editor (``currentEditor`` is non-nil only then, so this is
        an identity test against the window's first responder rather than a guess
        about how focus moved), and the window must be key. Without the second,
        the ring stayed lit on a bright blue outline after the user clicked into
        another application, because AppKit keeps the first responder in place.
        """
        wells = getattr(self, "field_wells", None)
        if not wells or self.settings is None:
            return
        responder = self.settings.firstResponder() if self.settings.isKeyWindow() else None
        # The nil check matters: before the form has installed its field editor
        # (and while it is being torn down) firstResponder is nil, and every
        # field's currentEditor is nil too -- nil is nil, so all rows would light.
        lit = responder is not None
        for key, field in self.fields.items():
            wells[key].set_focused(lit and responder is field.currentEditor())

    def layout_settings(self):
        """Follow the window's size without rebuilding, which would lose input.

        Width is carried by autoresizing masks; this only resizes the scroll
        document and re-pins the footer. The window may grow wider but never
        narrower than SETTINGS_WIDTH: label heights were all measured at that
        width, so shrinking would clip wrapped text.
        """
        # The views are built early in build_settings but the two height fields
        # only near its end, so guard on all of them: a resize arriving before the
        # first build completes must be a no-op, not an AttributeError.
        if not all(hasattr(self, name) for name in (
                "settings_root", "settings_scroll", "settings_footer", "settings_body",
                "settings_header_height", "claude_feedback_scroll")):
            return
        size = self.settings_root.bounds().size
        feedback_height = self._layout_claude_feedback(size.width)
        footer_height = SETTINGS_FOOTER_HEIGHT + feedback_height
        footer_top = size.height - footer_height
        self.settings_header.setFrame_(rect(0, 0, size.width, self.settings_header_height))
        self.settings_footer.setFrame_(rect(0, footer_top, size.width, footer_height))
        action_width = 146 if self.settings_page == "claude" else 112
        action_x = size.width - T.PAGE_INSET - action_width
        button_y = feedback_height + 12
        self.save_button.setFrame_(rect(action_x, button_y, action_width, T.BUTTON_HEIGHT))
        self.cancel_button.setFrame_(rect(action_x - T.GUTTER - 86, button_y, 86, T.BUTTON_HEIGHT))
        self.settings_scroll.setFrame_(rect(
            0, self.settings_header_height, size.width,
            max(0, footer_top - self.settings_header_height)))
        clip_width = self.settings_scroll.contentView().bounds().size.width
        self.settings_body.setFrameSize_(F.NSMakeSize(
            max(1, clip_width), self.settings_body.frame().size.height))
        if self.settings_page == "account":
            self._layout_credential_help()

    def _layout_credential_help(self):
        bottom = F.NSMaxY(self.help_button.frame())
        if self.help_expanded:
            self.help_text.setFrameSize_(F.NSMakeSize(
                self.help_text.frame().size.width, self.settings_message_height(self.help_text)))
            bottom = F.NSMaxY(self.help_text.frame())
        bottom += T.GUTTER
        card = self.credential_card.frame()
        self.credential_card.setFrameSize_(F.NSMakeSize(card.size.width, bottom - card.origin.y))
        self.settings_body.setFrameSize_(F.NSMakeSize(self.settings_body.frame().size.width,
                                                     bottom + T.GROUP_GAP))

    def toggle_credential_help(self):
        self.help_expanded = not self.help_expanded
        self.help_text.setHidden_(not self.help_expanded)
        self.help_button.setState_(A.NSControlStateValueOn if self.help_expanded else A.NSControlStateValueOff)
        self.help_button.setImage_(disclosure_image(self.help_expanded))
        self.help_button.setAccessibilityLabel_("收起凭据说明" if self.help_expanded else "展开凭据说明")
        self.help_button.setAccessibilityExpanded_(self.help_expanded)
        self.layout_settings()
        if self.help_expanded:
            self.reveal_setting(self.help_text)

    def _layout_claude_advanced(self):
        expanded = self.claude_advanced_expanded
        button = self.claude_advanced_button
        advanced = self.claude_advanced_body
        button.setState_(A.NSControlStateValueOn if expanded else A.NSControlStateValueOff)
        button.setImage_(disclosure_image(expanded))
        button.setAccessibilityExpanded_(expanded)
        button.setAccessibilityLabel_("收起高级选项" if expanded else "展开高级选项")
        advanced.setHidden_(not expanded)
        body = advanced.superview()
        bottom = F.NSMaxY((advanced if expanded else button).frame())
        body.setFrameSize_(F.NSMakeSize(body.frame().size.width, bottom + T.GROUP_GAP))

    def toggle_claude_advanced(self):
        self.settings.makeFirstResponder_(self.claude_advanced_button)
        self.claude_advanced_expanded = not self.claude_advanced_expanded
        self._layout_claude_advanced()
        self.update_settings_key_order()
        if self.claude_advanced_expanded:
            self.reveal_setting(self.auto_popup)
        self.refresh_field_focus()

    def _layout_claude_feedback(self, width):
        scroll = self.claude_feedback_scroll
        view = self.claude_feedback
        show = self.settings_page == "claude" and bool(view.stringValue())
        scroll.setHidden_(not show)
        if not show:
            return 0
        scroll_width = width - 2 * T.PAGE_INSET
        scroll.setFrame_(rect(T.PAGE_INSET, T.ROW_GAP, scroll_width, SETTINGS_FEEDBACK_MAX_HEIGHT))
        clip_width = scroll.contentView().bounds().size.width
        view.setFrameSize_(F.NSMakeSize(clip_width, view.frame().size.height))
        height = self.settings_message_height(view)
        view.setFrameSize_(F.NSMakeSize(clip_width, height))
        scroll.documentView().setFrameSize_(F.NSMakeSize(clip_width, height))
        visible = min(height, SETTINGS_FEEDBACK_MAX_HEIGHT)
        scroll.setFrameSize_(F.NSMakeSize(scroll_width, visible))
        return visible + T.ROW_GAP

    def save_settings(self):
        if self.settings_page == "preferences":
            self.save_monitor_preferences()
            return
        if self.settings_page != "account" or self._account_query is not None:
            return
        current = self.storage.load_settings()
        alerts = current.alert
        try:
            settings, credentials = validate_configuration(
                self.settings_provider,
                *(str(self.fields[key].stringValue()) for key in ("ak", "sk", "region")),
                str(current.refresh_minutes), self.existing, alerts.enabled,
                str(alerts.threshold_percent), alerts.notify_on_reset)
            if credentials != self.existing:
                self.storage.save_credentials(credentials, settings.provider)
                self.existing = credentials
            if settings != current:
                self.storage.save_settings(settings)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self._account_query = self.monitor.update_configuration(settings, credentials, query=True)
        self.set_account_editable(False)
        self.show_form_message("已保存，正在查询套餐余量…", "neutral")

    def save_monitor_preferences(self):
        try:
            interval, alerts = validate_preferences(
                str(self.fields["interval"].stringValue()),
                self.alert_enabled_button.state() == A.NSControlStateValueOn,
                str(self.fields["alert_threshold"].stringValue()),
                self.alert_reset_button.state() == A.NSControlStateValueOn)
            current = self.storage.load_settings()
            settings = replace(current, refresh_minutes=interval, alert=alerts)
            if settings != current:
                self.storage.save_settings(settings)
                self.monitor.update_preferences(settings)
                if settings.alert.enabled:
                    self.notifier.request_authorization()
            idx = self.quota_style_popup.indexOfSelectedItem()
            quota_style = QUOTA_STYLES[idx] if 0 <= idx < len(QUOTA_STYLES) else self.quota_style
            if quota_style != self.quota_style:
                appearance = replace(self.storage.load_appearance(), quota_style=quota_style)
                self.storage.save_appearance(appearance)
                self._set_quota_style(quota_style)
        except FieldValidationError as exc:
            self.show_form_message(exc.message)
            self.focus_settings_field(exc.field)
            return
        except QueryError as exc:
            self.show_form_message(exc.message)
            return
        self.show_form_message("偏好已保存", "ok")

    def set_account_editable(self, editable):
        self.provider_popup.setEnabled_(editable)
        for key in ("ak", "sk", "region"):
            self.fields[key].setEnabled_(editable)
            self.settings.invalidateCursorRectsForView_(self.field_wells[key])
        self.update_settings_save_button()

    def update_account_query(self, state):
        if self._account_query is None:
            return
        result = account_query_result(state, self._account_query)
        if result is None:
            return
        self._account_query = None
        if not self.settings.isVisible():
            return
        self.set_account_editable(True)
        if result == "success":
            self.fields["sk"].setStringValue_("")
            self.settings_messages["account"] = ("连接成功", "ok")
            if self.storage.load_settings().alert.enabled:
                self.notifier.request_authorization()
            if self.settings_page == "account":
                self.close_settings()
                self.show_details()
            return
        message = "查询来源已切换，请再次查询。" if result == "superseded" else (
            f"已保存，查询失败。{state.error or '请稍后重试。'}")
        self.settings_messages["account"] = (message, "error")
        if self.settings_page == "account":
            self.render_settings_message()
            if state.error_category in ("authentication", "configuration"):
                self.focus_settings_field("ak")
            elif state.error_category == "no_active_plan":
                self.focus_settings_field("region")
            else:
                self.settings.makeFirstResponder_(self.save_button)

    def claude_form_values(self):
        """Snapshot the Claude section: (popup id, custom, base url, key, prefs).

        prefs deliberately exclude the inference key — that is vault-only.
        """
        known = [option.id for option in self._claude_options]
        # Placeholder and custom-marker selections read as ""; the custom text
        # field wins over the popup (see ClaudeProviderPrefs below).
        popup = self._model_popups["model"].value(known)
        custom = str(self.fields["model"].stringValue()).strip()
        auto_popup = self._model_popups["auto_model"].value(known)
        auto_custom = str(self.fields["auto_model"].stringValue()).strip()
        subagent_popup = self._model_popups["subagent_model"].value(known)
        subagent_custom = str(self.fields["subagent_model"].stringValue()).strip()
        base_url = str(self.fields["base_url"].stringValue()).strip()
        key = str(self.fields["api_key"].stringValue())
        prefs = ClaudeProviderPrefs(
            model="" if custom else popup, custom_model=custom, base_url=base_url,
            auto_mode_model="" if auto_custom else auto_popup,
            auto_mode_custom_model=auto_custom,
            subagent_model="" if subagent_custom else subagent_popup,
            subagent_custom_model=subagent_custom)
        return popup, custom, base_url, key, prefs

    # --- Live model catalogue -------------------------------------------------
    # Fetching runs on a daemon thread and only ever hands results back through
    # _catalog_events; every Cocoa mutation happens in drain_model_catalog on the
    # main tick. A failure keeps the static catalogue, so the dialog never blocks
    # on the network and never loses its model list.

    def _catalog_status_for(self, provider):
        if provider in self._catalog_status:
            return self._catalog_status[provider]
        try:
            fetched = self.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return (f"已缓存 {len(fetched)} 个在线模型", "neutral")
        return ("使用内置模型清单，可在线刷新", "neutral")

    def _set_catalog_status(self, provider, text, tone):
        self._catalog_status[provider] = (text, tone)
        if (self.settings is not None and self.settings.isVisible()
                and self.claude_provider == provider
                and self.model_status_label is not None):
            color = SECONDARY if tone == "neutral" else T.tone(tone)
            self.model_status_label.setTextColor_(color)
            self.model_status_label.setStringValue_(text)
            self.model_status_label.setToolTip_(text)

    def _catalog_fetch_target(self, provider):
        """Resolve (base_url, key) for a fetch from the live form, then defaults."""
        spec = get_provider(provider)
        base_url = key = ""
        on_this_provider = (self.settings is not None
                            and self.claude_provider == provider)
        if on_this_provider and "base_url" in self.fields:
            base_url = str(self.fields["base_url"].stringValue()).strip()
            key = str(self.fields["api_key"].stringValue()).strip()
        if not base_url:
            region = ""
            if on_this_provider and "claude_region" in self.fields:
                region = str(self.fields["claude_region"].stringValue()).strip()
            base_url = spec.default_claude_base_url(region or spec.default_region)
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def _maybe_auto_fetch(self, provider):
        """Auto-pull on open / provider switch, only when a key and URL exist."""
        if provider in self._catalog_inflight:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not key:
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError:
            return
        if official_catalog(provider, base_url, origin):
            self._start_model_fetch(provider, base_url, key)

    def refresh_models(self):
        """Manual refresh button: force a re-pull with the current form values."""
        provider = self.claude_provider
        if provider in self._catalog_inflight:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not key:
            self._set_catalog_status(provider, "请先填写推理 API Key", "warning")
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError as exc:
            self._set_catalog_status(provider, exc.message, "warning")
            return
        if not official_catalog(provider, base_url, origin):
            if not self.confirm_catalog_origin(provider, origin):
                self._set_catalog_status(provider, "已取消在线刷新", "neutral")
                return
        self._start_model_fetch(provider, base_url, key)

    def confirm_catalog_origin(self, provider, origin):
        box = A.NSAlert.alloc().init()
        box.setMessageText_("向自定义地址发送推理 Key？")
        box.setInformativeText_(f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。")
        box.addButtonWithTitle_("取消")
        box.addButtonWithTitle_("发送并刷新")
        return box.runModal() == A.NSAlertSecondButtonReturn

    def _start_model_fetch(self, provider, base_url, key):
        self._catalog_inflight.add(provider)
        self._set_catalog_status(provider, "正在在线获取模型列表…", "neutral")
        threading.Thread(
            target=self._fetch_models_worker,
            args=(provider, base_url, key),
            name=f"model-catalog-{provider}",
            daemon=True,
        ).start()

    def _fetch_models_worker(self, provider, base_url, key):
        try:
            ids = self._fetch_model_ids(base_url, key)
            self._catalog_events.put((provider, ids, None))
        except QueryError as exc:
            self._catalog_events.put((provider, None, exc.message))
        except Exception:
            logger.exception("Unexpected model catalogue fetch failure")
            self._catalog_events.put((provider, None, "模型列表获取失败"))

    def drain_model_catalog(self):
        while True:
            try:
                provider, ids, error = self._catalog_events.get_nowait()
            except queue.Empty:
                return
            self._catalog_inflight.discard(provider)
            if error is not None:
                self._set_catalog_status(
                    provider, f"在线获取失败：{error}，已用内置清单", "warning")
                continue
            try:
                self.storage.save_model_catalog(provider, ids)
            except QueryError:
                pass
            self._set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok")
            if (self.settings is not None and self.settings.isVisible()
                    and self.claude_provider == provider
                    and not self._applying_claude):
                options = merge_model_options(get_provider(provider).claude_models, ids)
                self._apply_catalog_options(options)

    def _apply_catalog_options(self, options):
        """Rebuild just the model popups in place, preserving the selection.

        A full form rebuild would discard typing in the credential fields and
        bounce focus, so only the popups are touched. A selected model the plan
        no longer offers is demoted to the custom field rather than lost.
        """
        if (self.model_popup is None or self.auto_popup is None
                or self.subagent_popup is None):
            return
        popup, custom, _base, _key, prefs = self.claude_form_values()
        known = [option.id for option in options]
        self._model_popups["model"].repopulate(options, known, popup, custom, self.fields)
        self._model_popups["auto_model"].repopulate(
            options, known,
            prefs.auto_mode_custom_model or prefs.auto_mode_model,
            prefs.auto_mode_custom_model, self.fields)
        self._model_popups["subagent_model"].repopulate(
            options, known,
            prefs.subagent_custom_model or prefs.subagent_model,
            prefs.subagent_custom_model, self.fields)
        self._claude_options = options

    def show_form_message(self, text, tone="error"):
        self.settings_messages[self.settings_page] = (text, tone)
        self.render_settings_message()

    def render_settings_message(self):
        text, tone = self.settings_messages.get(self.settings_page, ("", "neutral"))
        self.setting_error.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))
        self.setting_error.setStringValue_(text)
        self.setting_error.setHidden_(not text)
        height = self.settings_message_height(self.setting_error) if text else 0
        self.setting_error.setFrameSize_(
            F.NSMakeSize(self.setting_error.frame().size.width, height))
        self.settings_header_height = (
            self.setting_error.frame().origin.y + height + 6 if text else SETTINGS_HEADER_HEIGHT)
        self.layout_settings()

    @staticmethod
    def settings_message_height(view):
        bounds = view.attributedStringValue().boundingRectWithSize_options_(
            F.NSMakeSize(view.frame().size.width, 100000),
            A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading)
        return ceil(bounds.size.height) + 6

    def show_claude_message(self, text, tone="error"):
        view = self.claude_feedback
        view.setStringValue_(text)
        view.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))
        self.layout_settings()
        if text:
            scroll = self.claude_feedback_scroll
            scroll.contentView().scrollToPoint_(F.NSMakePoint(0, 0))
            scroll.reflectScrolledClipView_(scroll.contentView())
        self.update_settings_key_order()

    def confirm_claude_write(self, lines):
        if self._confirm_override is not None:
            return bool(self._confirm_override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_("写入 Claude Code 配置？")
        box.setInformativeText_("\n".join(lines))
        box.addButtonWithTitle_("确认写入")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def apply_claude_config(self):
        """Validate, confirm, then write the provider + model into Claude Code."""
        if self._applying_claude:
            return
        self._applying_claude = True
        try:
            self.show_form_message("", "neutral")
            self.show_claude_message("", "neutral")
            provider = self.claude_provider
            popup, custom, base_url, key_text, prefs = self.claude_form_values()
            region = str(self.fields["claude_region"].stringValue())
            existing_key = self.stored_inference_key(provider)
            settings_path, onboarding_path = self.resolve_claude_paths()
            try:
                request = validate_claude_configuration(
                    provider, region, popup, custom, base_url, key_text, existing_key,
                    prefs.auto_mode_model, prefs.auto_mode_custom_model,
                    prefs.subagent_model, prefs.subagent_custom_model)
            except FieldValidationError as exc:
                self.show_form_message(exc.message, "error")
                self.focus_settings_field("claude_region" if exc.field == "region" else exc.field)
                return
            except QueryError as exc:
                self.show_claude_message(exc.message)
                return
            try:
                document, had_comments, digest = claude_code.read_document_version(settings_path)
            except ClaudeConfigError as exc:
                self.show_claude_message(
                    f"{exc.message}；原始文件未被修改，请先修复后重试。", "error")
                return
            pending = self._pending_claude_writes.get(provider)
            if (pending and pending[0] == request and pending[1].settings_path == settings_path
                    and pending[1].written_digest == digest):
                result = pending[1]
            else:
                patch = claude_code.compute_env_patch(request, document)
                changes = claude_code.describe_changes(request, patch, document, settings_path, had_comments)
                if not self.confirm_claude_write(changes):
                    self.show_claude_message("已取消本次写入。", "neutral")
                    return
                try:
                    result = claude_code.apply_request(request, settings_path, expected_version=digest)
                except QueryError as exc:
                    self.show_claude_message(f"配置文件写入失败。{exc.message}")
                    return
                self._pending_claude_writes[provider] = (request, result)

            notes = [f"配置已就绪：{settings_path}"]
            if result.backup_path:
                notes.append(f"原文件备份：{result.backup_path}")
            failures = []
            try:
                if self.storage.load_inference_key(provider) != request.api_key:
                    self.storage.save_inference_key(request.api_key, provider)
                self.inference_key = request.api_key
                self._claude_key_drafts.pop(provider, None)
                self.fields["api_key"].setStringValue_("")
                notes.append("钥匙串已保存")
            except QueryError as exc:
                failures.append(f"钥匙串待保存：{exc.message}")
            try:
                applied = replace(prefs, base_url=request.base_url)
                if self.storage.load_claude_prefs(provider) != applied:
                    self.storage.save_claude_prefs(applied, provider)
                notes.append("本地偏好已保存")
            except QueryError as exc:
                failures.append(f"本地偏好待保存：{exc.message}")
            if claude_code.mark_onboarding_completed(onboarding_path):
                notes.append("引导标记已就绪")
            else:
                failures.append(f"引导标记待写入：{onboarding_path}")
            if failures:
                self.show_claude_message("\n".join(notes + failures + ["再次点击写入可重试未完成的步骤。"]), "warning")
            else:
                self._pending_claude_writes.pop(provider, None)
                self._claude_drafts.pop(provider, None)
                self.show_claude_message("\n".join(notes + ["请重开 Claude Code 会话以确认生效"]), "ok")
        finally:
            self._applying_claude = False

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        # Never leave a drafted inference key reachable past this process.
        self._claude_key_drafts.clear()
        self._claude_drafts.clear()
        self._pending_claude_writes.clear()
        if self.timer:
            self.timer.invalidate()
        self.monitor.on_state = None
        self.monitor.stop()
        F.NSNotificationCenter.defaultCenter().removeObserver_(self.actions)
        A.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(self.actions)
        A.NSDistributedNotificationCenter.defaultCenter().removeObserver_(self.actions)
        for window in (self.details, self.settings, self.card, self.history):
            if window:
                window.orderOut_(None)
        if self.status_item:
            A.NSStatusBar.systemStatusBar().removeStatusItem_(self.status_item)
            self.status_item = None
