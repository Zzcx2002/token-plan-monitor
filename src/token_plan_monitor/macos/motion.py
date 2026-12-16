"""Shared CoreAnimation / AppKit motion primitives for the macOS shell.

All animations follow a strict model-layer-first contract: callers write the
final model value inside a disabled-actions transaction (or keep the view at
its final frame/opacity), then attach non-persistent ``CAAnimation`` objects on
GPU-composited properties (``transform``, ``opacity``, ``strokeEnd``,
``borderColor``, ``backgroundColor``, ``position``). Synchronous offscreen
captures and unit assertions therefore always observe the true final state.

Every animation respects ``accessibilityDisplayShouldReduceMotion()`` so
spatial travel, spinning, and pulsing degrade cleanly when Reduce Motion is on.
"""
from __future__ import annotations

from math import pi

import AppKit as A
import Foundation as F
import Quartz

# Routine UI durations stay under 300ms; scale subtly with distance.
DUR_FAST = 0.12
DUR_EXIT = 0.14
DUR_PRESS = 0.14
DUR_STANDARD = 0.18
DUR_COLOR = 0.18
DUR_MOVE = 0.22
DUR_DATA = 0.26

_CURVE_CACHE: dict[str, object] = {}
_FADE_TOKENS: dict[int, int] = {}


def prefers_reduced_motion() -> bool:
    """Return True when the macOS user prefers reduced motion."""
    workspace = A.NSWorkspace.sharedWorkspace()
    return bool(workspace.accessibilityDisplayShouldReduceMotion())


def ensure_layer(view: A.NSView):
    """Ensure ``view`` is layer-backed and return its ``CALayer``."""
    if not view.wantsLayer():
        view.setWantsLayer_(True)
    return view.layer()


def _bezier(name: str, x1: float, y1: float, x2: float, y2: float):
    fn = _CURVE_CACHE.get(name)
    if fn is None:
        fn = Quartz.CAMediaTimingFunction.functionWithControlPoints____(x1, y1, x2, y2)
        _CURVE_CACHE[name] = fn
    return fn


def curve_enter():
    """Decisive deceleration for entrances, reveals, and value transitions."""
    return _bezier("enter", 0.22, 1.0, 0.36, 1.0)


def curve_exit():
    """Asymmetric fast exit curve for dismissing floating surfaces."""
    return _bezier("exit", 0.32, 0.72, 0.0, 1.0)


def curve_move():
    """Smooth deceleration for slides, repositioning, and panels."""
    return _bezier("move", 0.25, 1.0, 0.5, 1.0)


def curve_press():
    """Snappy release curve after a 0ms press."""
    return _bezier("press", 0.25, 0.46, 0.45, 0.94)


def curve_linear():
    """Constant velocity for continuous rotation spinners only."""
    fn = _CURVE_CACHE.get("linear")
    if fn is None:
        fn = Quartz.CAMediaTimingFunction.functionWithName_(Quartz.kCAMediaTimingFunctionLinear)
        _CURVE_CACHE["linear"] = fn
    return fn


def curve_ease_in_out():
    """Gentle symmetric curve for slow ambient breathing pulses."""
    fn = _CURVE_CACHE.get("ease_in_out")
    if fn is None:
        fn = Quartz.CAMediaTimingFunction.functionWithName_(Quartz.kCAMediaTimingFunctionEaseInEaseOut)
        _CURVE_CACHE["ease_in_out"] = fn
    return fn


def set_anchor_preserving_frame(layer, anchor_x: float, anchor_y: float) -> None:
    """Update ``layer.anchorPoint`` without shifting its rendered ``frame``."""
    if layer is None:
        return
    current = layer.anchorPoint()
    if abs(current.x - anchor_x) < 1e-6 and abs(current.y - anchor_y) < 1e-6:
        return
    Quartz.CATransaction.begin()
    Quartz.CATransaction.setDisableActions_(True)
    try:
        frame = layer.frame()
        layer.setAnchorPoint_(F.NSMakePoint(anchor_x, anchor_y))
        layer.setFrame_(frame)
    finally:
        Quartz.CATransaction.commit()


