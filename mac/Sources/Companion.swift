import AppKit
import SwiftUI

/// Doji on the screen: what the mark, the pill and the card show, and what the user does with them. On Omarchy this is
/// qml/DojiCompanion.qml; docs/DESIGN.md lists the states. It takes the keyboard only when the user asks for it.
@MainActor final class Companion: ObservableObject {
    @Published var fieldOpen = false
    @Published var field = ""
    @Published private(set) var focused = false      // the keyboard is Doji's
    @Published private(set) var context: [String: Any]?   // what was on the screen at "ask about this"
    @Published private(set) var cardOpen = false
    @Published private(set) var card = Card()
    @Published private(set) var task = ""             // the running request, in a few words
    @Published var progress = ""                      // what it is doing right now, shown only when it takes long
    @Published private(set) var seconds = 0
    @Published private(set) var undoing = false
    @Published private(set) var copied = false
    @Published private(set) var perks = 0
    @Published private(set) var chosen = 0            // the button the keyboard is on
    @Published var spot = Rules.Spot.center
    @Published private(set) var makingRoom: Rules.Spot?   // another spot, as long as Doji points at something under this one
    @Published var hovered = false { didSet { if hovered != oldValue { wait() } } }

    let service: Service
    var words: Words { service.core.words }
    weak var window: CompanionWindow?
    var openControlPanel: (String) -> Void = { _ in }
    private var later: Card?                          // what the card goes back to after a question
    private var hiding: Timer?, expiring: Timer?, counting: Timer?

    init(_ service: Service) {
        self.service = service
        service.companion = self
    }

    var at: Rules.Spot { makingRoom ?? spot }
    var listening: Bool { service.voiceState == "listening" }
    var talking: Bool { !service.voiceState.isEmpty }   // or its words are being written down
    var typing: Bool { fieldOpen && !talking }
    var running: Bool { service.running }
    var paused: Bool { service.runState == "paused" }
    var showing: Bool { service.runState == "showing" }
    var yielding: Bool { service.runState == "waiting" }
    var asking: Bool { cardOpen && card.waits }
    var pillShown: Bool { fieldOpen || running || talking }
    var shown: Bool { pillShown || cardOpen }
    var buttons: [Card.Button] { card.buttons(words) }
    var mood: Mark.Mood {
        if paused, !talking { return .paused }
        if listening { return .listening }
        if asking { return .asking }
        if talking || running && !yielding && !showing { return .working }
        return cardOpen && card.kind == .failure ? .failed : .rest
    }
    var pill: String {
        if talking { return words.t(listening ? "pill.listening" : "pill.hearing") }
        return paused ? words.t("pill.paused") : showing ? words.t("pill.yourTurn") : yielding ? words.t("pill.waiting") : task.isEmpty ? words.t("pill.working") : task
    }
    var selected: Int { fieldOpen ? Int(context?.number("selectionChars") ?? 0) : 0 }
    var chips: [String] {
        var list: [String] = []
        if fieldOpen, let context { list.append([context.text("app"), context.text("title")].filter { !$0.isEmpty }.joined(separator: "  ·  ")) }
        if talking { return list }
        if paused { list.append(service.pauseReason) }
        else if running, !fieldOpen, !showing, seconds >= 8 {
            let time = Rules.elapsed(seconds)
            list.append(progress.isEmpty ? time : words.t("chip.step", progress, time))
        }
        if pillShown, !service.onlyApp.isEmpty { list.append(words.t("chip.only", service.onlyApp)) }
        return list.filter { !$0.isEmpty }
    }

    // MARK: called by the service

