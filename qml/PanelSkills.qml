import QtQuick
import Quickshell
import qs.Commons
import "panel.js" as Panel

// What Doji can do without thinking: learned from runs that worked, or written by the user.
Column {
  id: section

  required property var panel
  readonly property var svc: panel.svc
  readonly property var words: panel.words
  readonly property Item first: null
  // Pinned ones first, then the ones used last.
  readonly property var all: (svc.skillsData.skills || []).slice().sort(function(a, b) {
    return (b.pinned - a.pinned) || (b.lastUsedAt - a.lastUsedAt)
  })

  property bool writing: false
  property bool importing: false
  property var held: []   // from an import, waiting for a look

  spacing: Style.spacing.xl

  function takeFocus() { newButton.forceActiveFocus() }

  function act(path, body, done) {
    svc.skillAction("/v1/agent/skills/" + path, body, function(ok, summary, data) {
      section.panel.tell(ok, summary)
      if (done) done(ok, data)
    })
  }

  function importFile(anyway) {
    act("import", { path: file.text.trim(), allowRisky: anyway }, function(ok, data) {
      section.held = data && data.held ? data.held : []
      if (ok && section.held.length === 0) section.importing = false
    })
  }

  Row {
    spacing: Style.spacing.lg
    DojiButton {
      id: newButton
      look: section.panel.look
      text: section.words.t("skill.new")
      selected: section.writing
      onClicked: section.writing = !section.writing
    }
    DojiButton {
      look: section.panel.look
      text: section.words.t("skill.import")
      selected: section.importing
      onClicked: section.importing = !section.importing
    }
    DojiButton {
      visible: section.all.length > 0
      look: section.panel.look
      text: section.words.t("skill.export")
      onClicked: section.act("export", {})
    }
  }

  PanelSkillEditor {
    visible: section.writing
    width: parent.width
    panel: section.panel
    onVisibleChanged: if (visible) begin("", [])
    onCancelled: section.writing = false
    onSaved: function(trigger, steps) {
      section.act("create", { trigger: trigger, steps: steps }, function(ok) { if (ok) section.writing = false })
    }
  }

  Column {
    visible: section.importing
    width: parent.width
    spacing: Style.spacing.lg

    Item {
      width: parent.width
      implicitHeight: Math.max(file.height, fileButton.height)
      DojiField {
        id: file
        anchors { left: parent.left; right: fileButton.left; rightMargin: Style.spacing.lg; verticalCenter: parent.verticalCenter }
        look: section.panel.look
        name: section.words.t("skill.file")
        placeholderText: section.words.t("skill.filePlaceholder")
        onVisibleChanged: if (visible) forceActiveFocus()
        onAccepted: section.importFile(false)
      }
      DojiButton {
        id: fileButton
        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
        look: section.panel.look
        text: section.words.t("skill.import")
        onClicked: section.importFile(false)
      }
    }

    DojiText {
      visible: section.held.length > 0
      width: parent.width
      look: section.panel.look
      font.bold: true
      text: section.words.t("skill.held")
    }
    Repeater {
      model: section.held
      DojiText {
        required property var modelData
        width: parent.width
        look: section.panel.look
        text: String(modelData.trigger) + "\n" + (modelData.steps || []).map(function(s, i) { return "    " + (i + 1) + ". " + s }).join("\n")
      }
    }
    DojiButton {
      visible: section.held.length > 0
      look: section.panel.look
      text: section.words.t("skill.importHeld")
      onClicked: section.importFile(true)
    }
  }

  DojiText {
    visible: section.all.length === 0
    width: parent.width
    look: section.panel.look
    quiet: true
    text: section.words.t("skill.none")
  }

  Column {
    width: parent.width

    Repeater {
      model: ScriptModel { objectProp: "id"; values: section.all }   // keeps the rows that stay

      PanelItem {
        id: one
        required property var modelData
        property bool editing: false

        look: section.panel.look
        title: Panel.skillName(modelData)
        detail: [modelData.pinned ? section.words.t("skill.pinned") : modelData.used ? "" : section.words.t("skill.unused"), modelData.does.join(", ")].filter(Boolean).join("  ·  ")

        tools: DojiButton {
          look: one.look
          text: section.words.t("button.run")
          onClicked: {
            section.panel.close()
            section.svc.runSkill(one.modelData.id)
          }
        }

        DojiText {
          visible: !one.editing
          width: parent.width
          look: one.look
          text: one.modelData.does.map(function(s, i) { return (i + 1) + ". " + s }).join("\n")
          lineHeight: 1.25
        }
        DojiText {
          visible: !one.editing && one.modelData.hitCount > 0
          look: one.look
          quiet: true
          text: Panel.counted(section.words, "skill.used", one.modelData.hitCount)
        }
        DojiText {
          visible: !one.editing && !one.modelData.used
          width: parent.width
          look: one.look
          quiet: true
          text: section.words.t("skill.whyUnused")
        }
        Row {
          visible: !one.editing
          spacing: Style.spacing.lg
          DojiButton {
            look: one.look
            text: section.words.t("button.edit")
            onClicked: one.editing = true
          }
          DojiButton {
            look: one.look
            text: section.words.t(one.modelData.pinned ? "skill.unpin" : "skill.pin")
            onClicked: section.act("update", { id: one.modelData.id, pinned: !one.modelData.pinned })
          }
          PanelSure {
            look: one.look
            words: section.words
            label: section.words.t("button.delete")
            onSure: section.act("delete", { id: one.modelData.id })
          }
        }
        PanelSkillEditor {
          visible: one.editing
          width: parent.width
          panel: section.panel
          onVisibleChanged: if (visible) begin(one.modelData.examplePrompt, one.modelData.steps)
          onCancelled: one.editing = false
          onSaved: function(trigger, steps) {
            section.act("update", { id: one.modelData.id, trigger: trigger, steps: steps }, function(ok) { if (ok) one.editing = false })
          }
        }
      }
    }
  }
}
