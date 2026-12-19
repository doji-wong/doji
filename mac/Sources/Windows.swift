import AppKit
import Combine
import SwiftUI
import WebKit

/// The see-through window at the top of the screen, just below the menu bar. Clicks go through where nothing is drawn. It takes
/// the keyboard without making Doji the active app, so the user's own window stays in front.
@MainActor final class CompanionWindow: NSPanel, NSWindowDelegate {
    private let model: Companion
    private var watching: Set<AnyCancellable> = []
    private var grabbed: Double?
    private var changingKeyboard = false
    private var up = false

    init(_ model: Companion, _ service: Service) {
        self.model = model
        super.init(contentRect: NSRect(x: 0, y: 0, width: 500, height: 640), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .statusBar
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        hidesOnDeactivate = false
        animationBehavior = .none
        delegate = self
        contentView = NSHostingView(rootView: CompanionView(model: model, service: service))
        model.window = self
        // The values arrive just before they change, so look at them a moment later.
        model.objectWillChange.merge(with: service.objectWillChange).receive(on: RunLoop.main).sink { [weak self] in self?.follow() }.store(in: &watching)
        service.$settings.receive(on: RunLoop.main).sink { [weak model] in if let spot = Rules.Spot(rawValue: $0.text("companionPosition")) { model?.spot = spot } }.store(in: &watching)
        model.$spot.map { _ in () }.merge(with: model.$makingRoom.map { _ in () }).receive(on: RunLoop.main)
            .sink { [weak self] in if self?.grabbed == nil { self?.place() } }.store(in: &watching)
    }

    override var canBecomeKey: Bool { model.focused }

    /// Doji is about to click at this place (from the top left of the first screen). What is under the pill gets the click, not
    /// the pill: only the user answers Doji's questions. False when another window of Doji's is there.
    func stepAside(for spot: CGPoint) -> Bool {
        let at = NSPoint(x: spot.x, y: (NSScreen.screens.first?.frame.maxY ?? 0) - spot.y)
        if isVisible, frame.contains(at) {
            ignoresMouseEvents = true
            let covered = contentView?.hitTest(contentView!.superview?.convert(convertPoint(fromScreen: at), from: nil) ?? .zero) != nil
            if covered { alphaValue = 0.25 }
            returning?.invalidate()
            returning = Timer.scheduledTimer(withTimeInterval: 0.8, repeats: false) { [weak self] _ in
                MainActor.assumeIsolated { self?.ignoresMouseEvents = false; self?.alphaValue = 1 }
            }
            CATransaction.flush()
            usleep(40_000)   // until macOS knows
        }
        let front = NSWindow.windowNumber(at: at, belowWindowWithWindowNumber: 0)
        return front == windowNumber || !NSApp.windows.contains { $0.windowNumber == front && $0.isVisible && !$0.ignoresMouseEvents }
    }
    private var returning: Timer?

    private func follow() {
        if model.shown == up {
            if up, !isVisible { place(); orderFrontRegardless() }
            return
        }
        up = model.shown
        if up { place(); orderFrontRegardless() }
        else { DispatchQueue.main.asyncAfter(deadline: .now() + Look.leave + 0.03) { [weak self] in if self?.model.shown == false { self?.orderOut(nil) } } }
    }

    private var home = NSScreen.main
    private func place() {
        // The screen the user is on when Doji comes up. It stays there.
        if !isVisible { home = NSScreen.screens.first { $0.frame.contains(NSEvent.mouseLocation) } ?? NSScreen.main }
        guard let area = home?.visibleFrame else { return }
        let x = model.at == .left ? area.minX : model.at == .right ? area.maxX - frame.width : area.midX - frame.width / 2
        let height = min(640, area.height * 0.75)
        setFrame(NSRect(x: x.rounded(), y: area.maxY - height, width: frame.width, height: height), display: true)
    }

    private func fromTheTop(_ box: NSRect) -> CGRect { CGRect(x: box.minX, y: (NSScreen.screens.first?.frame.maxY ?? 0) - box.maxY, width: box.width, height: box.height) }
    /// Where Doji lives: the screen below the menu bar.
    var area: CGRect { fromTheTop((isVisible ? home : NSScreen.main)?.visibleFrame ?? .zero) }
    /// The middle of the dog's own place.
    var markPlace: CGPoint {
        let all = area
        return CGPoint(x: model.at == .left ? all.minX + 47 : model.at == .right ? all.maxX - 47 : all.midX, y: all.minY + 39)
    }

    func takeKeyboard(_ on: Bool) {
        changingKeyboard = true
        defer { changingKeyboard = false }
        if on {
            follow()
            makeKeyAndOrderFront(nil)
        } else if isKeyWindow {
            // Going away for a moment is how a window gives the keyboard back to the app behind it.
            orderOut(nil)
            if model.shown { orderFrontRegardless() }
        }
    }

    /// macOS selects everything in a field that gets the keyboard, and the next key would replace what was just said.
    func caretToEnd() { DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { [weak self] in (self?.firstResponder as? NSTextView)?.moveToEndOfDocument(nil) } }

    /// A click somewhere else gives the keyboard back too.
    func windowDidResignKey(_ notification: Notification) { if !changingKeyboard, model.focused { model.leave(done: false) } }

    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown, model.key(event) { return }
        if event.type == .leftMouseDown { model.steppedIn() }
        if event.type == .rightMouseDown { model.leave(done: false); model.openControlPanel(""); return }
        super.sendEvent(event)
    }
    override func performKeyEquivalent(with event: NSEvent) -> Bool { model.key(event) || super.performKeyEquivalent(with: event) }

