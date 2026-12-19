import QtQuick
import qs.Commons

// Something in a list: its name and one quiet line. A click or Enter shows the rest.
Column {
  id: item

  required property DojiStyle look
  property string title: ""
  property string detail: ""
  property bool open: false
  function takeFocus() { head.forceActiveFocus() }
  property alias tools: slot.data          // always there, at the end
  default property alias rest: inside.data  // while it is open

  width: parent ? parent.width : 0
  spacing: Style.spacing.lg

  Item {
    id: head
    width: parent.width
    implicitHeight: Math.max(text.implicitHeight, slot.height) + Style.spacing.md * 2
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: item.title + ". " + item.detail
    Accessible.expandable: true
    Accessible.expanded: item.open
    Accessible.onPressAction: item.open = !item.open
    Keys.onSpacePressed: item.open = !item.open
    Keys.onReturnPressed: item.open = !item.open
    Keys.onEnterPressed: item.open = !item.open

    Rectangle {
      anchors.fill: parent
      anchors.leftMargin: -Style.spacing.lg
      anchors.rightMargin: -Style.spacing.lg
      radius: Style.cornerRadius
      color: Qt.alpha(item.look.text, hover.hovered || item.open ? 0.06 : 0)

      DojiRing {
        look: item.look
        corner: parent.radius
        visible: head.activeFocus
      }
    }

    HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
    TapHandler {
      onTapped: {
        head.forceActiveFocus()
        item.open = !item.open
      }
    }

    Column {
      id: text
      anchors { left: parent.left; right: slot.left; rightMargin: Style.spacing.xl; verticalCenter: parent.verticalCenter }
      spacing: Style.spacing.xxs

      DojiText {
        width: parent.width
        look: item.look
        text: item.title
        maximumLineCount: item.open ? 20 : 1
        elide: Text.ElideRight
      }
      DojiText {
        width: parent.width
        look: item.look
        quiet: true
        text: item.detail
        visible: text !== ""
        maximumLineCount: 1
        elide: Text.ElideRight
      }
    }

    Row {
      id: slot
      anchors { right: parent.right; verticalCenter: parent.verticalCenter }
      spacing: Style.spacing.lg
    }
  }

  Column {
    id: inside
    visible: item.open
    width: parent.width
    spacing: Style.spacing.lg
    bottomPadding: Style.spacing.xl
  }
}
