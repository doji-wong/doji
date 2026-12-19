import AppKit
import Carbon.HIToolbox
import Combine
import ServiceManagement
import SwiftUI

/// Doji in the menu bar: the dog, the hotkeys, and everything put together.
@MainActor final class AppDelegate: NSObject, NSApplicationDelegate {
    let service = Service()
    private lazy var companion = Companion(service)
    private lazy var window = CompanionWindow(companion, service)
    private lazy var panel = ControlPanel(service)
    private var item: NSStatusItem?
    private var stopSignal: DispatchSourceSignal?
    private var watching: Set<AnyCancellable> = []
    private var words: Words { service.core.words }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        NSApp.mainMenu = menus()
        companion.openControlPanel = { [weak self] in self?.panel.open($0) }
        _ = window
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.target = self
        item.button?.action = #selector(clicked)
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        self.item = item
        service.objectWillChange.receive(on: RunLoop.main).sink { [weak self] in self?.draw() }.store(in: &watching)
        draw()
        Hotkeys.shared.add(kVK_ANSI_A) { [weak self] in self?.companion.summon() }
        Hotkeys.shared.add(kVK_ANSI_D) { [weak self] in self?.companion.askAboutScreen() }
        Hotkeys.shared.add(kVK_ANSI_S, up: { [weak self] in self?.companion.talk(false) }) { [weak self] in self?.companion.talk(true) }
        Hotkeys.shared.add(kVK_Escape) { [weak self] in self?.service.cancel() }
        // Told to stop from outside: take the core along too.
        signal(SIGTERM, SIG_IGN)
        let told = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        told.setEventHandler { NSApp.terminate(nil) }
        told.resume()
        stopSignal = told
        let overlay = service.overlay, hands = service.desk.hands
        hands.moved = { overlay.move($0, clicked: $1) }
        hands.clearTheWay = { [weak self] in self?.window.stepAside(for: $0) ?? true }
        service.start()
    }

    func applicationWillTerminate(_ notification: Notification) { service.stop() }
    /// Opened again from Finder or the Dock: there is no window to show, so ask.
    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool { if !hasVisibleWindows { companion.summon() }; return true }

    private var drawn: Bool?
    private func draw() {
        item?.button?.toolTip = words.t(service.automations.flag("paused") ? "bar.automationsPaused" : "bar.tooltip")
        if drawn == service.running { return }
        drawn = service.running
        let blue = service.running
        let image = NSImage(size: NSSize(width: 17, height: 18), flipped: true) { _ in
            guard let to = NSGraphicsContext.current?.cgContext else { return false }
            to.scaleBy(x: 18 / 24, y: 18 / 24)
            to.addPath(DogShape.alone.cgPath)
            to.setFillColor(blue ? NSColor(Look.blue).cgColor : .black)
            to.fillPath(using: .evenOdd)
            return true
        }
        image.isTemplate = !blue
        image.accessibilityDescription = words.t("mark.name")
        item?.button?.image = image
    }

    @objc private func clicked() {
        guard let event = NSApp.currentEvent, event.type == .rightMouseUp || event.modifierFlags.contains(.control) else { companion.summon(); return }
        let menu = NSMenu()
        func add(_ title: String, _ action: Selector, _ key: String = "", _ held: NSEvent.ModifierFlags = []) {
            let one = NSMenuItem(title: title, action: action, keyEquivalent: key)
            one.keyEquivalentModifierMask = held
            one.target = self
            menu.addItem(one)
        }
        add(words.t("bar.tooltip"), #selector(ask), "a", [.control, .option])
        add(words.t("mac.askAboutScreen"), #selector(askAboutScreen), "d", [.control, .option])
        add(words.t("mac.talk"), #selector(talk), "s", [.control, .option])
        if service.running { add(words.t("button.stop"), #selector(stop), "\u{1b}", [.control, .option]) }
        menu.addItem(.separator())
        add(words.t("panel.name") + "…", #selector(openPanel))
        add(words.t(service.automations.flag("paused") ? "mac.resumeAutomations" : "mac.pauseAutomations"), #selector(toggleAutomations))
        if !service.core.mayLook { add(words.t("mac.allowFolders"), #selector(allowFolders)) }
        if !Allowed.both { add(words.t("mac.allowScreen"), #selector(allowScreen)) }
        add(words.t("mac.atLogin"), #selector(openAtLogin))
        menu.items.last?.state = SMAppService.mainApp.status == .enabled ? .on : .off
        menu.addItem(.separator())
        add(words.t("mac.quit"), #selector(quit))
        item?.menu = menu
        item?.button?.performClick(nil)
        item?.menu = nil
    }
    @objc private func ask() { companion.summon() }
    @objc private func askAboutScreen() { companion.askAboutScreen() }
    @objc private func talk() { companion.talkFreely() }
    @objc private func allowScreen() { companion.askForScreen() }
    @objc private func openAtLogin() {
        do { if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() } else { try SMAppService.mainApp.register() } }
        catch { companion.fail(words.t("mac.atLoginFailed", error.localizedDescription)) }
        if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
    }
    @objc private func stop() { service.cancel() }
    @objc private func openPanel() { panel.open("") }
    @objc private func toggleAutomations() { service.toggleAutomations() }
    @objc private func allowFolders() { companion.askForFolders() }
    @objc private func quit() { NSApp.terminate(nil) }

    /// Without these, copy and paste don't work in Doji's own field.
    private func menus() -> NSMenu {
        let bar = NSMenu()
        func add(_ title: String, _ items: [(String, Selector, String)]) {
            let menu = NSMenu(title: title), holder = NSMenuItem()
            for (name, action, key) in items { menu.addItem(withTitle: name, action: action, keyEquivalent: key) }
            holder.submenu = menu
            bar.addItem(holder)
        }
        add("Doji", [(words.t("mac.quit"), #selector(NSApplication.terminate(_:)), "q")])
        add(words.t("button.edit"), [
            (words.t("button.undo"), Selector(("undo:")), "z"), (words.t("mac.cut"), #selector(NSText.cut(_:)), "x"), (words.t("button.copy"), #selector(NSText.copy(_:)), "c"),
            (words.t("mac.paste"), #selector(NSText.paste(_:)), "v"), (words.t("mac.selectAll"), #selector(NSText.selectAll(_:)), "a"),
        ])
        add(words.t("mac.window"), [(words.t("button.close"), #selector(NSWindow.performClose(_:)), "w")])
        return bar
    }
}

/// Keys that work in every app: Control and Option with one more. This way needs no permission.
@MainActor final class Hotkeys {
    static let shared = Hotkeys()
    private var acts: [UInt32: () -> Void] = [:], ups: [UInt32: () -> Void] = [:]

    private init() {
        let kinds = [kEventHotKeyPressed, kEventHotKeyReleased].map { EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32($0)) }
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
            var id = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil, MemoryLayout<EventHotKeyID>.size, nil, &id)
            let number = id.id, down = GetEventKind(event) == UInt32(kEventHotKeyPressed)
            MainActor.assumeIsolated { (down ? Hotkeys.shared.acts : Hotkeys.shared.ups)[number]?() }
            return noErr
        }, kinds.count, kinds, nil, nil)
    }

    /// `up`: when the key comes up again.
    func add(_ key: Int, up: (() -> Void)? = nil, _ act: @escaping () -> Void) {
        let number = UInt32(acts.count + 1)
        var ref: EventHotKeyRef?
        let done = RegisterEventHotKey(UInt32(key), UInt32(controlKey | optionKey), EventHotKeyID(signature: 0x444F4A49, id: number), GetApplicationEventTarget(), 0, &ref)
        if done != noErr { NSLog("Doji: another app has the hotkey %d", key) }
        acts[number] = act
        ups[number] = up
    }
}