def animate_scalar(layer, key_path: str, from_val: float, to_val: float,
                   duration: float = DUR_STANDARD, timing_fn=None, *,
                   delay: float = 0.0, key: str | None = None) -> None:
    """Attach a GPU-composited scalar ``CABasicAnimation`` on ``layer``."""
    if layer is None or prefers_reduced_motion():
        return
    anim = Quartz.CABasicAnimation.animationWithKeyPath_(key_path)
    anim.setFromValue_(float(from_val))
    anim.setToValue_(float(to_val))
    anim.setDuration_(duration)
    anim.setTimingFunction_(timing_fn or curve_enter())
    if delay > 0.0:
        anim.setBeginTime_(Quartz.CACurrentMediaTime() + delay)
        anim.setFillMode_(Quartz.kCAFillModeBackwards)
    anim.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(anim, key or f"motion.{key_path}")


def animate_color(layer, key_path: str, from_color, to_color,
                  duration: float = DUR_COLOR, timing_fn=None, *,
                  key: str | None = None) -> None:
    """Interpolate a ``CGColor`` layer attribute while keeping model state final."""
    if layer is None or from_color is None or to_color is None or prefers_reduced_motion():
        return
    anim = Quartz.CABasicAnimation.animationWithKeyPath_(key_path)
    anim.setFromValue_(from_color)
    anim.setToValue_(to_color)
    anim.setDuration_(duration)
    anim.setTimingFunction_(timing_fn or curve_enter())
    anim.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(anim, key or f"motion.{key_path}")


def _can_use_transform3d() -> bool:
    return (
        hasattr(Quartz, "CATransform3DScale")
        and hasattr(Quartz, "CATransform3DMakeTranslation")
        and hasattr(Quartz, "CATransform3DTranslate")
        and hasattr(Quartz, "CATransform3DIdentity")
        and hasattr(F, "NSValue")
        and hasattr(F.NSValue, "valueWithCATransform3D_")
    )


def _anchored_scale_transform(
    layer,
    scale: float,
    anchor: tuple[float, float],
    dx: float = 0.0,
    dy: float = 0.0,
):
    bounds = layer.bounds()
    ap = layer.anchorPoint()
    ax = (anchor[0] - ap.x) * bounds.size.width
    ay = (anchor[1] - ap.y) * bounds.size.height
    t = Quartz.CATransform3DMakeTranslation(ax + float(dx), ay + float(dy), 0.0)
    t = Quartz.CATransform3DScale(t, float(scale), float(scale), 1.0)
    return Quartz.CATransform3DTranslate(t, -ax, -ay, 0.0)


def _anchored_rotation_transform(
    layer,
    angle: float,
    anchor: tuple[float, float] = (0.5, 0.5),
):
    bounds = layer.bounds()
    ap = layer.anchorPoint()
    ax = (anchor[0] - ap.x) * bounds.size.width
    ay = (anchor[1] - ap.y) * bounds.size.height
    t = Quartz.CATransform3DMakeTranslation(ax, ay, 0.0)
    t = Quartz.CATransform3DRotate(t, float(angle), 0.0, 0.0, 1.0)
    return Quartz.CATransform3DTranslate(t, -ax, -ay, 0.0)


