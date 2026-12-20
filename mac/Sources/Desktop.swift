import AppKit
import ImageIO
import ScreenCaptureKit

// Windows, screens and pictures of them. All places are in points from the top left of the first screen, as the mouse counts.

/// Which window an element is. Apple has no public call for this; window managers have used this one for many years.
@_silgen_name("_AXUIElementGetWindow") private func windowNumber(_ element: AXUIElement, _ number: UnsafeMutablePointer<CGWindowID>) -> AXError

extension AXUIElement {
    static func app(_ pid: pid_t, timeout: Float = 0.5) -> AXUIElement {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, timeout)   // an app that hangs must not take Doji along
        return app
    }
    func get(_ name: String) -> CFTypeRef? {
        var value: CFTypeRef?
        return AXUIElementCopyAttributeValue(self, name as CFString, &value) == .success ? value : nil
    }
    func get(_ names: [String]) -> [String: CFTypeRef] {
        var values: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(self, names as CFArray, [], &values) == .success, let values = values as? [CFTypeRef] else { return [:] }
        var found: [String: CFTypeRef] = [:]
        for (name, value) in zip(names, values) where CFGetTypeID(value) != CFNullGetTypeID() {
            if CFGetTypeID(value) == AXValueGetTypeID(), AXValueGetType(value as! AXValue) == .axError { continue }   // it has none of this
            found[name] = value
        }
        return found
    }
    func element(_ name: String) -> AXUIElement? { get(name).flatMap { CFGetTypeID($0) == AXUIElementGetTypeID() ? ($0 as! AXUIElement) : nil } }
    @discardableResult func set(_ name: String, _ value: CFTypeRef) -> Bool { AXUIElementSetAttributeValue(self, name as CFString, value) == .success }
    @discardableResult func act(_ name: String) -> Bool { AXUIElementPerformAction(self, name as CFString) == .success }
    var number: CGWindowID { var id: CGWindowID = 0; return windowNumber(self, &id) == .success ? id : 0 }
    var pid: pid_t { var pid: pid_t = 0; AXUIElementGetPid(self, &pid); return pid }
}

extension Dictionary where Key == String, Value == CFTypeRef {
    func string(_ name: String) -> String { (self[name] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "" }
    func yes(_ name: String) -> Bool { self[name] as? Bool ?? false }
    var frame: CGRect? {
        var at = CGPoint.zero, size = CGSize.zero
        guard let one = self[kAXPositionAttribute], let two = self[kAXSizeAttribute], CFGetTypeID(one) == AXValueGetTypeID(), CFGetTypeID(two) == AXValueGetTypeID(),
              AXValueGetValue(one as! AXValue, .cgPoint, &at), AXValueGetValue(two as! AXValue, .cgSize, &size) else { return nil }
        return CGRect(origin: at, size: size)
    }
}

enum Screens {
    static func all() -> [[String: Any]] {
        onMain {
            let top = NSScreen.screens.first?.frame.maxY ?? 0, front = NSScreen.main
            return NSScreen.screens.map { screen in
                let all = screen.frame, free = screen.visibleFrame, scale = screen.backingScaleFactor
                let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.intValue ?? 0
                return [
                    "id": id, "name": screen.localizedName, "x": all.minX, "y": top - all.maxY, "width": all.width * scale, "height": all.height * scale, "scale": scale,
                    "focused": screen == front, "free": [free.minX, top - free.maxY, free.width, free.height],
                ]
            }
        }
    }
    static var locked: Bool { (CGSessionCopyCurrentDictionary() as? [String: Any])?["CGSSessionScreenIsLocked"] as? Bool ?? false }
}

func onMain<T>(_ work: @MainActor () -> T) -> T {
    Thread.isMainThread ? MainActor.assumeIsolated(work) : DispatchQueue.main.sync { MainActor.assumeIsolated(work) }
}

final class WindowList: @unchecked Sendable {
    private let lock = NSLock()
    private var known: [CGWindowID: AXUIElement] = [:]
    private static let mine = ProcessInfo.processInfo.processIdentifier

