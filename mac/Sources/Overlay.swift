import AppKit
import SwiftUI

/// Doji's hand: a blue arrow around the pointer where it acts, a ring when it clicks, and a blue outline around what it points at.
/// Only there while something happens, and the mouse goes straight through. On Omarchy this is qml/DojiCursorOverlay.qml.
@MainActor final class Overlay {
    private let panel: NSPanel
    private let arrow = CALayer(), ring = CAShapeLayer(), frame = CALayer()
    private var resting: Timer?, closing: Timer?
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
        let view = NSView()
        view.wantsLayer = true
        view.layer?.isGeometryFlipped = true
        panel.contentView = view

        // macOS draws its own pointer on top of this, so the blue one is a little bigger on every side, with a light edge.
        let shape = CGMutablePath()
        shape.addLines(between: [CGPoint(x: -4, y: -8), CGPoint(x: -4, y: 25.5), CGPoint(x: 4.2, y: 18.6), CGPoint(x: 17.5, y: 17.4)])
        shape.closeSubpath()
        for (color, wide) in [(NSColor.white, 7.0), (NSColor(Look.blue), 4.0)] {
            let layer = CAShapeLayer()
            (layer.path, layer.fillColor, layer.strokeColor, layer.lineWidth, layer.lineJoin) = (shape, color.cgColor, color.cgColor, wide, .round)
            arrow.addSublayer(layer)
        }
        ring.path = CGPath(ellipseIn: CGRect(x: -28, y: -28, width: 56, height: 56), transform: nil)
        (ring.fillColor, ring.strokeColor, ring.lineWidth, ring.opacity) = (nil, NSColor(Look.blue).cgColor, 2, 0)
        arrow.addSublayer(ring)
        let light = CALayer()
        (light.borderColor, light.borderWidth, light.name) = (NSColor.white.withAlphaComponent(0.7).cgColor, 5, "light")
        let blue = CALayer()
        (blue.borderColor, blue.borderWidth, blue.name) = (NSColor(Look.blue).cgColor, 3, "blue")
        for layer in [light, blue] { frame.addSublayer(layer) }
        for layer in [frame, arrow] { layer.opacity = 0; view.layer?.addSublayer(layer) }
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
        change(0) { arrow.position = here(to); arrow.opacity = 1 }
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
            guard let self, self.arrow.opacity == 0, self.frame.opacity == 0 else { return }
            self.panel.orderOut(nil)
        }
    }
}
