import CoreGraphics
import Foundation

// The small decisions of the companion, apart from any window, so mac/tests can check them.
// The same ones are in qml/DojiCompanion.qml.

enum Rules {
    /// "hey doji, can you open the calculator please" -> "Open the calculator"
    static func taskName(_ prompt: String) -> String {
        var t = prompt.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression).trimmingCharacters(in: .whitespaces)
        for (what, options) in [
            (#"^(hey|hi|ok|okay)?[ ,]*doji[ ,:]+"#, String.CompareOptions([.regularExpression, .caseInsensitive])),
            (#"^((please|can you|could you|would you|i want you to|i need you to)\s+)+"#, [.regularExpression, .caseInsensitive]),
            (#"[ ,]*(please|thanks|thank you)?[.!]*$"#, [.regularExpression, .caseInsensitive]),
        ] {
            if let found = t.range(of: what, options: options) { t.removeSubrange(found) }
        }
        return sentence(t)
    }

    static func sentence(_ text: String) -> String { text.prefix(1).uppercased() + text.dropFirst() }

    static func elapsed(_ seconds: Int) -> String {
        seconds >= 60 ? "\(seconds / 60)m \(seconds % 60)s" : "\(seconds)s"
    }

    /// "Step 3: Reading the page..." -> "Reading the page"
    static func plainLabel(_ label: String) -> String {
        label.replacingOccurrences(of: #"^step \d+(/\d+)?: *"#, with: "", options: [.regularExpression, .caseInsensitive])
            .replacingOccurrences(of: #"[.…]+$"#, with: "", options: .regularExpression).trimmingCharacters(in: .whitespaces)
    }

    /// How long a card stays: 6 to 20 seconds, by how long its text takes to read.
    static func cardSeconds(_ text: String) -> Double { min(20, 6 + 0.045 * Double(max(0, text.count - 40))) }

    /// How long spoken words show in the field before they are sent: long enough to read them.
    static func sendSeconds(_ text: String) -> Double { min(1.8, 0.6 + 0.01 * Double(text.count)) }

    /// One line of a stream of events. Nil for everything that isn't an event.
    static func event(_ line: String) -> [String: Any]? {
        guard line.hasPrefix("data:"), let data = line.dropFirst(5).data(using: .utf8) else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }

    enum Spot: String { case left, center, right }

    /// Where the mark goes when it is let go at `center` on a screen this wide.
    static func spot(dropped center: Double, width: Double) -> Spot {
        center < width / 3 ? .left : center > 2 * width / 3 ? .right : .center
    }

    /// Where the pill goes while Doji points at something under it; nothing when it can stay. `target` counts from the top left
    /// of where the pill lives, which is this wide.
    static func makeRoom(for target: CGRect, at usual: Spot, width: Double) -> Spot? {
        if target.minY > 220 || target.maxY < 0 { return nil }
        let wide = 440.0   // the widest card, and room for the dog and its words
        func left(_ spot: Spot) -> Double { spot == .left ? 24 : spot == .right ? width - 24 - wide : (width - wide) / 2 }
        func free(_ spot: Spot) -> Bool { left(spot) > target.maxX || left(spot) + wide < target.minX }
        if free(usual) { return nil }
        // Nothing is free next to something as wide as the screen: take a corner, then the dog sits on the other side.
        return [.right, .left, .center].first { $0 != usual && free($0) } ?? (usual == .center ? .right : nil)
    }
}

/// Doji shows the user where something is: the dog sits next to the thing with a few words beside it, and covers none of it.
/// All in the screen's own coordinates, from the top left. The same rules are in qml/DojiPointing.qml.
struct Pointing {
    static let size = 40.0, gap = 10.0
    var dog: CGRect
    var words: CGRect
    var looks: CGPoint       // -1 to 1 each way, at the thing

    init(at target: CGRect, words label: CGSize, on screen: CGSize, pill: Rules.Spot) {
        let size = Self.size, gap = Self.gap, wide = label.width + gap
        let along = target.width < 600 || pill == .center ? 1.0 / 2 : pill == .right ? 1.0 / 3 : 2.0 / 3   // its card must not meet the words
        let middle = CGPoint(x: max(gap, min(screen.width - size - gap, target.minX + target.width * along - size / 2)),
                             y: max(gap, min(screen.height - size - gap, target.midY - size / 2)))
        let tall = max(size, label.height), spot: CGPoint
        // Under the thing, else above it, next to it, or inside when it fills the screen.
        if target.maxY + gap + tall + gap <= screen.height { spot = CGPoint(x: middle.x, y: target.maxY + gap) }
        else if target.minY - gap - tall >= gap { spot = CGPoint(x: middle.x, y: target.minY - gap - size) }
        else if target.maxX + gap + size + wide <= screen.width - gap { spot = CGPoint(x: target.maxX + gap, y: middle.y) }
        else if target.minX - gap - size - wide >= gap { spot = CGPoint(x: target.minX - gap - size, y: middle.y) }
        else { spot = CGPoint(x: middle.x, y: target.maxY - size - 2 * gap) }
        // The words are right of the dog, unless there is no room or the thing itself is there.
        let left = spot.x + size + wide > screen.width - gap || (spot.x + size <= target.minX && spot.y < target.maxY && spot.y + size > target.minY)
        let up = target.maxY <= spot.y ? -1.0 : target.minY >= spot.y + size ? 1 : 0
        dog = CGRect(x: spot.x, y: spot.y, width: size, height: size)
        // Longer words grow away from the thing.
        words = CGRect(x: spot.x + (left ? -label.width - 6 : size + 6),
                       y: spot.y + (label.height <= size || up == 0 ? (size - label.height) / 2 : up < 0 ? 3 : size - label.height - 3), width: label.width, height: label.height)
        looks = CGPoint(x: up != 0 ? 0 : target.minX > spot.x ? 1 : -1, y: up)
    }
}

/// What the card shows. It keeps its content while it fades out.
struct Card {
    enum Kind { case none, answer, note, failure, plan, question }
    struct Step { var text: String; var oneWay: Bool }
    struct Move { var title: String; var prompt: String }

    var kind = Kind.none
    var text = ""
    var partial = false      // an answer that is still being written
    var undoId = ""
    var aside = ""           // who did it, when that isn't the agent the user chose
    var moves: [Move] = []
    var steps: [Step] = []
    var planId = ""
    var prompt = ""
    var questionId = ""
    var detail = ""          // the exact message or command a question is about
    var yes = "Yes"

    var waits: Bool { kind == .plan || kind == .question }

    struct Button: Equatable {
        enum Act: Equatable { case yes, no, undo, copy, move(String) }
        var act: Act
        var label: String
        var main = false
    }

    func buttons(_ words: Words) -> [Button] {
        switch kind {
        case .plan:
            let oneWay = steps.contains { $0.oneWay }
            return [Button(act: .yes, label: words.t("button.run"), main: !oneWay), Button(act: .no, label: words.t("button.cancel"), main: oneWay)]
        case .question:
            // "Send" goes with "Cancel", a plain "Yes" with "No".
            return [Button(act: .yes, label: yes), Button(act: .no, label: words.t(yes == "Yes" ? "button.no" : "button.cancel"), main: true)]
        default:
            if partial { return [] }
            var list: [Button] = []
            if !undoId.isEmpty { list.append(Button(act: .undo, label: words.t("button.undo"))) }
            if kind == .answer && text.count > 80 { list.append(Button(act: .copy, label: words.t("button.copy"))) }
            return list + moves.prefix(3).map { Button(act: .move($0.prompt), label: $0.title) }
        }
    }
}

/// Doji's words, from the same file as on Omarchy (qml/i18n/en.json).
struct Words {
    private let all: [String: Any]
    init(_ data: Data?) { all = (data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]) ?? [:] }

    func t(_ key: String, _ parts: String...) -> String { fill(all[key] as? String ?? key, parts) }

    /// Words that change with a number: { "one": …, "other": … }.
    func tn(_ key: String, _ count: Int) -> String {
        let forms = all[key] as? [String: String] ?? [:]
        return fill(forms[count == 1 ? "one" : "other"] ?? forms["other"] ?? key, [String(count)])
    }

    private func fill(_ text: String, _ parts: [String]) -> String {
        var text = text
        for (i, part) in parts.enumerated() { text = text.replacingOccurrences(of: "%\(i + 1)", with: part) }
        return text
    }
}

extension Dictionary where Key == String, Value == Any {
    func text(_ key: String) -> String { self[key] as? String ?? "" }
    func number(_ key: String) -> Double { (self[key] as? NSNumber)?.doubleValue ?? 0 }
    func flag(_ key: String) -> Bool { (self[key] as? NSNumber)?.boolValue ?? false }
    func part(_ key: String) -> [String: Any] { self[key] as? [String: Any] ?? [:] }
    func list(_ key: String) -> [[String: Any]] { self[key] as? [[String: Any]] ?? [] }
}

/// Turns what the user's mouse and keyboard do into what the core wants to know (linux/takeover.py): "mouse", "click", "release",
/// "wheel", "keyboard", or "stop" for Escape twice.
struct Noticed {
    enum Kind { case move(Double), down, up, wheel(Double), key(escape: Bool, ours: Bool) }
    // A bumped desk moves a mouse a few points; a hand moves it hundreds.
    private static let far = 40.0, within = 0.35, twice = 0.6
    private var gone = 0.0, since = -1.0, lastMove = -1.0, escape = -1.0

    mutating func take(_ kind: Kind, at now: Double) -> String? {
        switch kind {
        case .move(let by):
            if now - lastMove > Self.within || now - since > Self.within { gone = 0; since = now }
            lastMove = now
            gone += by
            guard gone >= Self.far else { return nil }
            gone = 0
            since = now
            return "mouse"
        case .down: return "click"
        case .up: return "release"
        case .wheel(let by): return by >= 1 ? "wheel" : nil
        case .key(_, ours: true): return nil   // Doji's own hotkeys
        case .key(escape: true, _):
            if escape >= 0, now - escape < Self.twice { escape = -1; return "stop" }
            escape = now
            return "keyboard"
        case .key: return "keyboard"
        }
    }
}
