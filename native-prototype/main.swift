import Cocoa
import WebKit

final class OutlineSelectionRow: NSTableRowView {
    override var interiorBackgroundStyle: NSView.BackgroundStyle { .normal }
    override func drawSelection(in dirtyRect: NSRect) {
        NSColor.unemphasizedSelectedContentBackgroundColor.setFill()
        NSBezierPath(roundedRect: bounds.insetBy(dx: 4, dy: 2), xRadius: 6, yRadius: 6).fill()
    }
}

final class Prototype: NSObject, NSApplicationDelegate, NSToolbarDelegate, WKScriptMessageHandler,
    NSSearchFieldDelegate, NSOutlineViewDataSource, NSOutlineViewDelegate, NSSplitViewDelegate {
    private var window: NSWindow!
    private var toolbar: NSToolbar!
    private var web: WKWebView!
    private let split = NSSplitView()
    private let sidebar = NSVisualEffectView()
    private let outline = NSOutlineView()
    private let formatting = NSStackView()
    private let findBar = NSStackView()
    private let findSurface = NSVisualEffectView()
    private let searchField = NSSearchField()
    private let count = NSTextField(labelWithString: "")
    private let status = NSTextField(labelWithString: "阅读")
    private var previous: NSButton!
    private var next: NSButton!
    private var ready = false
    private var editing = false
    private var changed = false
    private var captured = false
    private var findRevision = 0

    private final class Heading: NSObject {
        let id: String
        let text: String
        let level: Int

        init(id: String, text: String, level: Int) {
            self.id = id
            self.text = text
            self.level = level
        }
    }
    private var headings: [Heading] = []

    private enum Item {
        static let outline = NSToolbarItem.Identifier("outline")
        static let format = NSToolbarItem.Identifier("format")
        static let edit = NSToolbarItem.Identifier("edit")
        static let find = NSToolbarItem.Identifier("find")
        static let share = NSToolbarItem.Identifier("share")
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        makeMenu()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1080, height: 780),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "海岸步道.md"
        window.subtitle = "示例文稿 · 改动不会保存"
        window.minSize = NSSize(width: 700, height: 520)
        window.tabbingMode = .disallowed
        window.toolbarStyle = .unifiedCompact
        toolbar = NSToolbar(identifier: "PrototypeToolbar")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        window.toolbar = toolbar

        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "document")
        web = WKWebView(frame: .zero, configuration: config)
        web.setAccessibilityLabel("Markdown 文档")
        let resources = Bundle.main.resourceURL!
        web.loadFileURL(resources.appendingPathComponent("body.html"), allowingReadAccessTo: resources)
        makeContent()
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self, event.window === self.window, !self.findBar.isHidden else { return event }
            if event.keyCode == 53 {
                self.closeFind()
                return nil
            }
            if event.keyCode == 36, self.window.firstResponder === self.searchField.currentEditor() {
                self.performFind(backwards: event.modifierFlags.contains(.shift))
                return nil
            }
            return event
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    private func makeMenu() {
        let main = NSMenu()
        NSApp.mainMenu = main
        func submenu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            let menu = NSMenu(title: title)
            main.addItem(item)
            item.submenu = menu
            return menu
        }
        submenu("mdPreview").addItem(withTitle: "退出 mdPreview 原型", action: #selector(NSApplication.terminate(_:)),
                                    keyEquivalent: "q")
        let fileMenu = submenu("文件")
        fileMenu.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let save = fileMenu.addItem(withTitle: "保存…", action: #selector(explainSample), keyEquivalent: "s")
        save.target = self
        let edit = submenu("编辑")
        for (title, action, key) in [
            ("撤销", "undo:", "z"), ("剪切", "cut:", "x"), ("拷贝", "copy:", "c"),
            ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")
        ] {
            edit.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        edit.addItem(.separator())
        for (title, action, key, modifiers) in [
            ("查找", #selector(openFind), "f", NSEvent.ModifierFlags.command),
            ("查找下一个", #selector(findNext), "g", .command),
            ("查找上一个", #selector(findPrevious), "g", [.command, .shift])
        ] {
            let item = edit.addItem(withTitle: title, action: action, keyEquivalent: key)
            item.target = self
            item.keyEquivalentModifierMask = modifiers
        }
        submenu("显示").addItem(withTitle: "显示或隐藏目录", action: #selector(toggleSidebar), keyEquivalent: "0").target = self
    }

    @objc private func explainSample() {
        let alert = NSAlert()
        alert.messageText = "这是交互样例"
        alert.informativeText = "修改仅保留在当前窗口。此原型尚未接入文件保存，不会改动你的文档。"
        alert.addButton(withTitle: "知道了")
        alert.beginSheetModal(for: window)
    }

    private func makeContent() {
        let root = NSView()
        window.contentView = root
        split.translatesAutoresizingMaskIntoConstraints = false
        split.isVertical = true
        split.dividerStyle = .thin
        split.delegate = self
        root.addSubview(split)
        sidebar.material = .sidebar
        sidebar.blendingMode = .behindWindow
        let right = NSView()
        split.addArrangedSubview(sidebar)
        split.addArrangedSubview(right)
        split.setHoldingPriority(.defaultHigh, forSubviewAt: 0)
        NSLayoutConstraint.activate([
            split.topAnchor.constraint(equalTo: root.topAnchor),
            split.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            split.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            split.trailingAnchor.constraint(equalTo: root.trailingAnchor)
        ])
        makeSidebar()
        makeFormatting()
        makeFindBar()
        status.font = .systemFont(ofSize: 11)
        status.textColor = .secondaryLabelColor
        let body = NSStackView(views: [web])
        body.orientation = .vertical
        body.alignment = .width
        body.spacing = 0
        body.detachesHiddenViews = true
        body.translatesAutoresizingMaskIntoConstraints = false
        right.addSubview(body)
        NSLayoutConstraint.activate([
            body.topAnchor.constraint(equalTo: right.safeAreaLayoutGuide.topAnchor),
            body.bottomAnchor.constraint(equalTo: right.bottomAnchor),
            body.leadingAnchor.constraint(equalTo: right.leadingAnchor),
            body.trailingAnchor.constraint(equalTo: right.trailingAnchor)
        ])
        findSurface.material = .headerView
        findSurface.blendingMode = .withinWindow
        findSurface.translatesAutoresizingMaskIntoConstraints = false
        findSurface.isHidden = true
        findBar.translatesAutoresizingMaskIntoConstraints = false
        findBar.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 0)
        right.addSubview(findSurface)
        findSurface.addSubview(findBar)
        NSLayoutConstraint.activate([
            findSurface.topAnchor.constraint(equalTo: right.safeAreaLayoutGuide.topAnchor),
            findSurface.leadingAnchor.constraint(equalTo: right.leadingAnchor),
            findSurface.trailingAnchor.constraint(equalTo: right.trailingAnchor),
            findBar.leadingAnchor.constraint(equalTo: findSurface.leadingAnchor, constant: 14),
            findBar.trailingAnchor.constraint(equalTo: findSurface.trailingAnchor, constant: -14),
            findBar.topAnchor.constraint(equalTo: findSurface.topAnchor, constant: 12),
            findBar.bottomAnchor.constraint(equalTo: findSurface.bottomAnchor, constant: -10)
        ])
        root.layoutSubtreeIfNeeded()
        split.setPosition(228, ofDividerAt: 0)
    }

    private func makeSidebar() {
        let title = NSTextField(labelWithString: "目录")
        title.font = .systemFont(ofSize: 11, weight: .semibold)
        title.textColor = .secondaryLabelColor
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("heading"))
        outline.addTableColumn(column)
        outline.outlineTableColumn = column
        outline.headerView = nil
        outline.style = .sourceList
        outline.rowHeight = 28
        outline.backgroundColor = .clear
        outline.dataSource = self
        outline.delegate = self
        outline.setAccessibilityLabel("文档目录")
        let scroll = NSScrollView()
        scroll.documentView = outline
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        for view in [title, scroll] {
            view.translatesAutoresizingMaskIntoConstraints = false
            sidebar.addSubview(view)
        }
        NSLayoutConstraint.activate([
            title.topAnchor.constraint(equalTo: sidebar.safeAreaLayoutGuide.topAnchor, constant: 22),
            title.leadingAnchor.constraint(equalTo: sidebar.leadingAnchor, constant: 18),
            scroll.topAnchor.constraint(equalTo: title.bottomAnchor, constant: 7),
            scroll.leadingAnchor.constraint(equalTo: sidebar.leadingAnchor, constant: 7),
            scroll.trailingAnchor.constraint(equalTo: sidebar.trailingAnchor, constant: -7),
            scroll.bottomAnchor.constraint(equalTo: sidebar.bottomAnchor)
        ])
    }

    private func configureBar(_ bar: NSStackView, controls: [NSView]) {
        bar.orientation = .horizontal
        bar.alignment = .centerY
        bar.spacing = 8
        bar.edgeInsets = NSEdgeInsets(top: 7, left: 14, bottom: 7, right: 14)
        controls.forEach { bar.addArrangedSubview($0) }
        bar.isHidden = true
    }

    private func makeFormatting() {
        let style = NSPopUpButton()
        style.addItems(withTitles: ["正文", "一级标题", "二级标题", "引用"])
        style.target = self
        style.action = #selector(changeStyle(_:))
        style.setAccessibilityLabel("段落样式")
        style.widthAnchor.constraint(equalToConstant: 90).isActive = true
        let controls = [
            iconButton("bold", "加粗", #selector(applyFormat(_:)), tag: 0),
            iconButton("italic", "斜体", #selector(applyFormat(_:)), tag: 1),
            iconButton("link", "插入链接", #selector(applyFormat(_:)), tag: 2),
            iconButton("list.bullet", "无序列表", #selector(applyFormat(_:)), tag: 3),
            iconButton("list.number", "有序列表", #selector(applyFormat(_:)), tag: 4)
        ]
        configureBar(formatting, controls: [style] + controls)
        formatting.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 0)
        formatting.setContentHuggingPriority(.required, for: .horizontal)
    }

    private func makeFindBar() {
        searchField.placeholderString = "在文档中查找"
        searchField.delegate = self
        searchField.sendsSearchStringImmediately = true
        searchField.setAccessibilityLabel("在文档中查找")
        searchField.widthAnchor.constraint(equalToConstant: 260).isActive = true
        count.textColor = .secondaryLabelColor
        count.font = .monospacedDigitSystemFont(ofSize: 11, weight: .regular)
        previous = iconButton("chevron.up", "上一个匹配项", #selector(findPrevious))
        next = iconButton("chevron.down", "下一个匹配项", #selector(findNext))
        configureBar(findBar, controls: [NSView(), searchField, count, previous, next, iconButton("xmark", "关闭查找", #selector(closeFind))])
    }

    private func iconButton(_ symbol: String, _ label: String, _ action: Selector, tag: Int = 0) -> NSButton {
        let image = NSImage(systemSymbolName: symbol, accessibilityDescription: label) ?? NSImage()
        let button = NSButton(image: image, target: self, action: action)
        button.bezelStyle = .texturedRounded
        button.contentTintColor = .labelColor
        button.controlSize = .small
        button.toolTip = label
        button.setAccessibilityLabel(label)
        button.tag = tag
        button.setContentHuggingPriority(.required, for: .horizontal)
        return button
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [Item.outline, .flexibleSpace, Item.format, Item.edit, Item.find, Item.share]
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [Item.outline, .flexibleSpace, Item.edit, Item.find, Item.share]
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let item = NSToolbarItem(itemIdentifier: id)
        if id == Item.format {
            item.view = formatting
            item.label = "文本格式"
            return item
        }
        let configuration: (String, String, Selector)
        switch id {
        case Item.outline: configuration = ("sidebar.left", "目录", #selector(toggleSidebar))
        case Item.edit: configuration = ("square.and.pencil", "编辑", #selector(toggleEdit))
        case Item.find: configuration = ("magnifyingglass", "查找", #selector(openFind))
        case Item.share: configuration = ("square.and.arrow.up", "分享", #selector(share(_:)))
        default: return nil
        }
        let (symbol, label, action) = configuration
        if id == Item.edit {
            let button = NSButton(title: label, image: NSImage(systemSymbolName: symbol, accessibilityDescription: label)!, target: self, action: action)
            button.imagePosition = .imageLeading
            button.bezelStyle = .texturedRounded
        button.contentTintColor = .labelColor
        button.controlSize = .small
            item.view = button
        } else {
            item.image = NSImage(systemSymbolName: symbol, accessibilityDescription: label)
        }
        if id == Item.outline { item.isNavigational = true }
        item.label = label
        item.toolTip = label
        item.target = self
        item.action = action
        return item
    }

    func splitView(_ splitView: NSSplitView, constrainMinCoordinate proposed: CGFloat, ofSubviewAt index: Int) -> CGFloat { 175 }

    func splitView(_ splitView: NSSplitView, constrainMaxCoordinate proposed: CGFloat, ofSubviewAt index: Int) -> CGFloat { 300 }

    @objc private func toggleSidebar() {
        sidebar.isHidden.toggle()
        if !sidebar.isHidden { split.setPosition(228, ofDividerAt: 0) }
    }

    @objc private func toggleEdit() {
        guard ready else { return }
        editing.toggle()
        formatting.isHidden = !editing
        if editing {
            toolbar.insertItem(withItemIdentifier: Item.format, at: 2)
            toolbar.insertItem(withItemIdentifier: .space, at: 3)
        } else if let index = toolbar.items.firstIndex(where: { $0.itemIdentifier == Item.format }) {
            toolbar.removeItem(at: index)
            if let spacer = toolbar.items.firstIndex(where: { $0.itemIdentifier == .space }) { toolbar.removeItem(at: spacer) }
        }
        updateStatus()
        if findBar.isHidden { window.makeFirstResponder(web) }
        invoke("setEditing", [editing])
        if !findBar.isHidden { performFind(backwards: false) }
    }

    @objc private func changeStyle(_ sender: NSPopUpButton) {
        let block = ["p", "h1", "h2", "blockquote"][sender.indexOfSelectedItem]
        window.makeFirstResponder(web)
        invoke("format", ["formatBlock", block])
    }

    @objc private func applyFormat(_ sender: NSButton) {
        let command = ["bold", "italic", "createLink", "insertUnorderedList", "insertOrderedList"][sender.tag]
        if command == "createLink" {
            let alert = NSAlert()
            alert.messageText = "插入链接"
            alert.addButton(withTitle: "插入")
            alert.addButton(withTitle: "取消")
            let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
            input.placeholderString = "https://"
            alert.accessoryView = input
            alert.window.initialFirstResponder = input
            alert.beginSheetModal(for: window) { [weak self] response in
                guard let self else { return }
                self.window.makeFirstResponder(self.web)
                guard response == .alertFirstButtonReturn, let url = URL(string: input.stringValue),
                      ["https", "http"].contains(url.scheme?.lowercased() ?? ""), url.host != nil else { return }
                self.invoke("format", [command, url.absoluteString])
            }
        } else {
            window.makeFirstResponder(web)
            invoke("format", [command])
        }
    }

    @objc private func share(_ sender: Any?) {
        invoke("getText") { [weak self] value in
            guard let self, let text = value as? String, !text.isEmpty,
                  let view = sender as? NSView ?? self.window.contentView else { return }
            let anchor = sender is NSView ? view.bounds :
                NSRect(x: view.bounds.maxX - 40, y: view.bounds.maxY - 40, width: 20, height: 20)
            NSSharingServicePicker(items: [text]).show(relativeTo: anchor, of: view, preferredEdge: .minY)
        }
    }

    @objc private func openFind() {
        guard ready else { return }
        let wasHidden = findBar.isHidden
        findBar.isHidden = false
        findSurface.isHidden = false
        window.makeFirstResponder(searchField)
        searchField.selectText(nil)
        if wasHidden { performFind(backwards: false) }
    }

    @objc private func closeFind() {
        findRevision += 1
        findBar.isHidden = true
        findSurface.isHidden = true
        invoke("clearFind")
        window.makeFirstResponder(web)
    }

    @objc private func findNext() {
        if findBar.isHidden { openFind() } else { performFind(backwards: false) }
    }

    @objc private func findPrevious() {
        if findBar.isHidden { openFind() } else { performFind(backwards: true) }
    }

    func controlTextDidChange(_ obj: Notification) { performFind(backwards: false) }

    private func performFind(backwards: Bool) {
        findRevision += 1
        let revision = findRevision
        let query = searchField.stringValue
        if query.isEmpty {
            count.stringValue = ""
            previous.isEnabled = false
            next.isEnabled = false
            invoke("clearFind")
            return
        }
        invoke("find", [query, backwards]) { [weak self] value in
            guard let self, revision == self.findRevision, let result = value as? [String: Int],
                  let total = result["total"], let index = result["index"] else { return }
            self.count.stringValue = total > 0 ? "\(index) / \(total)" : "无匹配"
            self.previous.isEnabled = total > 0
            self.next.isEnabled = total > 0
        }
    }

    private func updateStatus() {
        let mode = editing ? "编辑" : "阅读"
        status.stringValue = changed ? "\(mode) · 未保存的更改" : mode
        window.isDocumentEdited = changed
        window.subtitle = changed ? "示例文稿 · 本次修改不会保存" : "示例文稿 · 改动不会保存"
        if let item = toolbar.items.first(where: { $0.itemIdentifier == Item.edit }) {
            let label = editing ? "结束编辑" : "编辑"
            (item.view as? NSButton)?.title = label
            item.label = label
            item.toolTip = label
        }
    }

    private func invoke(_ method: String, _ arguments: [Any] = [], completion: ((Any?) -> Void)? = nil) {
        guard let data = try? JSONSerialization.data(withJSONObject: arguments),
              let json = String(data: data, encoding: .utf8) else { return }
        web.evaluateJavaScript("window.prototype.\(method).apply(null, \(json))") { value, error in
            if let error { NSLog("Document bridge %@: %@", method, error.localizedDescription) }
            completion?(value)
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let payload = message.body as? [String: Any],
              let event = payload["event"] as? String else { return }
        if let rows = payload["headings"] as? [[String: Any]] {
            headings = rows.compactMap { row in
                guard let id = row["id"] as? String, let text = row["text"] as? String,
                      let level = row["level"] as? Int else { return nil }
                return Heading(id: id, text: text, level: level)
            }
            outline.reloadData()
            if !headings.isEmpty { outline.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false) }
        }
        if event == "ready" {
            ready = true
            startCapture()
        } else if event == "changed" {
            changed = true
            updateStatus()
        }
    }

    func outlineView(_ outline: NSOutlineView, numberOfChildrenOfItem item: Any?) -> Int { item == nil ? headings.count : 0 }

    func outlineView(_ outline: NSOutlineView, child index: Int, ofItem item: Any?) -> Any { headings[index] }

    func outlineView(_ outline: NSOutlineView, isItemExpandable item: Any) -> Bool { false }

    func outlineView(_ outline: NSOutlineView, viewFor tableColumn: NSTableColumn?, item: Any) -> NSView? {
        guard let heading = item as? Heading else { return nil }
        let label = NSTextField(labelWithString: heading.text)
        label.lineBreakMode = .byTruncatingTail
        label.font = .systemFont(ofSize: 13, weight: heading.level == 1 ? .semibold : .regular)
        label.textColor = heading.level > 2 ? .secondaryLabelColor : .labelColor
        let cell = NSTableCellView()
        cell.textField = label
        label.translatesAutoresizingMaskIntoConstraints = false
        cell.addSubview(label)
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: heading.level > 2 ? 20 : 4),
            label.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -8),
            label.centerYAnchor.constraint(equalTo: cell.centerYAnchor)
        ])
        return cell
    }

    func outlineView(_ outlineView: NSOutlineView, rowViewForItem item: Any) -> NSTableRowView? { OutlineSelectionRow() }

    func outlineViewSelectionDidChange(_ notification: Notification) {
        guard outline.selectedRow >= 0,
              let heading = outline.item(atRow: outline.selectedRow) as? Heading else { return }
        if ready { invoke("jump", [heading.id]) }
    }

    private func startCapture() {
        let args = CommandLine.arguments
        guard !captured else { return }
        captured = true
        guard let index = args.firstIndex(of: "--capture-dir"), args.indices.contains(index + 1) else {
            if args.contains("--self-test") { runSelfTest(capturesSucceeded: true) }
            return
        }
        let folder = URL(fileURLWithPath: args[index + 1], isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        } catch {
            NSLog("Cannot create capture directory: %@", error.localizedDescription)
            if args.contains("--capture-only") { exit(1) }
            return
        }
        afterSettling {
            let reading = self.capture(folder, "reading")
            self.toggleEdit()
            self.afterSettling {
                let editing = self.capture(folder, "editing")
                self.openFind()
                self.searchField.stringValue = "海岸"
                self.performFind(backwards: false)
                self.afterSettling {
                    let find = self.capture(folder, "find")
                    let capturesSucceeded = reading && editing && find
                    if args.contains("--self-test") {
                        self.runSelfTest(capturesSucceeded: capturesSucceeded)
                        return
                    }
                    if args.contains("--capture-only") { exit(capturesSucceeded ? 0 : 1) }
                    self.closeFind()
                    self.toggleEdit()
                }
            }
        }
    }

    private func runSelfTest(capturesSucceeded: Bool) {
        window.contentView?.layoutSubtreeIfNeeded()
        let initialFrame = web.convert(web.bounds, to: window.contentView)
        func checkFrame(_ state: String) {
            window.contentView?.layoutSubtreeIfNeeded()
            let frame = web.convert(web.bounds, to: window.contentView)
            guard abs(frame.minY - initialFrame.minY) < 0.5,
                  abs(frame.height - initialFrame.height) < 0.5 else {
                NSLog("Content frame moved in %@", state)
                exit(1)
            }
        }
        closeFind()
        checkFrame("close find")
        if editing { toggleEdit() }
        checkFrame("reading")
        toggleEdit()
        checkFrame("editing")
        openFind()
        checkFrame("find")
        print("Native layout self-test passed: stable content frame across reading, editing and find")
        let script = """
        (() => {
            const api = window.prototype;
            const root = document.getElementById('document');
            const assert = (condition, message) => { if (!condition) throw new Error(message); };
            const before = api.getText();
            assert(before.includes('海岸'), 'sample document unavailable');
            api.setEditing(false);
            assert(!root.isContentEditable, 'reading document is editable');
            const matches = api.find('海岸', false);
            assert(matches.total > 1 && matches.index === 1, 'find results missing');
            api.clearFind();
            assert(!root.querySelector('mark.search') && api.getText() === before, 'find changed document text');
            api.setEditing(true);
            assert(root.isContentEditable, 'edit mode did not enable editing');
            const walker = document.createTreeWalker(root.querySelector('p'), NodeFilter.SHOW_TEXT);
            const text = walker.nextNode();
            const range = document.createRange();
            range.setStart(text, 0);
            range.setEnd(text, Math.min(3, text.length));
            const selection = getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            document.dispatchEvent(new Event('selectionchange'));
            const oldBoldCount = root.querySelectorAll('b,strong').length;
            api.format('bold');
            assert(root.querySelectorAll('b,strong').length > oldBoldCount, 'bold did not update DOM');
            assert(api.getText() === before, 'format changed document text');
            return true;
        })()
        """
        web.evaluateJavaScript(script) { value, error in
            guard value as? Bool == true, error == nil, capturesSucceeded else {
                NSLog("Native prototype self-test failed: %@", error?.localizedDescription ?? "capture failed")
                exit(1)
            }
            print("Native prototype self-test passed: reading, editing, find, formatting")
            exit(0)
        }
    }

    private func afterSettling(_ action: @escaping () -> Void) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.65, execute: action)
    }

    private func capture(_ directory: URL, _ name: String) -> Bool {
        let target = directory.appendingPathComponent(name + ".png")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        process.arguments = ["-x", "-o", "-l", String(window.windowNumber), target.path]
        do {
            try process.run()
            process.waitUntilExit()
            if process.terminationStatus == 0, FileManager.default.fileExists(atPath: target.path) { return true }
            guard let frame = window.contentView?.superview ?? window.contentView,
                  let bitmap = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else { return false }
            frame.cacheDisplay(in: frame.bounds, to: bitmap)
            guard let data = bitmap.representation(using: .png, properties: [:]) else { return false }
            try data.write(to: target, options: .atomic)
            return true
        } catch {
            NSLog("Window capture failed: %@", error.localizedDescription)
            return false
        }
    }
}

let app = NSApplication.shared
let prototype = Prototype()
app.setActivationPolicy(.regular)
app.delegate = prototype
app.run()
