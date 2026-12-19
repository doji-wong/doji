import QtQuick
import qs.Commons

// Doji shows the user where something is: the dog leaves its place and sits next to the thing, with a few
// words beside it. DojiCursorOverlay draws this on every screen and adds the outline. The mouse goes
// straight through, so the user can click what it points at.
Item {
  id: pointing

  property DojiStyle look: DojiStyle {}
  property rect target       // what it points at, all in this screen's coordinates
  property point home        // the middle of the dog's own place
  property bool away: false  // the dog isn't at its own place
  property bool out: false   // it is at the target, or on its way there
  property string words: ""  // empty while Doji looks at what the user did
  property bool working: false
  property string pillAt: "center"   // left | right | center: its card must not meet the words

  readonly property real size: 40
  readonly property real gap: 10
  readonly property real labelWidth: label.width + gap

  // Under the thing, else above it, next to it, or inside when it fills the screen.
  readonly property point spot: {
    var along = target.width < 600 || pillAt === "center" ? 1 / 2 : (pillAt === "right" ? 1 / 3 : 2 / 3)
    var middleX = Math.max(gap, Math.min(width - size - gap, target.x + target.width * along - size / 2))
    var middleY = Math.max(gap, Math.min(height - size - gap, target.y + target.height / 2 - size / 2))
    var tall = Math.max(size, label.height)
    if (target.y + target.height + gap + tall + gap <= height) return Qt.point(middleX, target.y + target.height + gap)
    if (target.y - gap - tall >= gap) return Qt.point(middleX, target.y - gap - size)
    if (target.x + target.width + gap + size + labelWidth <= width - gap) return Qt.point(target.x + target.width + gap, middleY)
    if (target.x - gap - size - labelWidth >= gap) return Qt.point(target.x - gap - size, middleY)
    return Qt.point(middleX, target.y + target.height - size - 2 * gap)
  }
  // The words are right of the dog, unless there is no room or the thing itself is there.
  readonly property bool wordsLeft: spot.x + size + labelWidth > width - gap
    || (spot.x + size <= target.x && spot.y < target.y + target.height && spot.y + size > target.y)

  onWordsChanged: {
    if (words) {
      label.said = words
      vanish.stop()
      appear.restart()
      mark.perk()
    } else {
      appear.stop()
      vanish.restart()
    }
  }

  DojiMark {
    id: mark

    width: pointing.size
    height: pointing.size
    look: pointing.look
    working: pointing.working
    // It looks at the thing.
    readonly property real aboveMe: pointing.target.y + pointing.target.height <= pointing.spot.y ? -1 : pointing.target.y >= pointing.spot.y + pointing.size ? 1 : 0
    attention: pointing.out ? Qt.point(aboveMe ? 0 : (pointing.target.x > pointing.spot.x ? 1 : -1), aboveMe) : Qt.point(0, 0)

    visible: pointing.away
    x: pointing.out ? pointing.spot.x : pointing.home.x - width / 2
    y: pointing.out ? pointing.spot.y : pointing.home.y - height / 2
    Behavior on x { enabled: pointing.away; NumberAnimation { duration: pointing.look.fly; easing.type: Easing.OutCubic } }
    Behavior on y { enabled: pointing.away; NumberAnimation { duration: pointing.look.fly; easing.type: Easing.OutCubic } }
  }

  DojiGlass {
    id: label

    property string said: ""   // stays while it fades out
    look: pointing.look
    x: pointing.spot.x + (pointing.wordsLeft ? -width - 6 : pointing.size + 6)
    // Longer words grow away from the thing.
    y: pointing.spot.y + (height <= pointing.size || !mark.aboveMe ? (pointing.size - height) / 2 : mark.aboveMe < 0 ? 3 : pointing.size - height - 3)
    width: wordsText.width + 28
    height: wordsText.implicitHeight + 14
    radius: Math.min(height / 2, 17)
    opacity: 0
    visible: opacity > 0
    // The dog gets there first.
    SequentialAnimation {
      id: appear
      PauseAnimation { duration: pointing.look.arrive }
      NumberAnimation { target: label; property: "opacity"; to: 1; duration: pointing.look.leave; easing.type: Easing.OutCubic }
    }
    NumberAnimation { id: vanish; target: label; property: "opacity"; to: 0; duration: pointing.look.leave; easing.type: Easing.OutCubic }

    Text {
      id: oneLine
      visible: false
      textFormat: Text.PlainText
      text: label.said
      font: wordsText.font
    }
    Text {
      id: wordsText
      anchors.centerIn: parent
      width: Math.ceil(Math.min(oneLine.implicitWidth, 320))
      wrapMode: Text.Wrap
      textFormat: Text.PlainText
      text: label.said
      color: pointing.look.text
      font.family: pointing.look.family
      font.pixelSize: pointing.look.title
    }
  }
}
