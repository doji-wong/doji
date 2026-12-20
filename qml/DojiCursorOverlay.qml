import QtQuick
import QtQuick.Shapes
import Quickshell
import Quickshell.Hyprland
import Quickshell.Wayland
import qs.Commons

// Doji's hand: it turns the pointer blue where it acts, and draws a blue outline around what it
// points at. Both are there only while something happens, and the mouse goes straight through them.
Variants {
  id: overlay

  property var service: null
  property DojiStyle look: DojiStyle {}

  model: Quickshell.screens

  PanelWindow {
    id: win

    required property var modelData
    readonly property var monitor: Hyprland.monitorFor(modelData)
    readonly property real left: monitor ? monitor.x : 0
    readonly property real top: monitor ? monitor.y : 0
    readonly property real handX: overlay.service ? overlay.service.cursorX - left : 0
    readonly property real handY: overlay.service ? overlay.service.cursorY - top : 0
    readonly property bool handHere: !!overlay.service && overlay.service.cursorVisible
      && handX >= 0 && handX < modelData.width && handY >= 0 && handY < modelData.height
    readonly property rect target: overlay.service
      ? Qt.rect(overlay.service.target.x - left, overlay.service.target.y - top, overlay.service.target.width, overlay.service.target.height)
      : Qt.rect(0, 0, 0, 0)
    readonly property bool targetHere: !!overlay.service && overlay.service.targetVisible
      && target.x < modelData.width && target.y < modelData.height && target.x + target.width > 0 && target.y + target.height > 0

    screen: modelData
    visible: handHere || targetHere || hand.opacity > 0 || outline.opacity > 0 || (!!overlay.service && overlay.service.dogAway)
    color: "transparent"
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    mask: Region {}
    WlrLayershell.namespace: "doji-cursor-overlay"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    // Around the thing, not on it. It closes in on it once, so the eye finds it.
    Rectangle {
      id: outline
      property real wide: win.targetHere ? 5 : 26
      Behavior on wide { enabled: win.targetHere; NumberAnimation { duration: overlay.look.fly; easing.type: Easing.OutCubic } }
      x: win.target.x - wide
      y: win.target.y - wide
      width: win.target.width + 2 * wide
      height: win.target.height + 2 * wide
      radius: Style.cornerRadius
      color: "transparent"
      border.width: 3
      border.color: overlay.look.blue
      opacity: win.targetHere ? 1 : 0
      // A thin light edge for blue backgrounds.
      Rectangle {
        anchors.fill: parent
        anchors.margins: -1
        z: -1
        radius: parent.radius
        color: "transparent"
        border.width: 5
        border.color: Qt.alpha(overlay.look.white, 0.7)
      }
      Behavior on opacity { NumberAnimation { duration: win.targetHere ? overlay.look.arrive : overlay.look.leave; easing.type: Easing.OutCubic } }
    }

    DojiPointing {
      anchors.fill: parent
      look: overlay.look
      target: win.target
      home: overlay.service ? Qt.point(overlay.service.dogHome.x - win.left, overlay.service.dogHome.y - win.top) : Qt.point(0, 0)
      away: !!overlay.service && overlay.service.dogAway
      out: !!overlay.service && overlay.service.dogOut
      words: overlay.service && overlay.service.targetVisible ? overlay.service.targetWords : ""
      pillAt: overlay.service ? overlay.service.pillAt : "center"
      working: !!overlay.service && overlay.service.runState === "working" && !overlay.service.targetVisible
    }

    Item {
      id: hand

      x: win.handX
      y: win.handY
      opacity: win.handHere ? 1 : 0
      Behavior on opacity { NumberAnimation { duration: win.handHere ? 0 : overlay.look.leave } }
      // Locks 1:1 to the real pointer during live glide/drag streams; eases only discrete jumps.
      Behavior on x { enabled: hand.opacity === 1 && (!overlay.service || !overlay.service.cursorStepping); NumberAnimation { duration: overlay.look.arrive; easing.type: Easing.OutCubic } }
      Behavior on y { enabled: hand.opacity === 1 && (!overlay.service || !overlay.service.cursorStepping); NumberAnimation { duration: overlay.look.arrive; easing.type: Easing.OutCubic } }

      // Active drag grip halo while holding the button to highlight text or carry a window.
      Rectangle {
        id: dragGrip
        anchors.centerIn: parent
        width: 26
        height: 26
        radius: width / 2
        color: "transparent"
        border.width: 2
        border.color: overlay.look.blue
        opacity: (!!overlay.service && overlay.service.cursorDragging && win.handHere) ? 0.85 : 0
        Behavior on opacity { NumberAnimation { duration: overlay.look.arrive; easing.type: Easing.OutCubic } }
      }

      // A click: one ring that opens and is gone.
      Rectangle {
        id: ring
        anchors.centerIn: parent
        width: 56
        height: 56
        radius: 28
        color: "transparent"
        border.width: 2
        border.color: overlay.look.blue
        opacity: 0
        ParallelAnimation {
          id: ringOut
          NumberAnimation { target: ring; property: "scale"; from: 0.4; to: 1; duration: Style.duration(260); easing.type: Easing.OutCubic }
          NumberAnimation { target: ring; property: "opacity"; from: 0.9; to: 0; duration: Style.duration(260); easing.type: Easing.OutCubic }
        }
      }
      Connections {
        target: overlay.service
        function onClicked() { if (win.handHere) ringOut.restart() }
      }

      // The system draws its own pointer on top of this, at the same spot. So the blue arrow is a
      // few pixels bigger on every side, with a thin light edge for blue backgrounds.
      Shape {
        id: arrow
        readonly property string outline: "M-4 -8 L-4 25.5 L4.2 18.6 L17.5 17.4 Z"
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
          fillColor: overlay.look.white
          strokeColor: overlay.look.white
          strokeWidth: 7
          joinStyle: ShapePath.RoundJoin
          PathSvg { path: arrow.outline }
        }
        ShapePath {
          fillColor: overlay.look.blue
          strokeColor: overlay.look.blue
          strokeWidth: 4
          joinStyle: ShapePath.RoundJoin
          PathSvg { path: arrow.outline }
        }
      }
    }
  }
}
