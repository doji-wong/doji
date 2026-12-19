import AppKit

/// Starts Doji's core (doji_linux) and stays connected to it, sends requests, and keeps what the companion and the menu bar
/// show. On Omarchy this is qml/DojiService.qml.
@MainActor final class Service: ObservableObject {
    @Published private(set) var runState = "idle"     // idle | working | waiting | showing | paused | asking | stopped (run_gate.py)
    @Published private(set) var runId = ""
    @Published private(set) var pauseReason = ""
    @Published private(set) var gameTurn = false
    @Published private(set) var inFlight = 0           // requests sent from here that aren't answered yet
    @Published private(set) var othersRun = false      // one from somewhere else, such as an automation
    @Published private(set) var settings: [String: Any] = [:]
    @Published private(set) var automations: [String: Any] = [:]
    @Published private(set) var baseURL = ""

    let core = Core()
    /// What only this app may do on the Mac; the core asks for it (Line.swift).
    private(set) lazy var desk = Desk(core.words)
    let overlay = Overlay()
    weak var companion: Companion?
    private var line: Line?
    private var startProblem = ""
    private var serial = 0                             // the newest request owns the card
    private var process: Process?
    private var listening: Task<Void, Never>?
    private let loadedAt = Int(Date().timeIntervalSince1970)
    private lazy var web: URLSession = {
        let how = URLSessionConfiguration.ephemeral
        how.timeoutIntervalForRequest = 86400          // the core says something every 15 seconds while it works
        how.timeoutIntervalForResource = .infinity
        how.httpMaximumConnectionsPerHost = 16
        how.connectionProxyDictionary = [:]            // it is on this computer
        return URLSession(configuration: how)
    }()

    var activeRun: Bool { inFlight > 0 || othersRun }
    var running: Bool { activeRun || ["working", "paused", "showing", "waiting"].contains(runState) || (runState == "asking" && !runId.isEmpty) }
    /// Why nothing works right now, or nothing.
    var offline: String { baseURL.isEmpty ? (startProblem.isEmpty ? core.words.t("error.offline") : startProblem) : "" }
    /// The only app the agent sees in private mode.
    var onlyApp: String {
        let id = settings.text("privateApp")
        return settings.list("openApps").first { $0.text("value") == id }?.text("label") ?? id
    }

    // MARK: the connection

