import QtQuick
import Quickshell
import qs.Commons
import "panel.js" as Panel

// What Doji changed on the desktop, newest first, with a way back.
Column {
  id: section

  required property var panel
  readonly property var svc: panel.svc
  readonly property var groups: svc.actionsData.groups || []
  readonly property Item first: null

  spacing: Style.spacing.xl

  DojiText {
    visible: section.groups.length === 0
    width: parent.width
    look: section.panel.look
    quiet: true
    text: section.panel.words.t("activity.none")
  }

  Column {
    width: parent.width

    Repeater {
      model: ScriptModel { objectProp: "id"; values: section.groups }   // keeps the rows that stay

      PanelItem {
        id: one
        required property var modelData
        readonly property string from: ({ skill: "activity.skill", automation: "activity.automation" })[modelData.source] || ""

        look: section.panel.look
        title: Panel.line(modelData.label)
        detail: [
          Panel.ago(modelData.startedAt, section.panel.words),
          from ? section.panel.words.t(from) : "",
          modelData.entries.map(function(e) { return e.description }).join(", ")
        ].filter(Boolean).join("  ·  ")

        tools: DojiButton {
          look: one.look
          visible: one.modelData.undoable > 0
          text: section.panel.words.t("button.undo")
          onClicked: section.svc.undoActions(one.modelData.id, section.panel.tell)
        }

        Repeater {
          model: one.modelData.entries

          DojiText {
            required property var modelData
            readonly property string note: modelData.undone ? section.panel.words.t("activity.undone")
              : (modelData.undoError || (modelData.reversible ? "" : modelData.irreversibleReason || section.panel.words.t("plan.cantUndo")))
            width: parent.width
            look: one.look
            text: String(modelData.description || "") + (note ? "  (" + note + ")" : "")
          }
        }
      }
    }
  }

  PanelSure {
    look: section.panel.look
    visible: section.groups.length > 0
    words: section.panel.words
    label: section.panel.words.t("activity.clear")
    quiet: true
    onSure: section.svc.clearActions()
  }
}