    // The mark can be dragged to a corner.
    func drag() {
        let x = NSEvent.mouseLocation.x
        if grabbed == nil { grabbed = x - frame.minX }
        setFrameOrigin(NSPoint(x: x - grabbed!, y: frame.minY))
    }
    func drop() {
        guard grabbed != nil, let area = home?.visibleFrame else { return }
        let mark = model.at == .left ? 47.0 : model.at == .right ? frame.width - 47 : frame.width / 2
        model.dropped(at: frame.minX + mark - area.minX, width: area.width)
        grabbed = nil
        NSAnimationContext.runAnimationGroup { how in
            how.duration = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion ? 0 : Look.arrive
            let x = model.spot == .left ? area.minX : model.spot == .right ? area.maxX - frame.width : area.midX - frame.width / 2
            animator().setFrame(NSRect(x: x.rounded(), y: frame.minY, width: frame.width, height: frame.height), display: true)
        }
    }
}

/// The control panel: the same page as in the browser, in a window of its own.
@MainActor final class ControlPanel: NSObject, NSWindowDelegate, WKNavigationDelegate {
    private let service: Service
    private var window: NSWindow?
    private var page: WKWebView?
    init(_ service: Service) { self.service = service }

    func open(_ section: String) {
        guard !service.baseURL.isEmpty, let url = URL(string: service.baseURL + "/control" + (section.isEmpty ? "" : "#" + section)) else {
            service.companion?.fail(service.offline)
            return
        }
        if window == nil {
            let new = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 760, height: 680), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
            new.title = "Doji"
            new.isReleasedWhenClosed = false
            new.center()
            new.setFrameAutosaveName("DojiControlPanel")
            new.minSize = NSSize(width: 420, height: 400)
            new.delegate = self
            let view = WKWebView(frame: .zero)
            view.navigationDelegate = self
            new.contentView = view
            (window, page) = (new, view)
        }
        if let page, !service.token.isEmpty, let host = url.host,
           let cookie = HTTPCookie(properties: [.domain: host, .path: "/", .name: "doji_session", .value: service.token, .init("HttpOnly"): true]) {
            page.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) { page.load(URLRequest(url: url)) }
        } else {
            page?.load(URLRequest(url: url))
        }
        NSApp.setActivationPolicy(.regular)   // a window belongs in the Dock and in the app switcher
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    func windowDidBecomeKey(_ notification: Notification) { service.holds = true }
    func windowDidResignKey(_ notification: Notification) { service.holds = service.companion?.focused ?? false }
    func windowWillClose(_ notification: Notification) {
        page?.load(URLRequest(url: URL(string: "about:blank")!))   // it would go on asking the core for news
        NSApp.setActivationPolicy(.accessory)
    }

    /// Only Doji's own pages open here; everything else goes to the browser.
    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = action.request.url, url.scheme != "about", !url.absoluteString.hasPrefix(service.baseURL + "/") else { return .allow }
        if ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
        return .cancel
    }
}
