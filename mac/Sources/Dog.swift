import SwiftUI

/// The dog of Doji's logo (assets/doji.svg) as paths, made of parts that can move. On Omarchy this is qml/DojiDog.qml.
enum DogShape {
    static let standingEar = path("M18.37 12.01C18.87 9.34 18.88 7.06 17.77 4.51C17.69 4.31 17.41 3.68 17.21 3.61C16.98 3.54 16.61 3.93 16.46 4.08C15.16 5.41 14.12 7.26 13.61 9.05L13.13 10.70L18.04 13.71Z")
    static let foldedEar = path("M11.03 9.69C10.49 9.14 10.00 8.34 9.16 8.10C8.87 8.02 8.62 8.03 8.33 8.10C7.50 8.29 4.98 9.66 4.37 10.23C4.23 10.37 4.12 10.51 4.06 10.70C3.86 11.29 4.32 12.40 4.59 12.93C4.76 13.25 5.07 13.78 5.45 13.86C6.63 14.08 7.99 10.15 8.98 9.83C9.40 9.69 9.81 9.91 10.17 10.10L11.20 10.61L11.80 10.54Z")
    static let head = path("M18.37 12.01C17.09 10.31 15.71 8.72 13.61 9.05C12.90 9.16 12.64 9.12 11.89 9.37C11.58 9.47 11.35 9.59 11.03 9.69C10.68 9.79 10.46 9.87 10.17 10.10C9.88 10.33 9.53 10.52 9.21 10.77C8.08 11.63 7.12 12.82 7.27 14.33C7.33 14.84 7.49 15.29 7.61 15.78C7.02 16.97 6.73 17.92 7.63 19.10C8.08 19.70 8.67 20.11 9.38 20.34C12.64 21.38 19.51 18.41 19.42 14.55C19.40 13.52 18.96 12.80 18.37 12.01Z")
    static let nose = path("M13.03 16.29A0.89 0.61 -19.70 1 1 13.44 17.43A0.89 0.61 -19.70 1 1 13.03 16.29Z")

    struct Eye { let ball, shine: Path; let center: CGPoint; let lean: Double }
    static let eyes = [
        Eye(ball: path("M9.51 13.01A1.22 2.19 -20.74 1 1 11.06 17.11A1.22 2.19 -20.74 1 1 9.51 13.01Z"), shine: path("M9.53 13.49L8.92 14.30L9.99 14.54Z"),
            center: CGPoint(x: 10.29, y: 15.06), lean: -20.7),
        Eye(ball: path("M13.33 11.71A1.26 2.21 -21.41 1 1 14.95 15.83A1.26 2.21 -21.41 1 1 13.33 11.71Z"), shine: path("M13.36 12.19L12.75 13.00L13.80 13.24Z"),
            center: CGPoint(x: 14.14, y: 13.77), lean: -21.4),
    ]
    /// The whole head in one color, with the eyes and the nose cut out, 22 x 24.
    static let alone = path("M20.34 11.91C21.05 8.13 21.06 4.90 19.49 1.29C19.38 1.00 18.98 0.11 18.70 0.01C18.37 -0.09 17.85 0.46 17.64 0.68C15.80 2.56 14.32 5.18 13.60 7.71C12.60 7.87 12.23 7.81 11.17 8.17C10.73 8.31 10.40 8.48 9.95 8.62C9.18 7.84 8.49 6.71 7.30 6.37C6.89 6.26 6.54 6.27 6.13 6.37C4.95 6.64 1.38 8.58 0.52 9.39C0.32 9.58 0.16 9.78 0.08 10.05C-0.20 10.89 0.45 12.46 0.83 13.21C1.07 13.66 1.51 14.41 2.05 14.53C3.72 14.84 5.64 9.27 7.05 8.82C7.64 8.62 8.22 8.93 8.73 9.20C8.32 9.53 7.83 9.80 7.37 10.15C5.77 11.37 4.41 13.05 4.62 15.19C4.71 15.91 4.94 16.55 5.11 17.24C4.27 18.93 3.86 20.27 5.13 21.95C5.77 22.79 6.61 23.38 7.61 23.70C12.23 25.17 21.96 20.97 21.83 15.50C21.80 14.04 21.18 13.02 20.34 11.91ZM7.80 13.33A1.73 3.10 -20.74 1 1 10.00 19.12A1.73 3.10 -20.74 1 1 7.80 13.33ZM13.21 11.48A1.79 3.14 -21.41 1 1 15.50 17.31A1.79 3.14 -21.41 1 1 13.21 11.48ZM12.78 17.97A1.27 0.86 -19.70 1 1 13.36 19.58A1.27 0.86 -19.70 1 1 12.78 17.97ZM7.83 14.00L6.96 15.15L8.48 15.49ZM13.25 12.16L12.38 13.31L13.87 13.65Z")

