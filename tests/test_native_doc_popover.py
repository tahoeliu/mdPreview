"""Unit & real AppKit smoke tests for the titlebar document popover."""
import os
import tempfile
import unittest

import AppKit as AK
import Foundation

from mdpreview_core import native_doc_popover as dp


class RelativeRefScanTests(unittest.TestCase):
    def test_counts_relative_images_and_links_excluding_code_and_external(self):
        md = (
            '# Title\n'
            '![local](./img/photo.png)\n'
            '![nested](assets/a.jpg "cap")\n'
            '<img src="sub/pic.webp" />\n'
            '![remote](https://example.com/a.png)\n'
            '![data](data:image/png;base64,AAAA)\n'
            '[doc](./other.md)\n'
            '[anchor](#heading)\n'
            '[root](/abs/path.md)\n'
            '[web](https://example.com)\n'
            '[mail](mailto:a@b.com)\n'
            'Inline `![fake](./ignored.png)` and `[fake](./ignored.md)`\n'
            '```markdown\n'
            '![fenced](./ignored2.png)\n'
            '[fenced](./ignored2.md)\n'
            '```\n'
        )
        res = dp.scan_relative_refs(md)
        self.assertEqual(res['images'], 3)
        self.assertEqual(res['links'], 1)
        self.assertEqual(res['total'], 4)

    def test_empty_or_clean_markdown(self):
        self.assertEqual(dp.scan_relative_refs(''), {'images': 0, 'links': 0, 'total': 0})
        self.assertEqual(dp.scan_relative_refs('![x](https://a.com/x.png)'), {'images': 0, 'links': 0, 'total': 0})