def animate_scale_release(layer, from_scale: float = 0.97, duration: float = DUR_PRESS,
                          *, anchor: tuple[float, float] = (0.5, 0.5),
                          key: str = "motion.press") -> None:
    """Spring-like crisp release from ``from_scale`` back to 1.0."""
    if layer is None or prefers_reduced_motion():
        return
    if _can_use_transform3d():
        anim = Quartz.CABasicAnimation.animationWithKeyPath_("transform")
        anim.setFromValue_(F.NSValue.valueWithCATransform3D_(
            _anchored_scale_transform(layer, from_scale, anchor)
        ))
        anim.setToValue_(F.NSValue.valueWithCATransform3D_(Quartz.CATransform3DIdentity))
        anim.setDuration_(duration)
        anim.setTimingFunction_(curve_press())
        anim.setRemovedOnCompletion_(True)
        layer.addAnimation_forKey_(anim, key)
        return
    set_anchor_preserving_frame(layer, anchor[0], anchor[1])
    animate_scalar(layer, "transform.scale", from_scale, 1.0,
                   duration, curve_press(), key=key)


def animate_entrance(layer, *, dx: float = 0.0, dy: float = 0.0,
                     from_scale: float = 1.0, fade: bool = True,
                     duration: float = DUR_STANDARD, timing_fn=None,
                     anchor: tuple[float, float] = (0.5, 0.5),
                     key: str = "motion.enter") -> None:
    """Animate an entrance from offset/scale/opacity toward the resting model state."""
    if layer is None or prefers_reduced_motion():
        return
    animations = []
    if from_scale != 1.0 and _can_use_transform3d():
        t_anim = Quartz.CABasicAnimation.animationWithKeyPath_("transform")
        t_anim.setFromValue_(F.NSValue.valueWithCATransform3D_(
            _anchored_scale_transform(layer, from_scale, anchor, dx=dx, dy=dy)
        ))
        t_anim.setToValue_(F.NSValue.valueWithCATransform3D_(Quartz.CATransform3DIdentity))
        animations.append(t_anim)
    else:
        if from_scale != 1.0:
            set_anchor_preserving_frame(layer, anchor[0], anchor[1])
            scale = Quartz.CABasicAnimation.animationWithKeyPath_("transform.scale")
            scale.setFromValue_(float(from_scale))
            scale.setToValue_(1.0)
            animations.append(scale)
        if dx:
            tx = Quartz.CABasicAnimation.animationWithKeyPath_("transform.translation.x")
            tx.setFromValue_(float(dx))
            tx.setToValue_(0.0)
            animations.append(tx)
        if dy:
            ty = Quartz.CABasicAnimation.animationWithKeyPath_("transform.translation.y")
            ty.setFromValue_(float(dy))
            ty.setToValue_(0.0)
            animations.append(ty)
    if fade:
        op = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
        op.setFromValue_(0.0)
        op.setToValue_(1.0)
        animations.append(op)
    if not animations:
        return
    group = Quartz.CAAnimationGroup.animation()
    group.setAnimations_(animations)
    group.setDuration_(duration)
    group.setTimingFunction_(timing_fn or curve_enter())
    group.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(group, key)


def animate_shake(layer, *, distance: float = 4.0, duration: float = 0.22,
                  key: str = "motion.shake") -> None:
    """Gentle horizontal validation shake that does not alter layout."""
    if layer is None or prefers_reduced_motion():
        return
    kf = Quartz.CAKeyframeAnimation.animationWithKeyPath_("transform.translation.x")
    kf.setValues_([0.0, -distance, distance, -distance * 0.5, distance * 0.5, 0.0])
    kf.setKeyTimes_([0.0, 0.2, 0.45, 0.7, 0.88, 1.0])
    kf.setDuration_(duration)
    kf.setTimingFunction_(curve_enter())
    kf.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(kf, key)


def animate_stroke_draw(layer, from_val: float = 0.0, to_val: float = 1.0,
                        duration: float = DUR_DATA, *, key: str = "motion.stroke") -> None:
    """Animate ``CAShapeLayer.strokeEnd`` while keeping model state at ``to_val``."""
    animate_scalar(layer, "strokeEnd", from_val, to_val, duration, curve_enter(), key=key)


