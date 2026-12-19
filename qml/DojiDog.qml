import QtQuick
import QtQuick.Shapes
import qs.Commons

// The dog of Doji's logo (assets/doji.svg) as shapes, so it stays sharp at any size. In the round
// mark it is made of parts that can move: two ears, two eyes, the nose and the head itself.
// DojiMark says when they move. Alone it is one shape in one color, with the eyes and nose cut out.
Item {
  id: dog

  property color color: Color.foreground
  // Outline, nose and eyes. Only the dog in the round mark has them.
  property color features: color
  // True for the dog inside the round mark. Alone it fills its own box.
  property bool inDisc: false

  // ---- The pose. All zero is the logo. ----
  property real tilt: 0        // the head, in degrees clockwise
  property real upEar: 0       // the ear that stands, in degrees clockwise
  property real foldedEar: 0   // the ear that hangs: clockwise lifts it
  property real lookX: 0       // where the eyes point, -1 to 1
  property real lookY: 0
  property real lid: 0         // 0 is open, 1 is closed

  readonly property real unit: inDisc ? width / 24 : height / 24
  implicitWidth: inDisc ? 24 : 22
  implicitHeight: 24

  component Part: Shape {
    id: part
    property string path: ""
    property color fill: dog.color
    property bool outlined: false
    anchors.fill: parent
    preferredRendererType: Shape.CurveRenderer
    ShapePath {
      fillColor: part.fill
      fillRule: ShapePath.OddEvenFill
      strokeColor: part.fill
      strokeWidth: part.outlined ? 1.81 * dog.unit : -1
      joinStyle: ShapePath.RoundJoin
      scale: Qt.size(dog.unit, dog.unit)
      PathSvg { path: part.path }
    }
  }

  // Twice: first as the outline, then in white on top, so the parts melt into one head.
  component Head: Item {
    id: head
    property bool outlined: false
    property color fill: dog.color
    anchors.fill: parent
    Part {
      path: "M18.37 12.01C18.87 9.34 18.88 7.06 17.77 4.51C17.69 4.31 17.41 3.68 17.21 3.61C16.98 3.54 16.61 3.93 16.46 4.08C15.16 5.41 14.12 7.26 13.61 9.05L13.13 10.70L18.04 13.71Z"
      fill: head.fill
      outlined: head.outlined
      transform: Rotation { origin.x: 16 * dog.unit; origin.y: 11.2 * dog.unit; angle: dog.upEar }
    }
    Part {
      path: "M11.03 9.69C10.49 9.14 10.00 8.34 9.16 8.10C8.87 8.02 8.62 8.03 8.33 8.10C7.50 8.29 4.98 9.66 4.37 10.23C4.23 10.37 4.12 10.51 4.06 10.70C3.86 11.29 4.32 12.40 4.59 12.93C4.76 13.25 5.07 13.78 5.45 13.86C6.63 14.08 7.99 10.15 8.98 9.83C9.40 9.69 9.81 9.91 10.17 10.10L11.20 10.61L11.80 10.54Z"
      fill: head.fill
      outlined: head.outlined
      transform: Rotation { origin.x: 10.6 * dog.unit; origin.y: 9.9 * dog.unit; angle: dog.foldedEar }
    }
    Part {
      path: "M18.37 12.01C17.09 10.31 15.71 8.72 13.61 9.05C12.90 9.16 12.64 9.12 11.89 9.37C11.58 9.47 11.35 9.59 11.03 9.69C10.68 9.79 10.46 9.87 10.17 10.10C9.88 10.33 9.53 10.52 9.21 10.77C8.08 11.63 7.12 12.82 7.27 14.33C7.33 14.84 7.49 15.29 7.61 15.78C7.02 16.97 6.73 17.92 7.63 19.10C8.08 19.70 8.67 20.11 9.38 20.34C12.64 21.38 19.51 18.41 19.42 14.55C19.40 13.52 18.96 12.80 18.37 12.01Z"
      fill: head.fill
      outlined: head.outlined
    }
  }

  component Eye: Item {
    id: eye
    property string ball: ""
    property string shine: ""
    property real centerX: 0
    property real centerY: 0
    property real lean: 0
    anchors.fill: parent
    // Closes along its own length, then goes where the dog looks.
    transform: [
      Rotation { origin.x: eye.centerX * dog.unit; origin.y: eye.centerY * dog.unit; angle: -eye.lean },
      Scale { origin.x: eye.centerX * dog.unit; origin.y: eye.centerY * dog.unit; yScale: 1 - 0.8 * dog.lid },
      Rotation { origin.x: eye.centerX * dog.unit; origin.y: eye.centerY * dog.unit; angle: eye.lean },
      Translate { x: dog.lookX * 1.5 * dog.unit; y: dog.lookY * 1.2 * dog.unit }
    ]
    Part { path: eye.ball; fill: dog.features }
    Part { path: eye.shine; visible: dog.lid < 0.5 }
  }

  Item {
    anchors.fill: parent
    visible: dog.inDisc
    transform: Rotation { origin.x: 12 * dog.unit; origin.y: 14 * dog.unit; angle: dog.tilt }

    Head { outlined: true; fill: dog.features }
    Head { }
    Eye {
      centerX: 10.29; centerY: 15.06; lean: -20.7
      ball: "M9.51 13.01A1.22 2.19 -20.74 1 1 11.06 17.11A1.22 2.19 -20.74 1 1 9.51 13.01Z"
      shine: "M9.53 13.49L8.92 14.30L9.99 14.54Z"
    }
    Eye {
      centerX: 14.14; centerY: 13.77; lean: -21.4
      ball: "M13.33 11.71A1.26 2.21 -21.41 1 1 14.95 15.83A1.26 2.21 -21.41 1 1 13.33 11.71Z"
      shine: "M13.36 12.19L12.75 13.00L13.80 13.24Z"
    }
    Part {
      path: "M13.03 16.29A0.89 0.61 -19.70 1 1 13.44 17.43A0.89 0.61 -19.70 1 1 13.03 16.29Z"
      fill: dog.features
      transform: Translate { x: dog.lookX * 0.8 * dog.unit; y: dog.lookY * 0.6 * dog.unit }
    }
  }

  Part {
    visible: !dog.inDisc
    path: "M20.34 11.91C21.05 8.13 21.06 4.90 19.49 1.29C19.38 1.00 18.98 0.11 18.70 0.01C18.37 -0.09 17.85 0.46 17.64 0.68C15.80 2.56 14.32 5.18 13.60 7.71C12.60 7.87 12.23 7.81 11.17 8.17C10.73 8.31 10.40 8.48 9.95 8.62C9.18 7.84 8.49 6.71 7.30 6.37C6.89 6.26 6.54 6.27 6.13 6.37C4.95 6.64 1.38 8.58 0.52 9.39C0.32 9.58 0.16 9.78 0.08 10.05C-0.20 10.89 0.45 12.46 0.83 13.21C1.07 13.66 1.51 14.41 2.05 14.53C3.72 14.84 5.64 9.27 7.05 8.82C7.64 8.62 8.22 8.93 8.73 9.20C8.32 9.53 7.83 9.80 7.37 10.15C5.77 11.37 4.41 13.05 4.62 15.19C4.71 15.91 4.94 16.55 5.11 17.24C4.27 18.93 3.86 20.27 5.13 21.95C5.77 22.79 6.61 23.38 7.61 23.70C12.23 25.17 21.96 20.97 21.83 15.50C21.80 14.04 21.18 13.02 20.34 11.91ZM7.80 13.33A1.73 3.10 -20.74 1 1 10.00 19.12A1.73 3.10 -20.74 1 1 7.80 13.33ZM13.21 11.48A1.79 3.14 -21.41 1 1 15.50 17.31A1.79 3.14 -21.41 1 1 13.21 11.48ZM12.78 17.97A1.27 0.86 -19.70 1 1 13.36 19.58A1.27 0.86 -19.70 1 1 12.78 17.97ZM7.83 14.00L6.96 15.15L8.48 15.49ZM13.25 12.16L12.38 13.31L13.87 13.65Z"
  }
}
