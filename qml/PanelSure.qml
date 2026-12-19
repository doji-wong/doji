import QtQuick

// A button for something that can't be undone: it asks once more on the same spot.
DojiButton {
  id: button

  required property var words
  property string label: ""
  signal sure()

  text: again.running ? words.t("button.sure") : label
  onClicked: {
    if (again.running) {
      again.stop()
      sure()
    } else {
      again.start()
    }
  }

  Timer { id: again; interval: 4000 }
}
