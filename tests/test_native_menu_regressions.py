import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mdPreview as app
try:
    import AppKit
except ImportError:
    AppKit = None


class Item:
    def __init__(self, title='', action=None, separator=False):
        self._title, self._action, self._separator = title, action, separator
        self._submenu = None
        self.represented = None
    @classmethod
    def alloc(cls): return cls()
    @classmethod
    def separatorItem(cls): return cls(separator=True)
    def initWithTitle_action_keyEquivalent_(self, title, action, key):
        self._title, self._action = title, action
        return self
    def title(self): return self._title
    def action(self): return self._action
    def submenu(self): return self._submenu
    def setSubmenu_(self, menu): self._submenu = menu
    def setTitle_(self, title): self._title = title
    def setRepresentedObject_(self, value): self.represented = value
    def isSeparatorItem(self): return self._separator
    def __getattr__(self, name):
        if name.startswith('set'): return lambda *args: None
        raise AttributeError(name)


class Menu:
    def __init__(self, title=''): self._title, self.items = title, []
    @classmethod
    def alloc(cls): return cls()
    def initWithTitle_(self, title): self._title = title; return self
    def title(self): return self._title
    def setTitle_(self, title): self._title = title
    def numberOfItems(self): return len(self.items)
    def itemAtIndex_(self, index): return self.items[index]
    def itemArray(self): return self.items[:]
    def insertItem_atIndex_(self, item, index): self.items.insert(index, item)
    def removeItemAtIndex_(self, index): self.items.pop(index)
    def addItem_(self, item): self.items.append(item)
    def removeAllItems(self): self.items.clear()
    def setDelegate_(self, delegate): self._delegate = delegate
    def delegate(self): return getattr(self, '_delegate', None)


@unittest.skipUnless(app.HAS_COCOA and AppKit, 'AppKit unavailable')
class NativeMenuRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.main = Menu()
        self.view = Menu('View')
        self.file = Menu('File')
        appmenu = Menu('Application')
        appmenu.addItem_(Item('About'))
        for menu in (appmenu, self.file, self.view):
            item = Item(menu.title())
            item.setSubmenu_(menu)
            self.main.addItem_(item)
        handler = app.ViewMenuHandler.alloc().init()
        handler._edit_menu_setup = True
        patches = [mock.patch.object(AppKit, 'NSApplication'),
                   mock.patch.object(AppKit, 'NSMenuItem', Item),
                   mock.patch.object(AppKit, 'NSMenu', Menu),
                   mock.patch.object(app, '_view_menu_handler', handler),
                   mock.patch.object(app, '_view_menu_setup', False),
                   mock.patch.object(app, '_file_menu_setup', False),
                   mock.patch.object(app, '_app_menu_setup', True),
                   mock.patch.object(app, '_recent_menu_ref', None),
                   mock.patch.object(app.AppHelper, 'callAfter', side_effect=lambda fn, *args: fn(*args)),
                   mock.patch.object(app, '_set_symbol_icon'),
                   mock.patch.object(app, '_make_md_icon', return_value=None),
                   mock.patch.object(app, '_apply_toggle_shortcut'),
                   mock.patch.object(app, 'APP_SUPPORT_DIR', str(self.root)),
                   mock.patch.object(app, 'CONFIG_FILE', str(self.root / 'config.json')),
                   mock.patch.object(app, 'LEGACY_CONFIG_FILE', str(self.root / 'legacy.json'))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        AppKit.NSApplication.sharedApplication.return_value.mainMenu.return_value = self.main

    def test_view_menu_has_no_adjacent_separators(self):
        app.setup_all_menus()
        self.assertGreater(self.view.numberOfItems(), 5)
        self.assertFalse(any(a.isSeparatorItem() and b.isSeparatorItem()
                             for a, b in zip(self.view.items, self.view.items[1:])))
        full = next(i for i, item in enumerate(self.view.items) if item.action() == 'toggleFullScreen:')
        self.assertTrue(self.view.items[full - 1].isSeparatorItem())
        self.assertTrue(self.view.items[full + 1].isSeparatorItem())
        reset = next(i for i, item in enumerate(self.view.items) if item.action() == 'resetFontSize:')
        self.assertFalse(self.view.items[reset - 1].isSeparatorItem())

    def test_recent_menu_refreshes_when_files_open(self):
        app.setup_all_menus()
        recent = next(item.submenu() for item in self.file.items if item.submenu())
        path = str(self.root / 'new.md')
        app.add_recent_file(path)
        self.assertEqual([item.represented for item in recent.items], [path])
        # Reopening also reloads recent files changed outside this menu.
        self.assertIsNotNone(recent.delegate())
        recent.delegate().menuNeedsUpdate_(recent)
        self.assertEqual([item.represented for item in recent.items], [path])

    def test_properties_use_appearance_aware_background(self):
        panel = mock.MagicMock()
        window = mock.MagicMock()
        window.alloc.return_value.initWithContentRect_styleMask_backing_defer_.return_value = panel
        color = mock.MagicMock()
        with mock.patch.object(AppKit, 'NSWindow', window), mock.patch.object(AppKit, 'NSColor', color):
            app._show_native_properties_panel()
        color.windowBackgroundColor.assert_called()
        color.whiteColor.assert_not_called()


if __name__ == '__main__': unittest.main()