    /// The parts of SVG the logo uses: M, L, C, Z, and A only as two halves of an ellipse.
    static func path(_ text: String) -> Path {
        var found = Path(), at = CGPoint.zero
        let scan = Scanner(string: text)
        scan.charactersToBeSkipped = CharacterSet(charactersIn: " ,\n")
        func number() -> Double { scan.scanDouble() ?? 0 }
        func point() -> CGPoint { CGPoint(x: number(), y: number()) }
        var inEllipse = false
        while let letter = scan.scanCharacter() {
            switch letter {
            case "M": at = point(); inEllipse = false
                if text[scan.currentIndex...].first(where: { $0 != " " }) != "A" { found.move(to: at) }
            case "L": at = point(); found.addLine(to: at)
            case "C": let a = point(), b = point(); at = point(); found.addCurve(to: at, control1: a, control2: b)
            case "A":
                let rx = number(), ry = number(), turn = number(); _ = number(); _ = number()
                let end = point()
                if !inEllipse {
                    let place = CGAffineTransform(translationX: (at.x + end.x) / 2, y: (at.y + end.y) / 2).rotated(by: turn * .pi / 180)
                    found.addPath(Path(ellipseIn: CGRect(x: -rx, y: -ry, width: rx * 2, height: ry * 2)).applying(place))
                }
                inEllipse = true; at = end
            case "Z": if !inEllipse { found.closeSubpath() }
            default: break
            }
        }
        return found
    }
}

/// How the dog holds its head. All zero is the logo.
struct Pose: VectorArithmetic {
    var tilt = 0.0, standing = 0.0, folded = 0.0, lookX = 0.0, lookY = 0.0, lid = 0.0
    private var parts: [Double] { [tilt, standing, folded, lookX, lookY, lid] }
    private init(_ p: [Double]) { tilt = p[0]; standing = p[1]; folded = p[2]; lookX = p[3]; lookY = p[4]; lid = p[5] }
    init(tilt: Double = 0, standing: Double = 0, folded: Double = 0, lookX: Double = 0, lookY: Double = 0, lid: Double = 0) {
        self.init([tilt, standing, folded, lookX, lookY, lid])
    }
    static let zero = Pose()
    static func + (a: Pose, b: Pose) -> Pose { Pose(zip(a.parts, b.parts).map(+)) }
    static func - (a: Pose, b: Pose) -> Pose { Pose(zip(a.parts, b.parts).map(-)) }
    mutating func scale(by by: Double) { self = Pose(parts.map { $0 * by }) }
    var magnitudeSquared: Double { parts.reduce(0) { $0 + $1 * $1 } }
}

struct Dog: View, Animatable {
    var pose: Pose
    var animatableData: Pose { get { pose } set { pose = newValue } }

    var body: some View {
        Canvas { context, size in
            let unit = size.width / 24
            var all = context
            all.scaleBy(x: unit, y: unit)
            func turned(_ from: GraphicsContext, _ degrees: Double, _ x: Double, _ y: Double) -> GraphicsContext {
                var c = from
                c.translateBy(x: x, y: y); c.rotate(by: .degrees(degrees)); c.translateBy(x: -x, y: -y)
                return c
            }
            let whole = turned(all, pose.tilt, 12, 14)
            let parts = [(DogShape.standingEar, turned(whole, pose.standing, 16, 11.2)), (DogShape.foldedEar, turned(whole, pose.folded, 10.6, 9.9)), (DogShape.head, whole)]
            // Twice: first as the outline, then in white on top, so the parts melt into one head.
            for (path, c) in parts {
                c.fill(path, with: .color(Look.ink))
                c.stroke(path, with: .color(Look.ink), style: StrokeStyle(lineWidth: 1.81, lineJoin: .round))
            }
            for (path, c) in parts { c.fill(path, with: .color(.white)) }
            for eye in DogShape.eyes {
                var c = whole
                c.translateBy(x: pose.lookX * 1.5, y: pose.lookY * 1.2)
                c = turned(c, eye.lean, eye.center.x, eye.center.y)
                c.translateBy(x: eye.center.x, y: eye.center.y); c.scaleBy(x: 1, y: 1 - 0.8 * pose.lid); c.translateBy(x: -eye.center.x, y: -eye.center.y)
                c = turned(c, -eye.lean, eye.center.x, eye.center.y)
                c.fill(eye.ball, with: .color(Look.ink))
                if pose.lid < 0.5 { c.fill(eye.shine, with: .color(.white)) }
            }
            var nose = whole
            nose.translateBy(x: pose.lookX * 0.8, y: pose.lookY * 0.6)
            nose.fill(DogShape.nose, with: .color(Look.ink))
        }
    }
}

/// The dog in its blue disc. How it holds its head says what Doji is doing (docs/DESIGN.md); at rest nothing moves.
struct Mark: View {
    enum Mood { case rest, listening, working, paused, asking, failed }
    var mood: Mood
    var perks: Int            // goes up by one when both ears should go up for a moment
    @ObservedObject var voice: Loudness
    var size = 46.0
    var looks = CGPoint.zero  // at rest, -1 to 1 each way
    @State private var ears = 0.0
    @State private var glance = 0.0
    @State private var blink = 0.0
    @Environment(\.accessibilityReduceMotion) private var still

