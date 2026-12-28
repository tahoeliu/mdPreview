"""Unit tests for mdpreview_core.native_glass (native macOS 26 + fallbacks)."""
import types
import unittest
from unittest import mock

from mdpreview_core import native_glass


class _FakeColor:
    def __init__(self, rgba=None, provider=None):
        self.rgba = rgba
        self.provider = provider

    @classmethod
    def colorWithSRGBRed_green_blue_alpha_(cls, r, g, b, a):
        return cls((round(r * 255), round(g * 255), round(b * 255), a))

    @classmethod
    def colorWithName_dynamicProvider_(cls, name, provider):
        return cls(provider=provider)


class _FakeLayer:
    def __init__(self):
        self.corner_radius = None
        self.masks = None

    def setCornerRadius_(self, r):
        self.corner_radius = r

    def setMasksToBounds_(self, m):
        self.masks = m


class _FakeView:
    def __init__(self, frame=None):
        self.frame = frame
        self.mask = None
        self.subviews = []
        self.content_view = None
        self.style = None
        self.corner_radius = None
        self.tint = None
        self.blending = None
        self.material = None
        self.state = None
        self.wants_layer = False
        self._layer = _FakeLayer()

    @classmethod
    def alloc(cls):
        return cls()

    def initWithFrame_(self, frame):
        self.frame = frame
        return self

    def setAutoresizingMask_(self, m):
        self.mask = m

    def addSubview_(self, v):
        self.subviews.append(v)

    def setContentView_(self, v):
        self.content_view = v

    def setStyle_(self, s):
        self.style = s

    def setCornerRadius_(self, r):
        self.corner_radius = r

    def setTintColor_(self, c):
        self.tint = c

    def setBlendingMode_(self, m):
        self.blending = m

    def setMaterial_(self, m):
        self.material = m

    def setState_(self, s):
        self.state = s

    def setWantsLayer_(self, f):
        self.wants_layer = f

    def layer(self):
        return self._layer


class _Rect:
    def __init__(self, x, y, w, h):
        self.origin = types.SimpleNamespace(x=x, y=y)
        self.size = types.SimpleNamespace(width=w, height=h)


class NativeGlassTests(unittest.TestCase):
    def test_glass_tint_dynamic_and_static_fallback(self):
        c = native_glass.glass_tint_color(0.72, 0.64)
        self.assertIsNotNone(c)

        ak = types.SimpleNamespace(NSColor=_FakeColor, NSView=_FakeView)
        light_ap = types.SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda _: 'NSAppearanceNameAqua')
        dark_ap = types.SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda _: 'NSAppearanceNameDarkAqua')
        with mock.patch.object(native_glass, 'AK', ak):
            dyn = native_glass.glass_tint_color(0.72, 0.64)
            self.assertEqual(dyn.provider(light_ap).rgba, (255, 255, 255, 0.72))
            self.assertEqual(dyn.provider(dark_ap).rgba, (0x1E, 0x1E, 0x20, 0.64))

        class _StaticColor:
            @classmethod
            def colorWithSRGBRed_green_blue_alpha_(cls, r, g, b, a):
                return (round(r * 255), round(g * 255), round(b * 255), a)

        with mock.patch.object(native_glass, 'AK', types.SimpleNamespace(NSColor=_StaticColor, NSView=_FakeView)):
            self.assertEqual(native_glass.glass_tint_color(0.7, 0.6), (255, 255, 255, 0.7))

    def test_make_liquid_glass_native_path(self):
        ak = types.SimpleNamespace(
            NSColor=_FakeColor, NSView=_FakeView, NSGlassEffectView=_FakeView,
            NSViewWidthSizable=2, NSViewHeightSizable=16,
        )
        with mock.patch.object(native_glass, 'AK', ak), mock.patch.object(native_glass, 'NSMakeRect', _Rect):
            glass, content, is_native = native_glass.make_liquid_glass_view(_Rect(0, 0, 200, 40), corner_radius=14.0)
        self.assertTrue(is_native)
        self.assertIs(glass.content_view, content)
        self.assertEqual(glass.corner_radius, 14.0)
        self.assertEqual(glass.style, 0)

    def test_make_liquid_glass_vev_fallback(self):
        ak = types.SimpleNamespace(
            NSColor=_FakeColor, NSView=_FakeView, NSVisualEffectView=_FakeView,
            NSVisualEffectBlendingModeWithinWindow=1, NSVisualEffectMaterialHeaderView=6,
            NSVisualEffectStateActive=1, NSViewWidthSizable=2, NSViewHeightSizable=16,
        )
        with mock.patch.object(native_glass, 'AK', ak), mock.patch.object(native_glass, 'NSMakeRect', _Rect):
            vev, content, is_native = native_glass.make_liquid_glass_view(_Rect(0, 0, 200, 40), corner_radius=12.0)
        self.assertFalse(is_native)
        self.assertIs(vev, content)
        self.assertEqual(vev._layer.corner_radius, 12.0)
        self.assertTrue(vev._layer.masks)

    def test_make_liquid_glass_none_fallback(self):
        ak = types.SimpleNamespace(NSColor=_FakeColor, NSView=_FakeView)
        with mock.patch.object(native_glass, 'AK', ak), mock.patch.object(native_glass, 'NSMakeRect', _Rect):
            self.assertEqual(native_glass.make_liquid_glass_view(_Rect(0, 0, 100, 30)), (None, None, False))


if __name__ == '__main__':
    unittest.main()
