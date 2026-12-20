import AppKit
import Carbon.HIToolbox
import CoreAudio

/// Doji's mouse and keyboard, and noticing the user's. Everything Doji sends carries a number, so it is never taken for the user.
final class Hands: @unchecked Sendable {
    static let ours: Int64 = 0x444F4A49
    private let source: CGEventSource? = {
        let source = CGEventSource(stateID: .privateState)
        source?.localEventsSuppressionInterval = 0   // else macOS ignores the user's mouse for a moment after Doji moves it
        return source
    }()
    private let lock = NSLock()
    private var held: Set<String> = []
    private var at = CGPoint.zero
    private var last = (at: CGPoint.zero, time: 0.0, button: "", count: 0)
    /// Where Doji's hand is, and whether it clicked. For the blue arrow.
    var moved: @MainActor (CGPoint, Bool) -> Void = { _, _ in }
    /// Doji's own pill lets this click through. False: another window of Doji's is there.
    var clearTheWay: @MainActor (CGPoint) -> Bool = { _ in true }
    var noticed: (String) -> Void = { _ in }

    private func post(_ event: CGEvent?) {
        event?.setIntegerValueField(.eventSourceUserData, value: Self.ours)
        event?.post(tap: .cghidEventTap)
    }

    // MARK: the mouse

    private static let buttons: [String: (CGMouseButton, CGEventType, CGEventType, CGEventType)] = [
        "left": (.left, .leftMouseDown, .leftMouseUp, .leftMouseDragged), "right": (.right, .rightMouseDown, .rightMouseUp, .rightMouseDragged),
        "middle": (.center, .otherMouseDown, .otherMouseUp, .otherMouseDragged),
    ]

    func move(_ to: CGPoint) {
        lock.lock()
        at = to
        let pulling = held.first.flatMap { Self.buttons[$0] }
        lock.unlock()
        post(CGEvent(mouseEventSource: source, mouseType: pulling?.3 ?? .mouseMoved, mouseCursorPosition: to, mouseButton: pulling?.0 ?? .left))
        DispatchQueue.main.async { MainActor.assumeIsolated { self.moved(to, false) } }
    }

    private static func ease(_ t: Double) -> Double {
        t < 0.5 ? 4 * t * t * t : 1 - pow(-2 * t + 2, 3) / 2
    }

    /// Smooth deadline-paced glide in a single IPC call (eliminates 15-30 Python round-trips per move).
    func glide(to: CGPoint, durationMs: Int) {
        let start = CGEvent(source: nil)?.location ?? at
        let dx = Double(to.x - start.x), dy = Double(to.y - start.y), dist = hypot(dx, dy)
        if dist < 4.0 || durationMs <= 0 {
            move(to)
            return
        }
        let durMs = max(60, min(600, durationMs))
        let durSec = Double(durMs) / 1000.0
        let steps = max(10, min(26, Int((Double(durMs) / 14.0).rounded())))
        let arc = min(18.0, dist * 0.06)
        let cx = (Double(start.x) + Double(to.x)) * 0.5 + (-dy / dist) * arc
        let cy = (Double(start.y) + Double(to.y)) * 0.5 + (dx / dist) * arc
        let t0 = ProcessInfo.processInfo.systemUptime
        for i in 1...steps {
            let t = Self.ease(Double(i) / Double(steps)), inv = 1.0 - t
            let px = inv * inv * Double(start.x) + 2 * inv * t * cx + t * t * Double(to.x)
            let py = inv * inv * Double(start.y) + 2 * inv * t * cy + t * t * Double(to.y)
            move(CGPoint(x: px, y: py))
            if i < steps {
                let target = t0 + (Double(i) / Double(steps)) * durSec
                let rem = target - ProcessInfo.processInfo.systemUptime
                if rem > 0.001 { usleep(UInt32(rem * 1_000_000)) }
            }
        }
    }

