import QtQuick
import Quickshell

// Copies `what`, and says so for a moment.
DojiButton {
  id: button

  required property var words
  property string what: ""

  text: words.t(done.running ? "button.copied" : "button.copy")
  onClicked: {
    Quickshell.execDetached(["wl-copy", "--", what])
    done.restart()
  }

  Timer { id: done; interval: 2000 }
}
