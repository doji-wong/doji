import AppKit
import SwiftUI

/// `Doji --draw <folder>`: every state of the companion as a picture, without showing anything on the screen. For looking at a
/// change from another computer.
@MainActor enum Pictures {
    static func draw(into folder: URL) {
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let long = "Your invoices folder has 14 files from November. The largest is from the electricity company, 182 euros, and two of them aren't paid yet."
        let states: [(String, (Companion, Service) -> Void)] = [
            ("field", { c, _ in c.fieldOpen = true }),
            ("typed", { c, _ in c.fieldOpen = true; c.field = "Sort my downloads by kind" }),
            ("working", { c, s in s.pretend("working"); c.begin("hey doji, sort my downloads by kind please") }),
            ("paused", { c, s in s.pretend("paused", reason: "You used the mouse."); c.begin("Sort my downloads") }),
            ("answer", { c, _ in var a = Card(kind: .answer, text: long); a.undoId = "x"; a.aside = "Codex did this one: Claude's plan is nearly used up."; c.show(a) }),
            ("folders", { c, _ in c.askForFolders() }),
            ("failure", { c, _ in c.fail("Couldn't find Slack. Is it installed?") }),
            ("plan", { c, _ in c.askPlan(["id": "p", "expiresAt": Date().timeIntervalSince1970 + 99, "steps": [["text": "open Mail", "undoable": true], ["text": "write to Ana about Friday", "undoable": true], ["text": "send it", "undoable": false]]]) }),
            ("question", { c, s in s.pretend("asking"); c.begin("Mail Ana"); c.askFirst(["id": "q", "text": "Send this message to Ana?", "detail": "Hi Ana, Friday at 10 works for me.", "yes": "Send"]) }),
        ]
        pointer(into: folder)
        for dark in [false, true] {
            for (name, set) in states {
                let service = Service(), model = Companion(service)
                set(model, service)
                let view = NSHostingView(rootView: CompanionView(model: model, service: service, solid: true).background(dark ? Color(white: 0.25) : Color(white: 0.75)))
                let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 500, height: 320), styleMask: [.borderless], backing: .buffered, defer: false)
                window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
                window.contentView = view
                RunLoop.main.run(until: Date().addingTimeInterval(0.4))   // until it stands still
                view.layoutSubtreeIfNeeded()
                guard let picture = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { continue }
                view.cacheDisplay(in: view.bounds, to: picture)
                try? picture.representation(using: .png, properties: [:])?.write(to: folder.appendingPathComponent("\(name)-\(dark ? "dark" : "light").png"))
            }
        }
    }
}

extension Pictures {
    /// The blue edge with the real pointer in it, on a plain window of its own, so nothing of the user's screen is in the picture.
    /// Needs the permission to see the screen: `open -n Doji.app --args --draw <folder>`.
    static func pointer(into folder: URL) {
        let at = NSEvent.mouseLocation, top = NSScreen.screens.first?.frame.maxY ?? 0
        let plain = NSWindow(contentRect: NSRect(x: at.x - 90, y: at.y - 90, width: 180, height: 180), styleMask: [.borderless], backing: .buffered, defer: false)
        plain.backgroundColor = NSColor(white: 0.85, alpha: 1)
        plain.level = .popUpMenu
        plain.orderFrontRegardless()
        let overlay = Overlay()
        overlay.move(CGPoint(x: at.x, y: top - at.y), clicked: false)
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        let now = NSEvent.mouseLocation
        guard abs(now.x - at.x) < 30, abs(now.y - at.y) < 30 else { return plain.close() }   // the user is using it
        let shot = Process()
        shot.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        shot.arguments = ["-C", "-x", "-R\(Int(at.x) - 50),\(Int(top - at.y) - 50),100,100", folder.appendingPathComponent("pointer.png").path]
        try? shot.run()
        shot.waitUntilExit()
        plain.close()
        overlay.hideHand()
    }
}

extension Service {
    func pretend(_ state: String, reason: String = "") { take(run: ["state": state, "runId": "r", "reason": reason, "prompt": ""]) }
}