    /// Full glide-to-start + press + eased drag + release in a single IPC call.
    func drag(from: CGPoint, to: CGPoint, button: String, durationMs: Int, holdBeforeMs: Int, holdAfterMs: Int) throws {
        let start = CGEvent(source: nil)?.location ?? at
        let preDist = hypot(Double(from.x - start.x), Double(from.y - start.y))
        if preDist >= 4.0 {
            let preDur = Int(max(95.0, min(190.0, 90.0 + preDist * 0.09)).rounded())
            glide(to: from, durationMs: preDur)
        } else {
            move(from)
        }
        usleep(25_000)
        try down(button)
        defer { up(button) }
        if holdBeforeMs > 0 { usleep(UInt32(min(500, holdBeforeMs)) * 1000) }
        let durMs = max(80, min(3000, durationMs > 0 ? durationMs : 300))
        let durSec = Double(durMs) / 1000.0
        let steps = max(14, min(36, Int((Double(durMs) / 14.0).rounded())))
        let t0 = ProcessInfo.processInfo.systemUptime
        for i in 1...steps {
            let t = Self.ease(Double(i) / Double(steps))
            let px = Double(from.x) + (Double(to.x) - Double(from.x)) * t
            let py = Double(from.y) + (Double(to.y) - Double(from.y)) * t
            move(CGPoint(x: px, y: py))
            if i < steps {
                let target = t0 + (Double(i) / Double(steps)) * durSec
                let rem = target - ProcessInfo.processInfo.systemUptime
                if rem > 0.001 { usleep(UInt32(rem * 1_000_000)) }
            }
        }
        if holdAfterMs > 0 { usleep(UInt32(min(500, holdAfterMs)) * 1000) }
    }

    private func ready() throws {
        let at = CGEvent(source: nil)?.location ?? self.at
        guard onMain({ clearTheWay(at) }) else { throw No("One of Doji's own windows is at that place. Only the user clicks there.") }
        lock.lock(); self.at = at; lock.unlock()
    }

    func down(_ button: String) throws {
        guard let its = Self.buttons[button] else { throw No("There is no “\(button)” mouse button.") }
        try ready()
        lock.lock()
        let now = ProcessInfo.processInfo.systemUptime, near = abs(last.at.x - at.x) < 4 && abs(last.at.y - at.y) < 4
        last = (at, now, button, near && last.button == button && now - last.time < 0.4 ? last.count + 1 : 1)
        held.insert(button)
        let (place, count) = (at, last.count)
        lock.unlock()
        send(its.1, its.0, place, count)
        DispatchQueue.main.async { MainActor.assumeIsolated { self.moved(place, true) } }
    }

    func up(_ button: String) {
        guard let its = Self.buttons[button] else { return }
        lock.lock()
        held.remove(button)
        let (place, count) = (at, max(1, last.count))
        lock.unlock()
        send(its.2, its.0, place, count)
    }

    private func send(_ kind: CGEventType, _ button: CGMouseButton, _ place: CGPoint, _ count: Int) {
        let event = CGEvent(mouseEventSource: source, mouseType: kind, mouseCursorPosition: place, mouseButton: button)
        event?.setIntegerValueField(.mouseEventClickState, value: Int64(count))   // two clicks of one are no double click
        post(event)
    }

    /// Nothing stays pressed when the core goes away.
    func letGo() { lock.lock(); let all = held; lock.unlock(); all.forEach(up) }

    func scroll(right: Int, down: Int) throws {
        try ready()
        let notch = 100
        post(CGEvent(scrollWheelEvent2Source: source, units: .pixel, wheelCount: 2, wheel1: Int32(-down * notch), wheel2: Int32(-right * notch), wheel3: 0))
    }

    // MARK: the keyboard

    private static let named: [String: Int] = [
        "Return": kVK_Return, "Tab": kVK_Tab, "space": kVK_Space, "BackSpace": kVK_Delete, "Delete": kVK_ForwardDelete, "Escape": kVK_Escape,
        "Up": kVK_UpArrow, "Down": kVK_DownArrow, "Left": kVK_LeftArrow, "Right": kVK_RightArrow, "Home": kVK_Home, "End": kVK_End, "Prior": kVK_PageUp, "Next": kVK_PageDown,
        "F1": kVK_F1, "F2": kVK_F2, "F3": kVK_F3, "F4": kVK_F4, "F5": kVK_F5, "F6": kVK_F6, "F7": kVK_F7, "F8": kVK_F8, "F9": kVK_F9, "F10": kVK_F10, "F11": kVK_F11, "F12": kVK_F12,
        "Super_L": kVK_Command, "Alt_L": kVK_Option, "Shift_L": kVK_Shift, "Control_L": kVK_Control, "Help": kVK_Help,
    ]
    private static let media: [String: Int] = ["XF86AudioPlay": 16, "XF86AudioNext": 17, "XF86AudioPrev": 18]