    func start() {
        connect()
        Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in Task { @MainActor in self?.connect() } }
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in Task { @MainActor in self?.everyFewSeconds() } }
    }

    private var connecting = false
    /// Find the core where it wrote down its address. Start one only when nobody answers there: two at once would run every
    /// automation twice.
    private func connect() {
        guard baseURL.isEmpty, !connecting else { return }
        connecting = true
        Task {
            defer { connecting = false }
            if let url = core.address(), let found = await get(url + "/health"), found["contractVersion"] != nil {
                baseURL = url
                startProblem = ""
                companion?.welcome()
                listen()
                refresh()
            } else if process?.isRunning != true {
                launch()
            }
        }
    }

    private func launch() {
        let new = Process(), said = Pipe(), line = Line(desk.act)
        new.executableURL = core.python
        new.arguments = ["-m", "doji_linux"]
        new.currentDirectoryURL = core.folder
        new.environment = ProcessInfo.processInfo.environment.merging(core.environment) { $1 }.merging(line == nil ? [:] : ["DOJI_APP_LINE": "0"]) { $1 }
        new.standardInput = line?.theirs ?? FileHandle.nullDevice
        new.standardOutput = FileHandle.nullDevice
        new.standardError = said
        var last = ""
        said.fileHandleForReading.readabilityHandler = { from in
            let data = from.availableData
            if data.isEmpty { from.readabilityHandler = nil; return }
            let lines = String(decoding: data, as: UTF8.self).split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
            if let line = lines.last(where: { !$0.isEmpty }) { DispatchQueue.main.async { last = line } }
        }
        new.terminationHandler = { [weak self] gone in
            DispatchQueue.main.async {
                guard let self else { return }
                if gone.terminationStatus == 3 { self.startProblem = last }   // something it needs is missing (__main__.py)
                else if gone.terminationStatus != 0, !last.isEmpty { self.startProblem = self.core.words.t("error.start", last) }
                self.lost()
            }
        }
        do {
            try new.run()
            process = new
            self.line = line
            desk.line = line
            try? line?.theirs.close()   // so the line ends when the core does
            line?.start()
        } catch { startProblem = core.words.t("error.start", error.localizedDescription) }
    }

    /// Doji's core goes with the app that started it.
    func stop() {
        listening?.cancel()
        line?.end()   // it may wait for this thread, which waits for it
        if let process, process.isRunning {
            process.terminationHandler = nil
            process.terminate()
            process.waitUntilExit()
        }
    }

    private func lost() {
        listening?.cancel()
        baseURL = ""
        othersRun = false
        line = nil
        desk.hands.letGo()
        desk.hands.watch(false)
        overlay.hideHand()
        overlay.hideOutline()
        take(run: ["state": "idle"])
    }

    private func listen() {
        listening?.cancel()
        let url = baseURL
        listening = Task { [weak self, web, loadedAt] in
            while !Task.isCancelled {
                if let where_ = URL(string: "\(url)/v1/cursor/events?loaded=\(loadedAt)"), let (bytes, _) = try? await web.bytes(from: where_) {
                    do {
                        for try await line in bytes.lines { if let event = Rules.event(line) { self?.take(event) } }
                    } catch {}
                }
                if Task.isCancelled { return }
                if await self?.get(url + "/health") == nil { self?.lost(); return }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
    }

    // MARK: what the core says

    private func take(_ event: [String: Any]) {
        switch event.text("type") {
        case "snapshot": take(run: event.part("run"))
        case "run_state": take(run: event)
        case "settings": Task { await refreshSettings() }
        case "highlight": overlay.outline(event.part("frame").box, seconds: event.number("holdSeconds"))
        case "hide_hand": overlay.hideHand()
        case "begin_run": if inFlight == 0 { othersRun = true }
        case "thinking", "status_label": companion?.progress = Rules.plainLabel(event.text("label"))
        case "finish_run":
            overlay.hideHand()
            // Requests sent from here get their answer from their own stream. This is for the rest.
            guard inFlight == 0 else { return }
            othersRun = false
            let words = event.text("summary").trimmingCharacters(in: .whitespacesAndNewlines)
            if event.flag("ok") { companion?.say(words) }
            else if runState == "stopped" || event.flag("cancelled") { companion?.note(words) }
            else { companion?.fail(words) }
        default: break
        }
    }

    func take(run: [String: Any]) {
        let was = runState
        runId = run.text("runId")
        pauseReason = run.text("reason")
        gameTurn = run.flag("turn")
        runState = run["state"] as? String ?? "idle"
        companion?.askFirst(runState == "asking" ? run.part("question") : nil)
        // A request from somewhere else gets a name in the pill too.
        if runState == "working", inFlight == 0, !["working", "paused", "asking", "showing", "waiting"].contains(was) { companion?.begin(run.text("prompt")) }
    }

    // MARK: requests

    func submit(_ prompt: String, about context: [String: Any]? = nil) {
        var body: [String: Any] = ["prompt": prompt, "preview": true]
        if let context { body["contextId"] = context.text("id") }
        send(body, name: prompt.isEmpty ? context?.text("defaultQuestion") ?? "" : prompt)
    }
    /// What is on the screen right now, for "ask about this". Nothing when the core isn't there.
    func look() async -> [String: Any]? { await call("/v1/context/capture").map { $0.part("context") }.flatMap { $0.isEmpty ? nil : $0 } }
    func leaveOutSelection(_ context: String) async -> [String: Any]? { await call("/v1/context/drop_selection", ["id": context]).map { $0.part("context") }.flatMap { $0.isEmpty ? nil : $0 } }
    func runPlan(_ id: String, name: String) { send(["planId": id], name: name) }

    private func send(_ body: [String: Any], name: String) {
        guard !baseURL.isEmpty else { companion?.fail(offline); connect(); return }
        serial += 1
        inFlight += 1
        companion?.begin(name)
        let mine = serial, request = post("/v1/agent/ask", body)
        Task {
            var answered = false, tier = ""
            if let (bytes, _) = try? await web.bytes(for: request) {
                do {
                    for try await line in bytes.lines {
                        guard let event = Rules.event(line) else { continue }
                        switch event.text("type") {
                        case "start": tier = event.text("tier")
                        // Only a plain answer is worth reading while it comes in. The rest is the agent thinking aloud.
                        case "delta": if tier == "answer", mine == serial { companion?.stream(event.text("text")) }
                        case "done": answered = true; finished(event.part("result"), mine)
                        default: break
                        }
                    }
                } catch {}
            }
            inFlight -= 1
            if !answered, mine == serial { companion?.fail(core.words.t("error.connection")) }
            refresh()
        }
    }

    private func finished(_ result: [String: Any], _ mine: Int) {
        if result.text("status") == "needs_confirmation", result["plan"] != nil { companion?.askPlan(result.part("plan")); return }
        // A late answer to an older request doesn't replace what the user is waiting for.
        if mine != serial, inFlight > 1 { return }
        var card = Card(text: result.text("summary"))
        if result.number("undoable") > 0 { card.undoId = result.text("actionGroupId") }
        card.aside = result.text("note")
        card.moves = result.list("suggestedActions").filter { !$0.text("title").isEmpty && $0.text("title") != "Undo" }.map { .init(title: $0.text("title"), prompt: $0.text("prompt")) }
        card.kind = result.flag("ok") ? .answer : ["stopped", "cancelled"].contains(result.text("status")) ? .note : .failure
        companion?.show(card)
    }

    func cancel() { Task { _ = await call("/v1/agent/cancel"); othersRun = false } }
    func resume() { Task { _ = await call("/v1/agent/resume") } }
    func next() { Task { _ = await call("/v1/agent/next") } }
    func cancelPlan(_ id: String) { Task { if let said = await call("/v1/agent/plans/cancel", ["planId": id])?.text("summary"), !said.isEmpty { companion?.note(said) } } }
    func answer(_ id: String, _ yes: Bool) {
        Task { if let said = await call("/v1/agent/answer", ["id": id, "yes": yes]), !said.flag("ok") { companion?.note(said.text("summary")) } }
    }
    func undo(_ group: String) async -> (Bool, String) {
        let said = await call("/v1/agent/actions/undo", group.isEmpty ? [:] : ["groupId": group])
        return (said?.flag("ok") ?? false, said?.text("summary") ?? core.words.t("error.notDone"))
    }
    func save(_ patch: [String: Any]) { Task { if let new = await call("/v1/agent/settings", patch), new.flag("ok") || new["codingAgent"] != nil { settings = new } } }
    func toggleAutomations() { Task { _ = await call("/v1/agent/automations/pause"); await refreshAutomations() } }

    /// While Doji has the keyboard it must not type: it would land there. The core forgets this after 90 seconds.
    var holds = false { didSet { if holds != oldValue { report(); if holds { Task { _ = await call("/v1/agent/warm") } } } } }
    private var reported = Date.distantPast
    private func report() { reported = Date(); Task { _ = await call("/v1/agent/hold", ["on": holds]) } }

    private func refresh() { Task { await refreshSettings(); await refreshAutomations() } }
    private func refreshSettings() async { if let new = await get(baseURL + "/v1/agent/settings") { settings = new } }
    private func refreshAutomations() async { if let new = await get(baseURL + "/v1/agent/automations") { automations = new } }

    private var away = false
    private func everyFewSeconds() {
        guard !baseURL.isEmpty else { return }
        Task { await refreshAutomations() }
        if holds, Date().timeIntervalSince(reported) > 55 { report() }
        // For "when I come back". Only looked at while an automation asks for it.
        guard automations.flag("wantsIdle"), !automations.flag("paused"), let any = CGEventType(rawValue: ~0) else { return }
        let rested = CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: any)
        if (rested >= 60) != away {
            away.toggle()
            Task { [away] in _ = await call("/v1/agent/automations/idle", ["idle": away, "idleSeconds": away ? 60 : 0]) }
        }
    }

    // MARK: HTTP

    private func post(_ path: String, _ body: [String: Any]) -> URLRequest {
        var request = URLRequest(url: URL(string: baseURL + path)!)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        return request
    }
    @discardableResult private func call(_ path: String, _ body: [String: Any] = [:]) async -> [String: Any]? {
        guard !baseURL.isEmpty, let (data, _) = try? await web.data(for: post(path, body)) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }
    private func get(_ url: String) async -> [String: Any]? {
        guard let url = URL(string: url) else { return nil }
        var request = URLRequest(url: url)
        request.timeoutInterval = 5
        guard let (data, _) = try? await web.data(for: request) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }
}

