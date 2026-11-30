"""Shared AppKit widgets, window subclasses, and layout helpers for macOS."""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz  # registers CGColor / CALayer bridge metadata
from objc import python_method, super

from ..presentation import quota_display
from . import theme as T
from .layout import (
    CUSTOM_MODEL_MARKER,
    model_popup_restore,
    model_popup_value,
    resize_card_frame,
)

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
