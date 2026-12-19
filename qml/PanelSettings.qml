import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import "panel.js" as Panel

// Everything that can be changed, and whether Doji has what it needs. The rows are described in
// settings.json, which the web page reads too.
Column {
  id: section

  required property var panel
  readonly property var svc: panel.svc
  readonly property var words: panel.words
  readonly property var look: panel.look
  readonly property var settings: svc.settingsData
  readonly property Item first: null
  readonly property var groups: {
    try { return JSON.parse(file.text) } catch (e) { return [] }
  }
  property Commons.WatchedFile file: Commons.WatchedFile { path: String(Qt.resolvedUrl("settings.json")).replace(/^file:\/\//, "") }

  spacing: Style.spacing.panelGap

  function save(patch) {
    svc.saveSettings(patch, function(ok, summary) {
      if (ok) section.svc.checkSetup()   // it may need something else now
      else section.panel.tell(false, summary)
    })
  }

  component Heading: DojiText {
    look: section.look
    width: section.width
    topPadding: Style.spacing.xl
    font.bold: true
  }

  // ---- Setup: what is missing, with the command that fixes it ----

  Item {
    width: parent.width
    implicitHeight: Math.max(setupTitle.height, again.height)
    Heading {
      id: setupTitle
      anchors.verticalCenter: parent.verticalCenter
      topPadding: 0
      text: section.words.t("settings.setup")
    }
    DojiButton {
      id: again
      anchors { right: parent.right; verticalCenter: parent.verticalCenter }
      look: section.look
      text: section.words.t(section.svc.checkingSetup ? "setup.checking" : "setup.again")
      quiet: true
      visible: !section.svc.offline
      onClicked: section.svc.checkSetup()
    }
  }

  DojiText {
    width: parent.width
    look: section.look
    visible: !section.svc.offline || section.svc.startExplained
    text: section.svc.setupData.summary || section.words.t("setup.checking")
  }

  Repeater {
    model: ScriptModel { objectProp: "id"; values: Panel.missing(section.svc.setupData) }

    Column {
      id: need
      required property var modelData
      width: section.width
      spacing: Style.spacing.md

      DojiText {
        width: parent.width
        look: section.look
        text: need.modelData.name + ": " + need.modelData.detail
      }
      Command {
        visible: need.modelData.fix !== ""
        command: need.modelData.fix
        after: need.modelData.then
      }
    }
  }

  // A command to paste into a terminal.
  component Command: Column {
    id: cmd
    property string command: ""
    property string after: ""
    width: section.width
    spacing: Style.spacing.sm

    Rectangle {
      width: parent.width
      height: Math.max(code.implicitHeight, copy.height) + Style.spacing.md * 2
      radius: Style.cornerRadius
      color: Qt.alpha(section.look.text, 0.07)

      DojiText {
        id: code
        anchors { left: parent.left; leftMargin: Style.spacing.lg; right: copy.left; rightMargin: Style.spacing.lg; verticalCenter: parent.verticalCenter }
        look: section.look
        text: cmd.command
        wrapMode: Text.WrapAnywhere
      }
      PanelCopy {
        id: copy
        anchors { right: parent.right; rightMargin: Style.spacing.md; verticalCenter: parent.verticalCenter }
        look: section.look
        words: section.words
        what: cmd.command
      }
    }
    DojiText { width: parent.width; look: section.look; quiet: true; text: cmd.after; visible: cmd.after !== "" }
  }

  // Without them there is nothing to choose from yet.
  Column {
    width: parent.width
    spacing: section.spacing
    visible: section.settings.backend !== undefined

    // ---- The settings ----

    Repeater {
      model: section.groups

      Column {
        id: group
        required property var modelData
        width: section.width
        spacing: Style.spacing.panelGap

        Heading { text: section.words.t(group.modelData.title) }

        Repeater {
          model: group.modelData.rows

          PanelRow {
            id: row
            required property var modelData
            readonly property string label: section.words.t(modelData.name)
            look: section.look
            visible: Panel.shown(modelData, section.settings)
            name: label
            help: Panel.help(modelData, section.svc.setupData, section.words)

            DojiButton {
              visible: row.modelData.kind === "voice"
              anchors.verticalCenter: parent.verticalCenter
              look: section.look
              text: section.words.t("voice.hear")
              onClicked: section.svc.testVoice(function(ok, summary) { if (!ok) section.panel.tell(false, summary) })
            }
            Loader {
              anchors.verticalCenter: parent.verticalCenter
              sourceComponent: ({ text: textRow, "switch": switchRow, languages: languagesRow })[row.modelData.kind] || choiceRow
            }

            Component {
              id: choiceRow
              DojiChoice {
                look: section.look
                name: row.label
                asList: row.modelData.kind === "voice" || row.modelData.options === "apps" || options.length > 3
                find: row.modelData.kind === "model"
                options: Panel.optionsFor(row.modelData, section.settings, section.words)
                value: Panel.valueOf(row.modelData, section.settings)
                onPicked: function(value) { section.save(Panel.change(row.modelData, value)) }
              }
            }
            Component {
              id: switchRow
              DojiSwitch {
                look: section.look
                name: row.label
                checked: section.settings[row.modelData.key] === true
                onToggled: function(on) { section.save(Panel.change(row.modelData, on)) }
              }
            }
            Component {
              id: textRow
              DojiField {
                readonly property string saved: String(section.settings[row.modelData.key] || "")
                width: Style.spacing.dropdownWidth
                look: section.look
                name: row.label
                placeholderText: row.modelData.placeholder ? section.words.t(row.modelData.placeholder) : ""
                onSavedChanged: if (!activeFocus) text = saved
                Component.onCompleted: text = saved
                onEditingFinished: if (text.trim() !== saved) section.save(Panel.change(row.modelData, text.trim()))
              }
            }
            Component {
              id: languagesRow
              DojiChoice {
                look: section.look
                name: row.label
                several: true
                none: section.words.t(row.modelData.placeholder)
                options: section.settings.languageNames || []
                value: (section.settings.sttStatus || {}).languages || []
                onPicked: function(values) { section.save(Panel.change(row.modelData, values)) }
              }
            }
          }
        }
      }
    }

    // ---- Usage ----

    Heading { text: section.words.t("settings.usage") }

    Column {
      id: usage
      property string span: "week"
      readonly property var agents: Panel.usage(section.svc.usageData, span)
      width: parent.width
      spacing: Style.spacing.panelGap

      Repeater {
        model: Panel.plans(section.svc.usageData, section.words)

        Column {
          id: plan
          required property var modelData
          width: usage.width
          spacing: Style.spacing.md

          Item {
            width: parent.width
            implicitHeight: planName.height
            DojiText { id: planName; look: section.look; text: plan.modelData.name }
            DojiText {
              anchors { right: parent.right; baseline: planName.baseline }
              look: section.look
              quiet: true
              text: [plan.modelData.used, plan.modelData.resets].filter(Boolean).join("  ·  ")
            }
          }
          // Everything that is used, and in the full color what Doji used of it.
          Rectangle {
            id: bar
            readonly property color full: plan.modelData.part >= 0.9 ? section.look.urgent : section.look.accent
            width: parent.width
            height: Style.spacing.sm
            radius: Style.cornerRadius > 0 ? height / 2 : 0
            color: Qt.alpha(section.look.text, 0.12)
            Repeater {
              model: [[plan.modelData.part, 0.45], [plan.modelData.doji, 1]]
              Rectangle {
                required property var modelData
                width: Math.round(bar.width * modelData[0])
                height: bar.height
                radius: bar.radius
                color: Qt.alpha(bar.full, modelData[1])
              }
            }
          }
        }
      }

      DojiChoice {
        look: section.look
        name: section.words.t("settings.usage")
        asList: false
        options: [["today", "usage.today"], ["week", "usage.sevenDays"], ["month", "usage.thirtyDays"], ["all", "usage.allTime"]]
          .map(function(o) { return { value: o[0], label: section.words.t(o[1]) } })
        value: usage.span
        onPicked: function(value) { usage.span = value }
      }

      Repeater {
        model: usage.agents
        Item {
          id: agent
          required property var modelData
          width: usage.width
          implicitHeight: agentName.height
          DojiText { id: agentName; look: section.look; text: agent.modelData.label }
          DojiText {
            anchors { right: parent.right; baseline: agentName.baseline }
            look: section.look
            text: [Panel.counted(section.words, "usage.runs", agent.modelData.runs), Panel.fill(section.words.t("usage.tokens"), agent.modelData.tokens), agent.modelData.dollars]
              .filter(Boolean).join("  ·  ")
          }
        }
      }
      DojiText {
        width: parent.width
        look: section.look
        quiet: true
        text: section.words.t(usage.agents.length ? "usage.note" : "usage.none")
      }
      PanelSure {
        look: section.look
        words: section.words
        label: section.words.t("usage.reset")
        quiet: true
        onSure: section.svc.resetUsage()
      }
    }

    // ---- Connections ----

    Heading { text: section.words.t("settings.connections") }

    PanelRow {
      look: section.look
      name: section.words.t("connection.address")
      help: section.svc.baseURL
      DojiButton {
        look: section.look
        text: section.words.t("connection.open")
        onClicked: {
          section.svc.openWebControl()
          section.panel.close()
        }
      }
    }
    DojiText { width: parent.width; look: section.look; text: section.words.t("connection.mcp") }
    Command { command: section.svc.setupData.mcp || "" }
  }
}
