"""Shared progressive AppKit motion helpers for mdPreview native UI.

Uses NSAnimationContext with view-level frame/alpha transitions (no baked
CGColor values on CALayer) so Light/Dark appearance switches stay crisp and
unit tests without NSAnimationContext run synchronously.
"""
import logging
import AppKit as AK
import objc

logger = logging.getLogger(__name__)

EASE_OUT = (0.32, 0.72, 0.0, 1.0)


def timing_function(curve=EASE_OUT):
    """Return CAMediaTimingFunction matching the requested cubic-bezier curve."""
    try:
        cls = objc.lookUpClass('CAMediaTimingFunction')
        return cls.alloc().initWithControlPoints____(*curve)
    except Exception:
        return None


def reduce_motion():
    """Return True when macOS Reduce Motion accessibility option is enabled."""
    try:
        ws_cls = getattr(AK, 'NSWorkspace', None)
        if ws_cls is None or not hasattr(ws_cls, 'sharedWorkspace'):
            return False
        ws = ws_cls.sharedWorkspace()
        if ws is None or not hasattr(ws, 'accessibilityDisplayShouldReduceMotion'):
            return False
        return bool(ws.accessibilityDisplayShouldReduceMotion())
    except Exception:
        return False


def anim(view, use_animator):
    """Return view.animator() when animating inside an NSAnimationContext group."""
    if use_animator and view is not None and hasattr(view, 'animator'):
        return view.animator()
    return view


def animate(duration, run, completion=None, *, allow_animate=True, curve=EASE_OUT):
    """Run an NSAnimationContext group or fall back synchronously."""
    ctx_cls = getattr(AK, 'NSAnimationContext', None)
    can_animate = (
        allow_animate
        and duration > 0.0
        and ctx_cls is not None
        and hasattr(ctx_cls, 'runAnimationGroup_completionHandler_')
    )
    if not can_animate:
        run(False)
        if callable(completion):
            completion()
        return False

    effective_dur = min(float(duration), 0.08) if reduce_motion() else float(duration)

    def _group(context):
        try:
            context.setDuration_(effective_dur)
            if hasattr(context, 'setAllowsImplicitAnimation_'):
                context.setAllowsImplicitAnimation_(True)
            tf = timing_function(curve)
            if tf is not None and hasattr(context, 'setTimingFunction_'):
                context.setTimingFunction_(tf)
        except Exception:
            pass
        try:
            run(True)
        except Exception:
            logger.exception("native_motion animation group failed")
        return None

    def _done():
        try:
            completion()
        except Exception:
            logger.exception("native_motion animation completion failed")
        return None

    ctx_cls.runAnimationGroup_completionHandler_(_group, _done if callable(completion) else None)
    return True


def _quartz_layer_api():
    """Return (CABasicAnimation, CATransaction, CATransform3DMakeTranslation, CATransform3DIdentity) or None."""
    try:
        import Quartz as QZ
        anim_cls = getattr(QZ, 'CABasicAnimation', None)
        tx_cls = getattr(QZ, 'CATransaction', None)
        mk_t = getattr(QZ, 'CATransform3DMakeTranslation', None)
        ident = getattr(QZ, 'CATransform3DIdentity', None)
        if anim_cls is None or tx_cls is None or mk_t is None or ident is None:
            return None
        return anim_cls, tx_cls, mk_t, ident
    except Exception:
        return None


def reset_layer_slide(view):
    """Clear any CoreAnimation transform/opacity overrides on a view's layer."""
    try:
        api = _quartz_layer_api()
        layer = view.layer() if (view is not None and hasattr(view, 'layer')) else None
        if api is None or layer is None:
            return
        _, tx_cls, _, ident = api
        tx_cls.begin()
        tx_cls.setDisableActions_(True)
        if hasattr(layer, 'removeAnimationForKey_'):
            layer.removeAnimationForKey_('mdpreviewSlideTransform')
            layer.removeAnimationForKey_('mdpreviewSlideOpacity')
        if hasattr(layer, 'setTransform_'):
            layer.setTransform_(ident)
        if hasattr(layer, 'setOpacity_'):
            layer.setOpacity_(1.0)
        tx_cls.commit()
    except Exception:
        pass


def animate_layer_slide(
    view,
    *,
    from_dx=0.0,
    from_dy=0.0,
    to_dx=0.0,
    to_dy=0.0,
    from_alpha=None,
    to_alpha=None,
    duration=0.28,
    curve=EASE_OUT,
    completion=None,
):
    """Run a GPU-composited CALayer transform/opacity animation.

    Returns False when Quartz CoreAnimation or view layer backing is unavailable
    so callers can fall back to NSAnimationContext / synchronous frame updates.
    """
    api = _quartz_layer_api()
    if api is None or view is None or duration <= 0.0 or not hasattr(view, 'layer'):
        return False
    layer = view.layer()
    if layer is None or not hasattr(layer, 'addAnimation_forKey_') or not hasattr(layer, 'setTransform_'):
        return False

    anim_cls, tx_cls, mk_t, _ident = api
    effective_dur = min(float(duration), 0.08) if reduce_motion() else float(duration)
    tf = timing_function(curve)
    from_t = mk_t(float(from_dx), float(from_dy), 0.0)
    to_t = mk_t(float(to_dx), float(to_dy), 0.0)

    def _done():
        try:
            if callable(completion):
                completion()
        except Exception:
            logger.exception("native_motion layer animation completion failed")
        return None

    try:
        tx_cls.begin()
        tx_cls.setDisableActions_(True)
        tx_cls.setAnimationDuration_(effective_dur)
        if tf is not None and hasattr(tx_cls, 'setAnimationTimingFunction_'):
            tx_cls.setAnimationTimingFunction_(tf)
        if callable(completion) and hasattr(tx_cls, 'setCompletionBlock_'):
            tx_cls.setCompletionBlock_(_done)

        t_anim = anim_cls.animationWithKeyPath_('transform')
        t_anim.setFromValue_(objc.lookUpClass('NSValue').valueWithCATransform3D_(from_t))
        t_anim.setToValue_(objc.lookUpClass('NSValue').valueWithCATransform3D_(to_t))
        t_anim.setDuration_(effective_dur)
        if tf is not None:
            t_anim.setTimingFunction_(tf)
        layer.addAnimation_forKey_(t_anim, 'mdpreviewSlideTransform')
        layer.setTransform_(to_t)

        if from_alpha is not None and to_alpha is not None and hasattr(layer, 'setOpacity_'):
            o_anim = anim_cls.animationWithKeyPath_('opacity')
            o_anim.setFromValue_(float(from_alpha))
            o_anim.setToValue_(float(to_alpha))
            o_anim.setDuration_(effective_dur)
            if tf is not None:
                o_anim.setTimingFunction_(tf)
            layer.addAnimation_forKey_(o_anim, 'mdpreviewSlideOpacity')
            layer.setOpacity_(float(to_alpha))

        tx_cls.commit()
        return True
    except Exception:
        try:
            tx_cls.commit()
        except Exception:
            pass
        logger.exception("native_motion layer slide failed; falling back")
        return False
