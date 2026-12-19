import QtQuick

// Words in the panel: the theme's font and color, one of three sizes.
Text {
  required property DojiStyle look
  property bool quiet: false   // what can be skipped

  textFormat: Text.PlainText
  wrapMode: Text.Wrap
  color: quiet ? look.quietText : look.text
  font.family: look.family
  font.pixelSize: quiet ? look.small : look.body
}
