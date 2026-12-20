"""Design tokens for the native shell: appearance-aware color, type ramp, metrics.

This is the only place the macOS windows take color, type and shape from, so the
whole look is retunable here. Three rules the rest of the module obeys:

1. Every color here is *dynamic*: ``colorWithName:dynamicProvider:`` for the
   pairs this file owns, and catalog colors inside those providers. AppKit calls
   the provider with the appearance being drawn into, so a view assigned once at
   build time still changes color the moment the user switches appearance --
   no re-render, and no call site has to know which appearance it was built in.
   (Verified against this PyObjC: the provider returns different RGB under Aqua
   and DarkAqua; ``NSColor.CGColor`` and text colors both follow.)
2. Layer fills still resolve inside ``updateLayer``, because ``CALayer`` stores a
   single resolved ``CGColor``; ``SurfaceView`` marks itself for display when its
   effective appearance changes.
3. Tone and quiet-text colors are hand-picked pairs, not catalog colors, because
   Apple's system tones cannot cover both appearances here. Measured against the
   card each one is actually written on: on the light card all four fail
   (systemGreen 2.22:1, systemOrange 2.31:1, systemBlue 3.52:1, systemRed
   3.57:1); on the dark card systemRed (2.74:1), systemBlue (2.91:1) and
   systemOrange (4.22:1) still fail, and only systemGreen clears at 4.66:1 -- so
   there is no single catalog tone set that works, and mixing one passing tone
   with three failing ones would make "healthy" the only readable state. The
   literals below clear 4.5:1 in every combination (thinnest margin: dark error
   at 4.77:1). ``secondaryLabelColor`` is 3.92:1 on the light card and 4.12:1 on
   the dark one, under the 4.5:1 this project already holds its Windows palette
   to, so the quiet gray is a pair too.

Nothing here draws: no ``drawRect_``, no ``NSBezierPath``. Shape is CALayer
geometry on plain views -- including ``CAShapeLayer`` paths built from
``CGPath`` for the history charts (macos/chart.py), which are declarative
layer geometry, not custom drawing. The no-``drawRect_``/no-``NSBezierPath``
rule still holds everywhere, keeping the shell's all-native-controls rule.
"""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import super

# --- Metrics -----------------------------------------------------------------
# Content sits PAGE_INSET from the window edge and GUTTER inside the card behind
# it, so a card's edge is always GUTTER away from its text. The card's own inset
# differs by window on purpose: the settings form's document spans the full
# window, so its cards use CARD_INSET (12); the details document reserves room for
# its scroller on the right, so its cards use PAGE_INSET (24) to stay centered in
# the viewport instead of hugging the left edge. Both are asserted: preview.py's
# assert_details_width pins the card/content width relationship exactly.
PAGE_INSET = 24
CARD_INSET = 12        # settings cards; details uses PAGE_INSET
GUTTER = 12
CARD_PAD = 14
BENTO_GAP = 10
GROUP_GAP = 16
ROW_GAP = 8
LABEL_GAP = 4

RADIUS_CARD = 12
RADIUS_HUD = 16
RADIUS_ISLAND = 16
RADIUS_BENTO = 12
RADIUS_FIELD = 7
# Apple's continuous corner (the "squircle"): the same radius reads visibly
# softer than a circular arc, and it is the shape every system panel uses.
CORNER_CURVE = Quartz.kCACornerCurveContinuous

FIELD_HEIGHT = 32
WELL_PAD_X = 9
NUMERIC_FIELD_WIDTH = 96
BUTTON_HEIGHT = 32
SEAM_HEIGHT = 1


def _gray(value, alpha=1.0):
    return A.NSColor.colorWithSRGBRed_green_blue_alpha_(value, value, value, alpha)


_NAMES = set()


