import QtQuick
import qs.Commons
import qs.Ui

// One of several: buttons side by side for a few short ones, else a list that opens, with a search box
// when it is long (`find`). Or any number of them (`several`): then `value` is a list too.
Item {
  id: root

  required property DojiStyle look
  property string name: ""
  property var options: []   // [{ value, label }]
  property var value
  property bool asList: options.length > 3
  property bool find: false
  property bool several: false
  property string none: ""   // shown when none of several is picked
  signal picked(var value)

  implicitWidth: loader.implicitWidth
  implicitHeight: loader.implicitHeight

  // The controls only know text; the settings also have numbers.
  function pick(text) {
    for (var i = 0; i < options.length; i++) {
      if (String(options[i].value) === text && options[i].value !== value) root.picked(options[i].value)
    }
  }

  readonly property bool focusInside: {
    for (var item = root.Window.activeFocusItem; item; item = item.parent) if (item === root) return true
    return false
  }

  Loader {
    id: loader
    anchors.right: parent.right
    sourceComponent: root.several ? ticks : root.find ? search : root.asList ? list : buttons
  }

  Component {
    id: buttons
    ButtonGroup {
      id: group
      options: root.options.map(function(o) { return { value: String(o.value), label: o.label } })
      value: String(root.value)
      foreground: root.look.text
      fontSize: root.look.body
      Accessible.role: Accessible.RadioButton
      Accessible.name: root.name
      onChanged: function(text) {
        forceActiveFocus()
        root.pick(text)
      }
      // The arrow keys go on from what is picked: it looks for that when the focus arrives.
      onValueChanged: if (activeFocus) {
        root.forceActiveFocus()
        forceActiveFocus()
      }
    }
  }

  Component {
    id: list
    Dropdown {
      id: dropdown
      options: root.options.map(function(o) { return { value: String(o.value), label: o.label } })
      showLabel: false
      foreground: root.look.text
      Accessible.name: root.name
      onChanged: function(text) { root.pick(text) }
      // The list sets its value itself, so keep it on what is really saved.
      Binding { target: dropdown; property: "value"; value: String(root.value) }
    }
  }

  Component {
    id: search
    SearchableDropdown {
      id: long
      width: Style.space(330)
      options: root.options
      showLabel: false
      foreground: root.look.text
      Accessible.name: root.name
      onChanged: function(text) { root.pick(text) }
      Binding { target: long; property: "value"; value: String(root.value) }
    }
  }

  Component {
    id: ticks
    MultiSelect {
      id: multi
      width: Style.spacing.dropdownWidth
      options: root.options
      showLabel: false
      noSelectionText: root.none
      foreground: root.look.text
      Accessible.name: root.name
      onChanged: function(values) { root.picked(values) }
      Binding { target: multi; property: "values"; value: root.value }
    }
  }

  DojiRing {
    look: root.look
    corner: Style.cornerRadius
    visible: root.focusInside
  }
}
