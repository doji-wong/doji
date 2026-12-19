import QtQuick
import QtQuick.Effects
import QtQuick.Shapes

// One piece of Doji under the dog: the pill, a small label or the card. DojiStyle says what it is
// made of. Solid: the theme's surface and a thin edge. Frosted: see-through over Hyprland's blur, with
// a lit edge. Liquid: hyprglass bends and lights the edge, so here is only a little tint, thin at the
// edge and stronger in the middle, where the words are.
Item {
  id: glass

  property DojiStyle look: DojiStyle {}
  property real radius
  // For long texts: a calmer middle.
  property bool dense: false
  // An edge that means something, such as a failure. Otherwise the glass has its own.
  property color mark: "transparent"
  property bool bright: false   // the solid edge, a little stronger: the keyboard is here

  readonly property bool liquid: look.glass === "liquid"
  readonly property bool marked: mark.a > 0
  readonly property real rimTint: 0.14
  readonly property real middleTint: dense ? look.readableOver(look.text, 0.76, 0, 1) : look.readableOver(look.text, 0.3, look.darkest, look.lightest)

  Rectangle {
    anchors.fill: parent
    radius: glass.radius
    color: glass.liquid ? Qt.alpha(glass.look.solid, glass.rimTint) : glass.look.surface
  }

  // The middle: fades out before it reaches the edge.
  RectangularShadow {
    readonly property real soft: Math.min(9, glass.height / 4)
    visible: glass.liquid
    anchors.fill: parent
    anchors.margins: soft
    radius: Math.max(0, glass.radius - soft)
    blur: soft
    color: Qt.alpha(glass.look.solid, (glass.middleTint - glass.rimTint) / (1 - glass.rimTint))
  }

  // Light from above.
  Rectangle {
    visible: glass.look.glass !== ""
    anchors.fill: parent
    radius: glass.radius
    gradient: Gradient {
      GradientStop { position: 0; color: Qt.alpha(glass.look.white, glass.look.bright ? 0.22 : 0.08) }
      GradientStop { position: Math.min(0.5, 17 / Math.max(1, glass.height)); color: Qt.alpha(glass.look.white, 0) }
    }
  }

  // The lit edge of frosted glass. Liquid glass lights its own, but on a white page nothing shows
  // where it ends without this thin line.
  Shape {
    visible: !glass.marked && (glass.look.glass === "frosted" || (glass.liquid && glass.look.bright))
    anchors.fill: parent
    preferredRendererType: Shape.CurveRenderer
    ShapePath {
      strokeWidth: -1
      fillRule: ShapePath.OddEvenFill
      fillGradient: LinearGradient {
        y2: glass.height
        GradientStop { position: 0; color: glass.look.bright ? Qt.alpha(glass.look.text, 0.1) : Qt.alpha(glass.look.white, 0.42) }
        GradientStop { position: 0.5; color: Qt.alpha(glass.look.bright ? glass.look.text : glass.look.white, 0.12) }
        GradientStop { position: 1; color: Qt.alpha(glass.look.bright ? glass.look.text : glass.look.white, glass.look.bright ? 0.26 : 0.2) }
      }
      PathRectangle { width: glass.width; height: glass.height; radius: glass.radius }
      PathRectangle { x: 1; y: 1; width: glass.width - 2; height: glass.height - 2; radius: Math.max(0, glass.radius - 1) }
    }
  }

  Rectangle {
    visible: glass.look.glass === "" || glass.marked
    anchors.fill: parent
    radius: glass.radius
    color: "transparent"
    border.width: glass.marked ? 2 : 1
    border.color: glass.marked ? glass.mark : (glass.bright ? Qt.alpha(glass.look.text, 0.45) : glass.look.edge)
  }
}