def dynamic(name, light, dark):
    """A color that resolves per appearance at draw time.

    ``light``/``dark`` may themselves be catalog colors: the provider runs with
    the drawing appearance current, so catalog lookups inside resolve correctly.

    ``name`` must be unique per color. NSColor registers these by name and
    controls that store a color resolve it *by name*, so sharing one name made
    every tone the same color: a label recolored from ok to warning kept
    reading green because both were registered as "TokenPlanMonitor".
    """
    if name in _NAMES:
        raise ValueError(f"duplicate dynamic color name {name!r}: AppKit stores these "
                         "by name, so the second registration would silently make "
                         "controls resolve to whichever color was assigned first")
    _NAMES.add(name)

    def provide(trait):
        return dark if is_dark(trait) else light
    return A.NSColor.colorWithName_dynamicProvider_("TokenPlanMonitor." + name, provide)


# Tone pairs. The light values are v0.1.0's numbers, but restated from
# colorWithCalibratedRGB as sRGB -- the same triple is a slightly different,
# slightly darker color, which raises these ratios from v0.1.0's measured
# 5.7-6.2:1 to 7.3-8.2:1, so this is a change of color space as well as a
# restatement. Dark values are new, sized to clear 4.5:1 on the dark card.
# Kept as plain triples so tests/test_macos_theme.py can verify contrast without
# a display or a running app -- the colors below are built straight from them.
TONE_VALUES = {
    "ok": ((0.08, 0.37, 0.18), (0.41, 0.83, 0.57)),
    "warning": ((0.48, 0.29, 0.02), (1.0, 0.72, 0.37)),
    "error": ((0.66, 0.12, 0.09), (1.0, 0.62, 0.62)),
    "info": ((0.0, 0.30, 0.63), (0.52, 0.76, 1.0)),
    "subagent": ((0.38, 0.16, 0.66), (0.81, 0.70, 1.00)),
}

# Pay-as-you-go semantic palette (every pair clears WCAG >= 4.5:1 on both cards/pages).
METERED_TONE_VALUES = {
    "cost_official": ((0.00, 0.30, 0.63), (0.52, 0.76, 1.00)),
    "cost_estimate": ((0.52, 0.27, 0.00), (1.00, 0.74, 0.32)),
    "token_cache": ((0.05, 0.38, 0.20), (0.38, 0.85, 0.56)),
    "token_reasoning": ((0.38, 0.16, 0.66), (0.81, 0.70, 1.00)),
    "points": ((0.00, 0.37, 0.42), (0.38, 0.84, 0.90)),
}

# The surfaces each tone is written on, as measured from rasterized captures:
# light text sits on a 1.000 card or the 0.925 page, dark on 0.274 / 0.198.
SURFACE_VALUES = {
    "light": {"card": (1.0, 1.0, 1.0), "page": (0.925, 0.925, 0.925)},
    "dark": {"card": (0.274, 0.274, 0.274), "page": (0.198, 0.198, 0.198)},
}

SECONDARY_VALUES = ((0.0, 0.0, 0.0, 0.62), (1.0, 1.0, 1.0, 0.72))

# --- Text colors -------------------------------------------------------------
# labelColor is Apple's own and clears 14.9:1 / 7.4:1 on this app's surfaces, so
# it stays catalog. The quiet gray is not: secondaryLabelColor measures 3.95:1
# on a light card and 4.14:1 on a dark one, and it carries every 11-12pt detail
# line here, so it is replaced with a pair that clears 4.5:1 while staying the
# same neutral hue. There is deliberately no third, fainter gray: timestamps
# are information, not decoration.
TEXT = A.NSColor.labelColor()
SECONDARY = dynamic(
    "secondary",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(*SECONDARY_VALUES[0]),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(*SECONDARY_VALUES[1]))
ACCENT = A.NSColor.controlAccentColor()
SEPARATOR = A.NSColor.separatorColor()

# --- Surfaces ----------------------------------------------------------------
# The card must read *raised* against the page in both appearances, and no
# single catalog color does that: controlBackgroundColor is pure white in light
# but 0.090 in dark (below the 0.198 page), while
# unemphasizedSelectedContentBackgroundColor is the inverse. Rasterized check:
# light card 1.000 on page 0.925, dark card 0.274 on page 0.198.
CARD = dynamic("card", A.NSColor.controlBackgroundColor(),
               A.NSColor.unemphasizedSelectedContentBackgroundColor())