    func key(_ name: String, _ with: [String]) throws {
        if Self.media[name] != nil { media(name); return }
        var flags: CGEventFlags = []
        for one in with { flags.insert(["cmd": .maskCommand, "shift": .maskShift, "alt": .maskAlternate, "ctrl": .maskControl][one] ?? []) }
        var code = Self.named[name]
        if code == nil, name.count == 1, let found = onMain({ Layout.find(name) }) {
            code = found.code
            if found.shift { flags.insert(.maskShift) }
        }
        guard let code else { throw No("There is no key “\(name)” on this keyboard.") }
        if (kVK_LeftArrow...kVK_UpArrow).contains(code) || [kVK_Home, kVK_End, kVK_PageUp, kVK_PageDown, kVK_ForwardDelete].contains(code) { flags.insert(.maskSecondaryFn) }
        for down in [true, false] {
            let event = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(code), keyDown: down)
            event?.flags = flags
            post(event)
            if down { usleep(12_000) }
        }
    }

    /// One character, or a line break, or a tab.
    func type(_ text: String) {
        let code = text == "\n" ? kVK_Return : text == "\t" ? kVK_Tab : nil
        let letters = Array(text.utf16)
        for down in [true, false] {
            let event = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(code ?? 0), keyDown: down)
            event?.flags = []
            if code == nil { event?.keyboardSetUnicodeString(stringLength: letters.count, unicodeString: letters) }
            post(event)
        }
    }

    /// Multiple grapheme clusters in one IPC call, deadline-paced when `delayMs > 0`.
    func typeBatch(_ pieces: [String], delayMs: Int) {
        let nonEmpty = pieces.filter { !$0.isEmpty }
        guard !nonEmpty.isEmpty else { return }
        let clamped = max(0, min(200, delayMs))
        let delaySec = Double(clamped) / 1000.0
        let t0 = ProcessInfo.processInfo.systemUptime
        for (i, piece) in nonEmpty.enumerated() {
            type(piece)
            if i + 1 < nonEmpty.count {
                if clamped > 0 {
                    let target = t0 + Double(i + 1) * delaySec
                    let rem = target - ProcessInfo.processInfo.systemUptime
                    if rem > 0.001 { usleep(UInt32(rem * 1_000_000)) }
                } else {
                    usleep(800)
                }
            }
        }
    }

    func media(_ name: String) {
        guard let key = Self.media[name] else { return }
        onMain {
            for down in [true, false] {
                let state = down ? 0xA : 0xB
                let event = NSEvent.otherEvent(with: .systemDefined, location: .zero, modifierFlags: NSEvent.ModifierFlags(rawValue: UInt(state << 8)), timestamp: 0, windowNumber: 0,
                                               context: nil, subtype: 8, data1: key << 16 | state << 8, data2: -1)
                post(event?.cgEvent)
            }
        }
    }

    // MARK: the user's hands

    private var watcher: Any?
    private var seen = Noticed(), lastAt = NSPoint.zero
    /// Only while Doji works. Of a key only that one was pressed is used, and whether it was Escape twice.
    func watch(_ on: Bool) {
        onMain {
            if let watcher { NSEvent.removeMonitor(watcher); self.watcher = nil }
            guard on else { return }
            seen = Noticed()
            lastAt = NSEvent.mouseLocation
            let all: NSEvent.EventTypeMask = [
                .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged, .leftMouseDown, .rightMouseDown, .otherMouseDown,
                .leftMouseUp, .rightMouseUp, .otherMouseUp, .scrollWheel, .keyDown,
            ]
            watcher = NSEvent.addGlobalMonitorForEvents(matching: all) { [weak self] event in
                MainActor.assumeIsolated {
                    guard let self else { return }
                    // How far the pointer really went. The event's own number is empty when a program or a remote screen moves it.
                    let at = NSEvent.mouseLocation, gone = abs(at.x - self.lastAt.x) + abs(at.y - self.lastAt.y)
                    self.lastAt = at
                    guard event.cgEvent?.getIntegerValueField(.eventSourceUserData) != Self.ours else { return }
                    let kind: Noticed.Kind
                    switch event.type {
                    case .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged: kind = .move(max(gone, abs(event.deltaX) + abs(event.deltaY)))
                    case .leftMouseDown, .rightMouseDown, .otherMouseDown: kind = .down
                    case .leftMouseUp, .rightMouseUp, .otherMouseUp: kind = .up
                    case .scrollWheel: kind = .wheel(abs(event.scrollingDeltaX) + abs(event.scrollingDeltaY))
                    default:
                        if event.isARepeat { return }
                        let held = event.modifierFlags.intersection([.command, .control, .option])
                        kind = .key(escape: event.keyCode == UInt16(kVK_Escape) && held.isEmpty, ours: held == [.control, .option])
                    }
                    if let said = self.seen.take(kind, at: event.timestamp) { self.noticed(said) }
                }
            }
        }
    }
}

/// Where a letter is on the user's own keyboard layout.
@MainActor private enum Layout {
    private static var made: (id: String, keys: [String: (code: Int, shift: Bool)]) = ("", [:])

