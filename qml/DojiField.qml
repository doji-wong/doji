import QtQuick
import qs.Commons
import qs.Ui

// Omarchy's text field with Doji's focus ring.
TextField {
  id: field

  required property DojiStyle look
  property string name: ""

  foreground: look.text
  placeholderTextColor: look.quietText
  activeFocusOnTab: true
  Accessible.name: name

  DojiRing {
    look: field.look
    corner: Style.cornerRadius
    visible: field.activeFocus
  }
}
