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
    private var still: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }

    init() {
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
    }

    static let wide = 4.0
    /// macOS draws its own pointer on top, so this is the same shape, a little bigger on every side: blue, with a thin light edge.
    static func around(_ cursor: NSCursor) -> NSImage {
        let image = cursor.image, size = NSSize(width: image.size.width + 2 * wide, height: image.size.height + 2 * wide)
        func flat(_ color: NSColor) -> NSImage {
            NSImage(size: image.size, flipped: false) { box in
                image.draw(in: box)
                color.set()
                box.fill(using: .sourceIn)
                return true
            }
        }
        return NSImage(size: size, flipped: false) { _ in
            for (color, far) in [(NSColor.white, 3.0), (NSColor(Look.blue), 2.2)] {
                let one = flat(color)
                for step in 0..<24 {
                    let turn = Double(step) / 24 * 2 * .pi
                    one.draw(at: NSPoint(x: wide + cos(turn) * far, y: wide + sin(turn) * far), from: .zero, operation: .sourceOver, fraction: 1)
                }
            }
            return true
        }
    }

    /// The pointer moves between Doji's steps too, when the user takes the mouse, and it changes its shape over text.
    private func follow() {
        let cursor = NSCursor.currentSystem ?? .arrow, now = "\(cursor.image.size) \(cursor.hotSpot)"
        let at = NSEvent.mouseLocation
        change(0) {
            if now != shape {
                shape = now
                let image = Self.around(cursor), sharp = NSScreen.screens.map(\.backingScaleFactor).max() ?? 2
                (edge.contents, edge.contentsScale) = (image.layerContents(forContentsScale: sharp), sharp)
                edge.frame = CGRect(x: -cursor.hotSpot.x - Self.wide, y: -cursor.hotSpot.y - Self.wide, width: image.size.width, height: image.size.height)
            }
            arrow.position = CGPoint(x: at.x - panel.frame.minX, y: panel.frame.maxY - at.y)
        }
    }

    /// The whole desktop, all screens: places are counted from the top left of the first one.
    private func stretch() {
        let all = NSScreen.screens.reduce(NSRect.null) { $0.union($1.frame) }
        if panel.frame != all { panel.setFrame(all, display: false) }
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
        stretch()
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

    /// Around the thing, not on it. It closes in on it once, so the eye finds it.
    func outline(_ box: CGRect, seconds: Double) {
        stretch()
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
        change(0.35) { lay(5); frame.opacity = 1 }
        closing?.invalidate()
        closing = Timer.scheduledTimer(withTimeInterval: max(0.6, seconds), repeats: false) { [weak self] _ in MainActor.assumeIsolated { self?.hideOutline() } }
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
            guard self.frame.opacity == 0 else { return }
            self.panel.orderOut(nil)
        }
    }
}
