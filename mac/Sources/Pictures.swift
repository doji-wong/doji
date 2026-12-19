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
            ("talk", { c, s in s.take(settings: ["sttStatus": ["ready": true]]); c.fieldOpen = true }),
            ("talk-setup", { c, _ in c.askForTalking() }),
            ("listening", { _, s in s.take(voice: ["state": "listening"]); s.take(voice: ["state": "level", "level": 0.8]) }),
            ("hearing", { _, s in s.take(voice: ["state": "hearing"]) }),
            ("heard", { _, s in s.take(settings: ["sttStatus": ["ready": true]]); s.take(voice: ["state": "words", "text": "Open the folder with my invoices."]) }),
        ]
        edges(into: folder)
        pointer(into: folder)
        pointing(into: folder)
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
    /// The blue edge around three pointers as they are on a screen with two pixels for each point, on light and on dark.
    static func edges(into folder: URL) {
        let side = 48.0, cursors: [NSCursor] = [.arrow, .iBeam, .pointingHand]
        let picture = NSImage(size: NSSize(width: side * 3, height: side * 2), flipped: true) { _ in
            for (row, gray) in [0.93, 0.2].enumerated() {
                NSColor(white: gray, alpha: 1).setFill()
                NSRect(x: 0, y: side * Double(row), width: side * 3, height: side).fill()
                for (column, cursor) in cursors.enumerated() {
                    let size = cursor.image.size, at = NSPoint(x: side * (Double(column) + 0.5) - size.width / 2, y: side * (Double(row) + 0.5) - size.height / 2)
                    let frame = NSRect(origin: at, size: size)
                    if let edge = Overlay.around(cursor) {
                        NSImage(cgImage: edge, size: .zero).draw(in: frame.insetBy(dx: -Overlay.wide, dy: -Overlay.wide), from: .zero, operation: .sourceOver, fraction: 1, respectFlipped: true, hints: nil)
                    }
                    cursor.image.draw(in: frame, from: .zero, operation: .sourceOver, fraction: 1, respectFlipped: true, hints: nil)
                }
            }
            return true
        }
        guard let pixels = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(side * 6), pixelsHigh: Int(side * 4), bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: pixels)
        picture.draw(in: NSRect(x: 0, y: 0, width: side * 6, height: side * 4))
        NSGraphicsContext.restoreGraphicsState()
        try? pixels.representation(using: .png, properties: [:])?.write(to: folder.appendingPathComponent("edges.png"))
    }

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
        shoot(CGRect(x: at.x - 50, y: top - at.y - 50, width: 100, height: 100), withPointer: true, to: folder.appendingPathComponent("pointer.png"))
        plain.close()
        overlay.hideHand()
    }

    /// The dog next to what it points at and the pill out of its way, in front of a plain window that covers everything else.
    static func pointing(into folder: URL) {
        guard let area = NSScreen.main?.visibleFrame else { return }
        let size = NSSize(width: min(1100, area.width), height: 440), from = CGPoint(x: area.midX - size.width / 2, y: (NSScreen.screens.first?.frame.maxY ?? 0) - area.maxY)
        let things = [("middle", CGRect(x: size.width / 2 - 30, y: 14, width: 74, height: 26), "Share", "Click Share."),
                      ("corner", CGRect(x: size.width - 110, y: 14, width: 90, height: 26), "Settings", "Open the settings."),
                      ("side", CGRect(x: 24, y: 300, width: 260, height: 30), "Show hidden files", "Turn this on. Files whose name starts with a dot show up in every folder after that.")]
        let plain = NSWindow(contentRect: NSRect(x: from.x, y: area.maxY - size.height, width: size.width, height: size.height), styleMask: [.borderless], backing: .buffered, defer: false)
        plain.contentView = NSImageView(image: NSImage(size: size, flipped: true) { all in
            NSColor(white: 0.97, alpha: 1).setFill(); all.fill()
            NSColor(white: 0.88, alpha: 1).setFill(); NSRect(x: 0, y: 0, width: all.width, height: 54).fill()
            for (_, box, name, _) in things {
                NSColor.white.setFill(); NSBezierPath(roundedRect: box, xRadius: 6, yRadius: 6).fill()
                (name as NSString).draw(at: NSPoint(x: box.minX + 10, y: box.midY - 8), withAttributes: [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.black])
            }
            return true
        })
        let service = Service(), model = Companion(service), window = CompanionWindow(model, service)
        service.pretend("showing")
        for one in NSApp.windows where one !== plain { one.level = .init(rawValue: one.level.rawValue + 2000) }
        plain.level = .init(rawValue: 1500)
        plain.orderFrontRegardless()
        for (name, box, _, words) in things {
            let frame = box.offsetBy(dx: from.x, dy: from.y)
            service.take(["type": "point", "text": words, "frame": ["x": frame.minX, "y": frame.minY, "width": frame.width, "height": frame.height]])
            RunLoop.main.run(until: Date().addingTimeInterval(0.8))
            shoot(CGRect(origin: from, size: size), to: folder.appendingPathComponent("pointing-\(name).png"))
        }
        service.pretend("idle")
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        window.orderOut(nil)
        plain.close()
    }

    private static func shoot(_ box: CGRect, withPointer: Bool = false, to file: URL) {
        let shot = Process()
        shot.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        shot.arguments = (withPointer ? ["-C"] : []) + ["-x", "-R\(Int(box.minX)),\(Int(box.minY)),\(Int(box.width)),\(Int(box.height))", file.path]
        try? shot.run()
        shot.waitUntilExit()
    }
}

extension Service {
    func pretend(_ state: String, reason: String = "") { take(run: ["state": state, "runId": "r", "reason": reason, "prompt": ""]) }
}