    func begin(_ name: String) {
        task = Rules.taskName(name)
        progress = ""
        seconds = 0
        later = nil
        if card.kind != .question { cardOpen = false }
        counting?.invalidate()
        counting = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self, self.running else { timer.invalidate(); return }
                if !self.paused { self.seconds += 1 }
            }
        }
    }

    func stream(_ text: String) { show(Card(kind: .answer, text: text, partial: true)) }
    func say(_ text: String) { show(Card(kind: .answer, text: text)) }
    func note(_ text: String) { show(Card(kind: .note, text: text)) }
    func fail(_ text: String) { show(Card(kind: .failure, text: text)) }

    func askPlan(_ plan: [String: Any]) {
        var card = Card(kind: .plan)
        card.steps = plan.list("steps").map { .init(text: $0.text("text"), oneWay: ($0["undoable"] as? Bool) == false) }
        card.text = words.tn("plan.title", card.steps.count)
        card.planId = plan.text("id")
        card.prompt = plan.text("prompt")
        show(card)
        expiring?.invalidate()
        expiring = Timer.scheduledTimer(withTimeInterval: max(1, plan.number("expiresAt") - Date().timeIntervalSince1970), repeats: false) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                if self.later?.kind == .plan { self.later = nil }
                else if self.cardOpen, self.card.kind == .plan { self.note(self.words.t("plan.expired")) }
            }
        }
    }

    /// Something Doji may do only after a yes (guard.py), or nothing when that is settled.
    func askFirst(_ question: [String: Any]?) {
        let open = cardOpen && card.kind == .question
        guard let question, !question.text("id").isEmpty else {
            if open, !Companion.own.contains(card.questionId) { endQuestion() }
            return
        }
        if open, card.questionId == question.text("id") { return }
        if cardOpen, !open { later = card }
        card = Card()
        var new = Card(kind: .question, text: question.text("text"))
        new.questionId = question.text("id")
        new.detail = question.text("detail")
        if !question.text("yes").isEmpty { new.yes = question.text("yes") }
        show(new)
    }

    // MARK: what the user allows

    private static let folders = "folders", screen = "screen", talk = "talk", microphone = "microphone", own = [folders, screen, talk, microphone]

    /// When Doji starts, until the user has answered each once.
    func welcome() {
        if !service.core.mayLook, !UserDefaults.standard.bool(forKey: "askedForFolders") { askForFolders() }
        else if !Allowed.both, !UserDefaults.standard.bool(forKey: "askedForScreen") { askForScreen() }
    }
    func askForFolders() {
        var new = Card(kind: .question, text: words.t("mac.folders"))
        new.questionId = Companion.folders
        new.detail = words.t("mac.foldersWhy")
        new.yes = words.t("mac.allow")
        show(new)
    }

    private var allowing: Timer?

    func askForScreen() {
        var new = Card(kind: .question, text: words.t("mac.screen"))
        new.questionId = Companion.screen
        new.detail = words.t("mac.screenWhy")
        new.yes = words.t("mac.allow")
        show(new)
    }

    /// One after the other, or macOS puts two questions on top of each other.
    private func allowScreen() {
        allowing?.invalidate()
        let until = Date().addingTimeInterval(300)
        var asked = false
        if !Allowed.control { note(words.t("mac.allowControl")); Allowed.askForControl() }
        allowing = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self, Date() < until else { timer.invalidate(); return }
                guard Allowed.control else { return }
                if Allowed.pictures { timer.invalidate(); self.note(self.words.t("mac.screenOpen")); return }
                if !asked { asked = true; self.note(self.words.t("mac.allowPictures")); Allowed.askForPictures() }
            }
        }
    }

    func askForTalking() {
        var new = Card(kind: .question, text: words.t("mac.talkSetUp"))
        new.questionId = Companion.talk
        new.detail = words.t("mac.talkWhy")
        new.yes = words.t("mac.setUp")
        show(new)
    }

    // MARK: talking (the core listens, see doji_linux/linux/stt.py)

    private var spoken = "", meaning = "", sending: Timer?

    /// The talk key went down, or came up.
    func talk(_ down: Bool) {
        if !service.baseURL.isEmpty, !service.canTalk { if down { askForTalking() }; return }
        service.listen(down ? "press" : "release")
    }
    /// Without a key to hold: it listens until the user pauses.
    func talkFreely() {
        if !service.baseURL.isEmpty, !service.canTalk { askForTalking() } else { service.listen("handsFree") }
    }

    func listen() {
        steppedIn()
        // An answer may be what the user talks about; a failure is over.
        if card.kind == .failure || card.kind == .note { cardOpen = false }
        setFocus(true)
    }

    /// The words show in the field and are sent a moment later, unless the user steps in: typing or a click keeps them there,
    /// Return sends them at once, Esc throws them away.
    func heard(_ text: String, means: String) {
        let typed = fieldOpen && !field.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        fieldOpen = true
        field = typed ? field + (field.last?.isWhitespace == true ? "" : " ") + text : text
        (spoken, meaning) = typed ? ("", "") : (text, means)
        setFocus(true)
        window?.caretToEnd()
        // With a question open, words that don't answer it wait for the user.
        guard !typed, !means.isEmpty || !asking else { return }
        sending = Timer.scheduledTimer(withTimeInterval: Rules.sendSeconds(text), repeats: false) { [weak self] _ in MainActor.assumeIsolated { self?.submit() } }
    }

    /// It ended without words.
    func unheard() { if !fieldOpen { setFocus(false) } }

    func couldNotListen(_ why: String) {
        if Microphone.allowed == .notDetermined { note(why); return }   // macOS is asking about it now
        guard [.denied, .restricted].contains(Microphone.allowed) else { fail(why); return }
        var new = Card(kind: .question, text: words.t("mac.microphone"))
        new.questionId = Companion.microphone
        new.detail = why
        new.yes = words.t("mac.openSettings")
        show(new)
    }

    func steppedIn() { sending?.invalidate(); sending = nil }
    func edited() { if field != spoken { steppedIn() } }

    private func endQuestion() {
        if !fieldOpen { setFocus(false) }
        if let later { card = later }
        cardOpen = later != nil
        later = nil
        wait()
    }

    func show(_ new: Card) {
        var new = new
        new.text = new.text.trimmingCharacters(in: .whitespacesAndNewlines)
        if cardOpen, card.kind == .question {
            if !new.text.isEmpty { later = new }
            return
        }
        guard !new.text.isEmpty else { cardOpen = false; return }
        undoing = false
        copied = false
        let settled = new.kind == .answer && !new.partial
        card = new
        chosen = buttons.firstIndex { $0.main } ?? 0
        cardOpen = true
        if settled { perks += 1 }
        wait()
    }

    /// Cards that need nothing from the user go away by themselves, but never under the user's hand.
    private func wait() {
        hiding?.invalidate()
        guard cardOpen, !asking, card.kind != .failure, !running, !focused, !hovered, !undoing else { return }
        hiding = Timer.scheduledTimer(withTimeInterval: Rules.cardSeconds(card.text), repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.cardOpen = false }
        }
    }
    func changed() { wait() }   // the run ended or began

    // MARK: opening and closing

    /// The hotkey, or a click on the mark. Goes to what needs an answer first, else to the field.
    func summon() {
        if talking { service.listen("cancel"); return }
        if focused { leave(done: true); return }
        if asking || paused || showing { fieldOpen = false; setFocus(true) } else { openField() }
    }

    /// The hotkey for "ask about this". Look first, so it shows the window the user is in.
    func askAboutScreen() {
        leave(done: true)
        Task {
            context = await service.look()
            openField()
        }
    }
    func leaveOutSelection() { Task { if let id = context?.text("id"), let new = await service.leaveOutSelection(id) { context = new } } }

    func openField() {
        if !shown { perks += 1 }
        fieldOpen = true
        setFocus(true)
    }

    private func setFocus(_ on: Bool) {
        focused = on
        service.holds = on
        window?.takeKeyboard(on)
        wait()
    }

    /// Give the keyboard back. `done` also puts away the card, unless it waits for an answer, and the typed words.
    func leave(done: Bool) {
        steppedIn()
        fieldOpen = false
        if done { field = ""; context = nil }
        if done, !asking { cardOpen = false }
        setFocus(false)
    }

    func back() {
        if talking { service.listen("cancel"); return }
        let toQuestion = asking && fieldOpen
        if asking, !fieldOpen { decide(false) }
        leave(done: true)
        if toQuestion { setFocus(true) }
    }

    func submit() {
        let answer = field == spoken ? meaning : ""
        meaning = ""
        if !answer.isEmpty {
            leave(done: true)
            switch answer {
            case "stop": service.cancel()
            case "resume": service.resume()
            case "next": service.next()
            default: if asking { decide(answer == "yes") }
            }
            return
        }
        let prompt = field.trimmingCharacters(in: .whitespacesAndNewlines)
        let about = context
        guard !prompt.isEmpty || about != nil else { return }
        leave(done: service.offline.isEmpty)   // the words stay for the next try while Doji isn't running
        service.submit(prompt, about: about)
    }

    // MARK: the buttons

    func press(_ button: Card.Button) {
        switch button.act {
        case .yes: decide(true)
        case .no: decide(false)
        case .undo: undo(card.undoId)
        case .copy:
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(card.text, forType: .string)
            copied = true
        case .move(let prompt): leave(done: true); service.submit(prompt)
        }
    }

    private func decide(_ yes: Bool) {
        let was = card
        if was.kind == .question {
            endQuestion()
            if was.questionId == Companion.folders {
                UserDefaults.standard.set(true, forKey: "askedForFolders")
                Task {
                    if yes { note(words.t(await service.core.askForFolders() ? "mac.foldersOpen" : "mac.foldersClosed")) }
                    welcome()   // the next one, if there is one
                }
                return
            }
            if was.questionId == Companion.screen {
                UserDefaults.standard.set(true, forKey: "askedForScreen")
                if yes { allowScreen() }
                return
            }
            if was.questionId == Companion.talk {
                if yes { service.setUpTalking(); Microphone.ask() }
                return
            }
            if was.questionId == Companion.microphone {
                if yes, let page = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone") { NSWorkspace.shared.open(page) }
                return
            }
            service.answer(was.questionId, yes)
            return
        }
        expiring?.invalidate()
        cardOpen = false
        setFocus(false)
        if was.planId.isEmpty { return }
        if yes { service.runPlan(was.planId, name: was.prompt.isEmpty ? task : was.prompt) } else { service.cancelPlan(was.planId) }
    }

    func undo(_ group: String) {
        if undoing { return }
        undoing = true
        Task {
            let (ok, said) = await service.undo(group)
            undoing = false
            ok ? note(said) : fail(said)
        }
    }

    func stop() {
        if talking { service.listen("cancel"); return }
        setFocus(false)
        service.cancel()
    }
    /// Resume when it is paused, Next while Doji shows something.
    func goOn() { setFocus(false); paused ? service.resume() : service.next() }

    /// A key while Doji has the keyboard. False: it goes on to the field.
    func key(_ event: NSEvent) -> Bool {
        let command = event.modifierFlags.contains(.command)
        if talking {   // nothing else has a meaning now, least of all the keys that are held down
            if event.keyCode == 53 || command && event.charactersIgnoringModifiers == "." { service.listen("cancel") }
            else if listening, [36, 76].contains(event.keyCode) { service.listen("finish") }
            return true
        }
        steppedIn()
        switch (event.keyCode, event.charactersIgnoringModifiers ?? "") {
        case (53, _): back()                                                   // Esc
        case (_, ",") where command: leave(done: true); openControlPanel("settings")
        case (_, ".") where command: stop()
        case (_, "z") where command && fieldOpen && field.isEmpty: undo("")
        case (36, _), (76, _):                                                 // Return
            if fieldOpen { submit() }
            else if asking { if buttons.indices.contains(chosen) { press(buttons[chosen]) } }
            else if paused || showing { goOn() }
        case (48, _) where !fieldOpen && asking, (124, _) where !fieldOpen && asking, (123, _) where !fieldOpen && asking:   // Tab, right, left
            let by = event.keyCode == 123 || event.modifierFlags.contains(.shift) ? buttons.count - 1 : 1
            chosen = (chosen + by) % max(1, buttons.count)
        default: return false
        }
        return true
    }

    /// Doji points at this; nothing: it is done. From the top left of the first screen.
    func makeRoom(for target: CGRect?) {
        let area = window?.area ?? .zero
        let new = target.flatMap { Rules.makeRoom(for: $0.offsetBy(dx: -area.minX, dy: -area.minY), at: spot, width: area.width) }
        if new != makingRoom { makingRoom = new }
    }

    func dropped(at center: Double, width: Double) {
        makingRoom = nil
        let new = Rules.spot(dropped: center, width: width)
        if new != spot { spot = new; service.save(["companionPosition": new.rawValue]) }
    }
}