/// Where Doji's core is: inside the app, or for a build on a developer's Mac where mac/build.sh says.
struct Core {
    let folder: URL, python: URL, words: Words
    let environment: [String: String]
    private let temp: String
    /// Its presence tells the core that it may look into Desktop, Documents and Downloads (file_undo.py).
    private let allowed: URL

    init(_ app: Bundle = .main) {
        let inside = app.resourceURL ?? URL(fileURLWithPath: "/")
        func place(_ key: String) -> URL? { (app.object(forInfoDictionaryKey: key) as? String).map { URL(fileURLWithPath: $0) } }
        folder = place("DojiCore") ?? inside.appendingPathComponent("core")
        python = (place("DojiPython") ?? inside.appendingPathComponent("python")).appendingPathComponent("bin/python3")
        words = Words(try? Data(contentsOf: folder.appendingPathComponent("qml/i18n/en.json")))
        // A test build keeps its settings and copies apart from the user's.
        if let data = place("DojiData")?.path {
            temp = data + "/tmp"
            allowed = URL(fileURLWithPath: data + "/share/doji/folders-allowed")
            try? FileManager.default.createDirectory(atPath: temp, withIntermediateDirectories: true)
            environment = ["XDG_CONFIG_HOME": data + "/config", "XDG_DATA_HOME": data + "/share", "TMPDIR": temp, "PYTHONDONTWRITEBYTECODE": "1"]
        } else {
            temp = NSTemporaryDirectory()
            allowed = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/share/doji/folders-allowed")
            environment = ["TMPDIR": temp, "PYTHONDONTWRITEBYTECODE": "1"]
        }
    }

    var mayLook: Bool { FileManager.default.fileExists(atPath: allowed.path) }

    /// macOS asks the user about each folder the first time, and waits. True when the answer was yes to all of them.
    func askForFolders() async -> Bool {
        await Task.detached { [allowed] in
            let files = FileManager.default
            let open = [FileManager.SearchPathDirectory.desktopDirectory, .documentDirectory, .downloadsDirectory].map { folder in
                files.urls(for: folder, in: .userDomainMask).first.flatMap { try? files.contentsOfDirectory(atPath: $0.path) } != nil
            }
            guard !open.contains(false) else { return false }
            try? files.createDirectory(at: allowed.deletingLastPathComponent(), withIntermediateDirectories: true)
            return files.createFile(atPath: allowed.path, contents: nil)
        }.value
    }

    func address() -> String? {
        guard let data = FileManager.default.contents(atPath: temp + "/doji/runtime-manifest.json"),
              let said = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return said["baseURL"] as? String
    }
}
