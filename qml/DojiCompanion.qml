import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Doji on the screen: its mark at the top, a pill under it, and a card when there is something to
// say or to ask. docs/DESIGN.md ("Surfaces") lists the states. It takes the keyboard only when the
// user asks for it, and it never covers the bar.
PanelWindow {
  id: win

  property var service: null
  property DojiStyle look: DojiStyle {}

  // ---- What is on show ----
  property bool fieldOpen: false
  property bool focused: false       // the keyboard is Doji's
  property bool cardOpen: false
  // kind: answer | note | failure | plan | question. The card keeps its content while it fades out.
  property var card: ({ kind: "", text: "" })
  property var later: null           // what the card goes back to after a question
  property string task: ""           // the running request, in a few words
  property string progress: ""       // what it is doing right now, shown only when it takes long
  property int seconds: 0
  property bool undoing: false
  property bool copied: false
  property bool aside: false         // see-through and click-through while Doji clicks under it
  property string spoken: ""         // the words in the field, as long as they are as they were said
  property string meaning: ""        // "yes", "no", "stop", "resume" or "next" when that is what they say
  // left | center | right. After a drag `placed` holds until the settings have the new place.
  property string placed: ""
  property string makingRoom: ""     // another spot, as long as Doji points at something under this one
  readonly property string position: makingRoom || placed || (service ? String(service.settingsData.companionPosition || "center") : "center")
  property alias words: words

  readonly property bool paused: !!service && service.runState === "paused"
  readonly property bool running: !!service && (service.activeRun || ["working", "paused", "showing", "waiting"].indexOf(service.runState) >= 0
    || (service.runState === "asking" && service.runId !== ""))
  readonly property bool showing: !!service && service.runState === "showing"   // the user's turn in a guide
  readonly property bool yielding: !!service && service.runState === "waiting"  // the user's hands are busy
  readonly property bool listening: !!service && service.voiceState === "listening"
  readonly property bool talking: !!service && service.voiceState !== ""
  readonly property bool watching: !!service && service.watching
  readonly property bool typing: fieldOpen && !talking
  readonly property bool pillShown: fieldOpen || running || talking || watching
  readonly property bool shown: pillShown || cardOpen
  readonly property bool waits: card.kind === "plan" || card.kind === "question"   // for a yes or no
  readonly property bool asking: cardOpen && waits
  readonly property var context: service ? service.screenContext : null
  readonly property bool hovered: markHover.hovered || pillHover.hovered || cardHover.hovered

  onShownChanged: {
    if (!shown) return
    mark.perk()
    refreshBlur()
    unlit = look.glass !== ""
    checkBehind()
  }

  Commons.Translations { id: words; directory: Qt.resolvedUrl("i18n") }

  Connections {
    target: win.service
    function onSettingsDataChanged() { win.placed = "" }
  }

  // ---- Called by the service ----

  function begin(name) {
    if (!shown) pickScreen()
    task = taskName(name)
    progress = ""
    seconds = 0
    later = null
    if (card.kind !== "question") cardOpen = false
  }

  // An answer while it is still being written: no buttons yet.
  function stream(text) { showCard("answer", text, { partial: true }) }

  // extra: { undoId, aside, moves: [{title, prompt}] }
  function say(text, extra) { showCard("answer", text, extra) }
  function note(text, extra) { showCard("note", text, extra) }
  function fail(text, extra) { showCard("failure", text, extra) }

  function askPlan(plan) {
    var steps = plan.steps || []
    // "Run these 3 steps?" doesn't need a number when there is one.
    var title = words.tn("plan.title", steps.length)
    showCard("plan", steps.length === 1 ? title : title.arg(steps.length), { steps: steps, planId: String(plan.id || ""), prompt: String(plan.prompt || "") })
    planTimer.interval = Math.max(1000, Number(plan.expiresAt || 0) * 1000 - Date.now())
    planTimer.restart()
  }

  // Something Doji may do only after a yes (doji_linux/guard.py), or null when that is settled.
  function askFirst(question) {
    var open = cardOpen && card.kind === "question"
    if (!question) {
      if (open) endQuestion()
    } else if (!open || card.questionId !== question.id) {
      if (cardOpen && !open) later = card
      card = ({ kind: "", text: "" })
      showCard("question", question.text, { questionId: String(question.id), detail: String(question.detail || ""), yes: String(question.yes || "Yes") })
    }
  }

  function endQuestion() {
    if (!fieldOpen) focused = false
    cardOpen = false
    if (later) card = later
    cardOpen = !!later
    later = null
  }

  function showCard(kind, text, extra) {
    var next = Object.assign({ kind: kind, text: String(text || "").trim() }, extra || {})
    if (cardOpen && card.kind === "question") {
      if (next.text) later = next
      return
    }
    if (!next.text) {
      cardOpen = false
      return
    }
    if (!shown) pickScreen()
    undoing = false
    copied = false
    // The old card's buttons go away with it. Don't let the keyboard focus go with them.
    if (focused) (fieldOpen ? field : stage).forceActiveFocus()
    card = next
    cardOpen = true
    if (kind === "answer") mark.perk()
    if (mayHide) hideTimer.restart()
  }

  // ---- Talking (the daemon records, see doji_linux/linux/stt.py) ----

  function listen() {
    sendTimer.stop()
    if (!shown) pickScreen()
    // An answer may be what the user talks about; a failure is over.
    if (card.kind === "failure" || card.kind === "note") cardOpen = false
    takeKeyboard(stage)
  }

  // The words show in the field and are sent a moment later, unless the user steps in: typing or a
  // click keeps them there, Enter sends them at once, Esc throws them away.
  function heard(text, meaning) {
    var typed = fieldOpen && field.text.trim() !== ""
    if (!shown) pickScreen()
    fieldOpen = true
    if (typed) {
      field.insert(field.cursorPosition, (/(^|\s)$/.test(field.text.slice(0, field.cursorPosition)) ? "" : " ") + text)
    } else {
      field.text = text
      field.cursorPosition = field.text.length
    }
    win.spoken = typed ? "" : field.text
    win.meaning = typed ? "" : meaning
    takeKeyboard(field)
    // With a question open, words that don't answer it wait for the user.
    if (!typed && (meaning || !asking)) sendTimer.restart()
  }

  // It ended without words.
  function unheard() {
    if (fieldOpen) takeKeyboard(field)
    else focused = false
  }

  Timer {
    id: sendTimer
    interval: Math.min(1800, 600 + 10 * field.text.length)
    onTriggered: win.submit()
  }

  // Doji is about to click on something under the pill: let the click through for a moment.
  function stepAside() {
    aside = true
    asideReport.restart()
    asideTimer.restart()
  }

  // ---- Opening and closing ----

  // The hotkey, or a click on the mark. Goes to what needs an answer first, else to the field.
  function summon() {
    if (talking) { service.listen("cancel"); return }
    if (focused) { leave(true); return }
    pickScreen()
    if (asking) takeKeyboard(null)
    else if (paused) takeKeyboard(resumeButton)
    else if (showing) takeKeyboard(nextButton)
    else openField()
  }

  function openField() {
    pickScreen()
    fieldOpen = true
    takeKeyboard(field)
    Qt.callLater(function() { field.selectAll() })
  }

  function takeKeyboard(item) {
    primed = false
    focused = true
    prime()
    Qt.callLater(function() {
      if (!win.focused) return
      var target = item || cardRow.mainButton()
      if (target) target.forceActiveFocus()
    })
  }

  // Give the keyboard back. `done` also puts away the card, unless it waits for an answer, and the
  // typed words. After a click elsewhere they stay for the next time.
  function leave(done) {
    sendTimer.stop()
    focused = false
    fieldOpen = false
    if (done) field.text = ""
    if (done && !asking) cardOpen = false
    // A picture of the screen belongs to the question it was taken for.
    if (service) service.screenContext = null
  }

  function back() {
    if (talking) { service.listen("cancel"); return }
    // One level back from the field is the question under it, if there is one.
    var toQuestion = asking && fieldOpen
    if (asking && !fieldOpen) decide(false)
    leave(true)
    if (toQuestion) takeKeyboard(null)
  }

  function submit() {
    var answer = field.text === spoken ? meaning : ""
    if (service && answer) {
      leave(true)
      if (answer === "stop") service.cancelActiveRun()
      else if (answer === "resume") service.resumeRun()
      else if (answer === "next") service.nextStep()
      else if (asking) decide(answer === "yes")
      return
    }
    var prompt = field.text.trim()
    var contextId = context ? String(context.id) : ""
    if (!service || (!prompt && !contextId)) return
    var name = prompt || String(context.defaultQuestion || "")
    leave(!service.offline)   // the words stay for the next try while Doji isn't running
    service.submitPrompt(prompt, contextId, name)
  }

  // ---- Acting on the card and the pill ----

  function decide(yes) {
    var was = card
    if (was.kind === "question") {
      endQuestion()
      if (service) service.answerQuestion(was.questionId, yes)
      return
    }
    planTimer.stop()
    cardOpen = false
    focused = false
    if (!service || !was.planId) return
    if (yes) service.runPlan(was.planId, was.prompt || task)
    else service.cancelPlan(was.planId)
  }

  function press(button) {
    if (button.id === "yes") decide(true)
    else if (button.id === "no") decide(false)
    else if (button.id === "undo") undo(card.undoId)
    else if (button.id === "copy") {
      Quickshell.execDetached(["wl-copy", "--", card.text])
      copied = true
    } else if (button.id === "move" && service) {
      leave(true)
      service.submitPrompt(button.prompt, "", button.prompt)
    }
  }

  function undo(groupId) {
    if (!service || undoing) return
    undoing = true
    service.undoActions(groupId || "", function(ok, summary) {
      win.undoing = false
      if (ok) win.note(summary)
      else win.fail(summary)
    })
  }

  // ---- Words ----

  // "hey doji, can you open the calculator please" -> "Open the calculator"
  function taskName(prompt) {
    var t = String(prompt || "").replace(/\s+/g, " ").trim()
    t = t.replace(/^(hey|hi|ok|okay)?[ ,]*doji[ ,:]+/i, "")
    t = t.replace(/^((please|can you|could you|would you|i want you to|i need you to)\s+)+/i, "")
    t = t.replace(/[ ,]*(please|thanks|thank you)?[.!]*$/i, "")
    return t ? t.charAt(0).toUpperCase() + t.slice(1) : words.t("pill.working")
  }

  function elapsed(total) {
    var m = Math.floor(total / 60)
    return m > 0 ? m + "m " + (total % 60) + "s" : total + "s"
  }

  function sentence(text) {
    var t = String(text || "")
    return t.charAt(0).toUpperCase() + t.slice(1)
  }

  // ---- The window: the top of the screen, below the bar. Only what is drawn takes clicks. ----

  visible: shown || mark.opacity > 0 || cardItem.opacity > 0
  color: "transparent"
  implicitHeight: Math.round(Math.min(screen ? screen.height * 0.75 : 640, 680))
  anchors { top: true; left: true; right: true }
  exclusionMode: ExclusionMode.Normal
  exclusiveZone: 0

  WlrLayershell.namespace: "doji-companion"
  WlrLayershell.layer: WlrLayer.Overlay
  // Exclusive for a moment, then on demand, the way Omarchy's own panels take the keyboard: it gets
  // the focus at once, and clicks on other screens still work.
  WlrLayershell.keyboardFocus: !focused ? WlrKeyboardFocus.None
    : (primed ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.Exclusive)

  property bool primed: false
  function prime() { if (focused && backingWindowVisible) primeTimer.restart() }
  onBackingWindowVisibleChanged: prime()
  Timer { id: primeTimer; interval: 75; onTriggered: if (win.focused) win.primed = true }

  // A click anywhere else gives the keyboard back. Only once the focus is here: Hyprland drops any
  // grab at the moment a surface takes the keyboard.
  HyprlandFocusGrab {
    active: win.focused && win.primed
    windows: [win]
    onCleared: win.leave(false)
  }

  mask: Region {
    Region { item: win.aside ? null : mark }
    Region { item: win.aside || !pill.visible ? null : pill }
    Region { item: win.aside || !chips.visible ? null : chips }
    Region { item: win.aside || !win.cardOpen ? null : cardItem }
  }

  // The screen the user is on when something appears. It doesn't move to another one after that.
  function pickScreen() {
    var monitor = Hyprland.focusedMonitor
    var screens = Quickshell.screens
    for (var i = 0; monitor && i < screens.length; i++) {
      if (screens[i].name === monitor.name) {
        if (win.screen !== screens[i]) win.screen = screens[i]
        break
      }
    }
    Hyprland.refreshMonitors()
  }

  // ---- Place: one of three spots along the top ----

  readonly property int sideMargin: Style.spacing.huge
  property real dragged: 0
  property real slide: 0

  function spot(where, itemWidth) {
    if (where === "left") return sideMargin
    if (where === "right") return win.width - sideMargin - itemWidth
    return Math.round((win.width - itemWidth) / 2)
  }
  function placeX(itemWidth) { return spot(position, itemWidth) + dragged + slide }

  // Where the dog sits, in global coordinates.
  function markPlace() {
    var monitor = Hyprland.monitorFor(win.screen)
    var kept = monitor && monitor.lastIpcObject && monitor.lastIpcObject.reserved || [0, 0, 0, 0]
    return Qt.point((monitor ? monitor.x : 0) + Number(kept[0] || 0) + mark.x + mark.width / 2,
      (monitor ? monitor.y : 0) + Number(kept[1] || 0) + mark.y + mark.height / 2)
  }

  // Go to another spot while Doji points at something under this one; null goes back.
  function makeRoom(target) {
    makingRoom = ""
    if (!target || !screen) return
    var origin = markPlace()
    var left = target.x - (origin.x - mark.x - mark.width / 2), top = target.y - (origin.y - mark.y - mark.height / 2)
    if (top > 220 || top + target.height < 0) return
    var wide = 440   // the widest card, and room for the dog and its words
    function free(where) { return spot(where, wide) > left + target.width || spot(where, wide) + wide < left }
    var usual = position
    if (free(usual)) return
    // Nothing is free next to something as wide as the screen: take a corner, then the dog sits on the other side.
    makingRoom = ["right", "left", "center"].filter(function(w) { return w !== usual && free(w) })[0] || (usual === "center" ? "right" : "")
  }

  function dropMark() {
    makingRoom = ""
    var center = mark.x + mark.width / 2
    var third = win.width / 3
    var next = center < third ? "left" : (center > 2 * third ? "right" : "center")
    slide = mark.x - spot(next, mark.width)
    dragged = 0
    if (next !== position) {
      placed = next
      if (service) service.saveSettings({ companionPosition: next })
    }
    settle.restart()
  }

  NumberAnimation { id: settle; target: win; property: "slide"; to: 0; duration: win.look.arrive; easing.type: Easing.OutCubic }

  // Where Doji is, for clicks that have to reach what is under it (doji_linux/companion.py).
  readonly property string placeKey: [shown, aside, cardOpen, mark.x, pill.visible, pill.x, pill.width,
    chips.visible, chips.x, chips.width, cardItem.x, cardItem.y, cardItem.width, cardItem.height].join()
  onPlaceKeyChanged: placeTimer.restart()
  Timer { id: placeTimer; interval: 60; onTriggered: win.reportPlace() }

  function reportPlace() {
    if (!service || !service.baseURL) return
    var monitor = Hyprland.monitorFor(win.screen)
    var ipc = monitor && monitor.lastIpcObject ? monitor.lastIpcObject : {}
    var kept = ipc.reserved || [0, 0, 0, 0]
    var left = (monitor ? monitor.x : 0) + Number(kept[0] || 0)
    var top = (monitor ? monitor.y : 0) + Number(kept[1] || 0)
    var boxes = []
    var items = shown ? [mark, pill, chips, cardItem] : []
    for (var i = 0; i < items.length; i++) {
      if (items[i].visible) boxes.push({ x: left + items[i].x, y: top + items[i].y, width: items[i].width, height: items[i].height })
    }
    var ask = { boxes: boxes, aside: aside }
    if (lookBehind && look.glass !== "" && boxes.length && !aside && win.width > 0) {
      lookBehind = false
      ask.behind = { x: left, y: top, width: win.width, height: win.height, light: look.bright }
    }
    service.httpJson("POST", "/v1/companion", ask, function(status, data) {
      if (ask.behind) Qt.callLater(function() { win.unlit = false })
      if (!data || !data.behind) return
      look.darkest = data.behind.darkest
      look.lightest = data.behind.lightest
      look.bright = data.behind.light
    })
  }

  // Two frames, so the compositor has let go of the clicks before Doji is told to go ahead.
  Timer { id: asideReport; interval: 34; onTriggered: win.reportPlace() }
  Timer { id: asideTimer; interval: 1400; onTriggered: win.aside = false }

  // ---- Timers ----

  readonly property bool mayHide: cardOpen && !asking && card.kind !== "failure" && !running && !focused && !hovered && !undoing
  onMayHideChanged: mayHide ? hideTimer.restart() : hideTimer.stop()
  Timer {
    id: hideTimer
    // 6 to 20 seconds, by how long the text takes to read.
    interval: Math.min(20000, 6000 + 45 * Math.max(0, String(win.card.text || "").length - 40))
    onTriggered: win.cardOpen = false
  }

  Timer {
    id: planTimer
    onTriggered: {
      if (win.later && win.later.kind === "plan") win.later = null
      else if (win.cardOpen && win.card.kind === "plan") win.note(words.t("plan.expired"))
    }
  }

  Timer {
    interval: 1000
    repeat: true
    running: win.running && !win.paused
    onTriggered: win.seconds += 1
  }

  // ---- What the pill, the labels and the card are made of (DojiGlass) ----

  // Liquid with the hyprglass plugin and Doji's settings for it (script/hyprglass.lua), frosted with
  // only Hyprland's blur, solid without. Asked again whenever Doji comes up: without its glass, the
  // thin tint of the liquid kind can't be read.
  function refreshBlur() { if (!ruleProc.running) ruleProc.running = true }
  Component.onCompleted: refreshBlur()
  Connections {
    target: Hyprland
    // Rules set from here are gone after a config reload.
    function onRawEvent(event) {
      if (event.name === "configreloaded") win.refreshBlur()
      else if (["activewindowv2", "workspacev2", "focusedmon", "fullscreen"].indexOf(event.name) >= 0) win.checkBehind()
    }
  }
  Process {
    id: ruleProc
    command: ["hyprctl", "eval", "hl.layer_rule({ name = \"doji-companion\", match = { namespace = \"^doji-companion$\" }, blur = true, ignore_alpha = 0.4, no_anim = true })"]
    stdout: StdioCollector {
      onStreamFinished: {
        blurProc.ruleSet = text.trim() === "ok"
        blurProc.running = true
      }
    }
  }
  Process {
    id: blurProc
    property bool ruleSet: false
    property bool frosted: false
    command: ["hyprctl", "getoption", "decoration:blur:enabled", "-j"]
    stdout: StdioCollector {
      onStreamFinished: {
        var on = false
        try {
          var got = JSON.parse(text)
          on = got.bool === true || Number(got.int || 0) === 1
        } catch (e) {}
        blurProc.frosted = on && blurProc.ruleSet
        liquidProc.running = true
      }
    }
  }
  Process {
    id: liquidProc
    command: ["sh", "-c", "hyprctl eval 'assert(doji_glass)' | grep -qx ok && hyprctl -j hyprglass status"]
    stdout: StdioCollector {
      onStreamFinished: {
        var liquid = false
        try { liquid = JSON.parse(text).features.layers.active === true } catch (e) {}
        win.look.glass = liquid ? "liquid" : (blurProc.frosted ? "frosted" : "")
      }
    }
  }

  // Light or dark glass: the daemon looks at the screen around Doji when it comes up, when a card opens
  // and when another window or workspace comes to the front.
  property bool lookBehind: false
  function checkBehind() {
    if (!shown) return
    lookBehind = true
    placeTimer.restart()
    if (unlit) firstLook.restart()
  }
  // Doji comes up in the right light: nothing is drawn until the answer is here, or for a tenth of a second.
  property bool unlit: false
  onUnlitChanged: if (unlit) lightTimer.restart()
  Timer { id: firstLook; interval: 16; onTriggered: win.reportPlace() }
  Timer { id: lightTimer; interval: 110; onTriggered: win.unlit = false }
  onCardOpenChanged: checkBehind()

  // ---- What is drawn ----

  // Hyprland hears about a change of the keyboard mode only with the next frame. This invisible pixel
  // makes sure there is one.
  Rectangle {
    width: 1
    height: 1
    color: Qt.rgba(0, 0, 0, !win.focused ? 0 : (win.primed ? 0.008 : 0.004))
  }

  Item {
    id: stage
    anchors.fill: parent
    property real present: win.aside ? 0.15 : 1
    Behavior on present { NumberAnimation { duration: win.look.leave } }
    opacity: win.unlit ? 0 : present

    Keys.onEscapePressed: win.back()
    Keys.onReturnPressed: function(event) {
      event.accepted = win.listening
      if (win.listening) win.service.listen("finish")
    }
    // A long answer scrolls from the keyboard too.
    Keys.onPressed: function(event) {
      var by = { [Qt.Key_Down]: 40, [Qt.Key_Up]: -40, [Qt.Key_PageDown]: scroller.height - 40, [Qt.Key_PageUp]: 40 - scroller.height }[event.key]
      if (!by || !win.cardOpen || scroller.contentHeight <= scroller.height) return
      event.accepted = true
      scroller.contentY = Math.max(0, Math.min(scroller.contentHeight - scroller.height, scroller.contentY + by))
    }

    DojiGlass {
      id: pill

      look: win.look

      readonly property real want: win.typing
        ? Math.max(280, Math.min(480, fieldMetrics.advanceWidth + fieldTools.width + 44))
        : statusText.x + statusText.want + 10 + statusTools.width + 5
      property bool settled: false
      onVisibleChanged: {
        settled = false
        if (visible) Qt.callLater(function() { pill.settled = true })
      }

      visible: win.pillShown
      x: win.placeX(width)
      y: mark.y + mark.height - 5
      width: Math.ceil(want)   // a fraction too narrow already cuts the words
      height: 34
      radius: height / 2
      bright: field.activeFocus
      Behavior on width {
        enabled: pill.settled
        NumberAnimation { duration: win.look.arrive; easing.type: Easing.OutCubic }
      }

      HoverHandler { id: pillHover }

      TextMetrics {
        id: fieldMetrics
        font: field.font
        text: field.text || field.placeholder
      }

      TextInput {
        id: field

        readonly property string placeholder: win.context ? String(win.context.defaultQuestion || "")
          : words.t(win.service && win.service.canTalk ? "field.talkOrType" : "field.placeholder")
        visible: win.typing
        anchors { left: parent.left; leftMargin: 15; right: fieldTools.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
        clip: true
        color: win.look.text
        selectionColor: Qt.alpha(win.look.accent, Style.selectionFillAlpha)
        selectedTextColor: win.look.text
        font.family: win.look.family
        font.pixelSize: win.look.title
        activeFocusOnTab: true
        Accessible.name: words.t("field.name")

        onAccepted: win.submit()
        onTextEdited: sendTimer.stop()
        PointHandler { onActiveChanged: if (active) sendTimer.stop() }
        Keys.onPressed: function(event) {
          sendTimer.stop()
          var ctrl = event.modifiers & Qt.ControlModifier
          if (ctrl && event.key === Qt.Key_Comma && win.service) {
            event.accepted = true
            win.leave(true)
            win.service.openControlPanel("settings")
          } else if (ctrl && event.key === Qt.Key_Z && !field.text) {
            event.accepted = true
            win.undo("")
          }
        }

        Text {
          anchors.fill: parent
          verticalAlignment: Text.AlignVCenter
          visible: !field.text
          textFormat: Text.PlainText
          text: field.placeholder
          elide: Text.ElideRight
          color: win.look.quietText
          font: field.font
        }
      }

      Row {
        id: fieldTools
        visible: win.typing
        anchors { right: parent.right; rightMargin: 5; verticalCenter: parent.verticalCenter }
        spacing: 4
        PanelActionButton {
          visible: !!win.service && win.service.canTalk
          anchors.verticalCenter: parent.verticalCenter
          iconText: "󰍬"
          fontSize: win.look.title
          foreground: win.look.text
          focusable: true
          Accessible.name: words.t("field.talk")
          onClicked: win.service.listen("handsFree")
        }
        DojiStopButton {
          visible: win.running
          anchors.verticalCenter: parent.verticalCenter
          look: win.look
          label: words.t("button.stop")
          onClicked: win.service.cancelActiveRun()
        }
      }

      Text {
        id: statusText
        readonly property real want: Math.min(implicitWidth, 320)
        visible: !win.typing
        textFormat: Text.PlainText
        anchors { left: parent.left; leftMargin: 14; verticalCenter: parent.verticalCenter }
        // While the pill is still growing, the words wait for it.
        width: Math.max(0, Math.min(want, pill.width - x - statusTools.width - 15))
        elide: Text.ElideRight
        text: win.talking ? words.t(win.listening ? "pill.listening" : "pill.hearing")
          : win.paused ? words.t("pill.paused") : win.showing ? words.t("pill.yourTurn")
          : win.yielding ? words.t("pill.waiting")
          : (win.running ? (win.task || words.t("pill.working")) : (win.watching ? words.t("pill.watching") : (win.task || words.t("pill.working"))))
        color: win.look.text
        font.family: win.look.family
        font.pixelSize: win.look.title
      }

      Row {
        id: statusTools
        visible: !win.typing
        anchors { right: parent.right; rightMargin: 5; verticalCenter: parent.verticalCenter }
        spacing: 10

        DojiButton {
          id: resumeButton
          visible: win.paused && !win.talking
          anchors.verticalCenter: parent.verticalCenter
          look: win.look
          text: words.t("button.resume")
          verticalPadding: 3
          radius: height / 2
          main: true
          onClicked: {
            win.focused = false
            win.service.resumeRun()
          }
        }

        // For a step that is done already, or one the user doesn't need.
        DojiButton {
          id: nextButton
          visible: win.showing && !win.talking
          anchors.verticalCenter: parent.verticalCenter
          look: win.look
          text: words.t(win.service && win.service.gameTurn ? "button.done" : "button.next")
          verticalPadding: 3
          radius: height / 2
          main: true
          onClicked: {
            win.focused = false
            win.service.nextStep()
          }
        }

        DojiStopButton {
          anchors.verticalCenter: parent.verticalCenter
          look: win.look
          label: words.t("button.stop")
          onClicked: {
            if (win.talking) { win.service.listen("cancel"); return }
            if (win.watching && !win.running) { win.focused = false; win.service.stopWatching(); return }
            win.focused = false
            win.service.cancelActiveRun()
          }
        }
      }
    }

    DojiMark {
      id: mark

      visible: win.shown || opacity > 0
      // While Doji points at something the dog is there (DojiPointing).
      readonly property bool away: !!win.service && win.service.dogAway
      opacity: win.shown && !away ? 1 : 0
      Behavior on opacity { enabled: !win.shown && !mark.away; NumberAnimation { duration: win.look.leave } }
      x: win.placeX(width)
      y: Style.spacing.xl
      look: win.look
      working: (win.running && !win.asking && !win.yielding) || (win.talking && !win.listening)
      paused: win.paused && !win.talking
      asking: win.asking
      failed: win.cardOpen && win.card.kind === "failure"
      voice: win.listening ? win.service.voiceLevel : -1
      glowing: win.look.glass !== "liquid"
      Accessible.role: Accessible.Button
      Accessible.name: words.t("mark.name")

      HoverHandler { id: markHover; cursorShape: Qt.PointingHandCursor }
      TapHandler { acceptedButtons: Qt.LeftButton; onTapped: win.summon() }
      TapHandler { acceptedButtons: Qt.RightButton; onTapped: if (win.service) win.service.openControlPanel() }
      DragHandler {
        target: null
        yAxis.enabled: false
        onActiveTranslationChanged: if (active) win.dragged = activeTranslation.x
        onActiveChanged: if (!active) win.dropMark()
      }
    }

    // At most two: what the question is about, why Doji paused, where a long run is, or the only app the agent sees.
    Row {
      id: chips

      readonly property string first: {
        if (win.paused && !win.talking) return win.service.pauseReason
        if (win.fieldOpen) return win.context ? [win.context.app, win.context.title].filter(Boolean).join("  ·  ") : ""
        if (win.talking || win.showing) return ""
        if (win.running && win.seconds >= 8) {
          return win.progress ? words.t("chip.step").arg(win.progress).arg(win.elapsed(win.seconds)) : win.elapsed(win.seconds)
        }
        return ""
      }
      readonly property int selected: win.fieldOpen && win.context ? Number(win.context.selectionChars || 0) : 0

      // Private mode. Selected text is never there at the same time.
      readonly property string only: (win.fieldOpen || win.running) && !win.talking && win.service ? win.service.onlyApp : ""

      visible: win.pillShown && (first !== "" || selected > 0 || only !== "")
      x: win.placeX(width)
      y: pill.y + pill.height + 7
      spacing: 6

      DojiGlass {
        visible: chips.first !== ""
        look: win.look
        width: firstText.width + 22
        height: 26
        radius: height / 2
        Text {
          id: firstText
          anchors.centerIn: parent
          width: Math.min(implicitWidth, win.paused ? 480 : 300)   // why it paused must be readable in full
          elide: Text.ElideRight
          textFormat: Text.PlainText
          text: chips.first
          color: win.look.text
          font.family: win.look.family
          font.pixelSize: win.look.small
        }
      }

      DojiGlass {
        visible: chips.only !== ""
        look: win.look
        width: onlyText.width + 22
        height: 26
        radius: height / 2
        Text {
          id: onlyText
          anchors.centerIn: parent
          width: Math.min(implicitWidth, 220)
          elide: Text.ElideRight
          textFormat: Text.PlainText
          text: words.t("chip.only").arg(chips.only)
          color: win.look.text
          font.family: win.look.family
          font.pixelSize: win.look.small
        }
      }

      DojiGlass {
        visible: chips.selected > 0
        look: win.look
        width: selectedText.implicitWidth + dropSelection.width + 20
        height: 26
        radius: height / 2
        Text {
          id: selectedText
          anchors { left: parent.left; leftMargin: 11; verticalCenter: parent.verticalCenter }
          textFormat: Text.PlainText
          text: words.tn("chip.selected", chips.selected).arg(Commons.I18n.formatNumber(chips.selected))
          color: win.look.text
          font.family: win.look.family
          font.pixelSize: win.look.small
        }
        // Wayland keeps the last highlighted text around, so let the user leave out a stale one.
        PanelActionButton {
          id: dropSelection
          anchors { right: parent.right; rightMargin: 2; verticalCenter: parent.verticalCenter }
          iconText: "󰅖"
          fontSize: win.look.small
          foreground: win.look.text
          focusable: true
          Accessible.name: words.t("chip.dropSelection")
          onClicked: if (win.service) win.service.dropContextSelection()
        }
      }
    }

    DojiGlass {
      id: cardItem

      look: win.look
      dense: true

      readonly property int pad: Style.spacing.popupPadding
      // As wide as the text on one line or the row of buttons, up to a comfortable line length.
      readonly property real inner: Math.min(400, Math.max(win.waits ? 300 : win.card.aside ? 280 : 160, plainText.implicitWidth, cardRow.oneLine))

      visible: opacity > 0
      opacity: win.cardOpen ? 1 : 0
      scale: win.cardOpen ? 1 : 0.97
      transformOrigin: Item.Top
      Behavior on opacity { NumberAnimation { duration: win.cardOpen ? win.look.arrive : win.look.leave; easing.type: Easing.OutCubic } }
      Behavior on scale { NumberAnimation { duration: win.cardOpen ? win.look.arrive : win.look.leave; easing.type: Easing.OutCubic } }

      x: win.placeX(width)
      y: (chips.visible ? chips.y + chips.height : (pill.visible ? pill.y + pill.height : mark.y + mark.height)) + Style.spacing.lg
      width: Math.ceil(inner) + pad * 2
      height: cardColumn.implicitHeight + pad * 2
      radius: Style.cornerRadius
      mark: win.card.kind === "failure" ? win.look.urgent : "transparent"

      HoverHandler { id: cardHover }

      // How wide the text would be on one line, so short answers get a small card.
      Text {
        id: plainText
        visible: false
        textFormat: Text.PlainText
        text: String(win.card.text || "")
        font: cardText.font
      }

      Column {
        id: cardColumn
        x: cardItem.pad
        y: cardItem.pad
        width: cardItem.width - cardItem.pad * 2
        spacing: Style.spacing.xl

        Flickable {
          id: scroller
          width: parent.width
          height: Math.min(contentHeight, 320)
          contentHeight: cardBody.implicitHeight
          contentWidth: width
          clip: contentHeight > height
          boundsBehavior: Flickable.StopAtBounds

          Column {
            id: cardBody
            width: parent.width
            spacing: Style.spacing.md

            Text {
              id: cardText
              width: parent.width
              wrapMode: Text.Wrap
              textFormat: Text.PlainText
              text: String(win.card.text || "")
              color: win.look.text
              lineHeight: 1.3
              // Qt puts the extra height under the last line too; take it off there.
              bottomPadding: -Math.round(font.pixelSize * 0.35)
              font.family: win.look.family
              font.pixelSize: win.look.title
              font.bold: win.waits
            }

            // Who did it, when that isn't the agent the user chose.
            Text {
              visible: text !== ""
              width: cardBody.width
              wrapMode: Text.Wrap
              textFormat: Text.PlainText
              text: String(win.card.aside || "")
              color: win.look.quietText
              font.family: win.look.family
              font.pixelSize: win.look.small
            }

            // The exact message or command the question is about.
            Rectangle {
              visible: win.card.kind === "question" && exactText.text !== ""
              width: cardBody.width
              height: exactText.implicitHeight + Style.spacing.lg * 2
              radius: Style.cornerRadius
              color: Qt.alpha(win.look.text, 0.07)
              Text {
                id: exactText
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Style.spacing.lg }
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: String(win.card.detail || "")
                color: win.look.text
                font.family: win.look.family
                font.pixelSize: win.look.body
              }
            }

            Repeater {
              model: win.card.kind === "plan" ? win.card.steps : []
              Row {
                id: stepRow
                required property var modelData
                required property int index
                // undoable: true, false, or null when the agent doesn't know.
                readonly property bool oneWay: modelData.undoable === false
                width: cardBody.width
                spacing: Style.spacing.lg
                Text {
                  id: stepNumber
                  textFormat: Text.PlainText
                  text: (stepRow.index + 1) + "."
                  color: win.look.quietText
                  font.family: win.look.family
                  font.pixelSize: win.look.body
                }
                Text {
                  width: parent.width - stepNumber.width - parent.spacing
                  wrapMode: Text.Wrap
                  textFormat: Text.PlainText
                  text: win.sentence(stepRow.modelData.text) + (stepRow.oneWay ? "  (" + words.t("plan.cantUndo") + ")" : "")
                  color: win.look.text
                  lineHeight: 1.25
                  font.family: win.look.family
                  font.pixelSize: win.look.body
                }
              }
            }
          }
        }

        Flow {
          id: cardRow

          readonly property var buttons: {
            var c = win.card
            if (c.kind === "plan") {
              var oneWay = (c.steps || []).some(function(s) { return s.undoable === false })
              return [{ id: "yes", label: words.t("button.run"), main: !oneWay }, { id: "no", label: words.t("button.cancel"), main: oneWay }]
            }
            if (c.kind === "question") {
              // "Send" goes with "Cancel", a plain "Yes" with "No".
              return [{ id: "yes", label: c.yes }, { id: "no", label: words.t(c.yes === "Yes" ? "button.no" : "button.cancel"), main: true }]
            }
            var list = []
            if (c.partial) return list
            if (c.undoId) list.push({ id: "undo", label: words.t("button.undo") })
            if (c.kind === "answer" && String(c.text || "").length > 80) list.push({ id: "copy", label: words.t("button.copy") })
            var moves = c.moves || []
            for (var i = 0; i < Math.min(3, moves.length); i++) list.push({ id: "move", label: String(moves[i].title), prompt: String(moves[i].prompt) })
            return list
          }
          function mainButton() {
            for (var i = 0; i < buttons.length; i++) {
              if (buttons[i].main) return buttonRepeater.itemAt(i)
            }
            return buttonRepeater.itemAt(0)
          }

          readonly property real oneLine: {
            var total = 0
            for (var i = 0; i < children.length; i++) total += children[i].implicitWidth > 0 ? children[i].implicitWidth + spacing : 0
            return total - spacing
          }

          visible: buttons.length > 0
          width: parent.width
          spacing: Style.spacing.lg

          Repeater {
            id: buttonRepeater
            model: cardRow.buttons
            DojiButton {
              required property var modelData
              look: win.look
              text: modelData.id === "undo" && win.undoing ? words.t("answer.undoing")
                : modelData.id === "copy" && win.copied ? words.t("button.copied") : modelData.label
              main: modelData.main === true
              Keys.onRightPressed: { var next = nextItemInFocusChain(true); if (next) next.forceActiveFocus() }
              Keys.onLeftPressed: { var before = nextItemInFocusChain(false); if (before) before.forceActiveFocus() }
              onClicked: win.press(modelData)
            }
          }
        }
      }

      PanelActionButton {
        visible: !win.waits && cardHover.hovered
        anchors { top: parent.top; right: parent.right; margins: 4 }
        iconText: "󰅖"
        fontSize: win.look.small
        foreground: win.look.text
        Accessible.name: words.t("button.close")
        onClicked: win.leave(true)
      }
    }
  }

  // hyprglass puts glass under everything that is drawn here, so with it the glow of the mark gets a
  // window of its own, without clicks.
  PanelWindow {
    screen: win.screen
    visible: win.visible && win.look.glass === "liquid" && mark.glow > 0.01
    color: "transparent"
    anchors { top: true; left: true; right: true }
    implicitHeight: 110
    exclusionMode: ExclusionMode.Normal
    exclusiveZone: 0
    WlrLayershell.namespace: "doji-glow"
    WlrLayershell.layer: WlrLayer.Overlay
    mask: Region {}

    DojiGlow {
      look: win.look
      inner: mark.width / 2
      strength: mark.glow * mark.opacity * stage.opacity
      x: mark.x + mark.width / 2 - width / 2
      y: mark.y + mark.height / 2 - height / 2
    }
  }
}