def set_spin_animation(layer, active: bool, *, period: float = 1.0,
                       key: str = "motion.spin") -> None:
    """Start or stop a clockwise constant-speed spin on ``layer``."""
    if layer is None:
        return
    if not active or prefers_reduced_motion():
        layer.removeAnimationForKey_(key)
        if hasattr(layer, "delegate") and layer.delegate() is not None:
            set_anchor_preserving_frame(layer, 0.0, 0.0)
        return
    if layer.animationForKey_(key) is not None:
        return
    set_anchor_preserving_frame(layer, 0.5, 0.5)
    # Flipped layers point +Y downward, so clockwise rotation is +2*pi;
    # non-flipped layers point +Y upward, so clockwise is -2*pi.
    angle = 2.0 * pi if layer.isGeometryFlipped() else -2.0 * pi
    spin = Quartz.CABasicAnimation.animationWithKeyPath_("transform.rotation.z")
    spin.setFromValue_(0.0)
    spin.setToValue_(angle)
    spin.setDuration_(period)
    spin.setRepeatCount_(float("inf"))
    spin.setTimingFunction_(curve_linear())
    spin.setRemovedOnCompletion_(False)
    layer.addAnimation_forKey_(spin, key)


def set_pulse_animation(layer, active: bool, *, min_opacity: float = 0.35,
                        period: float = 1.1, key: str = "motion.pulse") -> None:
    """Start or stop a subtle opacity pulse on an in-progress status dot."""
    if layer is None:
        return
    if not active or prefers_reduced_motion():
        layer.removeAnimationForKey_(key)
        return
    if layer.animationForKey_(key) is not None:
        return
    pulse = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
    pulse.setFromValue_(1.0)
    pulse.setToValue_(float(min_opacity))
    pulse.setDuration_(period * 0.5)
    pulse.setAutoreverses_(True)
    pulse.setRepeatCount_(float("inf"))
    pulse.setTimingFunction_(curve_ease_in_out())
    pulse.setRemovedOnCompletion_(False)
    layer.addAnimation_forKey_(pulse, key)


def animate_spring_scale(layer, from_scale: float = 0.94, *,
                         stiffness: float = 340.0, damping: float = 34.0,
                         anchor: tuple[float, float] = (0.5, 0.0),
                         key: str = "motion.spring-scale") -> None:
    """Critically damped CASpringAnimation scale settle (no cheap bounce)."""
    if layer is None or prefers_reduced_motion():
        return
    if _can_use_transform3d():
        spring = Quartz.CASpringAnimation.animationWithKeyPath_("transform")
        spring.setFromValue_(F.NSValue.valueWithCATransform3D_(
            _anchored_scale_transform(layer, from_scale, anchor)
        ))
        spring.setToValue_(F.NSValue.valueWithCATransform3D_(Quartz.CATransform3DIdentity))
    else:
        set_anchor_preserving_frame(layer, anchor[0], anchor[1])
        spring = Quartz.CASpringAnimation.animationWithKeyPath_("transform.scale")
        spring.setFromValue_(float(from_scale))
        spring.setToValue_(1.0)
    spring.setMass_(1.0)
    spring.setStiffness_(float(stiffness))
    spring.setDamping_(float(damping))
    spring.setDuration_(spring.settlingDuration())
    spring.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(spring, key)


def set_wave_animation(bar_layers, active: bool, *, period: float = 0.9,
                       key: str = "motion.wave") -> None:
    """Drive staggered GPU scale-Y breathing on 3 equalizer bars."""
    layers = [layer for layer in (bar_layers or ()) if layer is not None]
    if not layers:
        return
    if not active or prefers_reduced_motion():
        for layer in layers:
            layer.removeAnimationForKey_(key)
        return
    now = Quartz.CACurrentMediaTime()
    offsets = (0.0, period * 0.2, period * 0.4)
    for idx, layer in enumerate(layers):
        if layer.animationForKey_(key) is not None:
            continue
        set_anchor_preserving_frame(layer, 0.5, 0.5)
        anim = Quartz.CABasicAnimation.animationWithKeyPath_("transform.scale.y")
        anim.setFromValue_(0.35)
        anim.setToValue_(1.0)
        anim.setDuration_(period * 0.5)
        anim.setAutoreverses_(True)
        anim.setRepeatCount_(float("inf"))
        anim.setTimingFunction_(curve_ease_in_out())
        anim.setBeginTime_(now - offsets[idx % len(offsets)])
        anim.setRemovedOnCompletion_(False)
        layer.addAnimation_forKey_(anim, key)


