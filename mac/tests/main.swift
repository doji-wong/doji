import CoreGraphics
import Foundation

// Run by mac/test.sh together with Rules.swift. Apple's test tools come only with the whole of Xcode.

var failed = 0
func same<T: Equatable>(_ one: T, _ two: T, _ line: Int = #line) {
    if one != two { failed += 1; print("line \(line): \(one) isn't \(two)") }
}

same(Rules.taskName("hey doji, can you open the calculator please"), "Open the calculator")
same(Rules.taskName("  Doji: sort   my\nfiles!! "), "Sort my files")
same(Rules.taskName("please"), "")
same(Rules.elapsed(59), "59s")
same(Rules.elapsed(125), "2m 5s")
same(Rules.plainLabel("Step 3/4: Reading the page..."), "Reading the page")
same(Rules.cardSeconds("Done."), 6)
same(Rules.cardSeconds(String(repeating: "x", count: 1000)), 20)
same(Rules.event("data: {\"type\":\"start\"}")?.text("type"), "start")
same(Rules.event(": keepalive") == nil, true)
same(Rules.event("data: {broken") == nil, true)
same(Rules.spot(dropped: 100, width: 1440), .left)
same(Rules.spot(dropped: 700, width: 1440), .center)
same(Rules.spot(dropped: 1400, width: 1440), .right)

same(Rules.sendSeconds("yes") < 0.7, true)
same(Rules.sendSeconds(String(repeating: "x", count: 500)), 1.8)

// Pointing: next to the thing, whole on the screen, and never on the thing or under the pill's card.
let mac = CGSize(width: 1280, height: 800), whole = CGRect(origin: .zero, size: mac), label = CGSize(width: 190, height: 31), long = CGSize(width: 348, height: 65)
for (name, target) in [
    ("a button", CGRect(x: 600, y: 300, width: 90, height: 30)), ("the menu bar's clock", CGRect(x: 1180, y: 0, width: 100, height: 24)), ("the Dock", CGRect(x: 200, y: 730, width: 880, height: 70)),
    ("a corner", CGRect(x: 1250, y: 770, width: 30, height: 30)), ("the first menu", CGRect(x: 0, y: 0, width: 40, height: 24)), ("a bar on the left", CGRect(x: 0, y: 24, width: 300, height: 776)),
    ("a bar on the right", CGRect(x: 980, y: 24, width: 300, height: 776)), ("a wide row at the bottom", CGRect(x: 0, y: 700, width: 1280, height: 60)),
] {
    for words in [label, long] {
        for pill in [Rules.Spot.left, .center, .right] {
            let it = Pointing(at: target, words: words, on: mac, pill: pill)
            if !whole.contains(it.dog) || !whole.contains(it.words) { failed += 1; print("\(name): off the screen: \(it)") }
            if it.dog.intersects(target) || it.words.intersects(target) { failed += 1; print("\(name): covered: \(it)") }
            if it.dog.intersects(it.words) { failed += 1; print("\(name): the words are on the dog: \(it)") }
        }
    }
}
let button = Pointing(at: CGRect(x: 600, y: 300, width: 90, height: 30), words: label, on: mac, pill: .center)
same(button.dog, CGRect(x: 625, y: 340, width: 40, height: 40))
same(button.looks, CGPoint(x: 0, y: -1))
same(Pointing(at: whole, words: label, on: mac, pill: .center).dog.maxY, 780)   // inside, when it fills the screen

same(Rules.makeRoom(for: CGRect(x: 600, y: 300, width: 90, height: 30), at: .center, width: 1280), nil)
same(Rules.makeRoom(for: CGRect(x: 600, y: 60, width: 90, height: 30), at: .center, width: 1280), .right)
same(Rules.makeRoom(for: CGRect(x: 1200, y: 60, width: 60, height: 30), at: .center, width: 1280), nil)
same(Rules.makeRoom(for: CGRect(x: 900, y: 60, width: 60, height: 30), at: .right, width: 1280), .left)
same(Rules.makeRoom(for: CGRect(x: 0, y: 60, width: 1280, height: 30), at: .center, width: 1280), .right)
same(Rules.makeRoom(for: CGRect(x: 0, y: 60, width: 1280, height: 30), at: .left, width: 1280), nil)

// The user's hands. Small bumps don't count, and Doji's own hotkeys neither.
var hands = Noticed()
same(hands.take(.move(30), at: 1), nil)
same(hands.take(.move(30), at: 1.1), "mouse")
same(hands.take(.move(30), at: 2), nil)
same(hands.take(.move(30), at: 3), nil)
same(hands.take(.down, at: 3), "click")
same(hands.take(.up, at: 3), "release")
same(hands.take(.wheel(0), at: 3), nil)
same(hands.take(.wheel(4), at: 3), "wheel")
same(hands.take(.key(escape: false, ours: true), at: 4), nil)
same(hands.take(.key(escape: false, ours: false), at: 4), "keyboard")
same(hands.take(.key(escape: true, ours: false), at: 5), "keyboard")
same(hands.take(.key(escape: true, ours: false), at: 5.4), "stop")
same(hands.take(.key(escape: true, ours: false), at: 5.5), "keyboard")

let words = Words(try? Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1])))
same(words.t("chip.step", "Reading", "9s"), "Reading · 9s")
same(words.tn("plan.title", 3).contains("3"), true)
same(words.tn("plan.title", 1).contains("%"), false)

var plan = Card(kind: .plan, steps: [.init(text: "open it", oneWay: false)])
same(plan.buttons(words).first { $0.main }?.act, .yes)
plan.steps.append(.init(text: "send it", oneWay: true))
same(plan.buttons(words).first { $0.main }?.act, .no)              // never Run when something can't be undone
var question = Card(kind: .question, text: "Delete it?")
same(question.buttons(words).map(\.label), ["Yes", "No"])
question.yes = "Delete"
same(question.buttons(words).map(\.label), ["Delete", "Cancel"])
same(question.buttons(words).first { $0.main }?.act, .no)
var answer = Card(kind: .answer, text: String(repeating: "word ", count: 30), undoId: "g")
same(answer.buttons(words).map(\.act), [.undo, .copy])
answer.partial = true
same(answer.buttons(words), [])

// Every word the app asks for is in the file.
for file in CommandLine.arguments.dropFirst(2) {
    let code = (try? String(contentsOfFile: file, encoding: .utf8)) ?? ""
    for found in code.matches(of: #/"((?:pill|field|button|chip|plan|answer|error|mark|bar|panel|mac)\.[A-Za-z]+)"/#) {
        let key = String(found.1)
        if words.t(key) == key && words.tn(key, 2) == key { failed += 1; print("\(file): no words for \(key)") }
    }
}
print(failed == 0 ? "OK" : "\(failed) failed")
exit(failed == 0 ? 0 : 1)
