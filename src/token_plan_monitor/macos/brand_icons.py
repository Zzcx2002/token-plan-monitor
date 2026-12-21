"""AppKit brand icon image loading, appearance-aware NSImageView, and layout helpers."""
from __future__ import annotations

from functools import lru_cache

import AppKit as A
import Foundation as F
from objc import python_method, super

from ..core.brand_icons import (
    ADAPTIVE_BRAND_ICONS,
    DARK_BACKED_BRAND_ICONS,
    agent_brand_icon,
    load_brand_icon_png_bytes,
    model_brand_icon,
    token_source_brand_icon,
)
from . import theme as T


def is_appearance_dark(target=None) -> bool:
    """Return True when ``target`` (view or appearance) resolves to DarkAqua."""
    appearance = None
    if target is not None and hasattr(target, "effectiveAppearance"):
        cur = target
        for _ in range(16):
            if cur is None:
                break
            if hasattr(cur, "window") and cur.window() is not None:
                appearance = cur.effectiveAppearance()
                break
            parent = cur.superview() if hasattr(cur, "superview") else None
            if parent is None:
                appearance = cur.effectiveAppearance() if hasattr(cur, "effectiveAppearance") else None
                break
            cur = parent
        if appearance is None:
            appearance = target.effectiveAppearance()
    elif target is not None and hasattr(target, "bestMatchFromAppearancesWithNames_"):
        appearance = target
    if appearance is None and hasattr(A.NSAppearance, "currentAppearance"):
        appearance = A.NSAppearance.currentAppearance()
    if appearance is not None and hasattr(appearance, "bestMatchFromAppearancesWithNames_"):
        try:
            return bool(T.is_dark(appearance))
        except Exception:
            # Fallback to light appearance when NSAppearance probe is unavailable.
            return False
    return False


@lru_cache(maxsize=128)
def ns_brand_image(icon_id: str | None, size: float, *, dark: bool = False):
    """Load and cache an ``NSImage`` from bundled 64x64 brand PNG bytes."""
    if not icon_id:
        return None
    raw = load_brand_icon_png_bytes(icon_id, dark=bool(dark))
    if not raw:
        return None
    data = F.NSData.dataWithBytes_length_(raw, len(raw))
    if data is None:
        return None
    image = A.NSImage.alloc().initWithData_(data)
    if image is None:
        return None
    sz = max(8.0, float(size))
    if hasattr(image, "setSize_"):
        image.setSize_(F.NSMakeSize(sz, sz))
    return image


@lru_cache(maxsize=128)
def ns_adaptive_brand_image(icon_id: str | None, size: float = 14.0, *, dark: bool = False):
    """Load an appearance-adaptive ``NSImage`` for menus, popups, and segments."""
    if not icon_id:
        return None
    sz = max(8.0, float(size))
    if (icon_id not in ADAPTIVE_BRAND_ICONS and icon_id not in DARK_BACKED_BRAND_ICONS) or not hasattr(
        A.NSImage, "imageWithSize_flipped_drawingHandler_"
    ):
        return ns_brand_image(icon_id, sz, dark=dark)
    light_img = ns_brand_image(icon_id, sz, dark=False)
    dark_img = ns_brand_image(icon_id, sz, dark=True)
    if light_img is None and dark_img is None:
        return None

    def _draw(dst_rect):
        app = (
            A.NSAppearance.currentDrawingAppearance()
            if hasattr(A.NSAppearance, "currentDrawingAppearance")
            else None
        )
        use_dark = bool(T.is_dark(app)) if app is not None else bool(dark)
        img = (dark_img or light_img) if use_dark else (light_img or dark_img)
        if img is None:
            return False
        img.drawInRect_fromRect_operation_fraction_(
            dst_rect,
            F.NSZeroRect,
            A.NSCompositingOperationSourceOver,
            1.0,
        )
        return True

    return A.NSImage.imageWithSize_flipped_drawingHandler_(
        F.NSMakeSize(sz, sz), False, _draw
    )


