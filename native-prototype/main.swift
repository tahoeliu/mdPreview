import Cocoa
import WebKit

private enum Palette {
    static let canvas = adaptive(0xFFFFFF, 0x1C1C1E)
    static let inkPrimary = adaptive(0x202023, 0xF0F0F2)
    static let inkSecondary = adaptive(0x55555B, 0xB6B6BF)
    static let inkTertiary = adaptive(0x63636B, 0xA1A1AC)
    static let sidebar = adaptive(0xF3F3F5, 0x171719)
    static let elevated = adaptive(0xF5F5F7, 0x28282B)
    static let border = adaptive(0x000000, 0xFFFFFF, lightAlpha: 0.16, darkAlpha: 0.16)
    static let hover = adaptive(0x000000, 0xFFFFFF, lightAlpha: 0.08, darkAlpha: 0.08)
    static let outlineSelection = adaptive(0x191919, 0xFFFFFF, lightAlpha: 0.065, darkAlpha: 0.09)

    private static func adaptive(_ light: UInt32, _ dark: UInt32, lightAlpha: CGFloat = 1, darkAlpha: CGFloat = 1) -> NSColor {
        NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let color = isDark ? dark : light
            return NSColor(srgbRed: CGFloat(color >> 16 & 255) / 255, green: CGFloat(color >> 8 & 255) / 255,
                           blue: CGFloat(color & 255) / 255, alpha: isDark ? darkAlpha : lightAlpha)
        }
    }
}

final class NeutralSurface: NSView {
    let fill: NSColor
    let floating: Bool

    init(fill: NSColor, floating: Bool = false) {
        self.fill = fill
        self.floating = floating
        super.init(frame: .zero)
        wantsLayer = true
    }

    required init?(coder: NSCoder) { fatalError("NeutralSurface is created programmatically") }

    override var wantsUpdateLayer: Bool { true }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        needsDisplay = true
    }

    override func updateLayer() {
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer?.backgroundColor = fill.cgColor
            if floating {
                layer?.cornerRadius = 10
                layer?.borderWidth = 1 / (window?.backingScaleFactor ?? 2)
                layer?.borderColor = Palette.border.cgColor
                layer?.shadowColor = NSColor.black.cgColor
                layer?.shadowOpacity = 0.09
                layer?.shadowRadius = 12
                layer?.shadowOffset = CGSize(width: 0, height: -4)
            }
        }
    }
}

final class DocumentWebView: WKWebView {
    var onAppearanceChange: (() -> Void)?

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        onAppearanceChange?()
    }
}

final class FindButton: NSButton {
    private var hoverArea: NSTrackingArea?
    private var hovered = false {
        didSet { needsDisplay = true }
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let hoverArea { removeTrackingArea(hoverArea) }
        let area = NSTrackingArea(rect: .zero, options: [.inVisibleRect, .mouseEnteredAndExited, .activeInKeyWindow],
                                  owner: self, userInfo: nil)
        addTrackingArea(area)
        hoverArea = area
    }

    override func mouseEntered(with event: NSEvent) { hovered = true }
    override func mouseExited(with event: NSEvent) { hovered = false }

    override func draw(_ dirtyRect: NSRect) {
        if hovered && isEnabled {
            Palette.hover.setFill()
            NSBezierPath(roundedRect: bounds, xRadius: 6, yRadius: 6).fill()
        }
        super.draw(dirtyRect)
    }
}

final class OutlineCell: NSTableCellView {
    let level: Int

    init(level: Int) {
        self.level = level
        super.init(frame: .zero)
    }

    required init?(coder: NSCoder) { fatalError("Outline cells are created programmatically") }
}

final class OutlineSelectionRow: NSTableRowView {
    override var interiorBackgroundStyle: NSView.BackgroundStyle { .normal }
    override func drawSelection(in dirtyRect: NSRect) {
        Palette.outlineSelection.setFill()
        NSBezierPath(roundedRect: bounds.insetBy(dx: 8, dy: 2), xRadius: 6, yRadius: 6).fill()
    }

    override func drawBackground(in dirtyRect: NSRect) {}