def animate_completion_pop(layer, *, key: str = "motion.complete-pop") -> None:
    """Single crisp completion confirmation settle (0.72 -> 1.0 + fade)."""
    if layer is None or prefers_reduced_motion():
        return
    animate_entrance(
        layer, from_scale=0.72, fade=True, duration=DUR_MOVE,
        timing_fn=curve_enter(), key=key,
    )


def fade_out_window(window: A.NSWindow, *, duration: float = DUR_FAST,
                    on_complete=None) -> None:
    """Asymmetric quick fade-out before ordering a panel out.

    Tracks per-window fade tokens so a rapid re-open increments the token and
    prevents an older completion handler from hiding the reopened window.
    """
    if window is None:
        return
    key = id(window)
    token = _FADE_TOKENS.get(key, 0) + 1
    _FADE_TOKENS[key] = token
    if prefers_reduced_motion() or not window.isVisible():
        window.setAlphaValue_(1.0)
        window.orderOut_(None)
        if on_complete is not None:
            on_complete()
        return

    def _finish():
        if _FADE_TOKENS.get(key) != token:
            return
        window.orderOut_(None)
        window.setAlphaValue_(1.0)
        if on_complete is not None:
            on_complete()

    def _animate(ctx):
        ctx.setDuration_(duration)
        ctx.setTimingFunction_(curve_enter())
        window.animator().setAlphaValue_(0.0)

    A.NSAnimationContext.runAnimationGroup_completionHandler_(_animate, _finish)


def cancel_window_fade(window: A.NSWindow) -> None:
    """Cancel any in-flight fade-out and restore full window opacity."""
    if window is None:
        return
    key = id(window)
    _FADE_TOKENS[key] = _FADE_TOKENS.get(key, 0) + 1
    window.setAlphaValue_(1.0)


def animate_segment_slide(layer, from_x: float, to_x: float,
                          duration: float = 0.20, *,
                          key: str = "motion.segment-slide") -> None:
    """Slide a segmented pill selection indicator without touching layout constraints."""
    if layer is None or prefers_reduced_motion():
        return
    dx = float(from_x) - float(to_x)
    if abs(dx) < 0.5:
        return
    animate_scalar(layer, "transform.translation.x", dx, 0.0,
                   duration, curve_move(), key=key)


def animate_number_tick(layer, direction: int = 1,
                        duration: float = 0.22, *,
                        key: str = "motion.number-tick") -> None:
    """Subtle directional tick (opacity + 4pt vertical glide) for live meter updates."""
    if layer is None or prefers_reduced_motion():
        return
    dy = 4.0 if direction >= 0 else -4.0
    ty = Quartz.CABasicAnimation.animationWithKeyPath_("transform.translation.y")
    ty.setFromValue_(dy)
    ty.setToValue_(0.0)
    op = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
    op.setFromValue_(0.65)
    op.setToValue_(1.0)
    group = Quartz.CAAnimationGroup.animation()
    group.setAnimations_([ty, op])
    group.setDuration_(duration)
    group.setTimingFunction_(curve_enter())
    group.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(group, key)


def animate_disclosure_reveal(layer, *, opening: bool = True,
                              key: str = "motion.disclosure") -> None:
    """Asymmetric reveal for expandable model cost details (enter 200ms / exit 140ms)."""
    if layer is None or prefers_reduced_motion():
        return
    if opening:
        animate_entrance(layer, dy=6.0, fade=True, duration=0.20,
                         timing_fn=curve_enter(), key=key)
    else:
        animate_scalar(layer, "opacity", 1.0, 0.0, DUR_EXIT, curve_exit(), key=key)


