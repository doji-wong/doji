import QtQuick
import qs.Commons

// The round Stop button at the end of the pill.
Rectangle {
  id: stop

  property DojiStyle look: DojiStyle {}
  property string label: "Stop"
  signal clicked()

  implicitWidth: 24
  implicitHeight: 24
  radius: width / 2
  color: area.containsMouse ? look.text : Qt.alpha(look.text, 0.92)
  scale: area.pressed ? 0.94 : 1
  Behavior on scale { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }

  activeFocusOnTab: true
  Accessible.role: Accessible.Button
  Accessible.name: label
  Accessible.onPressAction: clicked()
  Keys.onReturnPressed: clicked()
  Keys.onEnterPressed: clicked()
  Keys.onSpacePressed: clicked()

  Rectangle {
    anchors.centerIn: parent
    width: 8
    height: 8
    radius: 2
    color: stop.look.solid
  }

  // Focus: a ring just outside the button.
  Rectangle {
    anchors.centerIn: parent
    width: parent.width + 6
    height: width
    radius: width / 2
    color: "transparent"
    border.width: 2
    border.color: stop.look.text
    visible: stop.activeFocus
  }

  MouseArea {
    id: area
    anchors.fill: parent
    anchors.margins: -4
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onClicked: stop.clicked()
  }
}