class BrandIconView(A.NSImageView):
    """Appearance-reactive ``NSImageView`` for bundled brand PNGs with SF Symbol fallback."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._icon_id: str | None = None
        bounds = self.bounds() if hasattr(self, "bounds") else frame
        sz = bounds.size if hasattr(bounds, "size") else None
        min_dim = min(sz.width, sz.height) if sz is not None else min(frame[1][0], frame[1][1])
        self._icon_size: float = float(min_dim or 16.0)
        self._force_dark: bool | None = None
        self._fallback_symbol: str | None = None
        self._fallback_tint = None
        if hasattr(self, "setImageScaling_"):
            self.setImageScaling_(A.NSImageScaleProportionallyDown)
        if hasattr(self, "setAccessibilityElement_"):
            self.setAccessibilityElement_(False)
        return self

    def isFlipped(self):
        return True

    def viewDidChangeEffectiveAppearance(self):
        super().viewDidChangeEffectiveAppearance()
        self._refresh_image()

    @python_method
    def _refresh_image(self) -> bool:
        dark = bool(self._force_dark) if self._force_dark is not None else is_appearance_dark(self)
        img = ns_brand_image(self._icon_id, self._icon_size, dark=dark) if self._icon_id else None
        if img is not None:
            self.setImage_(img)
            if hasattr(self, "setContentTintColor_"):
                self.setContentTintColor_(None)
            self.setHidden_(False)
            return True
        if self._fallback_symbol:
            sym = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(self._fallback_symbol, None)
            if sym is not None:
                if hasattr(A, "NSImageSymbolConfiguration") and hasattr(sym, "imageWithSymbolConfiguration_"):
                    cfg = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
                        max(10.0, self._icon_size * 0.82), A.NSFontWeightMedium
                    )
                    configured = sym.imageWithSymbolConfiguration_(cfg)
                    if configured is not None:
                        sym = configured
                self.setImage_(sym)
                if hasattr(self, "setContentTintColor_"):
                    self.setContentTintColor_(self._fallback_tint)
                self.setHidden_(False)
                return True
        self.setImage_(None)
        self.setHidden_(True)
        return False

    @python_method
    def set_brand(
        self,
        icon_id: str | None,
        *,
        size: float | None = None,
        force_dark: bool | None = None,
        fallback_symbol: str | None = None,
        fallback_tint=None,
    ) -> bool:
        if size is not None:
            self._icon_size = float(size)
        self._icon_id = icon_id
        self._force_dark = force_dark
        self._fallback_symbol = fallback_symbol
        self._fallback_tint = fallback_tint
        return self._refresh_image()


def add_brand_icon(
    parent,
    icon_id: str | None,
    x: float,
    y: float,
    size: float,
    *,
    force_dark: bool | None = None,
    fallback_symbol: str | None = None,
    fallback_tint=None,
) -> BrandIconView | None:
    """Create, configure, and attach a ``BrandIconView`` if an icon or fallback resolves."""
    if not icon_id and not fallback_symbol:
        return None
    view = BrandIconView.alloc().initWithFrame_(F.NSMakeRect(x, y, size, size))
    if hasattr(view, "setAccessibilityElement_"):
        view.setAccessibilityElement_(False)
    parent.addSubview_(view)
    if not view.set_brand(
        icon_id,
        size=size,
        force_dark=force_dark,
        fallback_symbol=fallback_symbol,
        fallback_tint=fallback_tint,
    ):
        if hasattr(view, "removeFromSuperview"):
            view.removeFromSuperview()
        return None
    return view


def set_segment_brand_icon(
    segments,
    index: int,
    icon_id: str | None,
    size: float = 13.0,
    *,
    dark: bool = False,
) -> None:
    """Assign a brand icon image to a segment on ``NSSegmentedControl`` when supported."""
    if segments is None or not hasattr(segments, "setImage_forSegment_"):
        return
    img = ns_adaptive_brand_image(icon_id, size, dark=dark) if icon_id else None
    segments.setImage_forSegment_(img, index)
    if img is not None and hasattr(segments, "setImageScaling_forSegment_"):
        segments.setImageScaling_forSegment_(A.NSImageScaleProportionallyDown, index)


def _fallback_symbol_image(symbol_name: str, size: float = 14.0):
    if not symbol_name or not hasattr(A.NSImage, "imageWithSystemSymbolName_accessibilityDescription_"):
        return None
    sym = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol_name, None)
    if sym is None:
        return None
    if hasattr(A, "NSImageSymbolConfiguration") and hasattr(sym, "imageWithSymbolConfiguration_"):
        cfg = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
            max(10.0, float(size) * 0.82), A.NSFontWeightMedium
        )
        configured = sym.imageWithSymbolConfiguration_(cfg)
        if configured is not None:
            sym = configured
    if hasattr(sym, "setTemplate_"):
        sym.setTemplate_(True)
    return sym


def set_menu_item_brand_icon(
    item,
    icon_id: str | None,
    size: float = 14.0,
    *,
    dark: bool = False,
    fallback_symbol: str | None = None,
) -> None:
    """Assign an adaptive brand icon (or SF Symbol fallback) to an ``NSMenuItem``."""
    if item is None or not hasattr(item, "setImage_"):
        return
    img = ns_adaptive_brand_image(icon_id, size, dark=dark) if icon_id else None
    if img is None and fallback_symbol:
        img = _fallback_symbol_image(fallback_symbol, size=size)
    item.setImage_(img)


def set_popup_brand_icons(
    popup,
    icon_ids,
    size: float = 14.0,
    *,
    dark: bool = False,
    fallback_symbols=None,
) -> None:
    """Assign brand icons (and optional per-item fallback SF Symbols) to an ``NSPopUpButton``."""
    if popup is None or icon_ids is None:
        return
    menu = popup.menu() if hasattr(popup, "menu") else None
    get_item = (
        popup.itemAtIndex_
        if hasattr(popup, "itemAtIndex_")
        else (menu.itemAtIndex_ if menu is not None and hasattr(menu, "itemAtIndex_") else None)
    )
    if get_item is None:
        return
    count = (
        popup.numberOfItems()
        if hasattr(popup, "numberOfItems")
        else (menu.numberOfItems() if menu is not None and hasattr(menu, "numberOfItems") else None)
    )
    for idx, icon_id in enumerate(icon_ids):
        if count is not None and idx >= count:
            break
        try:
            item = get_item(idx)
        except Exception:
            break
        fb = None
        if isinstance(fallback_symbols, str):
            fb = fallback_symbols if not icon_id else None
        elif fallback_symbols is not None and idx < len(fallback_symbols):
            fb = fallback_symbols[idx]
        set_menu_item_brand_icon(item, icon_id, size=size, dark=dark, fallback_symbol=fb)


def token_stats_model_brand_icons(options) -> list[str | None]:
    """Resolve model brand icon IDs for ``(key, label)`` token-stats popup options."""
    return [
        None if key == "__all__" else (model_brand_icon(key) or model_brand_icon(label))
        for key, label in options
    ]


def token_stats_source_brand_icons(options) -> list[str | None]:
    """Resolve source brand icon IDs for ``(key, label)`` token-stats popup options."""
    return [token_source_brand_icon(key) for key, _ in options]


def layout_island_brand_icon(
    ui,
    agent_id: str | None,
    x: float,
    y: float,
    base_head_x: float,
    *,
    avail_after_shift: float | None = None,
    size: float = 13.0,
) -> float:
    """Update and position ``ui.island_brand_icon``, returning headline x origin."""
    icon = getattr(ui, "island_brand_icon", None)
    if icon is None:
        return base_head_x
    brand_id = agent_brand_icon(agent_id)
    if not brand_id or (avail_after_shift is not None and avail_after_shift < 36.0):
        icon.set_brand(None, size=size, force_dark=True)
        return base_head_x
    if icon.set_brand(brand_id, size=size, force_dark=True):
        icon.setFrame_(F.NSMakeRect(x, y, size, size))
        return x + size + 4.0
    return base_head_x