    /// What is on the screen now, the front one first: apps' windows, and above them menus and such.
    private static func shown() -> [[String: Any]] {
        CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    }
    /// The windows on the screen and where each is, to see whether one moved, opened or closed.
    static var places: [CGWindowID: CGRect] {
        Dictionary(shown().filter { level($0) == 0 && owner($0) != mine && seen($0) }.map { (number($0), box($0)) }, uniquingKeysWith: { one, _ in one })
    }
    /// Every window there is, on other Spaces too, and the highest number so far, for noticing that one opened. It asks macOS
    /// and not the apps, so it costs next to nothing.
    static func every() -> [String: Any] {
        let all = CGWindowListCopyWindowInfo([.optionAll], kCGNullWindowID) as? [[String: Any]] ?? []
        let windows = all.filter { level($0) == 0 && owner($0) != mine && seen($0) && box($0).width > 80 && box($0).height > 80 }
        return ["newest": Int(all.map(number).max() ?? 0), "windows": windows.map { one -> [String: Any] in
            ["number": Int(number(one)), "class": plain(one[kCGWindowOwnerName as String] as? String ?? ""), "title": one[kCGWindowName as String] as? String ?? "",
             "shown": one[kCGWindowIsOnscreen as String] as? Bool ?? false]
        }]
    }
    private static func level(_ one: [String: Any]) -> Int { (one[kCGWindowLayer as String] as? Int) ?? 0 }
    private static func owner(_ one: [String: Any]) -> pid_t { pid_t((one[kCGWindowOwnerPID as String] as? Int) ?? 0) }
    private static func number(_ one: [String: Any]) -> CGWindowID { CGWindowID((one[kCGWindowNumber as String] as? Int) ?? 0) }
    private static func box(_ one: [String: Any]) -> CGRect { (one[kCGWindowBounds as String] as? NSDictionary).flatMap { CGRect(dictionaryRepresentation: $0) } ?? .zero }
    private static func seen(_ one: [String: Any]) -> Bool { ((one[kCGWindowAlpha as String] as? Double) ?? 1) > 0.05 }

    /// PIDs that have at least one normal/floating window anywhere (including minimized/hidden), so 0-window apps need no AX IPC.
    private static func windowOwners() -> Set<pid_t> {
        let all = CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
        var pids: Set<pid_t> = []
        for one in all {
            let lvl = level(one), pid = owner(one)
            if pid != mine, lvl >= 0, lvl <= 8, box(one).width > 1, box(one).height > 1 {
                pids.insert(pid)
            }
        }
        return pids
    }

    /// Windows and menus from a single on-screen WindowServer snapshot.
    func snapshot() -> [String: Any] {
        let raw = Self.shown()
        return ["windows": list(from: raw), "menus": menus(from: raw)]
    }

    /// Every window of the user's apps on this Space, and the minimized ones. macOS tells nobody about other Spaces.
    func list() -> [[String: Any]] {
        list(from: Self.shown())
    }