# Input wells recess instead: they sit inside a card, and textBackgroundColor is
# the dark recess (0.119 under a 0.274 card) but pure white in light, which is
# exactly the card color -- an invisible field. Light uses a flat near-white.
FIELD = dynamic("field", _gray(0.976), A.NSColor.textBackgroundColor())
FIELD_OUTLINE = dynamic("field-outline", _gray(0.55), _gray(0.48))
PAGE = A.NSColor.windowBackgroundColor()

_TONES = {
    role: dynamic("tone-" + role,
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 1),
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 1))
    for role, (light, dark) in TONE_VALUES.items()
}
_METERED_TONES = {
    role: dynamic("metered." + role,
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 1),
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 1))
    for role, (light, dark) in METERED_TONE_VALUES.items()
}
_METERED_TINTS = {
    role: dynamic("metered.tint." + role,
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 0.11),
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 0.18))
    for role, (light, dark) in METERED_TONE_VALUES.items()
}

# Soft tinted fills for status pills, alert banners, and highlighted Bento slots.
TONE_TINT_VALUES = {
    "ok": ((0.08, 0.54, 0.24, 0.11), (0.20, 0.83, 0.45, 0.18)),
    "warning": ((0.72, 0.40, 0.02, 0.11), (0.98, 0.72, 0.24, 0.18)),
    "error": ((0.76, 0.16, 0.12, 0.11), (0.98, 0.45, 0.45, 0.18)),
    "info": ((0.0, 0.48, 1.0, 0.10), (0.38, 0.68, 1.0, 0.18)),
    "subagent": ((0.44, 0.22, 0.76, 0.10), (0.72, 0.56, 1.00, 0.18)),
    "neutral": ((0.0, 0.48, 1.0, 0.10), (0.38, 0.68, 1.0, 0.16)),
}
TONE_DOT_VALUES = {
    "ok": ((0.14, 0.54, 0.24), (0.20, 0.83, 0.60)),
    "warning": ((0.85, 0.47, 0.02), (0.98, 0.75, 0.14)),
    "error": ((0.86, 0.15, 0.15), (0.97, 0.44, 0.44)),
    "info": ((0.0, 0.48, 1.0), (0.25, 0.61, 1.0)),
    "subagent": ((0.48, 0.24, 0.80), (0.78, 0.64, 1.00)),
    "neutral": ((0.0, 0.48, 1.0), (0.25, 0.61, 1.0)),
    "muted": ((0.45, 0.47, 0.50), (0.62, 0.64, 0.68)),
}
SUBAGENT_RAIL = dynamic(
    "subagent-rail",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.42, 0.22, 0.72, 0.36),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.78, 0.66, 1.00, 0.42),
)
_TONE_TINTS = {
    role: dynamic("tone-tint-" + role,
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light),
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark))
    for role, (light, dark) in TONE_TINT_VALUES.items()
}
_TONE_DOTS = {
    role: dynamic("tone-dot-" + role,
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 1),
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 1))
    for role, (light, dark) in TONE_DOT_VALUES.items()
}
_TONE_SUBDUED = {
    role: dynamic("tone-subdued-" + role,
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 0.75),
                  A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 0.75))
    for role, (light, dark) in TONE_VALUES.items()
}
HEADROOM_START_VALUES = {
    "abundant": ((0.09, 0.64, 0.29), (0.13, 0.77, 0.37)),
    "steady": ((0.00, 0.40, 0.90), (0.15, 0.52, 0.96)),
    "tight": ((0.85, 0.47, 0.02), (0.96, 0.62, 0.04)),
    "critical": ((0.86, 0.15, 0.15), (0.94, 0.27, 0.27)),
}
HEADROOM_END_VALUES = {
    "abundant": ((0.20, 0.78, 0.35), (0.29, 0.87, 0.50)),
    "steady": ((0.23, 0.61, 1.00), (0.41, 0.71, 1.00)),
    "tight": ((0.96, 0.62, 0.04), (0.99, 0.83, 0.30)),
    "critical": ((0.98, 0.45, 0.09), (0.98, 0.57, 0.24)),
}
_HEADROOM_START = {
    level: dynamic("headroom-start-" + level,
                   A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 1),
                   A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 1))
    for level, (light, dark) in HEADROOM_START_VALUES.items()
}
_HEADROOM_END = {
    level: dynamic("headroom-end-" + level,
                   A.NSColor.colorWithSRGBRed_green_blue_alpha_(*light, 1),
                   A.NSColor.colorWithSRGBRed_green_blue_alpha_(*dark, 1))
    for level, (light, dark) in HEADROOM_END_VALUES.items()
}
HEADROOM_TICK = dynamic(
    "headroom-tick",
    _gray(0.0, 0.16),
    _gray(1.0, 0.18),
)
HEADROOM_THRESHOLD = dynamic(
    "headroom-threshold",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.76, 0.38, 0.04, 0.68),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.00, 0.72, 0.37, 0.74),
)
HEADROOM_THRESHOLD_ACTIVE = dynamic(
    "headroom-threshold-active",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.78, 0.15, 0.12, 0.78),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.00, 0.52, 0.52, 0.82),
)
HEADROOM_TIP = dynamic(
    "headroom-tip",
    _gray(1.0, 0.80),
    _gray(1.0, 0.84),
)
RING_TRACK = dynamic(
    "ring-track",
    _gray(0.0, 0.09),
    _gray(1.0, 0.13),
)
DEPLETED_TRACK = dynamic(
    "depleted-track",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.76, 0.16, 0.12, 0.12),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.98, 0.45, 0.45, 0.19),
)
DEPLETED_TRACK_BORDER = dynamic(
    "depleted-track-border",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.76, 0.16, 0.12, 0.36),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.98, 0.45, 0.45, 0.48),
)
CARD_BORDER = dynamic(
    "card-border",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.08),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.11),
)
HUD_BORDER = dynamic(
    "hud-border",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.10),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.15),
)
HUD_SLOT = dynamic(
    "hud-slot",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.52),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.065),
)
HUD_SLOT_ACTIVE = dynamic(
    "hud-slot-active",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.84),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.12),
)
# Opaque-card nested tiles (Details / Overview bento rings sit on solid white
# CARD in Light mode, where white-alpha HUD_SLOT is invisible).
CARD_SLOT = dynamic(
    "card-slot",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.032),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.065),
)
CARD_SLOT_ACTIVE = dynamic(
    "card-slot-active",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.42, 0.88, 0.075),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.12),
)
HOVER_PILL = dynamic(
    "hover-pill",
    _gray(0.0, 0.07),
    _gray(1.0, 0.12),
)
WELL_INSET = dynamic(
    "well-inset",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.038),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.24),
)
PRIMARY_BTN = dynamic(
    "primary-btn",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.42, 0.88, 1.0),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.03, 0.44, 0.88, 1.0),
)
PRIMARY_BTN_HOVER = dynamic(
    "primary-btn-hover",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.37, 0.78, 1.0),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.03, 0.39, 0.78, 1.0),
)
PRIMARY_BTN_DISABLED = dynamic(
    "primary-btn-disabled",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.42, 0.88, 0.42),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.03, 0.44, 0.88, 0.42),
)
ISLAND_SURFACE = dynamic(
    "island-surface",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.98, 0.98, 0.99, 0.92),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.14, 0.14, 0.16, 0.92),
)
ISLAND_BORDER = dynamic(
    "island-border",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.12),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.16),
)
CLEAR = A.NSColor.clearColor()