class ValidateFilenameTests(unittest.TestCase):
    def test_rejects_empty_and_invalid_chars(self):
        ok, _msg, _noop = dp.validate_new_filename('')
        self.assertFalse(ok)
        for bad in ('a/b.md', 'a:b.md', '..', '.'):
            ok, _msg, _noop = dp.validate_new_filename(bad)
            self.assertFalse(ok, bad)

    def test_preserves_extension_and_detects_conflict(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = os.path.join(td, 'notes.md')
            p2 = os.path.join(td, 'other.md')
            open(p1, 'w').close()
            open(p2, 'w').close()

            ok, final, noop = dp.validate_new_filename('renamed', p1)
            self.assertTrue(ok)
            self.assertEqual(final, 'renamed.md')
            self.assertFalse(noop)

            ok, final, noop = dp.validate_new_filename('notes.md', p1)
            self.assertTrue(ok)
            self.assertTrue(noop)

            ok, _msg, _noop = dp.validate_new_filename('other', p1)
            self.assertFalse(ok)

    def test_split_filename_stem_dotfiles(self):
        self.assertEqual(dp.split_filename_stem('海岸行记.md'), ('海岸行记', '.md'))
        self.assertEqual(dp.split_filename_stem('.gitignore'), ('.gitignore', ''))


class DocPopoverAppKitTests(unittest.TestCase):
    def test_builds_normal_warning_conflict_and_untitled_states(self):
        AK.NSApplication.sharedApplication()
        state = {'path': '/tmp/notes/海岸行记.md', 'title': '海岸行记.md', 'dirty': False, 'is_untitled': False}
        ctrl = dp.MDPreviewDocPopoverController.alloc().init().configure(
            get_state=lambda: state,
            on_rename=lambda n: {'success': True, 'path': f'/tmp/notes/{n}'},
            on_move=lambda d, save_first=False: {'success': True, 'path': os.path.join(d, '海岸行记.md')},
            translate=lambda en, zh: en,
        )
        ctrl._ensure_popover()
        ctrl._state = state
        ctrl._rebuild_ui(animate=False)
        self.assertAlmostEqual(float(ctrl.popover.contentSize().width), dp.POPOVER_WIDTH, delta=0.5)
        normal_h = float(ctrl.popover.contentSize().height)
        self.assertTrue(ctrl.copy_btn.isEnabled())
        self.assertTrue(ctrl.finder_btn.isEnabled())

        # Expanded relative-links warning card grows popover height smoothly
        ctrl._pending_dest = '/tmp/archive'
        ctrl._pending_refs = {'images': 2, 'links': 1, 'total': 3}
        ctrl._pending_dirty = True
        ctrl._rebuild_ui(animate=False)
        warn_h = float(ctrl.popover.contentSize().height)
        self.assertGreater(warn_h, normal_h + 70.0)
        self.assertIsNotNone(ctrl.card_view)

        # Untitled disables Copy Path & Show in Finder
        ctrl._reset_transient()
        ctrl._state = {'path': '', 'title': 'Untitled.md', 'dirty': False, 'is_untitled': True}
        ctrl._rebuild_ui(animate=False)
        self.assertFalse(ctrl.copy_btn.isEnabled())
        self.assertFalse(ctrl.finder_btn.isEnabled())

        # Copy Path writes pasteboard and shows right-aligned Copied badge
        ctrl._state = state
        ctrl._rebuild_ui(animate=False)
        ctrl.performCopyPath_(None)
        self.assertTrue(ctrl._is_copied)
        self.assertEqual(ctrl.copy_btn._badge_text, 'Copied')
        self.assertEqual(
            str(AK.NSPasteboard.generalPasteboard().stringForType_(
                getattr(AK, 'NSPasteboardTypeString', 'public.utf8-plain-text'))),
            state['path'],
        )
        ctrl.popoverDidClose_(None)
        self.assertFalse(ctrl._is_copied)

    def test_offscreen_draw_and_hover_states_for_popover_views(self):
        AK.NSApplication.sharedApplication()
        state = {'path': '/tmp/notes/海岸行记.md', 'title': '海岸行记.md', 'dirty': False, 'is_untitled': False}
        ctrl = dp.MDPreviewDocPopoverController.alloc().init().configure(
            get_state=lambda: state,
            on_rename=lambda n: {'success': True, 'path': f'/tmp/notes/{n}'},
            on_move=lambda d, save_first=False: {'success': True, 'path': os.path.join(d, '海岸行记.md')},
            translate=lambda en, zh: en,
        )
        ctrl._ensure_popover()
        ctrl._state = state

        def _render_tree(view):
            w = max(1, int(round(float(view.bounds().size.width))))
            h = max(1, int(round(float(view.bounds().size.height))))
            rep = AK.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
                None, w, h, 8, 4, True, False, AK.NSCalibratedRGBColorSpace, 0, 0
            )
            ctx = AK.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
            AK.NSGraphicsContext.saveGraphicsState()
            try:
                AK.NSGraphicsContext.setCurrentContext_(ctx)
                def _walk(v):
                    if hasattr(v, 'drawRect_'):
                        v.drawRect_(v.bounds())
                    for sub in (v.subviews() or ()):
                        _walk(sub)
                _walk(view)
            finally:
                AK.NSGraphicsContext.restoreGraphicsState()

        def _exercise_hover(v):
            if hasattr(v, 'updateTrackingAreas'):
                v.updateTrackingAreas()
            if hasattr(v, 'mouseEntered_'):
                v.mouseEntered_(None)
            _render_tree(v)
            if hasattr(v, 'mouseExited_'):
                v.mouseExited_(None)
            for sub in (v.subviews() or ()):
                _exercise_hover(sub)

        # Normal state draw + hover pass
        ctrl._rebuild_ui(animate=False)
        _render_tree(ctrl.root_view)
        _exercise_hover(ctrl.root_view)

        # Warning card state draw pass
        ctrl._pending_dest = '/tmp/archive'
        ctrl._pending_refs = {'images': 2, 'links': 1, 'total': 3}
        ctrl._pending_dirty = True
        ctrl._rebuild_ui(animate=False)
        _render_tree(ctrl.root_view)
        _exercise_hover(ctrl.root_view)

        # Rename error + conflict state draw pass
        ctrl._reset_transient()
        ctrl._rename_error = 'Invalid name'
        ctrl._conflict_msg = 'File already exists'
        ctrl._rebuild_ui(animate=False)
        _render_tree(ctrl.root_view)

        # Untitled disabled state draw pass
        ctrl._reset_transient()
        ctrl._state = {'path': '', 'title': 'Untitled.md', 'dirty': False, 'is_untitled': True}
        ctrl._rebuild_ui(animate=False)
        _render_tree(ctrl.root_view)

    def test_rename_move_cancel_reveal_and_error_guards(self):
        AK.NSApplication.sharedApplication()
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, 'draft.md')
            with open(src, 'w', encoding='utf-8') as f:
                f.write('# Draft\n![a](./img.png)\n')
            events = []
            state = {'path': src, 'title': 'draft.md', 'dirty': False, 'is_untitled': False}
            ctrl = dp.MDPreviewDocPopoverController.alloc().init().configure(
                get_state=lambda: state,
                on_rename=lambda n: (events.append(('rename', n)), {'success': True, 'path': os.path.join(td, n)})[1],
                on_move=lambda d, save_first=False: (events.append(('move', d, save_first)), {'success': True, 'path': os.path.join(d, 'draft.md')})[1],
                on_reveal=lambda p: events.append(('reveal', p)),
                translate=lambda en, zh: en,
            )
            ctrl._ensure_popover()
            ctrl._state = state
            ctrl._rebuild_ui(animate=False)

            # Empty / invalid filename shows inline error without calling on_rename
            ctrl.name_field.setStringValue_('bad/name')
            ctrl.performApplyRename_(None)
            self.assertEqual(events, [])

            # Same filename is a no-op
            ctrl.name_field.setStringValue_('draft.md')
            ctrl.performApplyRename_(None)
            self.assertEqual(events, [])

            # Valid filename calls on_rename and updates state
            ctrl.name_field.setStringValue_('renamed')
            ctrl.performApplyRename_(None)
            self.assertEqual(events[-1], ('rename', 'renamed.md'))

            # Reveal in Finder invokes callback
            ctrl.performShowInFinder_(None)
            self.assertEqual(events[-1], ('reveal', src))

            # Confirm move with warning card and cancel move reset transient state
            dest = os.path.join(td, 'sub')
            os.makedirs(dest, exist_ok=True)
            ctrl._pending_dest = dest
            ctrl._pending_refs = {'images': 1, 'links': 0, 'total': 1}
            ctrl._pending_dirty = True
            ctrl._rebuild_ui(animate=False)
            ctrl.performCancelMove_(None)
            self.assertIsNone(ctrl._pending_dest)

            ctrl._pending_dest = dest
            ctrl._pending_refs = {'images': 1, 'links': 0, 'total': 1}
            ctrl._pending_dirty = True
            ctrl.performConfirmMove_(None)
            self.assertEqual(events[-1][0], 'move')
            self.assertEqual(events[-1][1], dest)

            # Copy path with empty path / missing state is safely ignored
            ctrl._state = {'path': '', 'title': 'Untitled.md', 'dirty': False, 'is_untitled': True}
            ctrl.performCopyPath_(None)
            ctrl.performShowInFinder_(None)

    def test_scan_relative_refs_handles_edge_cases(self):
        # Reference-style, HTML img with single quotes, Windows backslash relative path
        md = (
            '<img src=\'local/pic.png\'>\n'
            '<img src="https://example.com/r.png">\n'
            '![ok](a/b.png)\n'
            '[link](sub/doc.md#sec)\n'
            '[tel](tel:12345)\n'
            '~~~\n'
            '![fenced](no.png)\n'
            '~~~\n'
        )
        res = dp.scan_relative_refs(md)
        self.assertEqual(res['images'], 2)
        self.assertEqual(res['links'], 1)
        self.assertEqual(res['total'], 3)

    def test_evaluate_move_text_delegate_and_install_paths(self):
        AK.NSApplication.sharedApplication()
        with tempfile.TemporaryDirectory() as td:
            src_dir = os.path.join(td, 'src')
            dest_dir = os.path.join(td, 'dest')
            os.makedirs(src_dir, exist_ok=True)
            os.makedirs(dest_dir, exist_ok=True)
            src = os.path.join(src_dir, 'doc.md')
            with open(src, 'w', encoding='utf-8') as f:
                f.write('# Doc\n![img](./a.png)\n[ref](./b.md)\n')
            events = []
            state = {
                'path': src, 'title': 'doc.md', 'dirty': False, 'is_untitled': False,
                'content': '# Doc\n![img](./a.png)\n[ref](./b.md)\n',
            }
            ctrl = dp.MDPreviewDocPopoverController.alloc().init().configure(
                get_state=lambda: state,
                on_rename=lambda n: {'success': False, 'error': 'disk error'},
                on_move=lambda d, save_first=False: (events.append((d, save_first)), {'success': True, 'path': os.path.join(d, 'doc.md')})[1],
                translate=lambda en, zh: en,
            )
            ctrl._ensure_popover()
            self.assertFalse(ctrl.is_shown())
            ctrl._state = state
            ctrl._rebuild_ui(animate=False)

            # Same directory is a no-op
            ctrl._evaluate_move(src_dir)
            self.assertEqual(events, [])
            self.assertIsNone(ctrl._pending_dest)

            # Conflict in destination directory sets conflict message
            with open(os.path.join(dest_dir, 'doc.md'), 'w', encoding='utf-8') as f:
                f.write('existing')
            ctrl._evaluate_move(dest_dir)
            self.assertTrue(bool(ctrl._conflict_msg))
            os.remove(os.path.join(dest_dir, 'doc.md'))

            # Destination with relative refs enters warning card state
            ctrl._evaluate_move(dest_dir)
            self.assertEqual(ctrl._pending_dest, dest_dir)
            self.assertEqual(ctrl._pending_refs['total'], 2)

            # Dirty file without relative refs also enters confirmation state
            state['dirty'] = True
            state['content'] = '# Clean\n'
            ctrl._pending_dest = None
            ctrl.configure(
                get_state=lambda: state,
                on_rename=lambda n: {'success': False, 'error': 'disk error'},
                on_move=lambda d, save_first=False: (events.append((d, save_first)), {'success': True, 'path': os.path.join(d, 'doc.md')})[1],
                translate=lambda en, zh: en,
            )
            ctrl._evaluate_move(dest_dir)
            self.assertTrue(ctrl._pending_dirty)

            # Rename failure surfaces inline error
            ctrl._pending_dest = None
            ctrl.name_field.setStringValue_('other')
            ctrl.performApplyRename_(None)
            self.assertTrue(bool(ctrl._rename_error))

            # Text delegate callbacks: begin/change/end + Escape/Return selectors
            ctrl.controlTextDidBeginEditing_(None)
            ctrl.controlTextDidChange_(None)
            ctrl.controlTextDidEndEditing_(None)
            self.assertFalse(ctrl.control_textView_doCommandBySelector_(ctrl.name_field, None, 'unknown:'))
            self.assertTrue(ctrl.control_textView_doCommandBySelector_(ctrl.name_field, None, 'insertNewline:'))
            self.assertTrue(ctrl.control_textView_doCommandBySelector_(ctrl.name_field, None, 'cancelOperation:'))

            # Clean move executes immediately without warning card
            state['dirty'] = False
            ctrl._evaluate_move(dest_dir)
            self.assertEqual(events[-1], (dest_dir, False))

            # Module-level install helper creates controller cleanly
            from types import SimpleNamespace
            win = SimpleNamespace()
            installed = dp.install(
                win,
                get_state=lambda: state,
                on_rename=lambda n: {'success': True, 'path': src},
                on_move=lambda d, save_first=False: {'success': True, 'path': src},
                translate=lambda en, zh: en,
            )
            self.assertIsNotNone(installed)
            self.assertIs(win._native_doc_popover, installed)
            self.assertIsNone(dp.install(None, get_state=lambda: state, on_rename=lambda n: {}, on_move=lambda d: {}))

    def test_rebuild_ui_preserves_hosted_root_origin_on_second_open(self):
        AK.NSApplication.sharedApplication()
        state = {'path': '/tmp/notes/海岸行记.md', 'title': '海岸行记.md', 'dirty': False, 'is_untitled': False}
        ctrl = dp.MDPreviewDocPopoverController.alloc().init().configure(
            get_state=lambda: state,
            on_rename=lambda n: {'success': True},
            on_move=lambda d, save_first=False: {'success': True},
            translate=lambda en, zh: en,
        )
        ctrl._ensure_popover()
        ctrl._state = state
        container = AK.NSView.alloc().initWithFrame_(Foundation.NSMakeRect(0.0, 0.0, 360.0, 260.0))
        ctrl.root_view.setFrameOrigin_(Foundation.NSMakePoint(12.0, 14.0))
        container.addSubview_(ctrl.root_view)
        ctrl._rebuild_ui(animate=False)
        origin = ctrl.root_view.frame().origin
        self.assertAlmostEqual(float(origin.x), 12.0, delta=0.1)
        self.assertAlmostEqual(float(origin.y), 14.0, delta=0.1)


