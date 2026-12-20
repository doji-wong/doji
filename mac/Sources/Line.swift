import AppKit
import UserNotifications

/// The line to Doji's core. macOS lets only this app see the screen and use the mouse and keyboard, so the core asks for each
/// of it here: one line of JSON with a number, what to do and with what, and one line back with the same number.
/// (doji_linux/mac/app_line.py is the other end.)
///
/// It is a pair of sockets without a name. The core gets one end as its standard input, so no other program can borrow
/// what the user allowed Doji to do.
final class Line: @unchecked Sendable {
    /// For the new process. Close it here once the process has it.
    let theirs: FileHandle
    private let mine: Int32
    private let writing = NSLock()
    private var open = true
    private let act: (String, [String: Any]) -> [String: Any]

    init?(_ act: @escaping (String, [String: Any]) -> [String: Any]) {
        var ends: [Int32] = [-1, -1]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &ends) == 0 else { return nil }
        mine = ends[0]
        theirs = FileHandle(fileDescriptor: ends[1], closeOnDealloc: true)
        self.act = act
        for end in ends { _ = fcntl(end, F_SETFD, FD_CLOEXEC) }
        var on: Int32 = 1
        setsockopt(mine, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))
    }

    func start() {
        Thread.detachNewThread { [self] in
            var waiting = Data(), room = [UInt8](repeating: 0, count: 65536)
            while true {
                let got = read(mine, &room, room.count)
                if got < 0, errno == EINTR { continue }
                if got <= 0 { break }
                waiting.append(contentsOf: room[0..<got])
                while let end = waiting.firstIndex(of: 10) {
                    let line = Data(waiting[waiting.startIndex..<end])
                    waiting = Data(waiting[waiting.index(after: end)...])
                    guard let asked = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
                    // Each on its own: one app that doesn't answer must not hold up Stop.
                    DispatchQueue.global(qos: .userInitiated).async { [self] in
                        var said = act(asked.text("do"), asked)
                        guard let number = asked["id"] else { return }   // it was only told, not asked
                        said["id"] = number
                        send(said)
                    }
                }
            }
            writing.lock(); open = false; Darwin.close(mine); writing.unlock()
        }
    }

    /// An answer, or something that happened: the user touched the mouse.
    func send(_ what: [String: Any]) {
        guard JSONSerialization.isValidJSONObject(what), var data = try? JSONSerialization.data(withJSONObject: what) else { return }
        data.append(10)
        writing.lock()
        defer { writing.unlock() }
        guard open else { return }
        data.withUnsafeBytes { bytes in
            var at = 0
            while at < bytes.count {
                let sent = write(mine, bytes.baseAddress! + at, bytes.count - at)
                if sent < 0, errno == EINTR { continue }
                if sent <= 0 { return }
                at += sent
            }
        }
    }

    /// Nothing more from the core: it is about to end.
    func end() { writing.lock(); if open { shutdown(mine, SHUT_RDWR) }; writing.unlock() }
}

/// The two things macOS lets only the user allow, by hand, in System Settings.
enum Allowed {
    static var control: Bool { AXIsProcessTrusted() }
    static var pictures: Bool { CGPreflightScreenCaptureAccess() }
    static var both: Bool { control && pictures }

    /// macOS shows its own question, with a button to the right page of System Settings.
    static func askForControl() { _ = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary) }
    static func askForPictures() { _ = CGRequestScreenCaptureAccess() }
}

/// "Doji finished", for a user who went on with something else. The first time, macOS asks them whether Doji may.
enum Notices {
    static func show(_ title: String, _ text: String) {
        guard Bundle.main.bundleIdentifier != nil else { return }
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert]) { may, _ in
            guard may else { return }   // the card says it too
            let notice = UNMutableNotificationContent()
            (notice.title, notice.body) = (title, text)
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: notice, trigger: nil))
        }
    }
}

/// What the core may ask for.
final class Desk: @unchecked Sendable {
    let windows = WindowList(), pictures = Camera(), hands = Hands(), chimes = Chimes(), elements: Elements, microphone: Microphone, systemAudio = SystemAudio()
    weak var line: Line?
    private let words: Words

    init(_ words: Words) {
        self.words = words
        elements = Elements(windows)
        microphone = Microphone(words)
        hands.noticed = { [weak self] kind in self?.line?.send(["event": "hands", "kind": kind]) }
        microphone.heard = { [weak self] number, sound in self?.line?.send(["event": "sound", "of": number, "pcm": sound.base64EncodedString()]) }
        systemAudio.heard = { [weak self] number, sound in self?.line?.send(["event": "systemSound", "of": number, "pcm": sound.base64EncodedString()]) }
    }

