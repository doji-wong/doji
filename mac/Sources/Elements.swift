import AppKit

/// What is in a window, by name: buttons, fields, links and text, as macOS tells screen readers. The core gives the roles the
/// names it knows from Linux (doji_linux/mac/elements.py).
final class Elements: @unchecked Sendable {
    private let windows: WindowList
    private let lock = NSLock()
    private var listed: [CGWindowID: [AXUIElement]] = [:]   // what the numbers in the last list of a window stand for
    private var order: [CGWindowID] = []
    private var woken: Set<pid_t> = []

    init(_ windows: WindowList) { self.windows = windows }

    private static let wanted = [
        kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXEnabledAttribute,
        kAXFocusedAttribute, kAXSelectedAttribute, kAXPlaceholderValueAttribute, kAXHelpAttribute, kAXChildrenAttribute,
    ]
    private static let quiet: Set<String> = ["AXGroup", "AXScrollArea", "AXSplitGroup", "AXUnknown", "AXLayoutArea", "AXLayoutItem", "AXGenericElement", "AXScrollBar", "AXSplitter", "AXValueIndicator"]
    private static let plain: Set<String> = ["AXStaticText", "AXImage", "AXHeading", "AXWebArea", "AXWindow", "AXToolbar", "AXTable", "AXOutline", "AXList"]
    private static let many: Set<String> = ["AXTable", "AXOutline", "AXList"]
    static let typing: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"]

    func tree(_ id: CGWindowID, most: Int) throws -> [String: Any] {
        guard let window = windows.element(id) else { throw No("This app doesn't tell Doji what is in its window.") }
        var (nodes, elements, cut, empty) = walk(window, most)
        // Browsers and the apps made with them keep the page to themselves until someone who needs it says so.
        let pid = window.pid
        lock.lock()
        let first = empty && Self.fromABrowser(pid) && woken.insert(pid).inserted
        lock.unlock()
        if first {
            let app = AXUIElement.app(pid)
            if !app.set("AXManualAccessibility", kCFBooleanTrue) { app.set("AXEnhancedUserInterface", kCFBooleanTrue) }
            let until = Date().addingTimeInterval(1.5)
            while empty, Date() < until { usleep(150_000); (nodes, elements, cut, empty) = walk(window, most) }
        }
        lock.lock()
        listed[id] = elements
        order.removeAll { $0 == id }
        order.append(id)
        if order.count > 8 { listed[order.removeFirst()] = nil }
        lock.unlock()
        return ["nodes": nodes, "cut": cut]
    }

    private static func fromABrowser(_ pid: pid_t) -> Bool {
        guard let place = NSRunningApplication(processIdentifier: pid)?.bundleURL?.appendingPathComponent("Contents/Frameworks") else { return false }
        let parts = (try? FileManager.default.contentsOfDirectory(atPath: place.path)) ?? []
        return parts.contains { $0.hasSuffix(" Framework.framework") || $0.contains("Chromium") }   // "Electron Framework", "Google Chrome Framework"
    }

    /// Puts words where the caret is, without macOS correcting them. Only where that surely works: the text areas of Mac apps,
    /// which are also the ones that correct. False: type it with keys.
    func insert(_ text: String) -> Bool {
        guard let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier, let element = AXUIElement.app(pid).element(kAXFocusedUIElementAttribute),
              element.get(kAXRoleAttribute) as? String == "AXTextArea" else { return false }
        var settable = DarwinBoolean(false)
        guard AXUIElementIsAttributeSettable(element, kAXSelectedTextAttribute as CFString, &settable) == .success, settable.boolValue else { return false }
        func caret() -> CFRange? {
            var range = CFRange()
            guard let value = element.get(kAXSelectedTextRangeAttribute), CFGetTypeID(value) == AXValueGetTypeID(), AXValueGetValue(value as! AXValue, .cfRange, &range) else { return nil }
            return range
        }
        guard let before = caret(), element.set(kAXSelectedTextAttribute, text as CFString), let after = caret() else { return false }
        return after.location == before.location + text.utf16.count
    }

