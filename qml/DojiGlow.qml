import QtQuick
import QtQuick.Shapes

// The glow around the mark as a ring, with a hole where the dog is.
Shape {
  id: glow

  property DojiStyle look: DojiStyle {}
  property real inner: 23
  property real strength: 0   // 0 to 1
  readonly property real outer: inner + 10 + 12 * strength

  width: outer * 2
  height: outer * 2
  preferredRendererType: Shape.CurveRenderer

  ShapePath {
    strokeWidth: -1
    fillGradient: RadialGradient {
      centerX: glow.outer; centerY: glow.outer
      focalX: centerX; focalY: centerY
      centerRadius: glow.outer
      GradientStop { position: (glow.inner - 3) / glow.outer; color: Qt.alpha(glow.look.blue, 0) }
      GradientStop { position: (glow.inner - 2) / glow.outer; color: Qt.alpha(glow.look.blue, 0.62 * glow.strength) }
      GradientStop { position: (1 + glow.inner / glow.outer) / 2; color: Qt.alpha(glow.look.blue, 0.2 * glow.strength) }
      GradientStop { position: 1; color: Qt.alpha(glow.look.blue, 0) }
    }
    PathRectangle { width: glow.width; height: glow.height; radius: glow.outer }
  }
}