def animate_error_shake(layer, *, distance: float = 4.0,
                        duration: float = 0.22,
                        key: str = "motion.shake") -> None:
    """Validation failure horizontal micro-shake (GPU transform only)."""
    animate_shake(layer, distance=distance, duration=duration, key=key)


def animate_badge_bump(layer, *, duration: float = DUR_STANDARD,
                       key: str = "motion.badge-bump") -> None:
    """Crisp scale-in confirmation when subagent count badge updates."""
    if layer is None or prefers_reduced_motion():
        return
    if _can_use_transform3d():
        scale = Quartz.CABasicAnimation.animationWithKeyPath_("transform")
        scale.setFromValue_(F.NSValue.valueWithCATransform3D_(
            _anchored_scale_transform(layer, 0.84, (0.5, 0.5))
        ))
        scale.setToValue_(F.NSValue.valueWithCATransform3D_(Quartz.CATransform3DIdentity))
    else:
        set_anchor_preserving_frame(layer, 0.5, 0.5)
        scale = Quartz.CABasicAnimation.animationWithKeyPath_("transform.scale")
        scale.setFromValue_(0.84)
        scale.setToValue_(1.0)
    op = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
    op.setFromValue_(0.60)
    op.setToValue_(1.0)
    group = Quartz.CAAnimationGroup.animation()
    group.setAnimations_([scale, op])
    group.setDuration_(duration)
    group.setTimingFunction_(curve_enter())
    group.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(group, key)


def animate_branch_row_enter(row_layer, rail_layer=None, *,
                             delay: float = 0.0, duration: float = 0.20,
                             key: str = "motion.branch-enter") -> None:
    """Staggered GPU reveal for newly attached subagent rows and branch rails."""
    if row_layer is None or prefers_reduced_motion():
        return
    clamped_delay = max(0.0, min(0.14, float(delay)))
    ty = Quartz.CABasicAnimation.animationWithKeyPath_("transform.translation.y")
    ty.setFromValue_(-5.0)
    ty.setToValue_(0.0)
    op = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
    op.setFromValue_(0.0)
    op.setToValue_(1.0)
    group = Quartz.CAAnimationGroup.animation()
    group.setAnimations_([ty, op])
    group.setDuration_(duration)
    group.setTimingFunction_(curve_enter())
    if clamped_delay > 0.0:
        group.setBeginTime_(Quartz.CACurrentMediaTime() + clamped_delay)
        group.setFillMode_(Quartz.kCAFillModeBackwards)
    group.setRemovedOnCompletion_(True)
    row_layer.addAnimation_forKey_(group, key)
    if rail_layer is not None:
        animate_scalar(
            rail_layer, "strokeEnd", 0.0, 1.0,
            duration, curve_enter(), delay=clamped_delay, key=f"{key}.rail",
        )


def animate_chevron_rotate(layer, *, expanded: bool,
                           key: str = "motion.chevron") -> None:
    """Asymmetric rotation settle for collapsible subagent disclosure indicators."""
    if layer is None or prefers_reduced_motion():
        return
    sign = 1.0 if layer.isGeometryFlipped() else -1.0
    from_angle = -sign * (pi * 0.5) if expanded else sign * (pi * 0.5)
    duration = 0.20 if expanded else DUR_EXIT
    timing = curve_enter() if expanded else curve_exit()
    if _can_use_transform3d() and hasattr(Quartz, "CATransform3DRotate"):
        anim = Quartz.CABasicAnimation.animationWithKeyPath_("transform")
        anim.setFromValue_(F.NSValue.valueWithCATransform3D_(
            _anchored_rotation_transform(layer, from_angle, (0.5, 0.5))
        ))
        anim.setToValue_(F.NSValue.valueWithCATransform3D_(Quartz.CATransform3DIdentity))
        anim.setDuration_(duration)
        anim.setTimingFunction_(timing)
        anim.setRemovedOnCompletion_(True)
        layer.addAnimation_forKey_(anim, key)
        return
    set_anchor_preserving_frame(layer, 0.5, 0.5)
    animate_scalar(
        layer, "transform.rotation.z", from_angle, 0.0,
        duration, timing, key=key,
    )


