import QtQuick
import qs.Commons
import qs.Ui

// Omarchy's on/off switch, for the keyboard too.
Item {
  id: root

  required property DojiStyle look
  property string name: ""
  property bool checked: false
  signal toggled(bool on)

  implicitWidth: knob.implicitWidth
  implicitHeight: knob.implicitHeight
  activeFocusOnTab: true
  Accessible.role: Accessible.CheckBox
  Accessible.name: name
  Accessible.checkable: true
  Accessible.checked: checked
  Accessible.onToggleAction: toggled(!checked)
  Accessible.onPressAction: toggled(!checked)
  Keys.onSpacePressed: toggled(!checked)
  Keys.onReturnPressed: toggled(!checked)
  Keys.onEnterPressed: toggled(!checked)

  ToggleSwitch {
    id: knob
    checked: root.checked
    foreground: root.look.text
    accent: root.look.accent
    cursorRing: false
    onToggled: {
      root.forceActiveFocus()
      root.toggled(!root.checked)
    }
  }

  DojiRing {
    look: root.look
    corner: Style.cornerRadius > 0 ? root.height / 2 : 0
    visible: root.activeFocus
  }
}
