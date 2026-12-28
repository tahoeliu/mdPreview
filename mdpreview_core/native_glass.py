"""Shared macOS 26 Liquid Glass helper with safe fallbacks for older macOS / mocks.

Uses AppKit's native NSGlassEffectView (macOS 26+) tinted with pure luminous
white in Light mode and deep charcoal in Dark mode, falling back cleanly to
NSVisualEffectView when unavailable.
"""
import AppKit as AK
import Foundation
from Foundation import NSMakeRect


def glass_tint_color(light_alpha=0.72, dark_alpha=0.64):
    """Dynamic NSColor tint: pure white (#FFFFFF) in Light, deep charcoal (#1E1E20) in Dark."""
    def _rgb(hx, alpha):
        return AK.NSColor.colorWithSRGBRed_green_blue_alpha_(
            ((hx >> 16) & 255) / 255.0,
            ((hx >> 8) & 255) / 255.0,
            (hx & 255) / 255.0,
            alpha,
        )

    factory = getattr(AK.NSColor, 'colorWithName_dynamicProvider_', None)
    if callable(factory):
        dark = 'NSAppearanceNameDarkAqua'
        return factory(
            None,
            lambda ap: _rgb(0x1E1E20, dark_alpha)
            if ap.bestMatchFromAppearancesWithNames_([dark, 'NSAppearanceNameAqua']) == dark
            else _rgb(0xFFFFFF, light_alpha),
        )
    return _rgb(0xFFFFFF, light_alpha)


def make_liquid_glass_view(frame, *, corner_radius=14.0, light_tint_alpha=0.72,
                           dark_tint_alpha=0.64, style=0):
    """Create a Liquid Glass container view.

    Returns (glass_view, content_view, is_native_glass).
    """
    full = getattr(AK, 'NSViewWidthSizable', 2) | getattr(AK, 'NSViewHeightSizable', 16)
    glass_cls = getattr(AK, 'NSGlassEffectView', None)
    if glass_cls is not None and hasattr(glass_cls, 'alloc'):
        try:
            glass = glass_cls.alloc().initWithFrame_(frame)
            if hasattr(glass, 'setStyle_'):
                glass.setStyle_(style)
            if hasattr(glass, 'setCornerRadius_'):
                glass.setCornerRadius_(float(corner_radius))
            if hasattr(glass, 'setTintColor_'):
                glass.setTintColor_(glass_tint_color(light_tint_alpha, dark_tint_alpha))
            glass.setAutoresizingMask_(full)
            w = max(0.0, float(frame.size.width))
            h = max(0.0, float(frame.size.height))
            content = AK.NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, w, h))
            content.setAutoresizingMask_(full)
            if hasattr(glass, 'setContentView_'):
                glass.setContentView_(content)
                return glass, content, True
            glass.addSubview_(content)
            return glass, content, True
        except Exception:
            pass

    if hasattr(AK, 'NSVisualEffectView'):
        vev = AK.NSVisualEffectView.alloc().initWithFrame_(frame)
        if hasattr(AK, 'NSVisualEffectBlendingModeWithinWindow') and hasattr(vev, 'setBlendingMode_'):
            vev.setBlendingMode_(AK.NSVisualEffectBlendingModeWithinWindow)
        mat = getattr(AK, 'NSVisualEffectMaterialHeaderView',
                      getattr(AK, 'NSVisualEffectMaterialPopover', 6))
        if hasattr(vev, 'setMaterial_'):
            vev.setMaterial_(mat)
        if hasattr(AK, 'NSVisualEffectStateActive') and hasattr(vev, 'setState_'):
            vev.setState_(AK.NSVisualEffectStateActive)
        vev.setAutoresizingMask_(full)
        if hasattr(vev, 'setWantsLayer_'):
            vev.setWantsLayer_(True)
        if hasattr(vev, 'layer') and vev.layer() is not None:
            gl = vev.layer()
            if hasattr(gl, 'setCornerRadius_'):
                gl.setCornerRadius_(float(corner_radius))
            if hasattr(gl, 'setMasksToBounds_'):
                gl.setMasksToBounds_(True)
        return vev, vev, False

    return None, None, False