ISLAND_SPRING_EXPAND = (1.0, 280.0, 24.0)
ISLAND_SPRING_BLOOM = (1.0, 320.0, 28.0)
ISLAND_SPRING_COLLAPSE = (1.0, 360.0, 33.0)


def animate_notch_path(
    layer,
    to_path,
    *,
    key_path: str = "path",
    key: str = "motion.island-path",
    spring: tuple[float, float, float] = ISLAND_SPRING_EXPAND,
    animate: bool = True,
) -> float:
    """Interruptibly morph a CAShapeLayer ``path`` or ``shadowPath`` with a spring."""
    if layer is None or to_path is None:
        return 0.0
    is_shadow = key_path == "shadowPath"
    from_path = None
    pres = layer.presentationLayer() if hasattr(layer, "presentationLayer") else None
    if pres is not None:
        from_path = pres.shadowPath() if (is_shadow and hasattr(pres, "shadowPath")) else (
            pres.path() if (not is_shadow and hasattr(pres, "path")) else None
        )
    if from_path is None:
        from_path = layer.shadowPath() if (is_shadow and hasattr(layer, "shadowPath")) else (
            layer.path() if (not is_shadow and hasattr(layer, "path")) else None
        )

    Quartz.CATransaction.begin()
    Quartz.CATransaction.setDisableActions_(True)
    try:
        if is_shadow:
            layer.setShadowPath_(to_path)
        else:
            layer.setPath_(to_path)
    finally:
        Quartz.CATransaction.commit()

    if not animate or prefers_reduced_motion() or from_path is None:
        layer.removeAnimationForKey_(key)
        return 0.0
    if not hasattr(Quartz, "CASpringAnimation"):
        return 0.0

    mass, stiffness, damping = spring
    anim = Quartz.CASpringAnimation.animationWithKeyPath_(key_path)
    anim.setMass_(float(mass))
    anim.setStiffness_(float(stiffness))
    anim.setDamping_(float(damping))
    anim.setFromValue_(from_path)
    anim.setToValue_(to_path)
    settling = float(anim.settlingDuration()) if hasattr(anim, "settlingDuration") else 0.42
    anim.setDuration_(settling)
    if hasattr(Quartz, "kCAFillModeBackwards"):
        anim.setFillMode_(Quartz.kCAFillModeBackwards)
    anim.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(anim, key)
    return settling


def animate_notch_reveal(
    layer,
    *,
    dx: float = 0.0,
    dy: float = -6.0,
    duration: float = DUR_STANDARD,
    key: str = "motion.island-reveal",
) -> None:
    """Subtle GPU fade + slide reveal for Dynamic Island wing/expanded content."""
    if layer is None or prefers_reduced_motion():
        return
    animations = []
    op = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
    op.setFromValue_(0.0)
    op.setToValue_(1.0)
    animations.append(op)
    if dx:
        tx = Quartz.CABasicAnimation.animationWithKeyPath_("transform.translation.x")
        tx.setFromValue_(float(dx))
        tx.setToValue_(0.0)
        animations.append(tx)
    if dy:
        ty = Quartz.CABasicAnimation.animationWithKeyPath_("transform.translation.y")
        ty.setFromValue_(float(dy))
        ty.setToValue_(0.0)
        animations.append(ty)
    group = Quartz.CAAnimationGroup.animation()
    group.setAnimations_(animations)
    group.setDuration_(duration)
    group.setTimingFunction_(curve_enter())
    group.setRemovedOnCompletion_(True)
    layer.addAnimation_forKey_(group, key)