    private func walk(_ window: AXUIElement, _ most: Int) -> ([[String: Any]], [AXUIElement], Bool, Bool) {
        var nodes: [[String: Any]] = [], elements: [AXUIElement] = [], waiting: [(AXUIElement, Int)] = [(window, 0)]
        var pages = 0, inPages = 0, hasMost = false, cut = false
        let until = Date().addingTimeInterval(2.5)
        while let (element, depth) = waiting.popLast() {
            if nodes.count >= most || Date() > until { cut = true; break }
            var a = element.get(Self.wanted)
            let role = a.string(kAXRoleAttribute), children = a[kAXChildrenAttribute] as? [AXUIElement] ?? []
            if role == "AXWebArea" { pages += 1; inPages += children.count }
            if depth < 40 {
                // A list of thousands: only the rows that can be seen.
                let rows = Self.many.contains(role) && children.count > 60 ? (element.get(kAXVisibleRowsAttribute) ?? element.get(kAXVisibleChildrenAttribute)) as? [AXUIElement] : nil
                for child in (rows ?? children).prefix(200).reversed() { waiting.append((child, depth + 1)) }
            }
            let secret = a.string(kAXSubroleAttribute) == kAXSecureTextFieldSubrole
            if secret { a[kAXValueAttribute] = nil }
            let value = Self.words(a[kAXValueAttribute]), name = Self.name(a, value)
            if Self.quiet.contains(role), name.isEmpty { continue }
            if role == "AXStaticText", name.isEmpty { continue }
            var actions: CFArray?
            if !Self.plain.contains(role) { AXUIElementCopyActionNames(element, &actions) }
            let can = (actions as? [String] ?? []).filter { !$0.hasPrefix("Name:") && $0 != "AXScrollToVisible" }
            var flags: [String] = []
            for (flag, on) in [("focused", a.yes(kAXFocusedAttribute)), ("selected", a.yes(kAXSelectedAttribute)), ("editable", Self.typing.contains(role)),
                               ("enabled", a[kAXEnabledAttribute] as? Bool ?? true), ("actionable", !can.isEmpty)] where on { flags.append(flag) }
            var node: [String: Any] = ["role": role, "subrole": a.string(kAXSubroleAttribute), "name": name, "flags": flags, "actions": can]
            if !value.isEmpty, value != name { node["value"] = String(value.prefix(200)); node["length"] = value.count }
            if let box = a.frame, box.width > 0, box.height > 0 { node["box"] = [box.minX, box.minY, box.width, box.height] }
            nodes.append(node)
            elements.append(element)
            hasMost = hasMost || inPages > 0
        }
        // No page at all, or one that says nothing: perhaps it isn't awake yet.
        return (nodes, elements, cut, pages > 0 ? !hasMost : nodes.count < 12)
    }

    private static func words(_ value: CFTypeRef?) -> String {
        guard let value else { return "" }
        if let text = value as? String { return text }
        if let number = value as? NSNumber { return number.stringValue }
        return ""
    }
    private static func name(_ a: [String: CFTypeRef], _ value: String) -> String {
        for name in [a.string(kAXTitleAttribute), a.string(kAXDescriptionAttribute)] where !name.isEmpty { return name }
        if a.string(kAXRoleAttribute) == "AXStaticText" { return String(value.prefix(400)) }
        for name in [a.string(kAXPlaceholderValueAttribute), a.string(kAXHelpAttribute)] where !name.isEmpty { return name }
        return ""
    }

    private func brief(_ element: AXUIElement) -> [String: Any] {
        var a = element.get([kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPlaceholderValueAttribute, kAXHelpAttribute])
        if a.string(kAXSubroleAttribute) == kAXSecureTextFieldSubrole { a[kAXValueAttribute] = nil }
        return ["role": a.string(kAXRoleAttribute), "subrole": a.string(kAXSubroleAttribute), "name": Self.name(a, Self.words(a[kAXValueAttribute]))]
    }

