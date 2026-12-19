import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "panel.js" as Panel

// Doji's control panel: five sections in one card over the screen. Esc or a click beside it closes it.
// The shell loads this file too, as the plugin's panel, so nothing is built before it is opened.
OverlayWindow {
  id: root

  property var shell: null
  property var manifest: null
  property var service: null
  property bool opened: false
  readonly property var svc: service || (shell && shell.serviceFor ? shell.serviceFor("doji") : null)

  property DojiStyle look: DojiStyle {}
  property alias words: words
  readonly property var sections: Object.keys(Panel.SECTIONS)
  property string section: "ask"

  // What just happened, for a few seconds.
  property string said: ""
  property bool saidOk: true

  function open(payloadJson) {
    var wanted = ""
    try { wanted = String(JSON.parse(payloadJson || "{}").section || "") } catch (e) {}
    if (sections.indexOf(wanted) >= 0) section = wanted
    said = ""
    for (var i = 0; i < sectionViews.count; i++) sectionViews.itemAt(i).contentY = 0
    opened = true
    if (svc) svc.refreshAll()
    arrive()
  }
  function close() { opened = false }
  function toggle() { opened ? close() : open("{}") }

  function go(to) {
    section = to
    said = ""
    if (tabs.activeFocus) card.forceActiveFocus()   // it comes back on the new section's name
    arrive()
  }

  function step(by) { go(sections[(sections.indexOf(section) + by + sections.length) % sections.length]) }

  // For the sections: the answer to something the user did.
  function tell(ok, text) {
    saidOk = ok
    said = String(text || "")
    saidTimer.restart()
  }
  Timer { id: saidTimer; interval: 4000 + 60 * root.said.length; onTriggered: root.said = "" }

  function arrive() {
    if (section === "settings" && svc) {
      svc.checkSetup()
      svc.refreshSettings()   // other apps may be open now
      svc.refreshPlans()
    }
    Qt.callLater(start)
  }

  // The keyboard goes to the section's first control.
  function start() {
    var content = views.current ? views.current.item : null
    if (opened) (content && content.first ? content.first : tabs).forceActiveFocus()
  }

  // What had the keyboard is gone or hidden, like "Undo" when it's done. Its row gets it.
  readonly property bool lost: {
    if (!opened || !card.Window.active) return false
    if (!focusItem || !focusItem.visible) return true
    for (var up = views.current ? views.current.item : null; up; up = up.parent) if (up === focusItem) return true
    return false
  }
  onLostChanged: if (lost) Qt.callLater(recover)
  function recover() {
    if (!lost) return
    for (var up = focusItem; up; up = up.parent) {
      if (up.visible && typeof up.takeFocus === "function") return up.takeFocus()
    }
    start()
  }

  // The keyboard is here now, so Doji must not type.
  onOpenedChanged: if (svc) svc.panelOpen = opened

  // A question from a run goes first. What was typed here stays for the next time.
  Connections {
    target: root.svc
    ignoreUnknownSignals: true
    function onRunStateChanged() { if (root.svc.runState === "asking") root.close() }
  }

  Commons.Translations { id: words; directory: Qt.resolvedUrl("i18n") }

  shown: opened
  WlrLayershell.namespace: "doji-panel"

  Rectangle {
    anchors.fill: parent
    color: Commons.Color.menu.scrim
    MouseArea { anchors.fill: parent; onClicked: root.close() }
  }

  Rectangle {
    id: card

    readonly property int pad: Style.spacing.panelPadding

    anchors.centerIn: parent
    width: Math.min(Style.space(760), root.width - Style.gapsOut * 2)
    height: Math.min(Style.space(680), root.height - Style.gapsOut * 2)
    radius: Style.cornerRadius
    color: root.look.solid
    border.width: 1
    border.color: root.look.edge

    MouseArea { anchors.fill: parent }   // a click on the card isn't beside it

    Accessible.role: Accessible.Dialog
    Accessible.name: words.t("panel.name")
    Keys.onEscapePressed: root.close()
    Keys.onPressed: function(event) {
      var view = views.current
      if (event.modifiers & Qt.ControlModifier && (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab)) {
        event.accepted = true
        root.step(event.key === Qt.Key_Backtab || event.modifiers & Qt.ShiftModifier ? -1 : 1)
      } else if (view && (event.key === Qt.Key_PageDown || event.key === Qt.Key_PageUp)) {
        event.accepted = true
        view.scrollBy((event.key === Qt.Key_PageDown ? 1 : -1) * (view.height - 40))
      }
    }

    Item {
      id: head
      anchors { left: parent.left; right: parent.right; top: parent.top; margins: card.pad }
      height: Math.max(mark.height, tabs.height)

      DojiMark {
        id: mark
        anchors.verticalCenter: parent.verticalCenter
        implicitWidth: 34
        implicitHeight: 34
        look: root.look
        working: !!root.svc && root.svc.runState === "working"
        paused: !!root.svc && root.svc.runState === "paused"
      }
      ButtonGroup {
        id: tabs
        anchors { left: mark.right; leftMargin: Style.spacing.huge; verticalCenter: parent.verticalCenter }
        options: root.sections.map(function(id) { return { value: id, label: words.t(Panel.SECTIONS[id]) } })
        value: root.section
        foreground: root.look.text
        fontSize: root.look.body
        Accessible.role: Accessible.PageTabList
        Accessible.name: words.t("panel.sections")
        onChanged: function(id) { root.go(id) }
      }
      DojiRing {
        anchors.fill: tabs
        look: root.look
        corner: Style.cornerRadius
        visible: tabs.activeFocus
      }
      DojiButton {
        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
        look: root.look
        iconText: "󰅖"
        iconSize: root.look.body
        bordered: false
        Accessible.name: words.t("button.close")
        onClicked: root.close()
      }
    }

    Item {
      id: views

      readonly property Item current: {
        for (var i = 0; i < sectionViews.count; i++) {
          var view = sectionViews.itemAt(i)
          if (view && view.modelData === root.section) return view
        }
        return null
      }

      anchors { left: parent.left; right: parent.right; top: head.bottom; bottom: foot.top; topMargin: card.pad }

      Repeater {
        id: sectionViews
        model: root.sections

        Flickable {
          id: view

          required property string modelData
          readonly property Item item: loader.item
          readonly property bool here: root.section === modelData

          function scrollBy(by) { contentY = Math.max(0, Math.min(contentHeight - height, contentY + by)) }

          anchors.fill: parent
          visible: here
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          contentWidth: width
          contentHeight: loader.height + card.pad

          WheelScroll { flickable: view }
          // What slides under the section names ends at a line.
          Rectangle {
            parent: view
            visible: view.contentY > 4
            width: view.width
            height: 1
            color: root.look.edge
          }

          Loader {
            id: loader
            x: card.pad
            y: 3   // room for a focus ring
            width: view.width - card.pad * 2
            // Built when first seen, and kept: what was typed is still there the next time.
            property bool seen: false
            readonly property bool wanted: root.opened && view.here && !!root.svc
            onWantedChanged: if (wanted) seen = true
            active: seen
            sourceComponent: ({ ask: askView, activity: activityView, automations: automationsView, skills: skillsView, settings: settingsView })[view.modelData]
          }
        }
      }
    }

    Component { id: askView; PanelAsk { panel: root } }
    Component { id: activityView; PanelActivity { panel: root } }
    Component { id: automationsView; PanelAutomations { panel: root } }
    Component { id: skillsView; PanelSkills { panel: root } }
    Component { id: settingsView; PanelSettings { panel: root } }

    // What just happened, or why nothing does.
    Rectangle {
      id: foot
      readonly property string offline: root.svc && !(root.section === "settings" && root.svc.startExplained) ? root.svc.offline : ""
      readonly property string text: offline || root.said
      anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 1 }
      height: text ? saidText.implicitHeight + Style.spacing.xl * 2 : 0
      radius: card.radius
      color: Qt.alpha(root.look.text, 0.07)
      clip: true
      Behavior on height { NumberAnimation { duration: root.look.arrive; easing.type: Easing.OutCubic } }

      Rectangle {
        visible: foot.offline !== "" || !root.saidOk
        width: 2
        height: parent.height
        color: root.look.urgent
      }
      DojiText {
        id: saidText
        anchors { left: parent.left; right: parent.right; leftMargin: card.pad; rightMargin: card.pad; verticalCenter: parent.verticalCenter }
        look: root.look
        text: foot.text
        Accessible.role: Accessible.AlertMessage
      }
    }
  }

  // Tab moves on: keep what has the keyboard in sight.
  readonly property Item focusItem: card.Window.activeFocusItem
  onFocusItemChanged: {
    var view = views.current
    if (!focusItem || !view || !view.item) return
    for (var up = focusItem; up && up !== view.item; up = up.parent) {}
    if (!up) return
    var top = focusItem.mapToItem(view.contentItem, 0, 0).y, bottom = top + focusItem.height
    if (top - 12 < view.contentY) view.contentY = Math.max(0, top - 12)
    else if (bottom + 12 > view.contentY + view.height) view.scrollBy(bottom + 12 - view.contentY - view.height)
  }
}