# --- History chart tokens ------------------------------------------------------
# The series stroke reuses tone("info") -- no new registration: that pair
# already clears 4.5:1 as text on both cards, which implies the >=3:1 a 2px
# non-text mark needs. The area is the same hue as a 10% wash (never a
# saturated block); the grid is deliberately recessive (~1.3:1 against the
# card -- decorative chrome, exempt from the 3:1 mark rule). Plain triples
# stay here so tests/test_macos_theme.py can verify them offline.
CHART_AREA_ALPHA = 0.10
CHART_GRID_VALUES = ((0.0, 0.0, 0.0, 0.10), (1.0, 1.0, 1.0, 0.14))
CHART_AREA = dynamic(
    "chart-area",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(*TONE_VALUES["info"][0], CHART_AREA_ALPHA),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(*TONE_VALUES["info"][1], CHART_AREA_ALPHA))
CHART_GRID = dynamic(
    "chart-grid",
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(*CHART_GRID_VALUES[0]),
    A.NSColor.colorWithSRGBRed_green_blue_alpha_(*CHART_GRID_VALUES[1]))

_WEIGHTS = {
    "regular": A.NSFontWeightRegular,
    "medium": A.NSFontWeightMedium,
    "semibold": A.NSFontWeightSemibold,
    "bold": A.NSFontWeightBold,
}