    static func find(_ letter: String) -> (code: Int, shift: Bool)? {
        guard let layout = TISCopyCurrentASCIICapableKeyboardLayoutInputSource()?.takeRetainedValue(),
              let raw = TISGetInputSourceProperty(layout, kTISPropertyUnicodeKeyLayoutData) else { return nil }
        let id = TISGetInputSourceProperty(layout, kTISPropertyInputSourceID).map { Unmanaged<CFString>.fromOpaque($0).takeUnretainedValue() as String } ?? ""
        if made.id != id || made.keys.isEmpty {
            let data = Unmanaged<CFData>.fromOpaque(raw).takeUnretainedValue() as Data
            made = (id, data.withUnsafeBytes { read($0.bindMemory(to: UCKeyboardLayout.self).baseAddress!) })
        }
        return made.keys[letter] ?? made.keys[letter.lowercased()].map { ($0.code, true) }
    }

    private static func read(_ layout: UnsafePointer<UCKeyboardLayout>) -> [String: (code: Int, shift: Bool)] {
        var keys: [String: (code: Int, shift: Bool)] = [:]
        for shift in [false, true] {
            for code in 0..<128 where !(kVK_ANSI_KeypadDecimal...kVK_ANSI_Keypad9).contains(code) {
                var dead: UInt32 = 0, count = 0, letters = [UniChar](repeating: 0, count: 4)
                UCKeyTranslate(layout, UInt16(code), UInt16(kUCKeyActionDisplay), shift ? UInt32(shiftKey >> 8) & 0xFF : 0, UInt32(LMGetKbdType()),
                               OptionBits(kUCKeyTranslateNoDeadKeysBit), &dead, letters.count, &count, &letters)
                let letter = String(utf16CodeUnits: letters, count: count)
                if count == 1, keys[letter] == nil { keys[letter] = (code, shift) }
            }
        }
        return keys
    }
}

/// The clipboard, and what was on it before Doji needed it for a moment.
enum Clipboard {
    private static var kept: [[NSPasteboard.PasteboardType: Data]]?
    private static let most = 40_000_000

    /// False when it holds something Doji couldn't put back.
    static func keep() -> Bool {
        onMain {
            var size = 0, all: [[NSPasteboard.PasteboardType: Data]] = []
            for item in NSPasteboard.general.pasteboardItems ?? [] {
                var one: [NSPasteboard.PasteboardType: Data] = [:]
                for type in item.types { if let data = item.data(forType: type) { size += data.count; one[type] = data } }
                if size > most { return false }
                all.append(one)
            }
            kept = all
            return true
        }
    }
    static func giveBack() {
        onMain {
            guard let all = kept else { return }
            kept = nil
            let board = NSPasteboard.general
            board.clearContents()
            board.writeObjects(all.map { one in
                let item = NSPasteboardItem()
                for (type, data) in one { item.setData(data, forType: type) }
                return item
            })
        }
    }
    /// `passing`: only there for a moment, so clipboard histories leave it out (nspasteboard.org).
    static func put(_ text: String, passing: Bool) {
        onMain {
            let board = NSPasteboard.general
            board.clearContents()
            board.setString(text, forType: .string)
            if passing { for type in ["TransientType", "ConcealedType"] { board.setString("", forType: .init("org.nspasteboard." + type)) } }
        }
    }
    static func read() -> [String: Any] {
        onMain {
            let board = NSPasteboard.general
            if let text = board.string(forType: .string) { return ["text": text] }
            return ["text": "", "kinds": (board.types ?? []).prefix(4).map(\.rawValue)]
        }
    }
}

enum Sound {
    private static let queue = DispatchQueue(label: "doji.sound")
    private static let asking = DispatchSemaphore(value: 1)

    /// Is any app playing something? Nothing says which one. macOS's sound service can hang, so there is a limit, and one question at a time.
    static var playing: Bool {
        guard asking.wait(timeout: .now()) == .success else { return false }
        let done = DispatchSemaphore(value: 0)
        nonisolated(unsafe) var on = false
        queue.async {
            on = asked
            asking.signal()
            done.signal()
        }
        return done.wait(timeout: .now() + 1) == .success && on
    }
    private static var asked: Bool {
        var device = AudioDeviceID(0), size = UInt32(MemoryLayout<AudioDeviceID>.size)
        var what = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &what, 0, nil, &size, &device) == noErr else { return false }
        var on = UInt32(0)
        size = UInt32(MemoryLayout<UInt32>.size)
        what.mSelector = kAudioDevicePropertyDeviceIsRunningSomewhere
        return AudioObjectGetPropertyData(device, &what, 0, nil, &size, &on) == noErr && on != 0
    }
}