    override var isSelected: Bool {
        didSet {
            guard isSelected != oldValue else { return }
            for case let cell as OutlineCell in subviews {
                guard let label = cell.textField else { continue }
                Self.update(label, level: cell.level, selected: isSelected)
            }
        }
    }

    static func update(_ label: NSTextField, level: Int, selected: Bool) {
        label.textColor = selected ? Palette.inkPrimary : (level > 2 ? Palette.inkTertiary : Palette.inkSecondary)
        label.font = .systemFont(ofSize: 13, weight: selected || level == 1 ? .medium : .regular)
    }
}

final class Prototype: NSObject, NSApplicationDelegate, NSWindowDelegate, NSToolbarDelegate, WKScriptMessageHandler,
    NSSearchFieldDelegate, NSOutlineViewDataSource, NSOutlineViewDelegate {
    private var window: NSWindow!
    private var toolbar: NSToolbar!
    private var requestedContentSize = NSSize.zero
    private var usesCompactFormatting = false
    private var sidebarTitlebarButton: NSButton?
    private let documentTitle = NSTextField(labelWithString: "")
    private var web: WKWebView!
    private let splitController = NSSplitViewController()
    private var sidebarItem: NSSplitViewItem!
    private let sidebar = NeutralSurface(fill: Palette.sidebar)
    private let windowFill = Palette.canvas
    private let outline = NSOutlineView()
    private let formatting = NSStackView()
    private let findBar = NSStackView()
    private let findSurface = NeutralSurface(fill: Palette.elevated, floating: true)
    private let style = NSPopUpButton()
    private let emphasis = NSSegmentedControl()
    private let blocks = ["p", "h1", "h2", "blockquote"]
    private var updatingOutline = false
    private var fontItems: [NSMenuItem] = []
    private var readingFont = "sans"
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
    private var onSelfTestSelection: (() -> Void)?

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
        static let format = NSToolbarItem.Identifier("format")
        static let edit = NSToolbarItem.Identifier("edit")
        static let find = NSToolbarItem.Identifier("find")
        static let share = NSToolbarItem.Identifier("share")
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        makeMenu()
        var size = NSSize(width: 1080, height: 780)
        if let value = launchValue("--size") {
            let dimensions = value.lowercased().split(separator: "x").compactMap { Double($0) }
            if dimensions.count == 2, dimensions.allSatisfy({ $0.isFinite }),
               dimensions[0] >= 700, dimensions[1] >= 520 {
                size = NSSize(width: dimensions[0], height: dimensions[1])
            }
        }
        requestedContentSize = size
        window = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "海岸步道.md"
        window.subtitle = "示例文稿 · 改动不会保存"
        window.contentMinSize = NSSize(width: 700, height: 520)
        window.tabbingMode = .disallowed
        window.toolbarStyle = .expanded
        window.titlebarSeparatorStyle = .none
        window.backgroundColor = windowFill
        if let appearance = launchValue("--appearance") {
            switch appearance.lowercased() {
            case "light": window.appearance = NSAppearance(named: .aqua)
            case "dark": window.appearance = NSAppearance(named: .darkAqua)
            default: break
            }
        }
        toolbar = NSToolbar(identifier: "PrototypeToolbar")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly

        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "document")
        let documentWeb = DocumentWebView(frame: .zero, configuration: config)
        documentWeb.onAppearanceChange = { [weak self] in self?.syncAppearance() }
        web = documentWeb
        web.setValue(false, forKey: "drawsBackground")
        web.setAccessibilityLabel("Markdown 文档")
        let resources = Bundle.main.resourceURL!
        web.loadFileURL(resources.appendingPathComponent("body.html"), allowingReadAccessTo: resources)
        makeContent()
        window.toolbar = toolbar
        window.setContentSize(requestedContentSize)
        usesCompactFormatting = window.frame.width < 900
        window.delegate = self
        window.contentView?.layoutSubtreeIfNeeded()
        splitController.splitView.setPosition(232, ofDividerAt: 0)
        window.center()
        window.makeKeyAndOrderFront(nil)
        installTitlebarControls()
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

    private func installTitlebarControls() {
        guard let zoom = window.standardWindowButton(.zoomButton),
              let frameView = window.contentView?.superview, zoom.isDescendant(of: frameView),
              let content = splitController.splitViewItems.last?.viewController.view else { return }
        let label = "显示或隐藏目录"
        let button = NSButton(image: symbolImage("sidebar.left", label), target: self, action: #selector(toggleSidebar))
        button.isBordered = false
        button.contentTintColor = .labelColor
        button.toolTip = label
        button.setAccessibilityLabel(label)
        sidebarTitlebarButton = button

        window.titleVisibility = .hidden
        documentTitle.lineBreakMode = .byTruncatingTail
        documentTitle.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        for control in [button, documentTitle] {
            control.translatesAutoresizingMaskIntoConstraints = false
            frameView.addSubview(control, positioned: .above, relativeTo: nil)
        }

        let alignWithContent = documentTitle.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 24)
        alignWithContent.priority = .defaultHigh
        NSLayoutConstraint.activate([
            button.leadingAnchor.constraint(equalTo: zoom.trailingAnchor, constant: 8),
            button.centerYAnchor.constraint(equalTo: zoom.centerYAnchor),
            button.widthAnchor.constraint(equalToConstant: 28),
            button.heightAnchor.constraint(equalToConstant: 26),
            documentTitle.centerYAnchor.constraint(equalTo: zoom.centerYAnchor),
            documentTitle.leadingAnchor.constraint(greaterThanOrEqualTo: button.trailingAnchor, constant: 16),
            documentTitle.trailingAnchor.constraint(lessThanOrEqualTo: frameView.trailingAnchor, constant: -24),
            alignWithContent
        ])
        updateDocumentTitle()
    }

    private func updateDocumentTitle() {
        let title = NSMutableAttributedString(string: window.title, attributes: [
            .font: NSFont.systemFont(ofSize: 12, weight: .semibold),
            .foregroundColor: NSColor.labelColor
        ])
        title.append(NSAttributedString(string: "  ·  " + window.subtitle, attributes: [
            .font: NSFont.systemFont(ofSize: 11),
            .foregroundColor: NSColor.secondaryLabelColor
        ]))
        documentTitle.attributedStringValue = title
    }

    func windowDidResize(_ notification: Notification) {
        let compact = window.frame.width < 900
        guard compact != usesCompactFormatting else { return }
        usesCompactFormatting = compact
        guard editing, let index = toolbar.items.firstIndex(where: { $0.itemIdentifier == Item.format }) else { return }
        toolbar.removeItem(at: index)
        toolbar.insertItem(withItemIdentifier: Item.format, at: index)
    }

    private func syncAppearance() {
        guard ready else { return }
        let isDark = web.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        invoke("setAppearance", [isDark ? "dark" : "light"])
    }

    private func launchValue(_ flag: String) -> String? {
        let arguments = CommandLine.arguments
        guard let index = arguments.firstIndex(of: flag), index + 1 < arguments.count else { return nil }
        return arguments[index + 1]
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
        edit.addItem(withTitle: "开始或结束编辑", action: #selector(toggleEdit), keyEquivalent: "e").target = self
        let view = submenu("显示")
        view.addItem(withTitle: "显示或隐藏目录", action: #selector(toggleSidebar), keyEquivalent: "0").target = self
        view.addItem(withTitle: "聚焦目录", action: #selector(focusOutline), keyEquivalent: "j").target = self
        view.addItem(.separator())
        fontItems = ["无衬线阅读字体", "衬线阅读字体"].enumerated().map { index, title in
            let item = view.addItem(withTitle: title, action: #selector(changeReadingFont(_:)), keyEquivalent: "")
            item.target = self
            item.tag = index
            item.state = index == 0 ? .on : .off
            return item
        }
    }

    @objc private func explainSample() {
        let alert = NSAlert()
        alert.messageText = "这是交互样例"
        alert.informativeText = "修改仅保留在当前窗口。此原型尚未接入文件保存，不会改动你的文档。"
        alert.addButton(withTitle: "知道了")
        alert.beginSheetModal(for: window)
    }

    private func makeContent() {
        let sidebarController = NSViewController()
        sidebar.frame = NSRect(origin: .zero, size: NSSize(width: 232, height: requestedContentSize.height))
        sidebarController.view = sidebar
        let contentController = NSViewController()
        let right = NeutralSurface(fill: windowFill)
        contentController.view = right
        splitController.splitView.isVertical = true
        splitController.splitView.dividerStyle = .thin
        sidebarItem = NSSplitViewItem(sidebarWithViewController: sidebarController)
        sidebarItem.minimumThickness = 184
        sidebarItem.maximumThickness = 280
        sidebarItem.canCollapse = true
        sidebarItem.canCollapseFromWindowResize = false
        sidebarItem.allowsFullHeightLayout = true
        sidebarItem.holdingPriority = .defaultHigh
        sidebarItem.titlebarSeparatorStyle = .none
        let contentItem = NSSplitViewItem(viewController: contentController)
        contentItem.titlebarSeparatorStyle = .line
        splitController.addSplitViewItem(sidebarItem)
        splitController.addSplitViewItem(contentItem)
        window.contentViewController = splitController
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
        findSurface.translatesAutoresizingMaskIntoConstraints = false
        findSurface.isHidden = true
        findBar.translatesAutoresizingMaskIntoConstraints = false
        right.addSubview(findSurface)
        findSurface.addSubview(findBar)
        NSLayoutConstraint.activate([
            findSurface.topAnchor.constraint(equalTo: right.safeAreaLayoutGuide.topAnchor, constant: 12),
            findSurface.trailingAnchor.constraint(equalTo: right.trailingAnchor, constant: -16),
            findSurface.widthAnchor.constraint(equalToConstant: 344),
            findSurface.heightAnchor.constraint(equalToConstant: 38),
            findBar.leadingAnchor.constraint(equalTo: findSurface.leadingAnchor, constant: 8),
            findBar.trailingAnchor.constraint(equalTo: findSurface.trailingAnchor, constant: -8),
            findBar.centerYAnchor.constraint(equalTo: findSurface.centerYAnchor)
        ])
    }

    private func makeSidebar() {
        let title = NSTextField(labelWithString: "目录")
        title.font = .systemFont(ofSize: 11, weight: .medium)
        title.textColor = Palette.inkTertiary
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("heading"))
        outline.addTableColumn(column)
        outline.outlineTableColumn = column
        outline.headerView = nil
        outline.style = .plain
        outline.rowHeight = 30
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
            title.topAnchor.constraint(equalTo: sidebar.safeAreaLayoutGuide.topAnchor, constant: 14),
            title.leadingAnchor.constraint(equalTo: sidebar.leadingAnchor, constant: 16),
            scroll.topAnchor.constraint(equalTo: title.bottomAnchor, constant: 7),
            scroll.leadingAnchor.constraint(equalTo: sidebar.leadingAnchor, constant: 7),
            scroll.trailingAnchor.constraint(equalTo: sidebar.trailingAnchor, constant: -7),
            scroll.bottomAnchor.constraint(equalTo: sidebar.bottomAnchor)
        ])
    }

    private func makeFormatting() {
        style.addItems(withTitles: ["正文", "一级标题", "二级标题", "引用"])
        style.target = self
        style.action = #selector(changeStyle(_:))
        style.bezelStyle = .accessoryBarAction
        style.setAccessibilityLabel("段落样式")
        style.widthAnchor.constraint(equalToConstant: 76).isActive = true

        let insert = NSSegmentedControl()
        configureSegments(emphasis, tracking: .selectAny, symbols: [("bold", "加粗"), ("italic", "斜体")])
        configureSegments(insert, tracking: .momentary, symbols: [
            ("link", "插入链接"), ("list.bullet", "无序列表"), ("list.number", "有序列表")
        ])
        formatting.orientation = .horizontal
        formatting.alignment = .centerY
        formatting.spacing = 10
        [style, emphasis, insert].forEach { formatting.addArrangedSubview($0) }
        formatting.setContentHuggingPriority(.required, for: .horizontal)
    }

    private func configureSegments(_ control: NSSegmentedControl, tracking: NSSegmentedControl.SwitchTracking,
                                   symbols: [(String, String)]) {
        control.segmentCount = symbols.count
        control.segmentStyle = .separated
        control.trackingMode = tracking
        control.target = self
        control.action = #selector(applySegmentFormat(_:))
        for (index, entry) in symbols.enumerated() {
            control.setImage(symbolImage(entry.0, entry.1), forSegment: index)
            control.setWidth(28, forSegment: index)
            control.setToolTip(entry.1, forSegment: index)
        }
    }

    private func makeFindBar() {
        searchField.placeholderString = "在文档中查找"
        searchField.delegate = self
        searchField.sendsSearchStringImmediately = true
        searchField.setAccessibilityLabel("在文档中查找")
        searchField.widthAnchor.constraint(equalToConstant: 186).isActive = true
        count.textColor = .secondaryLabelColor
        count.alignment = .right
        count.font = .monospacedDigitSystemFont(ofSize: 11, weight: .regular)
        count.widthAnchor.constraint(greaterThanOrEqualToConstant: 38).isActive = true
        count.lineBreakMode = .byTruncatingTail
        count.setContentHuggingPriority(.defaultLow, for: .horizontal)
        previous = findButton("chevron.up", "上一个匹配项", #selector(findPrevious))
        next = findButton("chevron.down", "下一个匹配项", #selector(findNext))
        findBar.orientation = .horizontal
        findBar.alignment = .centerY
        findBar.spacing = 4
        [searchField, count, previous!, next!, findButton("xmark", "关闭查找", #selector(closeFind))]
            .forEach { findBar.addArrangedSubview($0) }
        findBar.isHidden = true
    }

    private func symbolImage(_ symbol: String, _ label: String) -> NSImage {
        NSImage(systemSymbolName: symbol, accessibilityDescription: label)?
            .withSymbolConfiguration(.init(pointSize: 13.5, weight: .regular)) ?? NSImage()
    }

    private func findButton(_ symbol: String, _ label: String, _ action: Selector) -> NSButton {
        let button = FindButton()
        button.image = symbolImage(symbol, label)
        button.imagePosition = .imageOnly
        button.target = self
        button.action = action
        button.isBordered = false
        button.contentTintColor = .secondaryLabelColor
        button.toolTip = label
        button.setAccessibilityLabel(label)
        button.widthAnchor.constraint(equalToConstant: 24).isActive = true
        button.heightAnchor.constraint(equalToConstant: 24).isActive = true
        return button
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.sidebarTrackingSeparator, .flexibleSpace, Item.format, Item.edit, Item.find, Item.share]
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.sidebarTrackingSeparator, .flexibleSpace, Item.edit, Item.find, Item.share]
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        if id == Item.format {
            let label = "文本格式"
            let menu = makeFormatMenu(title: label)
            let item: NSToolbarItem
            if usesCompactFormatting {
                let compact = NSMenuToolbarItem(itemIdentifier: id)
                compact.image = symbolImage("textformat", label)
                compact.menu = menu
                item = compact
            } else {
                item = NSToolbarItem(itemIdentifier: id)
                item.view = formatting
            }
            item.label = label
            item.toolTip = label
            item.visibilityPriority = .standard
            let overflow = NSMenuItem(title: label, action: nil, keyEquivalent: "")
            overflow.submenu = makeFormatMenu(title: label)
            item.menuFormRepresentation = overflow
            return item
        }
        let item = NSToolbarItem(itemIdentifier: id)
        let configuration: (String, String, Selector)
        switch id {
        case Item.edit: configuration = ("square.and.pencil", "编辑", #selector(toggleEdit))
        case Item.find: configuration = ("magnifyingglass", "查找", #selector(openFind))
        case Item.share: configuration = ("square.and.arrow.up", "分享", #selector(share(_:)))
        default: return nil
        }
        let (symbol, label, action) = configuration
        if id == Item.edit {
            let button = NSButton(title: label, image: symbolImage(symbol, label), target: self, action: action)
            button.imagePosition = .imageLeading
            button.bezelStyle = .texturedRounded
            button.contentTintColor = .labelColor
            item.view = button
            item.visibilityPriority = .user
            let menuItem = NSMenuItem(title: label, action: action, keyEquivalent: "")
            menuItem.target = self
            item.menuFormRepresentation = menuItem
        } else {
            item.image = symbolImage(symbol, label)
        }
        item.label = label
        item.toolTip = label
        item.target = self
        item.action = action
        return item
    }

    private func makeFormatMenu(title: String) -> NSMenu {
        let menu = NSMenu(title: title)
        let titles = style.itemTitles + ["加粗", "斜体", "插入链接", "无序列表", "有序列表"]
        for (index, title) in titles.enumerated() {
            let item = menu.addItem(withTitle: title, action: #selector(applyToolbarMenuFormat(_:)), keyEquivalent: "")
            item.tag = index
            item.target = self
        }
        return menu
    }

    @objc private func toggleSidebar() {
        sidebarItem.isCollapsed.toggle()
    }

    @objc private func focusOutline() {
        sidebarItem.isCollapsed = false
        window.makeFirstResponder(outline)
    }

    @objc private func changeReadingFont(_ sender: NSMenuItem) {
        readingFont = sender.tag == 0 ? "sans" : "serif"
        fontItems.forEach { $0.state = $0 === sender ? .on : .off }
        if ready { invoke("setReadingFont", [readingFont]) }
    }

    @objc private func toggleEdit() {
        guard ready else { return }
        editing.toggle()
        if editing, let index = toolbar.items.firstIndex(where: { $0.itemIdentifier == Item.edit }) {
            syncSelection(bold: false, italic: false, block: "p")
            toolbar.insertItem(withItemIdentifier: Item.format, at: index)
        } else if let index = toolbar.items.firstIndex(where: { $0.itemIdentifier == Item.format }) {
            toolbar.removeItem(at: index)
        }
        updateStatus()
        if findBar.isHidden { window.makeFirstResponder(web) }
        invoke("setEditing", [editing])
        if !findBar.isHidden { performFind(backwards: false) }
    }

    @objc private func changeStyle(_ sender: NSPopUpButton) {
        guard blocks.indices.contains(sender.indexOfSelectedItem) else { return }
        let block = blocks[sender.indexOfSelectedItem]
        window.makeFirstResponder(web)
        invoke("format", ["formatBlock", block])
    }

    private func syncSelection(bold: Bool, italic: Bool, block: String) {
        emphasis.setSelected(bold, forSegment: 0)
        emphasis.setSelected(italic, forSegment: 1)
        style.selectItem(at: blocks.firstIndex(of: block.lowercased()) ?? 0)
    }

    @objc private func applySegmentFormat(_ sender: NSSegmentedControl) {
        let commands = sender === emphasis ? ["bold", "italic"] : ["createLink", "insertUnorderedList", "insertOrderedList"]
        guard commands.indices.contains(sender.selectedSegment) else { return }
        applyFormat(commands[sender.selectedSegment])
    }

    @objc private func applyToolbarMenuFormat(_ sender: NSMenuItem) {
        if blocks.indices.contains(sender.tag) {
            style.selectItem(at: sender.tag)
            changeStyle(style)
        } else {
            let commands = ["bold", "italic", "createLink", "insertUnorderedList", "insertOrderedList"]
            let index = sender.tag - blocks.count
            guard commands.indices.contains(index) else { return }
            applyFormat(commands[index])
        }
    }

    private func applyFormat(_ command: String) {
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
        updateDocumentTitle()
        if let item = toolbar.items.first(where: { $0.itemIdentifier == Item.edit }) {
            let label = editing ? "结束编辑" : "编辑"
            if let button = item.view as? NSButton {
                button.title = label
                button.image = symbolImage(editing ? "checkmark" : "square.and.pencil", label)
                button.setAccessibilityLabel(label)
                button.toolTip = label
            }
            item.label = label
            item.toolTip = label
            item.menuFormRepresentation?.title = label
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
        handleDocumentEvent(event, payload: payload)
    }

    private func handleDocumentEvent(_ event: String, payload: [String: Any]) {
        if let rows = payload["headings"] as? [[String: Any]] {
            let selectedID = outline.selectedRow >= 0 ? (outline.item(atRow: outline.selectedRow) as? Heading)?.id : nil
            updatingOutline = true
            headings = rows.compactMap { row in
                guard let id = row["id"] as? String, let text = row["text"] as? String,
                      let level = row["level"] as? Int else { return nil }
                return Heading(id: id, text: text, level: level)
            }
            outline.reloadData()
            if !headings.isEmpty {
                let row = headings.firstIndex(where: { $0.id == selectedID }) ?? 0
                outline.selectRowIndexes(IndexSet(integer: row), byExtendingSelection: false)
            }
            updatingOutline = false
        }
        switch event {
        case "ready":
            ready = true
            syncAppearance()
            if readingFont != "sans" { invoke("setReadingFont", [readingFont]) }
            startCapture()
        case "changed":
            changed = true
            updateStatus()
        case "selection":
            guard editing else { return }
            syncSelection(bold: payload["bold"] as? Bool ?? false, italic: payload["italic"] as? Bool ?? false,
                          block: payload["block"] as? String ?? "p")
            onSelfTestSelection?()
        case "activeHeading":
            guard let id = payload["id"] as? String,
                  let row = headings.firstIndex(where: { $0.id == id }), outline.selectedRow != row else { return }
            updatingOutline = true
            outline.selectRowIndexes(IndexSet(integer: row), byExtendingSelection: false)
            outline.scrollRowToVisible(row)
            updatingOutline = false
        default:
            break
        }
    }

    func outlineView(_ outline: NSOutlineView, numberOfChildrenOfItem item: Any?) -> Int { item == nil ? headings.count : 0 }

    func outlineView(_ outline: NSOutlineView, child index: Int, ofItem item: Any?) -> Any { headings[index] }

    func outlineView(_ outline: NSOutlineView, isItemExpandable item: Any) -> Bool { false }

    func outlineView(_ outline: NSOutlineView, viewFor tableColumn: NSTableColumn?, item: Any) -> NSView? {
        guard let heading = item as? Heading else { return nil }
        let label = NSTextField(labelWithString: heading.text)
        label.lineBreakMode = .byTruncatingTail
        OutlineSelectionRow.update(label, level: heading.level, selected: outline.row(forItem: heading) == outline.selectedRow)
        let cell = OutlineCell(level: heading.level)
        cell.textField = label
        label.translatesAutoresizingMaskIntoConstraints = false
        cell.addSubview(label)
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: heading.level > 2 ? 32 : 16),
            label.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -8),
            label.centerYAnchor.constraint(equalTo: cell.centerYAnchor)
        ])
        return cell
    }

    func outlineView(_ outlineView: NSOutlineView, rowViewForItem item: Any) -> NSTableRowView? { OutlineSelectionRow() }

    func outlineViewSelectionDidChange(_ notification: Notification) {
        guard !updatingOutline, outline.selectedRow >= 0,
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
        let actualContentSize = window.contentRect(forFrameRect: window.frame).size
        guard abs(actualContentSize.width - requestedContentSize.width) < 0.5,
              abs(actualContentSize.height - requestedContentSize.height) < 0.5 else {
            NSLog("Window content size %@ does not match requested %@", NSStringFromSize(actualContentSize),
                  NSStringFromSize(requestedContentSize))
            exit(1)
        }
        guard !sidebarItem.isCollapsed, !sidebar.isHiddenOrHasHiddenAncestor,
              abs(sidebar.bounds.width - 232) < 0.5,
              outline.numberOfRows > 0, let visible = outline.view(atColumn: 0, row: 0, makeIfNecessary: false),
              !visible.isHiddenOrHasHiddenAncestor, visible.visibleRect.height > 0 else {
            NSLog("Directory must open at a width of 232 pt with its first heading visible (sidebar %@, outline %@, rows %d)",
                  NSStringFromRect(sidebar.frame), NSStringFromRect(outline.visibleRect), outline.numberOfRows)
            exit(1)
        }
        guard let zoom = window.standardWindowButton(.zoomButton), let button = sidebarTitlebarButton else {
            NSLog("Traffic-light sidebar button is missing")
            exit(1)
        }
        window.contentView?.superview?.layoutSubtreeIfNeeded()
        let zoomFrame = zoom.convert(zoom.bounds, to: nil)
        let buttonFrame = button.convert(button.bounds, to: nil)
        guard abs(zoomFrame.midY - buttonFrame.midY) < 0.5,
              abs(buttonFrame.minX - zoomFrame.maxX - 8) < 0.5,
              !button.isHiddenOrHasHiddenAncestor, !button.visibleRect.isEmpty else {
            NSLog("Sidebar button %@ must sit 8 pt after the green window button %@ on the same row",
                  NSStringFromRect(buttonFrame), NSStringFromRect(zoomFrame))
            exit(1)
        }
        let initialWindow = window.frame
        let initialFrame = web.convert(web.bounds, to: window.contentView)
        func checkFrame(_ state: String) {
            window.contentView?.layoutSubtreeIfNeeded()
            let frame = web.convert(web.bounds, to: window.contentView)
            guard abs(window.frame.width - initialWindow.width) < 0.5,
                  abs(window.frame.height - initialWindow.height) < 0.5,
                  abs(frame.minX - initialFrame.minX) < 0.5,
                  abs(frame.minY - initialFrame.minY) < 0.5,
                  abs(frame.width - initialFrame.width) < 0.5,
                  abs(frame.height - initialFrame.height) < 0.5 else {
                NSLog("Window or content frame moved in %@ (window %@, web %@)", state,
                      NSStringFromRect(window.frame), NSStringFromRect(frame))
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
        if let right = findSurface.superview {
            guard right.bounds.contains(findSurface.frame), abs(findSurface.frame.width - 344) < 0.5,
                  abs(findSurface.frame.height - 38) < 0.5 else {
                NSLog("Find capsule is clipped or incorrectly sized: %@ in %@", NSStringFromRect(findSurface.frame),
                      NSStringFromRect(right.bounds))
                exit(1)
            }
        }
        guard toolbar.visibleItems?.contains(where: { $0.itemIdentifier == Item.format }) == true
                || toolbar.items.first(where: { $0.itemIdentifier == Item.format })?.menuFormRepresentation?.submenu?.items.count == 9 else {
            NSLog("Editing format controls are unavailable")
            exit(1)
        }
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
            const jump = api.jump;
            window.testOutlineJumps = 0;
            api.jump = (...args) => { window.testOutlineJumps++; return jump(...args); };
            return true;
        })()
        """
        web.evaluateJavaScript(script) { [self] value, error in
            guard value as? Bool == true, error == nil, capturesSucceeded else {
                NSLog("Native prototype self-test failed: %@", error?.localizedDescription ?? "capture failed")
                exit(1)
            }
            onSelfTestSelection = { [self] in
                guard emphasis.isSelected(forSegment: 0), style.indexOfSelectedItem == 0 else { return }
                onSelfTestSelection = nil
                let headingRow = outline.selectedRow == 0 ? 1 : 0
                guard headings.indices.contains(headingRow) else {
                    NSLog("Native prototype self-test requires at least two outline headings")
                    exit(1)
                }
                handleDocumentEvent("activeHeading", payload: ["id": headings[headingRow].id])
                guard outline.selectedRow == headingRow else {
                    NSLog("Native prototype self-test could not select the active heading")
                    exit(1)
                }
                web.evaluateJavaScript("window.testOutlineJumps") { result, error in
                    guard error == nil, result as? Int == 0 else {
                        NSLog("Native prototype self-test: scroll spy echoed a jump into the document")
                        exit(1)
                    }
                    print("Native prototype self-test passed: reading, editing, find, formatting, selection and outline sync")
                    exit(0)
                }
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
                NSLog("Native prototype self-test timed out waiting for selection state")
                exit(1)
            }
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
            NSLog("Composited window capture unavailable. No bitmap fallback: it omits the macOS sidebar. Use the authorized native screenshot tool.")
            return false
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
