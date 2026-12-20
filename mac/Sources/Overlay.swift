import AppKit
import SwiftUI

/// Doji's hand: a blue edge around the pointer where it acts, whatever shape the pointer has, a ring when it clicks, and a blue outline around what it points at.
/// Only there while something happens, and the mouse goes straight through. On Omarchy this is qml/DojiCursorOverlay.qml.
@MainActor final class Overlay {
    /// Counts from the top, as the places do. Said of the view: macOS takes back what is said of its layer.
    private final class FromTheTop: NSView { override var isFlipped: Bool { true } }
    private let panel: NSPanel
    private let arrow = CALayer(), edge = CALayer(), ring = CAShapeLayer(), frame = CALayer()
    private var resting: Timer?, closing: Timer?, following: Timer?
    private var shape = ""
    private var edges: [String: CGImage] = [:]
    private let guide = Guide(), dog: NSView, label: NSHostingView<GuideWords>
    private var away = false          // the dog isn't at its own place
    private var still: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }

    init() {
        dog = NSHostingView(rootView: GuideDog(guide: guide))
        label = NSHostingView(rootView: GuideWords(text: ""))
        panel = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.level = .screenSaver
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.animationBehavior = .none
        let view = FromTheTop()
        view.wantsLayer = true
        panel.contentView = view

        edge.minificationFilter = .trilinear
        arrow.addSublayer(edge)
        ring.path = CGPath(ellipseIn: CGRect(x: -20, y: -20, width: 40, height: 40), transform: nil)
        (ring.fillColor, ring.strokeColor, ring.lineWidth, ring.opacity) = (nil, NSColor(Look.blue).cgColor, 2, 0)
        arrow.addSublayer(ring)
        let light = CALayer()
        (light.borderColor, light.borderWidth, light.name) = (NSColor.white.withAlphaComponent(0.7).cgColor, 5, "light")
        let blue = CALayer()
        (blue.borderColor, blue.borderWidth, blue.name) = (NSColor(Look.blue).cgColor, 3, "blue")
        for layer in [light, blue] { frame.addSublayer(layer) }
        for layer in [frame, arrow] { layer.opacity = 0; view.layer?.addSublayer(layer) }
        for one in [label, dog] { one.wantsLayer = true; one.alphaValue = 0; view.addSubview(one) }
        dog.setFrameSize(NSSize(width: 100, height: 100))   // with room for its glow
    }

    static let wide = 3.0, fine = 4.0
    /// macOS draws its own pointer on top, so this is the same shape, a little bigger on every side: blue, with a hairline of light.
    static func around(_ cursor: NSCursor) -> CGImage? {
        let size = cursor.image.size, whole = CGRect(x: 0, y: 0, width: (size.width + 2 * wide) * fine, height: (size.height + 2 * wide) * fine)
        var box = NSRect(x: 0, y: 0, width: size.width * fine, height: size.height * fine)
        let w = Int(box.width), h = Int(box.height), colors = CGColorSpace(name: CGColorSpace.sRGB)!
        func room(_ w: Int, _ h: Int) -> CGContext? {
            CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: colors, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        }
        guard w > 0, h > 0, let image = cursor.image.cgImage(forProposedRect: &box, context: nil, hints: nil), let flat = room(w, h), let canvas = room(Int(whole.width), Int(whole.height)) else { return nil }
        box = NSRect(x: 0, y: 0, width: w, height: h)
        flat.draw(image, in: box)
        // Only what is solid: with the pointer's soft shadow the edge would be thicker below.
        guard let drawn = flat.data?.assumingMemoryBound(to: UInt8.self), let from = CGDataProvider(data: Data((0..<w * h).map { drawn[$0 * 4 + 3] > 140 ? 255 : 0 }) as CFData),
              let solid = CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 8, bytesPerRow: w, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGBitmapInfo(),
                                  provider: from, decode: nil, shouldInterpolate: true, intent: .defaultIntent) else { return nil }
        for (color, far) in [(NSColor.white, 1.9), (NSColor(Look.blue), 1.4)] {
            canvas.setFillColor(color.cgColor)
            for step in 0..<24 {
                let turn = Double(step) / 24 * 2 * .pi
                canvas.saveGState()
                canvas.clip(to: box.offsetBy(dx: (wide + cos(turn) * far) * fine, dy: (wide + sin(turn) * far) * fine), mask: solid)
                canvas.fill(whole)
                canvas.restoreGState()
            }
        }
        return canvas.makeImage()
    }

    /// The pointer moves between Doji's steps too, when the user takes the mouse, and it changes its shape over text.
    private func follow() {
        let cursor = NSCursor.currentSystem ?? .arrow, now = "\(cursor.image.size) \(cursor.hotSpot)"
        let at = NSEvent.mouseLocation
        change(0) {
            if now != shape {
                shape = now
                let size = cursor.image.size
                let outline: CGImage?
                if let cached = edges[now] {
                    outline = cached
                } else if let built = Self.around(cursor) {
                    if edges.count >= 24 { edges.removeAll(keepingCapacity: true) }
                    edges[now] = built
                    outline = built
                } else {
                    outline = nil
                }
                edge.contents = outline
                edge.frame = CGRect(x: -cursor.hotSpot.x - Self.wide, y: -cursor.hotSpot.y - Self.wide, width: size.width + 2 * Self.wide, height: size.height + 2 * Self.wide)
            }
            arrow.position = CGPoint(x: at.x - panel.frame.minX, y: panel.frame.maxY - at.y)
        }
    }

    /// The screen where this place is. macOS shows a window on one screen only.
    private func stretch(over place: CGPoint) {
        let at = NSPoint(x: place.x, y: (NSScreen.screens.first?.frame.maxY ?? 0) - place.y)
        guard let screen = NSScreen.screens.first(where: { NSMouseInRect(at, $0.frame, false) }) ?? NSScreen.screens.first else { return }
        if panel.frame != screen.frame { panel.setFrame(screen.frame, display: false) }
        if !panel.isVisible { panel.orderFrontRegardless() }
    }
    private func here(_ at: CGPoint) -> CGPoint { CGPoint(x: at.x - panel.frame.minX, y: at.y - ((NSScreen.screens.first?.frame.maxY ?? 0) - panel.frame.maxY)) }

    private func change(_ seconds: Double, _ work: () -> Void) {
        CATransaction.begin()
        CATransaction.setAnimationDuration(still ? 0 : seconds)
        CATransaction.setDisableActions(still || seconds == 0)
        CATransaction.setAnimationTimingFunction(CAMediaTimingFunction(name: .easeOut))
        work()
        CATransaction.commit()
    }

    func move(_ to: CGPoint, clicked: Bool) {
        stretch(over: to)
        follow()
        change(0) { arrow.position = here(to); arrow.opacity = 1 }
        if following == nil {
            following = Timer.scheduledTimer(withTimeInterval: 1 / 60, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.follow() } }
        }
        if clicked, !still {
            let grow = CABasicAnimation(keyPath: "transform.scale"), fade = CABasicAnimation(keyPath: "opacity"), both = CAAnimationGroup()
            (grow.fromValue, grow.toValue, fade.fromValue, fade.toValue) = (0.4, 1, 0.9, 0)
            (both.animations, both.duration, both.timingFunction) = ([grow, fade], 0.26, CAMediaTimingFunction(name: .easeOut))
            ring.add(both, forKey: "click")
        }
        resting?.invalidate()
        resting = Timer.scheduledTimer(withTimeInterval: 2, repeats: false) { [weak self] _ in MainActor.assumeIsolated { self?.hideHand() } }
    }

    func hideHand() {
        resting?.invalidate()
        change(Look.leave) { arrow.opacity = 0 }
        tidy()
    }

    /// Around the thing, not on it. It closes in on it once, so the eye finds it. Without seconds it stays until hideOutline().
    func outline(_ box: CGRect, seconds: Double?) {
        stretch(over: CGPoint(x: box.midX, y: box.midY))
        func lay(_ wide: Double) {
            let size = CGSize(width: box.width + 2 * wide, height: box.height + 2 * wide), at = here(box.origin)
            frame.frame = CGRect(origin: CGPoint(x: at.x - wide, y: at.y - wide), size: size)
            for layer in frame.sublayers ?? [] {
                let out = layer.name == "light" ? 1.0 : 0
                layer.frame = CGRect(origin: .zero, size: size).insetBy(dx: -out, dy: -out)
                layer.cornerRadius = 10 + out
            }
        }
        change(0) { lay(26); frame.opacity = 0 }
        CATransaction.flush()
        change(Look.fly) { lay(5); frame.opacity = 1 }
        closing?.invalidate()
        if let seconds { closing = Timer.scheduledTimer(withTimeInterval: max(0.6, seconds), repeats: false) { [weak self] _ in MainActor.assumeIsolated { self?.hideOutline() } } }
    }

    func hideOutline() {
        closing?.invalidate()
        change(Look.leave) { frame.opacity = 0 }
        tidy()
    }

    private func tidy() {
        DispatchQueue.main.asyncAfter(deadline: .now() + Look.leave + 0.05) { [weak self] in
            guard let self, self.arrow.opacity == 0 else { return }
            self.following?.invalidate()
            self.following = nil
            guard self.frame.opacity == 0, !self.away else { return }
            self.panel.orderOut(nil)
        }
    }

    // MARK: showing the user where something is

    /// The dog leaves its place for the thing and stays next to it, with a few words. `home` is the middle of its own place.
    func point(at box: CGRect, _ words: String, from home: CGPoint, pill: Rules.Spot) {
        outline(box, seconds: nil)
        let target = CGRect(origin: here(box.origin), size: box.size)
        label.rootView = GuideWords(text: words)
        let place = Pointing(at: target, words: label.fittingSize, on: panel.frame.size, pill: pill)
        if !away {
            away = true
            dog.setFrameOrigin(middle(here(home)))
            dog.alphaValue = 1
        }
        (guide.working, guide.looks) = (false, place.looks)
        guide.perks += 1
        glide(to: middle(CGPoint(x: place.dog.midX, y: place.dog.midY)))
        label.alphaValue = 0
        label.frame = place.words
        fade(1, after: still ? 0 : Look.arrive)   // the dog gets there first
    }

    /// The user did it. The dog waits there for the next step.
    func pointed() {
        hideOutline()
        fade(0, after: 0)
        if away { (guide.working, guide.looks) = (true, .zero) }
    }

    /// Back to its own place, and then it is there again.
    func goHome(to home: CGPoint, _ there: @escaping () -> Void) {
        guard away else { return there() }
        hideOutline()
        fade(0, after: 0)
        (guide.working, guide.looks) = (false, .zero)
        glide(to: middle(here(home)))
        DispatchQueue.main.asyncAfter(deadline: .now() + (still ? 0 : Look.fly)) { [weak self] in
            there()
            self?.dog.alphaValue = 0
            self?.away = false
            self?.tidy()
        }
    }

    private func middle(_ at: CGPoint) -> NSPoint { NSPoint(x: at.x - dog.frame.width / 2, y: at.y - dog.frame.height / 2) }
    private func glide(to place: NSPoint) {
        NSAnimationContext.runAnimationGroup { how in
            how.duration = still ? 0 : Look.fly
            how.timingFunction = CAMediaTimingFunction(name: .easeOut)
            dog.animator().setFrameOrigin(place)
        }
    }
    private var fading = 0
    private func fade(_ to: Double, after: Double) {
        fading += 1
        let mine = fading
        DispatchQueue.main.asyncAfter(deadline: .now() + after) { [weak self] in
            guard let self, mine == self.fading else { return }
            NSAnimationContext.runAnimationGroup { how in
                how.duration = self.still ? 0 : Look.leave
                self.label.animator().alphaValue = to
            }
        }
    }
}

/// What the dog does while it points.
@MainActor private final class Guide: ObservableObject {
    @Published var working = false
    @Published var looks = CGPoint.zero
    @Published var perks = 0
    let voice = Loudness()
}

private struct GuideDog: View {
    @ObservedObject var guide: Guide
    var body: some View { Mark(mood: guide.working ? .working : .rest, perks: guide.perks, voice: guide.voice, size: Pointing.size, looks: guide.looks).frame(width: 100, height: 100) }
}

private struct GuideWords: View {
    var text: String
    private var wide: Double { min(320, ceil((text as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: Look.title)]).width) + 1) }
    var body: some View {
        Text(text).font(.system(size: Look.title)).frame(width: wide, alignment: .leading).fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 14).padding(.vertical, 7).background(Glass(radius: 15))
    }
}