    private func list(from raw: [[String: Any]]) -> [[String: Any]] {
        let order = raw.filter { Self.level($0) == 0 && Self.owner($0) != Self.mine && Self.seen($0) }
        let place = Dictionary(order.enumerated().map { (Self.number($1), $0) }, uniquingKeysWith: { one, _ in one })
        let owners = Set(order.map(Self.owner))
        let anyOwners = Self.windowOwners()
        let front = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
        let apps = NSWorkspace.shared.runningApplications.filter {
            let pid = $0.processIdentifier
            return pid != Self.mine && (owners.contains(pid) || pid == front || ($0.activationPolicy == .regular && anyOwners.contains(pid)))
        }
        var found = [[[String: Any]]](repeating: [], count: apps.count), elements: [CGWindowID: AXUIElement] = [:]
        let adding = NSLock()
        DispatchQueue.concurrentPerform(iterations: apps.count) { i in
            let app = apps[i], pid = app.processIdentifier
            let onScreen = owners.contains(pid) || pid == front
            let element = AXUIElement.app(pid, timeout: onScreen ? 0.5 : 0.15)
            let windows = element.get(kAXWindowsAttribute) as? [AXUIElement] ?? []
            let focused = pid == front ? (element.element(kAXFocusedWindowAttribute) ?? element.element(kAXMainWindowAttribute))?.number ?? 0 : 0
            let named = Self.name(app), file = app.bundleURL?.deletingPathExtension().lastPathComponent ?? named
            var mine: [[String: Any]] = [], its: [(CGWindowID, AXUIElement)] = []
            for window in windows {
                let a = window.get([kAXRoleAttribute, kAXTitleAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXMinimizedAttribute, "AXFullScreen"])
                let id = window.number
                guard id != 0, a.string(kAXRoleAttribute) == kAXWindowRole, let box = a.frame, box.width > 1, box.height > 1 else { continue }
                let small = a.yes(kAXMinimizedAttribute) || app.isHidden
                its.append((id, window))
                mine.append(Self.describe(id, pid, named, file, a.string(kAXTitleAttribute), box, visible: place[id] != nil && !small, small: small,
                                          full: a.yes("AXFullScreen"), z: place[id] ?? 9000 + i, focused: id == focused))
            }
            // Some apps tell nothing about their windows. They are still there.
            for one in order where Self.owner(one) == pid && !its.contains(where: { $0.0 == Self.number(one) }) {
                let box = Self.box(one)
                guard app.activationPolicy == .regular, box.width > 80, box.height > 80 else { continue }
                let id = Self.number(one)
                mine.append(Self.describe(id, pid, named, file, one[kCGWindowName as String] as? String ?? "", box, visible: true, small: false,
                                          full: false, z: place[id] ?? 9000, focused: id == focused))
            }
            adding.lock()
            found[i] = mine
            for (id, window) in its { elements[id] = window }
            adding.unlock()
        }
        lock.lock(); known = elements; lock.unlock()
        return found.flatMap { $0 }.sorted { ($0["focusHistoryID"] as? Int ?? 0) < ($1["focusHistoryID"] as? Int ?? 0) }
    }

    /// The form of one of Hyprland's clients (linux/hyprland.py), so everything above it stays the same.
    private static func describe(_ id: CGWindowID, _ pid: pid_t, _ app: String, _ file: String, _ title: String, _ box: CGRect, visible: Bool, small: Bool,
                                 full: Bool, z: Int, focused: Bool) -> [String: Any] {
        [
            "address": "0x" + String(id, radix: 16), "stableId": String(id), "class": app, "initialClass": file, "title": title, "pid": Int(pid),
            "at": [Int(box.minX.rounded()), Int(box.minY.rounded())], "size": [Int(box.width.rounded()), Int(box.height.rounded())], "mapped": true,
            "visible": visible, "hidden": small, "floating": true, "fullscreen": full ? 1 : 0, "focusHistoryID": z, "onTop": -z, "focused": focused,
        ]
    }

    private static func name(_ app: NSRunningApplication) -> String {
        plain(app.localizedName ?? app.bundleURL?.deletingPathExtension().lastPathComponent ?? "App")
    }
    /// WhatsApp's name begins with a letter nobody sees.
    private static func plain(_ name: String) -> String {
        String(name.unicodeScalars.filter { !$0.properties.isDefaultIgnorableCodePoint && $0.properties.generalCategory != .control })
    }

    /// Open menus, Spotlight, and macOS asking for a password: above the windows, and no window themselves.
    func menus() -> [String] {
        menus(from: Self.shown())
    }

