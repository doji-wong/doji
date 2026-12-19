import QtQuick
import qs.Commons

// The words that start a skill, and its steps.
Column {
  id: editor

  required property var panel
  signal saved(string trigger, var steps)
  signal cancelled()

  spacing: Style.spacing.lg

  function begin(trigger, steps) {
    say.text = trigger
    doing.text = steps.join("\n")
    say.forceActiveFocus()
  }

  DojiText { look: editor.panel.look; text: editor.panel.words.t("skill.say") }
  DojiField {
    id: say
    width: parent.width
    look: editor.panel.look
    name: editor.panel.words.t("skill.say")
    onAccepted: doing.editor.forceActiveFocus()
  }
  DojiText { look: editor.panel.look; text: editor.panel.words.t("skill.do") }
  DojiArea {
    id: doing
    width: parent.width
    look: editor.panel.look
    name: editor.panel.words.t("skill.do")
    placeholder: editor.panel.words.t("skill.doExample")
    enterAccepts: false
    fewest: 3
  }
  Row {
    spacing: Style.spacing.lg
    DojiButton {
      look: editor.panel.look
      text: editor.panel.words.t("button.save")
      selected: true
      onClicked: editor.saved(say.text.trim(), doing.text.split("\n").map(function(s) { return s.trim() }).filter(Boolean))
    }
    DojiButton {
      look: editor.panel.look
      text: editor.panel.words.t("button.cancel")
      onClicked: editor.cancelled()
    }
  }
}
