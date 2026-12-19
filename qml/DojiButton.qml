import QtQuick
import qs.Commons
import qs.Ui

// Omarchy's button with Doji's focus ring.
Button {
  id: button

  property DojiStyle look: DojiStyle {}
  // For what is rarely used: no box, and the words start where the text above them does.
  property bool quiet: false

  // The button that is most likely the right one.
  property bool main: false

  // Omarchy's button takes most of its colors from the theme itself. On glass that is the other way around
  // (dark words on light glass) they would be white on white, so there they come from the words.
  readonly property bool ownColors: look.swapped
  selected: main && !ownColors
  Binding {
    target: button
    when: button.ownColors
    property: "color"
    value: Qt.alpha(button.look.text, button.hot ? 0.2 : (button.main ? 0.14 : 0))
  }
  Binding {
    target: button
    when: button.ownColors
    property: "borderSpec"
    value: button.bordered ? Border.flat(Qt.alpha(button.look.text, button.hot || button.main ? 0.6 : 0.4), 1) : Border.none()
  }

  x: quiet ? -horizontalPadding : 0
  foreground: look.text
  fontSize: look.body
  bordered: !quiet
  focusable: true
  Accessible.role: Accessible.Button
  Accessible.name: text
  Accessible.onPressAction: clicked()

  DojiRing {
    look: button.look
    corner: button.radius
    visible: button.activeFocus
  }
}
