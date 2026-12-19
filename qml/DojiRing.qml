import QtQuick

// The focus ring, just outside of what it sits in. The theme's own focus color can be fainter than
// a selected button; this one shows on every theme.
Rectangle {
  id: ring

  property DojiStyle look: DojiStyle {}
  property real corner: 0   // of what it goes around

  anchors.fill: parent
  anchors.margins: -3
  radius: corner > 0 ? corner + 3 : 0
  color: "transparent"
  border.width: 2
  border.color: look.text
}
