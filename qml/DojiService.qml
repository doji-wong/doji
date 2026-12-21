import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import "panel.js" as Panel

// Runs in the background of the Omarchy shell: starts the local Doji daemon and stays connected to
// it, sends requests, and keeps the state that the companion, the cursor and the panel show.
Item {
  id: serviceRoot

  property var shell: null
  property var manifest: null

  readonly property string home: Quickshell.env("HOME")
  readonly property string tmpDir: (Quickshell.env("TMPDIR") || "/tmp").replace(/\/$/, "")
  readonly property string manifestPath: tmpDir + "/doji/runtime-manifest.json"
  readonly property string curlAuthPath: tmpDir + "/doji/curl-auth"
  readonly property string pluginDir: (manifest && manifest.__sourceDir) ? String(manifest.__sourceDir) : (home + "/.config/omarchy/plugins/doji")

  property string baseURL: ""
  property string apiToken: ""
  property bool daemonReady: false
  property bool activeRun: false
  // idle | working | waiting | showing | paused | asking | stopped, and why it is paused (see doji_linux/run_gate.py).
  property string runState: "idle"
  property bool gameTurn: false   // the user's turn in a game, not a step of a guide
  property string runId: ""          // empty when an agent outside of Doji's own runs asks something
  property string pauseReason: ""
  // Hold to talk: "" | listening | hearing (turning it into words). The daemon records; this shows it.
  property string voiceState: ""
  property real voiceLevel: 0        // 0 to 1
  property bool watching: false
  property string watchTitle: ""
  property int watchSlides: 0
  property int watchSegments: 0
  readonly property bool canTalk: !!(settingsData.sttStatus && settingsData.sttStatus.ready)
  property var recentRuns: []
  // The control panel is open, so it has the keyboard.
  property bool panelOpen: false
  readonly property bool hasKeyboard: companion.focused || panelOpen
  // Since when this code runs. The daemon compares it with the files, to notice an old shell.
  readonly property real loadedAt: Date.now() / 1000
  property string startProblem: ""   // why Doji couldn't start, until it can
  property bool startExplained: false   // setupData has the way to fix it
  // Why nothing works right now, in a sentence; empty while Doji runs.
  readonly property string offline: daemonReady && baseURL ? "" : startProblem || companion.words.t("error.offline")

  // Requests sent from here, streamed back one curl each. The newest one owns the companion's card.
  property int runSerial: 0
  property int panelRunsInFlight: 0
  property var settingsData: ({})
  readonly property string onlyApp: Panel.onlyApp(settingsData)
  property var setupData: ({})       // what Doji needs, see doji_linux/setup_check.py
  property bool checkingSetup: false
  property var usageData: ({})
  property var automationsData: ({})
  property var skillsData: ({})
  property var actionsData: ({})
  // "Ask about this": what was on screen when the hotkey was pressed (see /v1/context/capture).
  property var screenContext: null
  readonly property bool automationsPaused: !!(automationsData && automationsData.paused)
  readonly property bool automationRunning: !!(automationsData && automationsData.runningId)

  // Where Doji acts on the screen, in global coordinates; shown by DojiCursorOverlay.
  property bool cursorVisible: false
  property bool cursorStepping: false
  property bool cursorDragging: false
  property real cursorX: 0
  property real cursorY: 0
  property bool targetVisible: false
  property rect target: Qt.rect(0, 0, 0, 0)

  signal clicked()   // Doji pressed a mouse button

  // Doji shows where something is (DojiPointing): the dog leaves its place next to the pill for the target.
  property string targetWords: ""
  property point dogHome: Qt.point(0, 0)
  property bool dogAway: false
  property bool dogOut: false
  readonly property string pillAt: companion.position
  property bool pointHeld: false    // it stays for a while after the answer

  function pointAt(ev) {
    var first = !dogAway
    target = Qt.rect(Number(ev.frame.x || 0), Number(ev.frame.y || 0), Number(ev.frame.width || 0), Number(ev.frame.height || 0))
    if (first) dogHome = companion.markPlace()
    companion.makeRoom(target)
    targetTimer.stop()
    backTimer.stop()
    cursorVisible = false
    targetWords = String(ev.text || "")
    dogAway = true
    pointHeld = !!ev.holdSeconds
    if (pointHeld) {
      pointTimer.interval = Math.round(Number(ev.holdSeconds) * 1000)
      pointTimer.restart()
    }
    // First at home, then off.
    Qt.callLater(function() {
      serviceRoot.dogOut = true
      serviceRoot.targetVisible = true
    })
  }

  function stopPointing() {
    pointTimer.stop()
    pointHeld = false
    if (!dogAway) return
    targetVisible = false
    companion.makeRoom(null)
    dogHome = companion.markPlace()
    dogOut = false
    backTimer.restart()
  }

  function nextStep() {
    httpJson("POST", "/v1/agent/next", {}, null)
  }

  Timer { id: pointTimer; onTriggered: serviceRoot.stopPointing() }
  Timer { id: backTimer; interval: companion.look.fly; onTriggered: serviceRoot.dogAway = false }
  // What it pointed at has moved or gone.
  Connections {
    target: Hyprland
    function onRawEvent(event) {
      if (serviceRoot.pointHeld && ["workspacev2", "openwindow", "closewindow", "movewindowv2", "fullscreen"].indexOf(event.name) >= 0) serviceRoot.stopPointing()
    }
  }

  // The daemon writes its address and local key here. Start one only when there is no address, or nobody answers
  // there: two daemons at once would run every automation twice.
  function readManifestText(raw) {
    var url = "", tok = ""
    try {
      var parsed = JSON.parse(String(raw || ""))
      url = String(parsed.baseURL || "").replace(/\/$/, "")
      tok = String(parsed.token || "")
    } catch (e) {}
    if (url) probeHealthAndConnect(url, tok)
    else ensureDaemonStarted()
  }

  function probeHealthAndConnect(candidateUrl, candidateToken) {
    var xhr = new XMLHttpRequest()
    xhr.open("GET", candidateUrl + "/health")
    xhr.onreadystatechange = function() {
      if (xhr.readyState !== XMLHttpRequest.DONE) return
      if (xhr.status === 200) {
        if (candidateUrl !== baseURL || candidateToken !== apiToken || !daemonReady) {
          baseURL = candidateUrl
          apiToken = candidateToken || ""
          daemonReady = true
          startProblem = ""
          startExplained = false
          if (panelOpen) checkSetup()
          reconnectSse()
          refreshAll()
        }
      } else {
        // The address is from a daemon that is gone.
        baseURL = ""
        apiToken = ""
        daemonReady = false
        ensureDaemonStarted()
      }
    }
    xhr.send()
  }

  function ensureDaemonStarted() {
    if (daemonReady && baseURL) return
    if (!daemonProc.running) {
      daemonProc.command = ["python3", "-m", "doji_linux"]
      daemonProc.workingDirectory = pluginDir
      daemonProc.running = true
    }
  }

  function reconnectSse() {
    if (!baseURL) return
    if (sseProc.running) sseProc.running = false
    sseProc.command = ["curl", "-sN", "--no-buffer", "-K", curlAuthPath, baseURL + "/v1/cursor/events?loaded=" + Math.floor(loadedAt)]
    sseProc.running = true
  }

  function handleCursorEventLine(line) {
    var trimmed = String(line || "").trim()
    if (trimmed.indexOf("data:") !== 0) return
    var jsonStr = trimmed.slice(5).trim()
    if (!jsonStr) return
    try {
      var ev = JSON.parse(jsonStr)
      applyCursorEvent(ev)
    } catch (e) {}
  }

  function applyCursorEvent(ev) {
    if (!ev || !ev.type) return
    if (ev.type === "snapshot") {
      voiceState = ""
      stopPointing()
      applyRunState(ev.run || { state: "idle" })
    } else if (ev.type === "voice") {
      applyVoice(ev)
    } else if (ev.type === "watch") {
      watching = !!ev.active
      watchTitle = String(ev.title || "")
      watchSlides = Number(ev.slideCount || 0)
      watchSegments = Number(ev.transcriptCount || 0)
    } else if (ev.type === "run_state") {
      applyRunState(ev)
    } else if (ev.type === "make_way") {
      companion.stepAside()
    } else if (ev.type === "settings") {
      refreshSettings()
    } else if (ev.type === "begin_run") {
      activeRun = true
    } else if (ev.type === "thinking" || ev.type === "status_label") {
      companion.progress = Panel.plainLabel(ev.label)
    } else if (ev.type === "highlight") {
      if (!ev.frame) return
      target = Qt.rect(Number(ev.frame.x || 0), Number(ev.frame.y || 0), Number(ev.frame.width || 0), Number(ev.frame.height || 0))
      targetWords = ""
      targetVisible = true
      targetTimer.interval = Math.max(600, Math.round(Number(ev.holdSeconds || 1.2) * 1000))
      targetTimer.restart()
    } else if (ev.type === "point") {
      if (ev.frame) pointAt(ev)
    } else if (ev.type === "point_end") {
      targetVisible = false   // the dog waits there for the next step
    } else if (ev.type === "hide_hand") {
      cursorVisible = false
      cursorStepping = false
      cursorDragging = false
    } else if (ev.type === "finish_run") {
      cursorVisible = false
      cursorStepping = false
      cursorDragging = false
      if (!pointHeld) stopPointing()
      // Requests sent from here get their answer from their own stream. This is for the rest:
      // automations, other programs and the web page.
      if (panelRunsInFlight > 0) return
      activeRun = false
      var summary = String(ev.summary || "").trim()
      if (ev.ok) companion.say(summary)
      else if (runState === "stopped" || ev.cancelled) companion.note(summary)
      else companion.fail(summary)
    } else if (ev.type === "pointer_step" && ev.x !== undefined && ev.x !== null && ev.y !== undefined && ev.y !== null) {
      cursorStepping = true
      cursorDragging = !!ev.dragging
      cursorX = Number(ev.x)
      cursorY = Number(ev.y)
      cursorVisible = true
      cursorTimer.restart()
    } else if (ev.x !== undefined && ev.x !== null && ev.y !== undefined && ev.y !== null) {
      // move_to, click, type, scroll, drag
      var nx = Number(ev.x), ny = Number(ev.y)
      cursorStepping = (Math.abs(cursorX - nx) <= 2 && Math.abs(cursorY - ny) <= 2)
      if (ev.type === "drag") cursorDragging = true
      else if (ev.type === "click" || ev.type === "scroll" || ev.type === "move_to") cursorDragging = false
      cursorX = nx
      cursorY = ny
      cursorVisible = true
      cursorTimer.restart()
      if (ev.type === "click") clicked()
    }
  }

  function applyVoice(ev) {
    if (ev.state === "level") {
      voiceLevel = Number(ev.level || 0)
      return
    }
    voiceLevel = 0
    if (ev.state === "listening") {
      companion.listen()
      if (!canTalk) refreshSettings()   // it was set up a moment ago
    }
    voiceState = ev.state === "listening" || ev.state === "hearing" ? ev.state : ""
    if (ev.state === "words") {
      companion.heard(String(ev.text || ""), String(ev.means || ""))
    } else if (!voiceState) {
      companion.unheard()
      if (ev.state === "nothing") companion.note(ev.text)
      else if (ev.state === "failed") companion.fail(ev.text)
    }
  }

  // press | release | handsFree | finish | cancel (see doji_linux/server.py). The talk key doesn't come
  // through here: script/talk.sh goes straight to the daemon.
  function listen(action) {
    if (!baseURL) companion.fail(offline)
    httpJson("POST", "/v1/voice/listen", { action: action }, null)
  }

  function httpJson(method, path, bodyObj, callback) {
    if (!baseURL) {
      ensureDaemonStarted()
      return
    }
    var xhr = new XMLHttpRequest()
    xhr.open(method, baseURL + path)
    if (apiToken) {
      xhr.setRequestHeader("Authorization", "Bearer " + apiToken)
    }
    if (bodyObj !== null && bodyObj !== undefined) {
      xhr.setRequestHeader("Content-Type", "application/json")
    }
    xhr.onreadystatechange = function() {
      if (xhr.readyState === XMLHttpRequest.DONE) {
        if (xhr.status === 0 || xhr.status === 401) {
          daemonReady = false
          baseURL = ""
          apiToken = ""
          manifestFile.reload()
          if (xhr.status === 0) ensureDaemonStarted()
          if (callback) callback(xhr.status, null)
          return
        }
        var parsed = null
        try { parsed = JSON.parse(xhr.responseText || "{}") } catch (e) {}
        if (callback) callback(xhr.status, parsed)
      }
    }
    xhr.send(bodyObj !== null && bodyObj !== undefined ? JSON.stringify(bodyObj) : null)
  }

  function refreshSettings() {
    httpJson("GET", "/v1/agent/settings", null, function(st, data) {
      if (st === 200 && data) settingsData = data
    })
  }

  property bool checkOnceMore: false
  function checkSetup() {
    if (!baseURL) return
    if (checkingSetup) { checkOnceMore = true; return }
    checkingSetup = true
    httpJson("GET", "/v1/setup", null, function(st, data) {
      checkingSetup = false
      if (st === 200 && data) setupData = data
      if (checkOnceMore) { checkOnceMore = false; checkSetup() }
    })
  }

  function refreshAll() {
    if (!baseURL) return
    refreshSettings()
    refreshRuns()
    refreshUsage()
    refreshAutomations()
    refreshSkills()
    refreshActions()
  }

  function refreshRuns() {
    httpJson("GET", "/v1/agent/sessions", null, function(st, data) {
      if (st === 200 && data && data.recentRuns) recentRuns = data.recentRuns
    })
  }

  // For something the user did in the panel: cb(ok, summary, data).
  function act(path, body, cb) {
    if (!baseURL) {
      ensureDaemonStarted()
      if (cb) cb(false, offline, null)
      return
    }
    httpJson("POST", path, body, function(st, data) {
      var ok = st === 200 && !!data && data.ok !== false
      if (cb) cb(ok, String(data && (data.summary || data.message) || (ok ? "" : companion.words.t("error.notDone"))), data)
    })
  }

  // ---- Plan preview ----
  // Streams like a normal request, so a plan shows its progress and can be stopped.
  function runPlan(planId, name) {
    if (planId) send({ planId: planId }, name)
  }

  function cancelPlan(planId) {
    httpJson("POST", "/v1/agent/plans/cancel", { planId: planId }, function(st, data) {
      if (data && data.summary) companion.note(String(data.summary))
    })
  }

  // ---- Action history / undo ----
  function refreshActions() {
    if (!baseURL) return
    httpJson("GET", "/v1/agent/actions", null, function(st, data) {
      if (st === 200 && data) actionsData = data
    })
  }

  function undoActions(groupId, cb) {
    act("/v1/agent/actions/undo", groupId ? { groupId: groupId } : {}, function(ok, summary) {
      refreshActions()
      if (cb) cb(ok, summary)
    })
  }

  function clearActions() {
    act("/v1/agent/actions/clear", {}, refreshActions)
  }

  // ---- Skills ----
  function refreshSkills() {
    if (!baseURL) return
    httpJson("GET", "/v1/agent/skills", null, function(st, data) {
      if (st === 200 && data) skillsData = data
    })
  }

  // cb(ok, summary, data): data carries extras such as import "held" skills or an export path.
  function skillAction(path, body, cb) {
    act(path, body, function(ok, summary, data) {
      refreshSkills()
      if (cb) cb(ok, summary, data)
    })
  }

  // Its result shows like every other run's. Here only what comes before: steps to look at, or why it didn't start.
  function runSkill(id) {
    act("/v1/agent/skills/run", { id: id, preview: true }, function(ok, summary, data) {
      refreshSkills()
      refreshActions()
      if (data && data.status === "needs_confirmation") companion.askPlan(data.plan)
      else if (!ok && !(data && data.status)) companion.fail(summary)
    })
  }

  // ---- Automations ----
  function refreshAutomations() {
    if (!baseURL) return
    httpJson("GET", "/v1/agent/automations", null, function(st, data) {
      if (st === 200 && data) automationsData = data
    })
  }

  // cb(ok, summary) lets the panel show the daemon's own message (saved, or why not).
  function automationAction(path, body, cb) {
    act(path, body, function(ok, summary) {
      refreshAutomations()
      if (cb) cb(ok, summary)
    })
  }

  function createAutomation(text, allowLlm, cb) {
    automationAction("/v1/agent/automations/create", { text: text, budget: allowLlm ? "allow_llm" : "local_only" }, cb)
  }
  function toggleAutomation(id, cb) { automationAction("/v1/agent/automations/toggle", { id: id }, cb) }
  function allowAgent(id, allowed, cb) { automationAction("/v1/agent/automations/agent", { id: id, allowed: allowed }, cb) }
  function deleteAutomation(id, cb) { automationAction("/v1/agent/automations/delete", { id: id }, cb) }
  function runAutomationNow(id) {
    automationAction("/v1/agent/automations/run", { id: id }, function(ok, summary) { if (!ok) companion.fail(summary) })
  }
  function toggleAutomationsPaused(cb) { automationAction("/v1/agent/automations/pause", {}, cb) }

  function refreshUsage() {
    if (!baseURL) return
    httpJson("GET", "/v1/agent/usage", null, function(st, data) {
      if (st === 200 && data) usageData = data
    })
  }

  // The user uses the same plans, so ask them again. Takes a few seconds.
  function refreshPlans() {
    if (!baseURL) return
    httpJson("POST", "/v1/agent/usage/refresh", {}, function(st, data) {
      if (st === 200 && data) usageData = data
    })
  }

  function resetUsage() {
    if (!baseURL) return
    httpJson("POST", "/v1/agent/usage/reset", {}, function(st, data) {
      if (st === 200 && data) usageData = data
    })
  }

  // `name` is what the pill calls the request, when the words aren't the user's own.
  function submitPrompt(promptText, contextId, name) {
    var prompt = String(promptText || "").trim()
    // With a screen capture an empty question is fine: the daemon asks its default one.
    if (!prompt && !contextId) return
    // preview: several steps, or steps that can't be undone, come back as a plan to run or cancel.
    var body = { prompt: prompt, preview: true }
    if (contextId) body.contextId = contextId
    send(body, name || prompt)
  }

  function send(body, name) {
    if (!baseURL) {
      ensureDaemonStarted()
      companion.fail(offline)
      return
    }
    stopPointing()
    runSerial += 1
    panelRunsInFlight += 1
    activeRun = true
    companion.begin(name)
    // One curl per request, so a new one never cuts off an answer that is still coming in.
    var proc = askProcComponent.createObject(serviceRoot, { serial: runSerial })
    proc.command = [
      "curl", "-sN", "--no-buffer", "-K", curlAuthPath, "-X", "POST",
      "-H", "Content-Type: application/json",
      "--data-binary", JSON.stringify(body),
      baseURL + "/v1/agent/ask"
    ]
    proc.running = true
  }

  function handleAskLine(proc, line) {
    var trimmed = String(line || "").trim()
    if (trimmed.indexOf("data:") !== 0) return
    var ev = null
    try { ev = JSON.parse(trimmed.slice(5).trim()) } catch (e) { return }
    if (!ev || !ev.type) return
    if (ev.type === "start") {
      proc.tier = String(ev.tier || "")
    } else if (ev.type === "delta") {
      // Only a plain answer is worth reading while it comes in. For anything else the words are
      // the agent thinking aloud, and the pill already names the task.
      if (proc.tier === "answer" && proc.serial === runSerial) companion.stream(String(ev.text || ""))
    } else if (ev.type === "done") {
      proc.gotDone = true
      applyRunResult(proc.serial, ev.result || {})
    }
  }

  function applyRunResult(serial, data) {
    var summary = String(data.summary || "")
    if (data.actionGroupId) refreshActions()
    if (data.status === "needs_confirmation" && data.plan) {
      companion.askPlan(data.plan)
      return
    }
    // A late answer to an older request doesn't replace what the user is waiting for.
    if (serial !== runSerial && panelRunsInFlight > 1) return
    var extra = {
      undoId: Number(data.undoable || 0) > 0 ? String(data.actionGroupId || "") : "",
      aside: String(data.note || ""),
      moves: (data.suggestedActions || []).filter(function(a) { return a && a.title && a.title !== "Undo" })
    }
    if (data.ok) companion.say(summary, extra)
    else if (data.status === "stopped" || data.status === "cancelled") companion.note(summary, extra)
    else companion.fail(summary, extra)
  }

  function finishAskProc(proc) {
    panelRunsInFlight = Math.max(0, panelRunsInFlight - 1)
    if (panelRunsInFlight === 0) activeRun = false
    if (!proc.gotDone && proc.serial === runSerial) companion.fail(companion.words.t("error.connection"))
    refreshAll()
    Qt.callLater(function() { proc.destroy() })
  }

  function applyRunState(run) {
    var started = run.state === "working" && ["working", "paused", "asking", "showing", "waiting"].indexOf(runState) < 0
    runId = String(run.runId || "")
    runState = String(run.state || "idle")
    gameTurn = !!run.turn
    pauseReason = String(run.reason || "")
    if ((runState === "idle" || runState === "stopped") && !pointHeld) stopPointing()
    companion.askFirst(run.state === "asking" ? run.question : null)
    // A request from somewhere else, such as an automation, gets a name in the pill too.
    if (started && panelRunsInFlight === 0) companion.begin(String(run.prompt || ""))
  }

  function resumeRun() {
    httpJson("POST", "/v1/agent/resume", {}, null)
  }

  function answerQuestion(id, yes) {
    httpJson("POST", "/v1/agent/answer", { id: id, yes: yes }, function(st, data) {
      if (data && !data.ok && data.summary) companion.note(String(data.summary))
    })
  }

  function cancelActiveRun() {
    if (!baseURL) return
    httpJson("POST", "/v1/agent/cancel", {}, function() { activeRun = false })
  }

  function resetSessions(cb) {
    act("/v1/agent/sessions/reset", {}, function(ok, summary) {
      refreshRuns()
      if (cb) cb(ok, summary)
    })
  }

  function saveSettings(patch, cb) {
    act("/v1/agent/settings", patch, function(ok, summary, data) {
      if (ok && data) settingsData = data
      if (cb) cb(ok, summary)
    })
  }

  function testVoice(cb) { act("/v1/voice/test", {}, cb) }
  function stopWatching(cb) {
    httpJson("POST", "/v1/watch/stop", {}, function(status, data) {
      watching = false
      if (data && data.summary) companion.showAnswer(String(data.summary), data.ok !== false, false)
      if (cb) cb(status, data)
    })
  }

  // The Doji hotkey: an answer Doji waits for, else the field to type in.
  function toggleMiniCommand() {
    screenContext = null
    controlPanel.close()
    companion.summon()
  }

  // Look first, then open the field, so the picture shows the user's window and not Doji.
  function askAboutScreen() {
    controlPanel.close()
    companion.leave(true)
    if (!baseURL) {
      companion.openField()
      return
    }
    warmEngine()
    httpJson("POST", "/v1/context/capture", {}, function(st, data) {
      screenContext = st === 200 && data && data.context ? data.context : null
      companion.openField()
    })
  }

  function dropContextSelection() {
    if (!screenContext || !baseURL) return
    var cid = screenContext.id
    httpJson("POST", "/v1/context/drop_selection", { id: cid }, function(st, data) {
      if (st === 200 && data && data.context && screenContext && screenContext.id === cid) screenContext = data.context
    })
  }

  // The fast engine starts while the user types, so the first step comes sooner.
  function warmEngine() {
    if (baseURL) httpJson("POST", "/v1/agent/warm", {}, null)
  }

  function openControlPanel(section) {
    companion.leave(false)
    controlPanel.open(JSON.stringify({ section: section || "" }))
  }

  function openWebControl() {
    if (!baseURL) return
    Quickshell.execDetached(["xdg-open", baseURL + "/control"])
  }

  // While Doji's own field or panel has the keyboard, Doji must not type: it would land there.
  onHasKeyboardChanged: {
    reportKeyboard()
    if (hasKeyboard) warmEngine()
  }
  function reportKeyboard() {
    if (baseURL) httpJson("POST", "/v1/agent/hold", { on: hasKeyboard }, null)
  }
  // The daemon forgets it after 90 seconds, in case the shell is gone.
  Timer { interval: 60000; repeat: true; running: serviceRoot.hasKeyboard; onTriggered: serviceRoot.reportKeyboard() }

  // `omarchy-shell doji <name>`. ShellIpc answers on the shell's own socket, 45 ms sooner than an
  // IpcHandler does, so the hotkey feels instant.
  ShellIpc {
    target: "doji"

    function toggleMini(): void {
      serviceRoot.toggleMiniCommand()
    }

    function askAboutScreen(): void {
      serviceRoot.askAboutScreen()
    }

    function openControl(): void {
      serviceRoot.openControlPanel()
    }

    function runPrompt(prompt: string): void {
      serviceRoot.submitPrompt(prompt)
    }

    function toggleAutomationsPaused(): void {
      serviceRoot.toggleAutomationsPaused(null)
    }
    // Listens until you pause. For holding a key while you talk, see script/talk.sh.
    function talk(): void {
      serviceRoot.listen("handsFree")
    }
    function cancelRun(): void {
      serviceRoot.cancelActiveRun()
    }
    function resumeRun(): void {
      serviceRoot.resumeRun()
    }
  }

  FileView {
    id: manifestFile
    path: serviceRoot.manifestPath
    watchChanges: true
    printErrors: false
    onLoaded: serviceRoot.readManifestText(text())
    onLoadFailed: serviceRoot.ensureDaemonStarted()
    onFileChanged: reload()
  }

  Process {
    id: daemonProc
    running: false
    property string report: ""
    property string lastLine: ""
    stdout: SplitParser { onRead: data => daemonProc.report = String(data) }
    stderr: SplitParser { onRead: data => { if (String(data).trim()) daemonProc.lastLine = String(data).trim() } }
    onExited: function(code) {
      // 3: something it needs is missing (doji_linux/__main__.py).
      if (code === 3) {
        startProblem = lastLine
        try {
          setupData = JSON.parse(report)
          startExplained = true
        } catch (e) {}
      } else if (code !== 0 && !daemonReady && lastLine) startProblem = Panel.fill(companion.words.t("error.start"), lastLine)
      daemonReady = false
      daemonRestartTimer.restart()
    }
  }

  Timer {
    id: daemonRestartTimer
    interval: 2500
    // Prefer an already-running daemon (e.g. one started by script/start.sh) over
    // spawning a duplicate; probeHealthAndConnect starts one only if the manifest is stale.
    onTriggered: {
      serviceRoot.baseURL = ""
      manifestFile.reload()
    }
  }

  Component {
    id: askProcComponent

    Process {
      id: askProc
      property int serial: 0
      property string tier: ""
      property bool gotDone: false
      running: false
      stdout: SplitParser {
        onRead: data => serviceRoot.handleAskLine(askProc, data)
      }
      onExited: serviceRoot.finishAskProc(askProc)
    }
  }

  Process {
    id: sseProc
    running: false
    stdout: SplitParser {
      onRead: data => serviceRoot.handleCursorEventLine(data)
    }
    onExited: {
      if (serviceRoot.baseURL) sseReconnectTimer.restart()
    }
  }

  Timer {
    id: sseReconnectTimer
    interval: 2000
    onTriggered: serviceRoot.reconnectSse()
  }

  Timer {
    id: targetTimer
    onTriggered: serviceRoot.targetVisible = false
  }

  Timer {
    id: cursorTimer
    interval: 2600
    onTriggered: {
      if (!serviceRoot.activeRun && !serviceRoot.cursorDragging) {
        serviceRoot.cursorVisible = false
        serviceRoot.cursorStepping = false
      }
    }
  }

  Timer {
    id: bootEnsureTimer
    interval: 600
    running: true
    onTriggered: manifestFile.reload()
  }

  // Watchdog: the daemon rewrites runtime-manifest.json via an atomic rename, which
  // drops FileView's inotify watch. Re-read the manifest whenever we're disconnected
  // so a restarted daemon (new port) is picked up instead of leaving the cursor dead.
  Timer {
    id: connectionWatchdog
    interval: 3000
    repeat: true
    running: true
    onTriggered: {
      if (!serviceRoot.daemonReady || !serviceRoot.baseURL || !sseProc.running) manifestFile.reload()
    }
  }

  // Automations run without the panel open, so poll their state for the bar widget's
  // running dot and paused mark. One loopback GET every 5 s.
  Timer {
    id: automationsPoll
    interval: 5000
    repeat: true
    running: serviceRoot.daemonReady && !!serviceRoot.baseURL
    triggeredOnStart: true
    onTriggered: serviceRoot.refreshAutomations()
  }

  // Idle and "when I come back" automations: the shell sees Wayland idle (ext-idle-notify),
  // the daemon does not, so report changes to it. Fixed 60 s timeout (never retimed; see
  // Omarchy's idle service for why), so idle stretches are counted from a minute in.
  // Only watches while some idle/return automation exists and automations are not paused.
  IdleMonitor {
    id: automationIdleMonitor
    enabled: serviceRoot.daemonReady && !serviceRoot.automationsPaused
      && !!(serviceRoot.automationsData && serviceRoot.automationsData.wantsIdle)
    timeout: 60
    respectInhibitors: true
    onIsIdleChanged: {
      // Disabling the monitor also flips isIdle; that is not the user coming back.
      if (!enabled) return
      serviceRoot.httpJson("POST", "/v1/agent/automations/idle",
        { idle: isIdle, idleSeconds: isIdle ? timeout : 0 }, null)
    }
  }

  DojiCursorOverlay {
    service: serviceRoot
  }

  DojiCompanion {
    id: companion
    service: serviceRoot
  }

  DojiControlPanel {
    id: controlPanel
    shell: serviceRoot.shell
    manifest: serviceRoot.manifest
    service: serviceRoot
  }
}