    private var pose: Pose {
        switch mood {
        case .rest: return Pose(lookX: looks.x, lookY: looks.y)
        case .working: return Pose()
        case .listening: return Pose(tilt: -5, standing: -4 - 8 * voice.level, folded: 8 + 18 * voice.level)
        case .paused: return Pose(standing: 14, folded: -5, lid: 1)
        case .asking: return Pose(tilt: 9, folded: 12, lookX: 0.4, lookY: -0.5)
        case .failed: return Pose(tilt: -3, standing: 17, folded: -5, lookY: 0.7, lid: 0.3)
        }
    }

    var body: some View {
        Circle().fill(mood == .paused ? Look.asleep : Look.blue)
            .overlay { Dog(pose: pose + Pose(standing: -9 * ears, folded: 20 * ears, lookX: glance, lid: blink)) }
            .animation(still ? nil : .easeOut(duration: Look.arrive), value: mood)
            .animation(still ? nil : .easeOut(duration: Look.arrive), value: looks)
            .animation(still ? nil : .easeOut(duration: 0.09), value: voice.level)
            .background { if mood == .working || mood == .listening { Glow(still: still, level: mood == .listening ? voice.level : nil, size: size * 2.1).frame(width: size * 2.1, height: size * 2.1) } }
            .frame(width: size, height: size)
            .onChange(of: perks) { perk() }
            .task(id: mood) { await watch() }
    }

    private func perk() {
        if still { return }
        withAnimation(.easeOut(duration: Look.leave)) { ears = 1 }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.28) { withAnimation(.easeOut(duration: 0.26)) { ears = 0 } }
    }

    /// At work it looks left and right, as if it follows what it does, and blinks in between. Nothing is drawn while it looks.
    private func watch() async {
        func rest(_ seconds: Double) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1e9)) }
        func look(_ to: Double) { withAnimation(.easeOut(duration: Look.arrive)) { glance = to } }
        func close() async {
            withAnimation(.easeOut(duration: 0.07)) { blink = 1 }
            await rest(0.08)
            withAnimation(.easeOut(duration: 0.11)) { blink = 0 }
        }
        look(0)
        blink = 0
        while mood == .working, !still, !Task.isCancelled {
            await rest(0.5); if Task.isCancelled { break }
            look(1)
            await rest(1.3); if Task.isCancelled { break }
            await close()
            await rest(0.6); if Task.isCancelled { break }
            look(-0.8)
            await rest(1.5); if Task.isCancelled { break }
            look(0)
            await rest(0.6); if Task.isCancelled { break }
            await close()
        }
    }
}

/// The soft light around the mark while Doji works, and while it listens as strong as the voice. At work the system moves it, so
/// the app has nothing to do meanwhile.
struct Glow: NSViewRepresentable {
    var still: Bool
    var level: Double?
    var size: Double

    func makeNSView(context: Context) -> NSView {
        let view = NSView(), light = CAGradientLayer()
        view.layer = CALayer()
        view.wantsLayer = true
        light.type = .radial
        light.startPoint = CGPoint(x: 0.5, y: 0.5)
        light.endPoint = CGPoint(x: 1, y: 1)
        let blue = NSColor(Look.blue)
        light.colors = [0, 0.7, 0.25, 0].map { blue.withAlphaComponent($0).cgColor }
        light.locations = [0.44, 0.46, 0.68, 1]
        light.frame = CGRect(x: 0, y: 0, width: size, height: size)
        view.layer?.addSublayer(light)
        updateNSView(view, context: context)
        return view
    }

    func updateNSView(_ view: NSView, context: Context) {
        guard let light = view.layer?.sublayers?.first else { return }
        CATransaction.begin()
        CATransaction.setAnimationDuration(still ? 0 : 0.09)
        light.opacity = level.map { Float(0.35 + 0.65 * $0) } ?? 0.7
        CATransaction.commit()
        if level != nil || still { light.removeAnimation(forKey: "pulse") }
        else if light.animation(forKey: "pulse") == nil {
            let pulse = CABasicAnimation(keyPath: "opacity")
            (pulse.fromValue, pulse.toValue) = (0.45, 1)
            pulse.duration = 0.8
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            pulse.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            light.add(pulse, forKey: "pulse")
        }
    }
}

/// Doji's own values. Everything else is the Mac's: its colors, its font, light or dark.
enum Look {
    static let blue = Color(red: 0x40 / 255, green: 0x8F / 255, blue: 0xF4 / 255)     // only the mark, the cursor, the outline of a target
    static let ink = Color(red: 0x17 / 255, green: 0x15 / 255, blue: 0x14 / 255)
    static let asleep = Color(red: 0x7F / 255, green: 0x88 / 255, blue: 0x94 / 255)
    static let title = 14.0, body = 13.0, small = 11.0
    static let arrive = 0.18, leave = 0.12, fly = 0.32
    static let radius = 12.0
}