# Corner radius per surface role. Page and seam fill a whole window band, so
# rounding them would clip the window's own edges.
_RADII = {
    "card": RADIUS_CARD,
    "field": RADIUS_FIELD,
    "slot": RADIUS_BENTO,
    "slot-active": RADIUS_BENTO,
    "well-inset": RADIUS_FIELD + 2,
    "island": RADIUS_ISLAND,
    "page": 0,
    "seam": 0,
}


def is_dark(appearance):
    """True when ``appearance`` resolves to dark aqua."""
    return appearance.bestMatchFromAppearancesWithNames_(
        [A.NSAppearanceNameAqua, A.NSAppearanceNameDarkAqua]
    ) == A.NSAppearanceNameDarkAqua


def tone(role):
    """Status tone as a dynamic color: assign it once, it follows the system."""
    return _TONES[role]


def metered_tone(role):
    """Dynamic color for pay-as-you-go cost, token, and points semantics."""
    return _METERED_TONES[role]


def metered_tint(role):
    """Soft dynamic tint matching a metered semantic tone."""
    return _METERED_TINTS[role]


def tone_tint(role):
    """Soft tinted fill matching a semantic tone."""
    return _TONE_TINTS.get(role, _TONE_TINTS["neutral"])


def tone_dot(role):
    """Vibrant dot / ring-accent color matching a semantic tone."""
    return _TONE_DOTS.get(role, _TONE_DOTS["neutral"])


def tone_subdued(role):
    """75%-alpha dynamic color matching a semantic tone."""
    return _TONE_SUBDUED.get(role, SECONDARY)


def headroom_colors(level):
    """Gradient ``(start, end)`` dynamic colors for a visual headroom level."""
    key = level if level in _HEADROOM_START else "steady"
    return _HEADROOM_START[key], _HEADROOM_END[key]


# --- Type ramp ---------------------------------------------------------------
# Apple's own UI is semibold/medium at these sizes, never true bold: the all
# bold weight was most of what made the old windows feel heavy. ``detail``/
# ``caption`` stay legal-pinned rather than dynamic because label heights are
# measured from the point size (``text_label`` -> ``max(size + 6, ...)``), which
# the y-cursor layout depends on.
ROLES = {
    # window/page title
    "title": (20, "semibold"),
    # grouped section header (was a 22pt bold shout)
    "group": (15, "semibold"),
    # plan name
    "plan": (15, "semibold"),
    # quota window name ("5 小时") and other in-card headers
    "kind": (13, "semibold"),
    # status line, primary button labels
    "status": (13, "semibold"),
    # body copy and control values: the system default size
    "body": (A.NSFont.systemFontSize(), "regular"),
    # secondary explanations
    "detail": (12, "regular"),
    # timestamps and hints
    "caption": (A.NSFont.smallSystemFontSize(), "regular"),
    # remaining-percentage figures in the details window
    "metric": (20, "semibold"),
    # remaining-percentage figures on the desktop card
    "metric_large": (22, "semibold"),
    # KPI hero numbers in Token Stats and summary cards
    "kpi_hero": (20, "semibold"),
    # monospace roles for keys, URLs, prefixes, and env identifiers
    "mono": (12, "regular"),
    "mono_caption": (11, "regular"),
}