class RenameDocumentSafetyTests(unittest.TestCase):
    def _make_api(self, file_path):
        import mdPreview
        api = mdPreview.MarkdownAPI()
        api.file_path = file_path
        api.is_untitled = False
        return api

    def test_rejects_path_traversal_and_invalid_names(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, 'note.md')
            with open(src, 'w', encoding='utf-8') as f:
                f.write('hello')
            api = self._make_api(src)
            for bad in ('../evil.md', 'sub/file.md', 'bad:name.md', 'a\x00b.md', '..', '.', '', '   ', None):
                with self.subTest(bad=bad):
                    res = api.rename_document(bad)
                    self.assertFalse(res.get('success'))
                    self.assertTrue(os.path.exists(src))

    def test_case_only_rename_rolls_back_on_second_rename_failure(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, 'note.md')
            target = os.path.join(td, 'Note.md')
            with open(src, 'w', encoding='utf-8') as f:
                f.write('hello')
            api = self._make_api(src)
            real_rename = os.rename
            calls = []

            def flaky_rename(a, b):
                calls.append((a, b))
                if len(calls) == 2:
                    raise OSError('simulated failure on second rename')
                return real_rename(a, b)

            with patch('os.rename', side_effect=flaky_rename), \
                    patch('os.path.exists', side_effect=lambda p: True if p in (src, target) else os.path.lexists(p)), \
                    patch('os.path.samefile', return_value=True):
                res = api.rename_document('Note.md')
            self.assertFalse(res.get('success'))
            self.assertEqual(len(calls), 3)
            self.assertTrue(os.path.exists(src))


if __name__ == '__main__':
    unittest.main()
