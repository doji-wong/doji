import QtQuick
import QtQuick.Effects
import qs.Commons

// Doji's mark: the dog in its blue disc. How it holds its head says what Doji is doing, and it glows
// only while Doji listens or works. It loops only while Doji works; at rest nothing moves.
Item {
  id: mark

  property DojiStyle look: DojiStyle {}
  property bool working: false
  property bool paused: false
  property bool asking: false      // waits for the user's answer
  property bool failed: false
  property point attention: Qt.point(0, 0)   // where it looks at rest, -1 to 1 each way
  // 0 to 1 while listening, so the glow and the ears follow the voice; below 0 when not listening.
  property real voice: -1

  readonly property string mood: paused ? "paused" : voice >= 0 ? "listening" : asking ? "asking"
    : working ? "working" : failed ? "failed" : ""
  readonly property real heard: Math.max(0, Math.min(1, voice))

  property bool glowing: true      // false when something else draws the glow (DojiGlow)

  implicitWidth: 46
  implicitHeight: 46

  property real pulse: 0.6
  readonly property real glow: mood === "listening" ? 0.35 + 0.65 * heard : (mood === "working" ? pulse : 0)

  // Both ears up for a moment: when it comes, and when it is done.
  function perk() {
    if (!Style.reduceMotion) perking.restart()
  }

  SequentialAnimation on pulse {
    running: mark.mood === "working" && mark.visible && !Style.reduceMotion
    loops: Animation.Infinite
    NumberAnimation { to: 1; duration: Style.duration(800); easing.type: Easing.InOutSine }
    NumberAnimation { to: 0.45; duration: Style.duration(800); easing.type: Easing.InOutSine }
  }

  RectangularShadow {
    anchors.fill: disc
    radius: disc.radius
    spread: 1 + 4 * mark.glow
    blur: 14 + 12 * mark.glow
    color: Qt.alpha(mark.look.blue, 0.8 * mark.glow)
    visible: mark.glowing && mark.glow > 0.01
    Behavior on color {
      enabled: mark.voice >= 0
      ColorAnimation { duration: Style.duration(90) }
    }
  }

  Rectangle {
    id: disc
    anchors.fill: parent
    radius: width / 2
    color: mark.paused ? mark.look.asleep : mark.look.blue
    antialiasing: true

    DojiDog {
      id: dog

      // On top of the pose: the eyes while working, and the ears of perk().
      property real glance: 0
      property real blink: 0
      property real ears: 0

      anchors.fill: parent
      inDisc: true
      color: mark.look.white
      features: mark.look.ink

      tilt: pose.tilt
      upEar: pose.upEar - 9 * ears
      foldedEar: pose.foldedEar + 20 * ears
      lookX: pose.lookX + glance
      lookY: pose.lookY
      lid: Math.max(pose.lid, blink)

      // Where each mood puts the head. They move there once and stay.
      QtObject {
        id: pose
        readonly property int time: mark.mood === "listening" ? Style.duration(90) : mark.look.arrive
        property real tilt: ({ listening: -5, asking: 9, failed: -3 })[mark.mood] || 0
        property real upEar: mark.mood === "listening" ? -4 - 8 * mark.heard : ({ paused: 14, failed: 17 })[mark.mood] || 0
        property real foldedEar: mark.mood === "listening" ? 8 + 18 * mark.heard : ({ asking: 12, paused: -5, failed: -5 })[mark.mood] || 0
        property real lookX: ({ asking: 0.4 })[mark.mood] || (mark.mood === "" ? mark.attention.x : 0)
        property real lookY: ({ asking: -0.5, failed: 0.7 })[mark.mood] || (mark.mood === "" ? mark.attention.y : 0)
        property real lid: ({ paused: 1, failed: 0.3 })[mark.mood] || 0
        Behavior on tilt { NumberAnimation { duration: mark.look.arrive; easing.type: Easing.OutCubic } }
        Behavior on upEar { NumberAnimation { duration: pose.time; easing.type: Easing.OutCubic } }
        Behavior on foldedEar { NumberAnimation { duration: pose.time; easing.type: Easing.OutCubic } }
        Behavior on lookX { NumberAnimation { duration: mark.look.arrive; easing.type: Easing.OutCubic } }
        Behavior on lookY { NumberAnimation { duration: mark.look.arrive; easing.type: Easing.OutCubic } }
        Behavior on lid { NumberAnimation { duration: mark.look.arrive; easing.type: Easing.OutCubic } }
      }

      // At work it looks left and right, as if it follows what it does, and blinks in between.
      SequentialAnimation {
        id: watching
        running: mark.mood === "working" && mark.visible && !Style.reduceMotion
        loops: Animation.Infinite
        onStopped: settle.restart()
        PauseAnimation { duration: Style.duration(500) }
        NumberAnimation { target: dog; property: "glance"; to: 1; duration: mark.look.arrive; easing.type: Easing.OutCubic }
        PauseAnimation { duration: Style.duration(1100) }
        NumberAnimation { target: dog; property: "blink"; to: 1; duration: Style.duration(70) }
        NumberAnimation { target: dog; property: "blink"; to: 0; duration: Style.duration(110) }
        PauseAnimation { duration: Style.duration(500) }
        NumberAnimation { target: dog; property: "glance"; to: -0.8; duration: mark.look.arrive; easing.type: Easing.OutCubic }
        PauseAnimation { duration: Style.duration(1300) }
        NumberAnimation { target: dog; property: "glance"; to: 0; duration: mark.look.arrive; easing.type: Easing.OutCubic }
        PauseAnimation { duration: Style.duration(400) }
        NumberAnimation { target: dog; property: "blink"; to: 1; duration: Style.duration(70) }
        NumberAnimation { target: dog; property: "blink"; to: 0; duration: Style.duration(110) }
      }
      ParallelAnimation {
        id: settle
        NumberAnimation { target: dog; property: "glance"; to: 0; duration: mark.look.leave }
        NumberAnimation { target: dog; property: "blink"; to: 0; duration: mark.look.leave }
      }

      SequentialAnimation {
        id: perking
        NumberAnimation { target: dog; property: "ears"; to: 1; duration: mark.look.leave; easing.type: Easing.OutCubic }
        PauseAnimation { duration: Style.duration(160) }
        NumberAnimation { target: dog; property: "ears"; to: 0; duration: Style.duration(260); easing.type: Easing.OutCubic }
      }
    }
  }
}