def font(role="body"):
    size, weight = ROLES[role]
    return A.NSFont.systemFontOfSize_weight_(size, _WEIGHTS[weight])


def label_font(size=None, role=None, bold=False, numeric=False):
    """The font a label gets, resolved once so weight is never dropped.

    A role carries both a size *and* a weight. ``text_label`` used to take only
    the size and derive weight from the ``bold`` flag alone, so every role that
    asks for semibold (the 15pt group headers) silently rendered Regular and the
    intended hierarchy collapsed to 2pt of size. ``bold`` still overrides,
    because several call sites emphasize a role that is already semibold.
    """
    if role is not None:
        role_size, weight = ROLES[role]
        size = role_size if size is None else size
        if bold:
            weight = "semibold"
    else:
        size = size if size is not None else ROLES["body"][0]
        weight = "semibold" if bold else "regular"
    return (metric_sized(size, weight) if numeric else sized_font(size, weight))


def sized_font(size, weight="regular"):
    """Ramp entry for a call site that lays out by explicit point size.

    ``text_label`` measures its own height from the size it was handed, so
    labels keep taking a number even though the ramp is role-based.
    """
    return A.NSFont.systemFontOfSize_weight_(size, _WEIGHTS[weight])


# SF Rounded is the softer numeral face the redesign wanted. The obvious API
# for it is a PyObjC trap -- ``systemFontOfSize:weight:design:`` exists in the
# metadata but silently returns Helvetica for every design value -- while the
# descriptor route below measurably works and, applied to the tabular-digit
# face, keeps digits fixed width ("111111.1%" and "888888.8%" render at the
# identical 113.965pt). Turn this off if a future OS breaks the descriptor path.
ROUNDED_NUMERALS = True


def _rounded(face, size):
    if not ROUNDED_NUMERALS:
        return face
    descriptor = face.fontDescriptor().fontDescriptorWithDesign_(
        A.NSFontDescriptorSystemDesignRounded)
    return A.NSFont.fontWithDescriptor_size_(descriptor, size) if descriptor else face


def metric_sized(size, weight="semibold"):
    """Tabular figures at an explicit size (see ``sized_font`` for why)."""
    return _rounded(
        A.NSFont.monospacedDigitSystemFontOfSize_weight_(size, _WEIGHTS[weight]), size)


def mono_font(size=12.0, bold=False):
    """Monospace system face (SF Mono) for URLs, keys, model IDs, and prefixes."""
    weight = _WEIGHTS["semibold" if bold else "regular"]
    if hasattr(A.NSFont, "monospacedSystemFontOfSize_weight_"):
        return A.NSFont.monospacedSystemFontOfSize_weight_(float(size), weight)
    return A.NSFont.userFixedPitchFontOfSize_(float(size))


def backing_scale(view) -> float:
    """Resolve backing scale factor for a view (2.0 default for Retina when detached)."""
    if view is not None:
        win = view.window() if hasattr(view, "window") else None
        if win is not None and hasattr(win, "backingScaleFactor"):
            try:
                scale = float(win.backingScaleFactor())
                if scale > 0:
                    return max(1.0, scale)
            except Exception:
                pass
    screen = A.NSScreen.mainScreen() if hasattr(A, "NSScreen") and hasattr(A.NSScreen, "mainScreen") else None
    if screen is not None and hasattr(screen, "backingScaleFactor"):
        try:
            scale = float(screen.backingScaleFactor())
            if scale > 0:
                return max(1.0, scale)
        except Exception:
            pass
    return 2.0


def apply_layer_scale(layer, scale: float) -> None:
    """Recursively apply ``contentsScale`` to a CALayer tree and its masks."""
    if layer is None:
        return
    resolved = max(1.0, float(scale))
    stack = [layer]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current is None:
            continue
        ident = id(current)
        if ident in seen:
            continue
        seen.add(ident)
        if hasattr(current, "setContentsScale_"):
            current.setContentsScale_(resolved)
        if hasattr(current, "mask"):
            mask = current.mask()
            if mask is not None:
                stack.append(mask)
        if hasattr(current, "sublayers"):
            subs = current.sublayers() or ()
            for sub in subs:
                stack.append(sub)


