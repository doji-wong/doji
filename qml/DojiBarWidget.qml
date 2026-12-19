import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Doji on the Omarchy bar: the dog, blue while Doji works. Left click asks, right click opens the
// control panel, middle click pauses or resumes automations.
BarWidget {
  id: root

  property var shell: null
  property var service: null
  property DojiStyle look: DojiStyle {}
  readonly property var doji: service || (shell && shell.serviceFor ? shell.serviceFor("doji") : null)
  readonly property bool working: !!doji && (doji.activeRun || doji.automationRunning || doji.runState === "working")
  readonly property bool automationsPaused: !!doji && doji.automationsPaused

  moduleName: "doji"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Commons.Translations { id: words; directory: Qt.resolvedUrl("i18n") }

  // Through the shell's own command when the service isn't at hand.
  function call(method, command) {
    if (doji && typeof doji[method] === "function") doji[method](null)
    else Quickshell.execDetached(["omarchy-shell", "doji", command])
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    tooltipText: words.t(root.automationsPaused ? "bar.automationsPaused" : "bar.tooltip")
    onPressed: function(which) {
      if (which === Qt.RightButton) root.call("openControlPanel", "openControl")
      else if (which === Qt.MiddleButton) root.call("toggleAutomationsPaused", "toggleAutomationsPaused")
      else root.call("toggleMiniCommand", "toggleMini")
    }

    iconComponent: Component {
      Item {
        DojiDog {
          anchors.centerIn: parent
          width: height * 22 / 24
          height: parent.height
          color: root.working ? root.look.blue : button.foreground
          opacity: root.automationsPaused && !root.working ? 0.55 : 1
        }
        // Two bars: automations are paused.
        Row {
          visible: root.automationsPaused && !root.working
          anchors { right: parent.right; top: parent.top; rightMargin: -2; topMargin: -2 }
          spacing: 1
          Repeater {
            model: 2
            Rectangle { width: 2; height: 6; color: button.foreground }
          }
        }
      }
    }
  }
}