    /// Runs away from the main thread.
    func act(_ what: String, _ a: [String: Any]) -> [String: Any] {
        do {
            switch what {
            case "allowed": return ["control": Allowed.control, "pictures": Allowed.pictures, "microphone": Microphone.allowed == .authorized, "nativeMotion": true, "nativeTyping": true, "systemAudio": true]
            case "screens": return ["screens": Screens.all(), "locked": Screens.locked]
            case "pointer":
                let at = CGEvent(source: nil)?.location ?? .zero
                return ["x": at.x, "y": at.y]
            case "picture":
                guard Allowed.pictures else { throw No(words.t("mac.noPictures")) }
                return try pictures.take(a)
            case "playing": return ["on": Sound.playing]
            case "everyWindow": return WindowList.every()
            case "notify": Notices.show(a.text("title"), a.text("body")); return ["ok": true]
            case "sound": chimes.play(a.text("path")); return ["ok": true]
            case "listen":
                let number = Int(a.number("of"))
                if a.flag("on") { try microphone.start(number) } else { microphone.stop(number) }
                return ["ok": true]
            case "watchAudio":
                let number = Int(a.number("of"))
                if a.flag("on") { try systemAudio.start(number, pid: pid_t(a.number("pid"))) } else { systemAudio.stop(number) }
                return ["ok": true]
            case "keepClipboard": return ["ok": Clipboard.keep()]
            case "returnClipboard": Clipboard.giveBack(); return ["ok": true]
            case "copy": Clipboard.put(a.text("text"), passing: a.flag("passing")); return ["ok": true]
            case "clipboard": return Clipboard.read()
            case "watch": hands.watch(a.flag("on")); return ["ok": true]
            default: break
            }
            guard Allowed.control else { throw No(words.t("mac.noControl")) }
            switch what {
            case "windows": return windows.snapshot()
            case "focus": try windows.focus(a.id("window"))
            case "place": try windows.place(a.id("window"), a.box)
            case "close": try windows.close(a.id("window"))
            case "fullscreen": try windows.fullscreen(a.id("window"), a["on"] as? Bool)
            case "tree": return try elements.tree(a.id("window"), most: Int(a.number("most")))
            case "elementAt": return elements.at(pid_t(a.number("pid")), CGPoint(x: a.number("x"), y: a.number("y")))
            case "focused": return elements.focused(pid_t(a.number("pid")))
            case "selected": return elements.selected()
            case "frame": return elements.frame(a.id("window"), Int(a.number("index")))
            case "press": return try elements.press(a.id("window"), Int(a.number("index")), a.text("action"))
            case "set": return try elements.set(a.id("window"), Int(a.number("index")), a.text("value"))
            case "move": hands.move(CGPoint(x: a.number("x"), y: a.number("y")))
            case "glide": hands.glide(to: CGPoint(x: a.number("x"), y: a.number("y")), durationMs: Int(a.number("durationMs")))
            case "drag":
                try hands.drag(
                    from: CGPoint(x: a.number("fromX"), y: a.number("fromY")),
                    to: CGPoint(x: a.number("toX"), y: a.number("toY")),
                    button: a.text("button").isEmpty ? "left" : a.text("button"),
                    durationMs: Int(a.number("durationMs")),
                    holdBeforeMs: Int(a.number("holdBeforeMs")),
                    holdAfterMs: Int(a.number("holdAfterMs"))
                )
            case "down": try hands.down(a.text("button"))
            case "up": hands.up(a.text("button"))
            case "scroll": try hands.scroll(right: Int(a.number("right")), down: Int(a.number("down")))
            case "key": try hands.key(a.text("key"), a["with"] as? [String] ?? [])
            case "type": hands.type(a.text("text"))
            case "typeBatch": hands.typeBatch(a["pieces"] as? [String] ?? [], delayMs: Int(a.number("delayMs")))
            case "insert": return ["ok": elements.insert(a.text("text"))]
            case "media": hands.media(a.text("key"))
            default: throw No("Doji's app doesn't know “\(what)”.")
            }
            return ["ok": true]
        } catch let no as No {
            return ["error": no.why]
        } catch {
            return ["error": error.localizedDescription]
        }
    }
}

struct No: Error { let why: String; init(_ why: String) { self.why = why } }

extension Dictionary where Key == String, Value == Any {
    func id(_ key: String) -> CGWindowID { CGWindowID(exactly: number(key)) ?? 0 }
    var box: CGRect { CGRect(x: number("x"), y: number("y"), width: number("width"), height: number("height")) }
}