    private static let pressed: Set<String> = ["AXButton", "AXMenuItem", "AXLink", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXMenuButton"]
    /// What a click at this place would press. The words on a button are an element of their own.
    func at(_ pid: pid_t, _ point: CGPoint) -> [String: Any] {
        var found: AXUIElement?
        guard AXUIElementCopyElementAtPosition(AXUIElement.app(pid), Float(point.x), Float(point.y), &found) == .success, let found else { return [:] }
        let this = brief(found)
        var up: AXUIElement? = found
        for _ in 0..<5 {
            guard let one = up else { break }
            if Self.pressed.contains(one.get(kAXRoleAttribute) as? String ?? "") {
                var button = brief(one)
                if button.text("name").isEmpty { button["name"] = this["name"] }
                return button
            }
            up = one.element(kAXParentAttribute)
        }
        return this
    }

    func focused(_ pid: pid_t) -> [String: Any] {
        guard let element = AXUIElement.app(pid).element(kAXFocusedUIElementAttribute) else { return [:] }
        var said = brief(element), settable = DarwinBoolean(false)
        AXUIElementIsAttributeSettable(element, kAXValueAttribute as CFString, &settable)
        let role = said.text("role")
        // Pages have boxes to type in that aren't called a field.
        said["typing"] = Self.typing.contains(role) || (settable.boolValue && element.get(kAXSelectedTextRangeAttribute) != nil)
        return said
    }

    /// The text the user has highlighted, in the app in front.
    func selected() -> [String: Any] {
        guard let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier, let element = AXUIElement.app(pid).element(kAXFocusedUIElementAttribute),
              element.get(kAXSubroleAttribute) as? String != kAXSecureTextFieldSubrole else { return ["text": ""] }
        return ["text": element.get(kAXSelectedTextAttribute) as? String ?? ""]
    }

    private func element(_ id: CGWindowID, _ index: Int) -> AXUIElement? {
        lock.lock()
        defer { lock.unlock() }
        guard let all = listed[id], all.indices.contains(index) else { return nil }
        return all[index]
    }
    private func sure(_ id: CGWindowID, _ index: Int) throws -> AXUIElement {
        guard let one = element(id, index) else { throw No("Element \(index) isn't in the last list of this window. Call get_window_state again.") }
        return one
    }

    /// It may have moved since it was listed.
    func frame(_ id: CGWindowID, _ index: Int) -> [String: Any] {
        guard let box = element(id, index)?.get([kAXPositionAttribute, kAXSizeAttribute]).frame, box.width > 0, box.height > 0 else { return [:] }
        return ["box": [box.minX, box.minY, box.width, box.height]]
    }

    func press(_ id: CGWindowID, _ index: Int, _ wanted: String) throws -> [String: Any] {
        let one = try sure(id, index)
        var names: CFArray?
        AXUIElementCopyActionNames(one, &names)
        let all = names as? [String] ?? []
        let asked = wanted.lowercased().replacingOccurrences(of: " ", with: "")
        let name = asked.isEmpty ? (all.contains(kAXPressAction) ? kAXPressAction : all.first) : all.first { $0.lowercased() == asked || $0.lowercased() == "ax" + asked } ?? all.first { $0.lowercased().contains(asked) }
        guard let name else { throw No(asked.isEmpty ? "Nothing can be done with this element." : "This element can't “\(wanted)”. It can: \(all.joined(separator: ", ")).") }
        return ["ok": one.act(name), "action": name]
    }

    func set(_ id: CGWindowID, _ index: Int, _ value: String) throws -> [String: Any] {
        let one = try sure(id, index)
        let number = (one.get(kAXValueAttribute) as? NSNumber) != nil ? Double(value) : nil
        return ["ok": one.set(kAXValueAttribute, number.map { $0 as CFNumber } ?? value as CFString)]
    }
}
