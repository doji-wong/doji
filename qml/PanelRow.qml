import QtQuick
import qs.Commons

// One setting: its name, a line of help if the name isn't enough, and its control at the end.
Item {
  id: row

  required property DojiStyle look
  property string name: ""
  property string help: ""
  default property alias control: slot.data

  width: parent ? parent.width : 0
  implicitHeight: Math.max(text.implicitHeight, slot.height, Style.spacing.controlHeight)

  Column {
    id: text
    anchors { left: parent.left; right: slot.left; rightMargin: Style.spacing.huge; verticalCenter: parent.verticalCenter }
    spacing: Style.spacing.xxs

    DojiText { width: parent.width; look: row.look; text: row.name }
    DojiText { width: parent.width; look: row.look; quiet: true; text: row.help; visible: row.help !== "" }
  }

  Row {
    id: slot
    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
    spacing: Style.spacing.lg
  }
}
