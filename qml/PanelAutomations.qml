import QtQuick
import Quickshell
import qs.Commons
import "panel.js" as Panel

// What Doji does by itself, at a set time or when something happens.
Column {
  id: section

  required property var panel
  readonly property var svc: panel.svc
  readonly property var words: panel.words
  readonly property var all: svc.automationsData.automations || []
  readonly property Item first: field

  spacing: Style.spacing.xl

  function add() {
    var text = field.text.trim()
    if (!text) return
    svc.createAutomation(text, agent.checked, function(ok, summary) {
      section.panel.tell(ok, summary)
      if (ok) field.text = ""
    })
  }

  Item {
    width: parent.width
    implicitHeight: Math.max(field.height, addButton.height)

    DojiField {
      id: field
      anchors { left: parent.left; right: addButton.left; rightMargin: Style.spacing.lg; verticalCenter: parent.verticalCenter }
      look: section.panel.look
      name: section.words.t("automation.name")
      placeholderText: section.words.t("automation.placeholder")
      onAccepted: section.add()
    }
    DojiButton {
      id: addButton
      anchors { right: parent.right; verticalCenter: parent.verticalCenter }
      look: section.panel.look
      text: section.words.t("automation.add")
      selected: true
      onClicked: section.add()
    }
  }

  PanelRow {
    look: section.panel.look
    name: section.words.t("automation.agent")
    help: section.words.t("automation.agentHelp")
    DojiSwitch {
      id: agent
      look: section.panel.look
      name: section.words.t("automation.agent")
      onToggled: function(on) { checked = on }
    }
  }

  DojiText {
    visible: section.svc.automationsPaused
    width: parent.width
    look: section.panel.look
    font.bold: true
    text: section.words.t("automation.paused")
  }

  // Nothing yet: a few to start from.
  Column {
    visible: section.all.length === 0
    width: parent.width
    spacing: Style.spacing.lg

    DojiText { width: parent.width; look: section.panel.look; quiet: true; text: section.words.t("automation.none") }
    Repeater {
      model: ["automation.exampleDay", "automation.exampleFile", "automation.exampleBack"]
      DojiButton {
        required property string modelData
        look: section.panel.look
        text: section.words.t(modelData)
        onClicked: {
          field.text = text
          field.forceActiveFocus()
        }
      }
    }
  }

  Column {
    width: parent.width

    Repeater {
      model: ScriptModel { objectProp: "id"; values: section.all }   // keeps the rows that stay

      PanelItem {
        id: one
        required property var modelData
        readonly property string last: !modelData.lastRunAt ? section.words.t("automation.never")
          : Panel.fill(section.words.t(modelData.lastOk === false ? "automation.failed" : "automation.last"), Panel.ago(modelData.lastRunAt, section.words), modelData.lastResult || "")

        look: section.panel.look
        title: Panel.sentence(Panel.line(modelData.prompt))
        detail: Panel.sentence(modelData.triggerSummary)

        tools: DojiSwitch {
          look: one.look
          name: section.words.t("automation.on")
          checked: one.modelData.enabled
          onToggled: section.svc.toggleAutomation(one.modelData.id, function(ok, summary) { if (!ok) section.panel.tell(ok, summary) })
        }

        DojiText { width: parent.width; look: one.look; text: one.last }
        PanelRow {
          look: one.look
          name: section.words.t("automation.agent")
          DojiSwitch {
            look: one.look
            name: section.words.t("automation.agent")
            checked: one.modelData.budget === "allow_llm"
            onToggled: function(on) { section.svc.allowAgent(one.modelData.id, on, section.panel.tell) }
          }
        }
        Row {
          spacing: Style.spacing.lg
          DojiButton {
            look: one.look
            text: section.words.t("automation.runNow")
            onClicked: {
              section.panel.close()
              section.svc.runAutomationNow(one.modelData.id)
            }
          }
          PanelSure {
            look: one.look
            words: section.words
            label: section.words.t("button.delete")
            onSure: section.svc.deleteAutomation(one.modelData.id, section.panel.tell)
          }
        }
      }
    }
  }

  DojiButton {
    visible: section.all.length > 0
    look: section.panel.look
    text: section.words.t(section.svc.automationsPaused ? "automation.resume" : "automation.pause")
    quiet: true
    onClicked: section.svc.toggleAutomationsPaused(function(ok, summary) { if (!ok) section.panel.tell(ok, summary) })
  }
}