def role_size(role):
    return ROLES[role][0]


def _surface_fill_color(role):
    if role == "seam":
        return SEPARATOR
    if role == "field":
        return FIELD
    if role == "page":
        return PAGE
    if role == "slot":
        return HUD_SLOT
    if role == "slot-active":
        return HUD_SLOT_ACTIVE
    if role == "card-slot":
        return CARD_SLOT
    if role == "card-slot-active":
        return CARD_SLOT_ACTIVE
    if role == "card-hover":
        return HOVER_PILL
    if role == "well-inset":
        return WELL_INSET
    if role == "island":
        return ISLAND_SURFACE
    if role == "clear":
        return CLEAR
    if role and role.startswith("metered-"):
        sub = role[len("metered-"):]
        if sub.endswith("-tint"):
            return metered_tint(sub[:-5])
        if sub in _METERED_TONES:
            return metered_tone(sub)
    if role and role.endswith("-tint"):
        return tone_tint(role[:-5])
    if role and role.endswith("-dot"):
        return tone_dot(role[:-4])
    return CARD


def _surface_border_color(role):
    if role == "hairline":
        return CARD_BORDER
    if role == "hud":
        return HUD_BORDER
    if role == "island":
        return ISLAND_BORDER
    if role == "accent":
        return ACCENT
    if role == "seam":
        return SEPARATOR
    if role in _TONES or role == "neutral":
        return tone_dot(role)
    return None


class SurfaceView(A.NSView):
    """A rounded panel: the inset-grouped / Bento card the shell draws with."""

    fill = "card"
    corner = None
    border_role = None
    border_width = 1.0

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        # Opt in explicitly rather than relying on AppKit inferring it from the
        # presence of updateLayer: without this, setNeedsDisplay_ routes to
        # drawRect_ (which this class has none of) and a state change like a
        # focus ring never reaches the layer.
        return True

    def updateLayer(self):
        # Every fill is a dynamic color, and updateLayer runs with this view's
        # appearance current, so CGColor() resolves to the right half of each
        # pair. viewDidChangeEffectiveAppearance below re-runs this on a switch.
        layer = self.layer()
        color = _surface_fill_color(self.fill)
        layer.setBackgroundColor_(color.CGColor())
        if self.corner == "pill":
            radius = self.bounds().size.height / 2.0
        elif self.corner is not None:
            radius = self.corner
        else:
            radius = _RADII.get(self.fill, RADIUS_CARD)
        layer.setCornerRadius_(radius)
        layer.setCornerCurve_(CORNER_CURVE)
        border_color = _surface_border_color(self.border_role)
        if border_color is not None and self.border_width > 0:
            layer.setBorderWidth_(self.border_width)
            layer.setBorderColor_(border_color.CGColor())
        else:
            layer.setBorderWidth_(0.0)

    def viewDidChangeEffectiveAppearance(self):
        # Re-resolve the stored CGColor for the new appearance. AppKit runs
        # updateLayer again once the view is marked for display.
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()


def surface(parent, x, y, width, height, fill="card", corner=None, behind=True,
            cls=None, border=None, border_width=1.0):
    """Add a surface panel at ``x, y``.

    ``behind=True`` (the default) pushes the panel under every sibling, which is
    how the details window already places card backgrounds after laying their
    text. Input wells pass ``behind=False`` instead: they are added just before
    the field that sits on top of them, so normal sibling order is enough and
    they stay above the group card behind them.
    """
    view = (cls or SurfaceView).alloc().initWithFrame_(F.NSMakeRect(x, y, width, height))
    view.setWantsLayer_(True)
    view.fill = fill
    view.corner = corner
    view.border_role = border
    view.border_width = border_width
    if behind:
        parent.addSubview_positioned_relativeTo_(view, A.NSWindowBelow, None)
    else:
        parent.addSubview_(view)
    return view