    private func menus(from raw: [[String: Any]]) -> [String] {
        raw.compactMap { one in
            guard Self.owner(one) != Self.mine, Self.seen(one), Self.box(one).width > 20, Self.box(one).height > 20 else { return nil }
            let owner = one[kCGWindowOwnerName as String] as? String ?? ""
            if ["SecurityAgent", "coreautha", "LocalAuthenticationRemoteService", "universalAccessAuthWarn"].contains(owner) { return "askpass " + owner }
            if Self.level(one) == Int(CGWindowLevelForKey(.statusWindow)) && Self.box(one).height < 50 { return nil }   // an icon in the menu bar
            if owner == "Spotlight" { return owner }
            return Self.level(one) == Int(CGWindowLevelForKey(.popUpMenuWindow)) ? "menu of " + owner : nil
        }
    }

    func element(_ id: CGWindowID) -> AXUIElement? {
        lock.lock()
        let one = known[id]
        lock.unlock()
        if let one { return one }
        _ = list()
        lock.lock()
        defer { lock.unlock() }
        return known[id]
    }
    private func sure(_ id: CGWindowID) throws -> AXUIElement {
        guard let one = element(id) else { throw No("That window is gone, or its app doesn't let Doji use it.") }
        return one
    }

    func focus(_ id: CGWindowID) throws {
        let window = try sure(id), pid = window.pid, app = AXUIElement.app(pid)
        let running = NSRunningApplication(processIdentifier: pid)
        if running?.isHidden == true { running?.unhide() }
        if window.get(kAXMinimizedAttribute) as? Bool == true { window.set(kAXMinimizedAttribute, kCFBooleanFalse) }
        window.set(kAXMainAttribute, kCFBooleanTrue)
        window.act(kAXRaiseAction)
        if !app.set(kAXFrontmostAttribute, kCFBooleanTrue) { running?.activate() }
        let until = Date().addingTimeInterval(0.7)
        while Date() < until {
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid, app.element(kAXFocusedWindowAttribute)?.number == id { return }
            usleep(15_000)
        }
    }

    func place(_ id: CGWindowID, _ box: CGRect) throws {
        let window = try sure(id)
        var at = box.origin, size = box.size
        guard let place = AXValueCreate(.cgPoint, &at), let wide = AXValueCreate(.cgSize, &size) else { return }
        func here() -> CGRect {
            var at = CGPoint.zero, size = CGSize.zero
            if let value = window.get(kAXPositionAttribute), CFGetTypeID(value) == AXValueGetTypeID() { AXValueGetValue(value as! AXValue, .cgPoint, &at) }
            if let value = window.get(kAXSizeAttribute), CFGetTypeID(value) == AXValueGetTypeID() { AXValueGetValue(value as! AXValue, .cgSize, &size) }
            return CGRect(origin: at, size: size)
        }
        func near(_ a: CGRect, _ b: CGRect) -> Bool { abs(a.minX - b.minX) < 2 && abs(a.minY - b.minY) < 2 && abs(a.width - b.width) < 2 && abs(a.height - b.height) < 2 }
        // An app says yes and does nothing while its window is still opening, so look, and ask again.
        let before = here()
        for _ in 0..<5 {
            // The size first and last: a window near the edge may not grow before it has moved.
            window.set(kAXSizeAttribute, wide)
            window.set(kAXPositionAttribute, place)
            window.set(kAXSizeAttribute, wide)
            usleep(60_000)
            if near(here(), box) { return }
        }
        if near(here(), before) { throw No("This window can't be moved.") }
    }

    func close(_ id: CGWindowID) throws {
        guard let button = try sure(id).element(kAXCloseButtonAttribute), button.act(kAXPressAction) else { throw No("This window has no close button that works.") }
    }

