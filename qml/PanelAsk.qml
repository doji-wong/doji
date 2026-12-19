import QtQuick
import Quickshell
import qs.Commons
import "panel.js" as Panel

// A longer request than fits the pill, and what was asked before.
Column {
  id: section

  required property var panel
  readonly property var svc: panel.svc
  readonly property Item first: field.editor
  readonly property var earlier: (svc.recentRuns || []).slice().reverse()

  spacing: Style.spacing.xl

  function ask(prompt) {
    if (!prompt.trim()) return
    field.text = ""
    panel.close()   // Doji needs the screen
    svc.submitPrompt(prompt)
  }

  DojiArea {
    id: field
    width: parent.width
    look: section.panel.look
    name: section.panel.words.t("field.name")
    placeholder: section.panel.words.t("field.placeholder")
    onAccepted: section.ask(text)
  }

  Item {
    width: parent.width
    implicitHeight: run.height

    DojiButton {
      look: section.panel.look
      visible: section.earlier.length > 0
      text: section.panel.words.t("ask.newConversation")
      quiet: true
      onClicked: section.svc.resetSessions(section.panel.tell)
    }
    DojiButton {
      id: run
      anchors.right: parent.right
      look: section.panel.look
      text: section.panel.words.t("button.run")
      selected: true
      onClicked: section.ask(field.text)
    }
  }

  DojiText {
    look: section.panel.look
    width: parent.width
    quiet: section.earlier.length === 0
    font.bold: !quiet
    text: section.panel.words.t(quiet ? "ask.none" : "ask.earlier")
  }

  Column {
    width: parent.width

    Repeater {
      model: ScriptModel { objectProp: "timestamp"; values: section.earlier }   // keeps the rows that stay

      PanelItem {
        id: one
        required property var modelData

        look: section.panel.look
        title: Panel.line(modelData.prompt)
        detail: Panel.ago(modelData.timestamp, section.panel.words) + "  ·  " + Panel.line(modelData.summary)

        DojiText {
          width: parent.width
          look: one.look
          text: String(one.modelData.summary || "")
          lineHeight: 1.25
        }
        Row {
          spacing: Style.spacing.lg
          DojiButton {
            look: one.look
            text: section.panel.words.t("ask.again")
            onClicked: section.ask(String(one.modelData.prompt))
          }
          PanelCopy {
            look: one.look
            words: section.panel.words
            what: String(one.modelData.summary || "")
          }
        }
      }
    }
  }
}
