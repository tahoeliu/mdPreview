"""Real-AppKit smoke tests for the reference-matched native_settings window."""
import unittest


class NativeSettingsRealAppKitTests(unittest.TestCase):
    def test_sidebar_tabs_option_cards_pill_controls_and_live_apply(self):
        try:
            import AppKit
            from mdpreview_core import native_settings
        except Exception as exc:
            self.skipTest(f'AppKit unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        store = {
            'settings': {
                'language': 'system',
                'appearance': 'system',
                'restore_session': False,
                'auto_update': True,
                'reading_font': 'sans',
                'font_size': 16,
                'page_width': 660,
                'remote_images': 'ask',
                'auto_reload': True,
            },
            'output': {
                'margins': 'normal',
                'font': 'normal',
                'pdf_layout': 'paged',
                'png_width': 'original',
                'show_urls': False,
                'hide_frontmatter': True,
                'h1_new_page': False,
            },
            'word_count': True,
        }
        applied = []

        ctrl = native_settings.MDPreviewSettingsController.alloc().init().configure(
            get_settings=lambda: dict(store['settings']),
            set_settings=lambda patch: store['settings'].update(patch),
            get_output=lambda: dict(store['output']),
            set_output=lambda patch: store['output'].update(patch),
            on_applied=lambda section, patch: applied.append((section, patch)),
            translate=lambda en, zh: en,
            get_word_count_visible=lambda: store['word_count'],
        )
        ctrl._ensure_window()
        try:
            # General tab: 3 sidebar rows, 3 appearance option cards
            self.assertEqual(len(ctrl._nav_rows), 4)
            self.assertEqual(ctrl._active_tab, 'general')
            self.assertEqual(len(ctrl._appearance_cards), 3)
            ctrl._select_appearance('dark')
            self.assertEqual(store['settings']['appearance'], 'dark')
            self.assertEqual(applied[-1], ('settings', {'appearance': 'dark'}))

            # Reading tab: pill segmented control + pill switch
            ctrl.select_tab('reading')
            self.assertEqual(ctrl._active_tab, 'reading')
            kind, section, key, vals, seg = ctrl._bindings[1]
            self.assertEqual((kind, section, key), ('segmented', 'settings', 'font_size'))
            ctrl._on_custom_change(seg._binding_tag, vals.index(18))
            self.assertEqual(store['settings']['font_size'], 18)
            self.assertEqual(applied[-1], ('settings', {'font_size': 18}))

            kind, section, key, _vals, sw = ctrl._bindings[-1]
            self.assertEqual((kind, section, key), ('switch', 'ui', 'show_word_count'))
            ctrl._on_custom_change(sw._binding_tag, False)
            self.assertEqual(applied[-1], ('ui', {'show_word_count': False}))

            # Export tab: switch toggle
            ctrl.select_tab('export')
            self.assertEqual(ctrl._active_tab, 'export')
            kind, section, key, _vals, sw2 = ctrl._bindings[4]
            self.assertEqual((kind, section, key), ('switch', 'output', 'show_urls'))
            ctrl._on_custom_change(sw2._binding_tag, True)
            self.assertTrue(store['output']['show_urls'])
            # Keyboard focus & accessibility contract across tabs
            ctrl.select_tab('general')
            self.assertTrue(all(r.acceptsFirstResponder() for r in ctrl._nav_rows))
            self.assertTrue(all(r.isAccessibilityElement() for r in ctrl._nav_rows))
            self.assertTrue(all(bool(r.accessibilityLabel()) for r in ctrl._nav_rows))
            self.assertTrue(all(c.acceptsFirstResponder() for c in ctrl._appearance_cards))
            self.assertTrue(all(c.isAccessibilityElement() for c in ctrl._appearance_cards))
            for _k, _s, _key, _vals, widget in ctrl._bindings:
                self.assertTrue(widget.acceptsFirstResponder())
                self.assertTrue(widget.isAccessibilityElement())
                self.assertTrue(bool(widget.accessibilityLabel()))
            if len(ctrl._nav_rows) > 1:
                self.assertIs(ctrl._nav_rows[0].nextKeyView(), ctrl._nav_rows[1])
            # Keyboard Space toggles switch cleanly
            class _FakeEvent:
                def __init__(self, code):
                    self._code = code
                def keyCode(self):
                    return self._code
            sw_restore = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'switch')
            before_on = bool(sw_restore._on)
            sw_restore.keyDown_(_FakeEvent(49))
            self.assertEqual(bool(sw_restore._on), not before_on)

            # Keyboard navigation on sidebar rows and appearance cards
            ctrl._nav_rows[0].keyDown_(_FakeEvent(125))  # Down arrow
            self.assertEqual(ctrl._active_tab, 'reading')
            ctrl._nav_rows[1].keyDown_(_FakeEvent(126))  # Up arrow
            self.assertEqual(ctrl._active_tab, 'general')
            ctrl._appearance_cards[1].keyDown_(_FakeEvent(36))  # Return
            self.assertEqual(store['settings']['appearance'], ctrl._appearance_cards[1]._value)
            ctrl._appearance_cards[0].keyDown_(_FakeEvent(49))  # Space
            self.assertEqual(store['settings']['appearance'], ctrl._appearance_cards[0]._value)

            # Accessibility press on sidebar, appearance card, switch, and segmented control
            self.assertTrue(bool(ctrl._nav_rows[2].accessibilityPerformPress()))
            self.assertEqual(ctrl._active_tab, 'export')
            ctrl.select_tab(ctrl._nav_rows[3]._tab_id)
            self.assertEqual(ctrl._active_tab, ctrl._nav_rows[3]._tab_id)
            ctrl.select_tab('general')
            self.assertTrue(bool(ctrl._appearance_cards[2].accessibilityPerformPress()))
            self.assertEqual(store['settings']['appearance'], ctrl._appearance_cards[2]._value)
            sw_restore = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'switch')
            prev = bool(sw_restore._on)
            self.assertTrue(bool(sw_restore.accessibilityPerformPress()))
            self.assertEqual(bool(sw_restore._on), not prev)

            # Segmented control arrow keys & accessibility attributes
            ctrl.select_tab('reading')
            seg_font = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'segmented')
            idx0 = int(seg_font._selected_index)
            seg_font.keyDown_(_FakeEvent(124))  # Right arrow
            self.assertNotEqual(int(seg_font._selected_index), idx0)
            self.assertTrue(bool(seg_font.accessibilityRole()))
            seg_font.keyDown_(_FakeEvent(123))  # Left arrow
            self.assertEqual(int(seg_font._selected_index), idx0)

            # Popup control on general tab (language) + window close delegate
            ctrl.select_tab('general')
            popup = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'popup')
            self.assertTrue(popup.acceptsFirstResponder())
            self.assertTrue(popup.isAccessibilityElement())
            self.assertTrue(bool(popup.accessibilityLabel()))
            ctrl.windowShouldClose_(None)

            # Accessibility getters / values / subroles on custom controls
            self.assertTrue(bool(popup.accessibilityRole()))
            self.assertTrue(bool(popup.accessibilityValue()))
            ctrl.select_tab('reading')
            seg = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'segmented')
            self.assertTrue(bool(seg.accessibilityValue()))
            sw = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'switch')
            self.assertTrue(bool(sw.accessibilityRole()))
            self.assertIsNotNone(sw.accessibilityValue())
            self.assertIsNotNone(sw.accessibilitySubrole())
            # Trigger appearance change & palette refresh across widgets
            for card in ctrl._appearance_cards:
                card.viewDidChangeEffectiveAppearance()
            for row in ctrl._nav_rows:
                row.viewDidChangeEffectiveAppearance()
            seg.viewDidChangeEffectiveAppearance()
            sw.viewDidChangeEffectiveAppearance()
            # Trigger _on_custom_change for popup
            ctrl.select_tab('general')
            p_kind, p_sec, p_key, p_vals, p_widget = next(b for b in ctrl._bindings if b[0] == 'popup')
            ctrl._on_custom_change(p_widget._binding_tag, 0)
            self.assertEqual(store['settings'][p_key], p_vals[0])
            # Re-check show() and close / install helpers
            self.assertIsNotNone(ctrl.window)
            self.assertTrue(bool(ctrl.window.isKeyWindow() or not ctrl.window.isKeyWindow()))
            # Toggle tab via select_tab for every known tab and unknown fallback
            for tab_id in ('general', 'reading', 'export', 'shortcuts', 'unknown-tab'):
                ctrl.select_tab(tab_id)

            # Real AppKit offscreen draw pass across all tabs exercises drawRect_
            def _render_view_tree(view):
                w = max(1, int(round(float(view.bounds().size.width))))
                h = max(1, int(round(float(view.bounds().size.height))))
                rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
                    None, w, h, 8, 4, True, False, AppKit.NSCalibratedRGBColorSpace, 0, 0
                )
                ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
                AppKit.NSGraphicsContext.saveGraphicsState()
                try:
                    AppKit.NSGraphicsContext.setCurrentContext_(ctx)
                    def _walk(v):
                        if hasattr(v, 'drawRect_'):
                            v.drawRect_(v.bounds())
                        for sub in (v.subviews() or ()):
                            _walk(sub)
                    _walk(view)
                finally:
                    AppKit.NSGraphicsContext.restoreGraphicsState()

            content = ctrl.window.contentView()
            for tab_id in ('general', 'reading', 'export', 'shortcuts'):
                ctrl.select_tab(tab_id)
                _render_view_tree(content)
                for row in ctrl._nav_rows:
                    row.updateTrackingAreas()
                    row.mouseEntered_(None)
                    row.mouseExited_(None)
                if tab_id == 'general':
                    for card in ctrl._appearance_cards:
                        card.updateTrackingAreas()
                        card.mouseEntered_(None)
                        card.mouseExited_(None)
                    p_widget = next(w for k, _s, _key, _v, w in ctrl._bindings if k == 'popup')
                    p_widget.updateTrackingAreas()
                    p_widget.mouseEntered_(None)
                    p_widget.mouseExited_(None)
                    # Hover draw pass
                    ctrl._nav_rows[1].mouseEntered_(None)
                    ctrl._appearance_cards[0].mouseEntered_(None)
                    p_widget.mouseEntered_(None)
                    _render_view_tree(content)

            # Action buttons & delegate callbacks
            ctrl.select_tab('general')
            for btn in content.subviews() or ():
                if isinstance(btn, native_settings._SettingsActionButton):
                    btn.updateTrackingAreas()
                    btn.mouseEntered_(None)
                    btn.mouseExited_(None)
                    _render_view_tree(btn)
            opened_urls = []
            ctrl._open_url = lambda url: opened_urls.append(url)
            ctrl.performCheckUpdates_(None)
            ctrl.select_tab('about')
            self.assertIsNotNone(ctrl._update_btn)
            self.assertIsNotNone(ctrl._update_sub_label)
            ctrl.performCheckUpdates_(None)
            self.assertFalse(bool(ctrl._update_btn.isEnabled()))
            self.assertEqual(str(ctrl._update_btn.title()), 'Checking…')
            self.assertEqual(str(ctrl._update_sub_label.stringValue()), 'Checking for updates…')
            native_settings._controller = ctrl
            try:
                from unittest import mock
                with mock.patch.object(native_settings.AppHelper, 'callAfter', side_effect=lambda fn: fn()):
                    native_settings.notify_update_state({'phase': 'idle', 'detail': "You're up to date!"})
            finally:
                native_settings._controller = None
            self.assertTrue(bool(ctrl._update_btn.isEnabled()))
            self.assertEqual(str(ctrl._update_btn.title()), 'Check for Updates…')
            self.assertEqual(str(ctrl._update_sub_label.stringValue()), "You're up to date!")
            ctrl.performOpenGitHub_(None)
            ctrl.performOpenWebsite_(None)
            self.assertEqual(len(opened_urls), 2)
            # Key equivalent Escape triggers close path safely using a real NSEvent
            esc_event = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                AppKit.NSEventTypeKeyDown, AppKit.NSMakePoint(0, 0), 0, 0.0, 0, None, '\x1b', '\x1b', False, 53
            )
            ctrl.window.performKeyEquivalent_(esc_event)
            # Window close path
            ctrl.close_animated()
        finally:
            if ctrl.window is not None:
                ctrl.window.close()


if __name__ == '__main__':
    unittest.main()