    func fullscreen(_ id: CGWindowID, _ on: Bool?) throws {
        let window = try sure(id), now = window.get("AXFullScreen") as? Bool ?? false
        guard window.set("AXFullScreen", (on ?? !now) as CFBoolean) else { throw No("This window can't fill the screen.") }
    }
}

/// Pictures of one window, or of a part of the screen with Doji's own pill left out.
final class Camera: @unchecked Sendable {
    private let lock = NSLock()
    private var stuck = false
    private var cachedArea: (content: SCShareableContent, at: Date)?
    private var cachedWindows: (content: SCShareableContent, at: Date)?
    private static let contentCacheTTL: TimeInterval = 5.0

    func take(_ a: [String: Any]) throws -> [String: Any] {
        let box = a.box, scale = a.number("scale"), id = a.id("window"), path = a.text("path")
        let wide = Int((box.width * scale).rounded()), high = Int((box.height * scale).rounded())
        guard wide > 0, high > 0, wide < 20000, high < 20000, !path.isEmpty else { throw No("That is no size for a picture.") }
        let image = try asked(id, box, scale, wide, high) ?? Self.older(id, box, wide, high)
        guard let to = CGImageDestinationCreateWithURL(URL(fileURLWithPath: path) as CFURL, "public.jpeg" as CFString, 1, nil) else { throw No("The picture can't be saved.") }
        CGImageDestinationAddImage(to, image, [kCGImageDestinationLossyCompressionQuality: 0.82] as CFDictionary)
        guard CGImageDestinationFinalize(to) else { throw No("The picture can't be saved.") }
        return ["ok": true, "width": image.width, "height": image.height]
    }

    /// Nothing when macOS doesn't answer. That happens when its sound service hangs, which it asks for the time. A question that
    /// hangs keeps a thread for good, so there is never a second one.
    private func asked(_ id: CGWindowID, _ box: CGRect, _ scale: Double, _ wide: Int, _ high: Int) throws -> CGImage? {
        lock.lock()
        let wait = !stuck
        lock.unlock()
        guard wait else { return nil }
        let done = DispatchSemaphore(value: 0), answer = Answer()
        Task.detached { [self] in
            do { answer.result = .success(try await id != 0 ? window(id, wide, high) : area(box, scale, wide, high)) } catch { answer.result = .failure(error) }
            lock.withLock { stuck = false }
            done.signal()
        }
        guard done.wait(timeout: .now() + 3) == .success else {
            lock.lock()
            if answer.result == nil { stuck = true }
            lock.unlock()
            return nil
        }
        return try answer.result?.get()
    }
    private final class Answer: @unchecked Sendable { var result: Result<CGImage, Error>? }

    /// The way from before ScreenCaptureKit. Apple took it out of its tools but not out of macOS.
    private static func older(_ id: CGWindowID, _ box: CGRect, _ wide: Int, _ high: Int) throws -> CGImage {
        typealias Make = @convention(c) (CGRect, CFArray, UInt32) -> Unmanaged<CGImage>?
        guard let found = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreateImageFromArray") else { throw No("macOS didn't give a picture in time.") }
        let all = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []
        let mine = Int(ProcessInfo.processInfo.processIdentifier)
        let numbers = id != 0 ? [Int(id)] : all.filter { $0[kCGWindowOwnerPID as String] as? Int != mine }.compactMap { $0[kCGWindowNumber as String] as? Int }
        var pointers = numbers.map { UnsafeRawPointer(bitPattern: $0) }
        let boundsIgnoreFraming: UInt32 = 1
        guard let list = CFArrayCreate(nil, &pointers, pointers.count, nil),
              let image = unsafeBitCast(found, to: Make.self)(id != 0 ? .null : box, list, boundsIgnoreFraming)?.takeRetainedValue(),
              let canvas = CGContext(data: nil, width: wide, height: high, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                     bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw No("macOS didn't give a picture.") }
        canvas.interpolationQuality = .high
        canvas.draw(image, in: CGRect(x: 0, y: 0, width: wide, height: high))
        guard let made = canvas.makeImage() else { throw No("macOS didn't give a picture.") }
        return made
    }

