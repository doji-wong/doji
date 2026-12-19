import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Ui

// A text field of several lines that grows with its text, up to `most` lines.
BorderSurface {
  id: area

  required property DojiStyle look
  property string name: ""
  property string placeholder: ""
  property int fewest: 2
  property int most: 8
  property alias text: edit.text
  readonly property alias editor: edit
  signal accepted()   // Enter; Shift+Enter starts a new line
  property bool enterAccepts: true

  readonly property real line: metrics.lineSpacing
  readonly property real around: Style.spacing.inputPaddingY * 2 + 2

  implicitHeight: Math.ceil(Math.max(fewest, Math.min(most, edit.lineCount)) * line + around)
  radius: Style.cornerRadius
  color: Style.controlFill(edit.activeFocus, hover.hovered, look.text, look.accent)
  borderSpec: Border.controlSpec(edit.activeFocus ? "focus" : (hover.hovered ? "hover-cursor" : "normal"), look.text, look.accent)

  FontMetrics { id: metrics; font: edit.font }
  HoverHandler { id: hover; cursorShape: Qt.IBeamCursor }

  Flickable {
    anchors.fill: parent
    anchors.margins: 1
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    TextArea.flickable: TextArea {
      id: edit

      textFormat: TextEdit.PlainText
      wrapMode: TextEdit.Wrap
      color: area.look.text
      selectionColor: Style.selectionFillFor(area.look.text, area.look.accent)
      selectedTextColor: area.look.text
      placeholderText: area.placeholder
      placeholderTextColor: area.look.quietText
      font.family: area.look.family
      font.pixelSize: area.look.body
      leftPadding: Style.spacing.controlPaddingX
      rightPadding: Style.spacing.controlPaddingX
      topPadding: Style.spacing.inputPaddingY
      bottomPadding: Style.spacing.inputPaddingY
      background: null
      activeFocusOnTab: true
      Accessible.name: area.name

      Keys.priority: Keys.BeforeItem
      Keys.onPressed: function(event) {
        var enter = event.key === Qt.Key_Return || event.key === Qt.Key_Enter
        var tab = event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab
        if (enter && area.enterAccepts && !(event.modifiers & Qt.ShiftModifier)) {
          event.accepted = true
          area.accepted()
        } else if (tab && !(event.modifiers & Qt.ControlModifier)) {
          // On to the next control, instead of a tab in the text.
          event.accepted = true
          var next = edit.nextItemInFocusChain(event.key === Qt.Key_Tab)
          if (next) next.forceActiveFocus(Qt.TabFocusReason)
        }
      }
    }
  }

  DojiRing {
    look: area.look
    corner: area.radius
    visible: edit.activeFocus
  }
}