    private func how(_ wide: Int, _ high: Int) -> SCStreamConfiguration {
        let how = SCStreamConfiguration()
        (how.width, how.height, how.showsCursor, how.scalesToFit) = (wide, high, false, true)
        how.ignoreShadowsSingleWindow = true
        how.captureResolution = .best
        return how
    }

    private func windowContent(fresh: Bool) async throws -> SCShareableContent {
        if !fresh, let entry = lock.withLock({ cachedWindows }), Date().timeIntervalSince(entry.at) < Self.contentCacheTTL {
            return entry.content
        }
        let all = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        lock.withLock { cachedWindows = (all, Date()) }
        return all
    }

    private func window(_ id: CGWindowID, _ wide: Int, _ high: Int, fresh: Bool = false) async throws -> CGImage {
        let all = try await windowContent(fresh: fresh)
        guard let target = all.windows.first(where: { $0.windowID == id }) else {
            if !fresh {
                lock.withLock { cachedWindows = nil }
                return try await window(id, wide, high, fresh: true)
            }
            throw No("That window can't be pictured.")
        }
        do {
            return try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: target), configuration: how(wide, high))
        } catch {
            if !fresh {
                lock.withLock { cachedWindows = nil }
                return try await window(id, wide, high, fresh: true)
            }
            throw error
        }
    }

    private func areaContent(fresh: Bool) async throws -> SCShareableContent {
        if !fresh, let entry = lock.withLock({ cachedArea }), Date().timeIntervalSince(entry.at) < Self.contentCacheTTL {
            return entry.content
        }
        let all = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        lock.withLock { cachedArea = (all, Date()) }
        return all
    }

    private func area(_ box: CGRect, _ scale: Double, _ wide: Int, _ high: Int, fresh: Bool = false) async throws -> CGImage {
        let all = try await areaContent(fresh: fresh)
        let doji = all.applications.filter { $0.processID == ProcessInfo.processInfo.processIdentifier }
        let parts: [(SCDisplay, CGRect)] = all.displays.compactMap { screen in
            let part = screen.frame.intersection(box)
            return (!part.isNull && part.width >= 1 && part.height >= 1) ? (screen, part) : nil
        }
        guard !parts.isEmpty else { throw No("That place isn't on any screen.") }
        do {
            // Single-display fast path: skip allocating a second CGContext and CPU-blitting the whole frame.
            if parts.count == 1 {
                let (screen, part) = parts[0]
                if abs(part.minX - box.minX) < 0.5, abs(part.minY - box.minY) < 0.5, abs(part.width - box.width) < 0.5, abs(part.height - box.height) < 0.5 {
                    let this = how(wide, high)
                    this.sourceRect = part.offsetBy(dx: -screen.frame.minX, dy: -screen.frame.minY)
                    return try await SCScreenshotManager.captureImage(
                        contentFilter: SCContentFilter(display: screen, excludingApplications: doji, exceptingWindows: []),
                        configuration: this
                    )
                }
            }
            guard let canvas = CGContext(data: nil, width: wide, height: high, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                         bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw No("There is no room for a picture.") }
            for (screen, part) in parts {
                let this = how(max(1, Int((part.width * scale).rounded())), max(1, Int((part.height * scale).rounded())))
                this.sourceRect = part.offsetBy(dx: -screen.frame.minX, dy: -screen.frame.minY)
                let image = try await SCScreenshotManager.captureImage(
                    contentFilter: SCContentFilter(display: screen, excludingApplications: doji, exceptingWindows: []),
                    configuration: this
                )
                canvas.draw(image, in: CGRect(x: (part.minX - box.minX) * scale, y: Double(high) - (part.maxY - box.minY) * scale, width: part.width * scale, height: part.height * scale))
            }
            guard let image = canvas.makeImage() else { throw No("That place isn't on any screen.") }
            return image
        } catch {
            if !fresh {
                lock.withLock { cachedArea = nil }
                return try await area(box, scale, wide, high, fresh: true)
            }
            throw error
        }
    }
}
