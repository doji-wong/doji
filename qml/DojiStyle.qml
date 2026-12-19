import QtQuick
import qs.Commons
import qs.Commons as Commons

// How Doji looks: the user's Omarchy theme, plus the two values that are Doji's own.
// docs/DESIGN.md says how to use them.
QtObject {
  // Only the mark, the cursor and target outlines are blue. Never text, never buttons.
  readonly property color blue: "#408FF4"
  // Outline, nose and eyes of the mark, and anything written on the blue (5.6:1).
  readonly property color ink: "#171514"
  // The dog itself, and the thin edge around Doji's hand.
  readonly property color white: "#FFFFFF"
  // The mark's disc while Doji is paused.
  readonly property color asleep: "#7F8894"

  // What is under the dog: "" is solid, "frosted" needs only Hyprland's blur, "liquid" also the
  // hyprglass plugin. Set by DojiCompanion; everything else stays solid.
  property string glass: ""
  // What is behind the glass: is it light, and how dark and light are its parts (luminance, 0 to 1)?
  property bool bright: false
  property real darkest: 0
  property real lightest: 1

  // Glass follows what is behind it: over a light page it is light with dark words, whichever way
  // around the theme has them. The two colors stay the theme's.
  readonly property color themeSolid: Qt.alpha(Commons.Color.popups.background, 1)
  readonly property bool swapped: glass !== "" && bright !== (Util.luminance(themeSolid) > Util.luminance(Commons.Color.popups.text))
  readonly property color text: swapped ? themeSolid : Commons.Color.popups.text
  // Light glass is nearly white, also where the theme's light color is grey.
  readonly property color solid: {
    var base = swapped ? Qt.alpha(Commons.Color.popups.text, 1) : themeSolid
    return glass !== "" && bright ? mix(base, white, 0.4) : base
  }
  // Frosted glass has enough tint for its words over any page, white or black (4.5:1).
  readonly property color surface: Qt.alpha(solid, glass === "" ? 1 : readableOver(text, 0.55, 0, 1))
  // 70% of the text color, or as much more as it takes to stay at 4.5:1.
  readonly property color quietText: {
    var alpha = glass === "" ? 0.7 : 0.85   // more over glass, which is never one even color
    while (alpha < 1 && contrast(mix(text, solid, alpha), solid) < 4.5) alpha += 0.02
    return Qt.alpha(text, Math.min(1, alpha))
  }
  readonly property color edge: Qt.alpha(text, 0.18)
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent

  // Three text sizes per surface at most.
  readonly property string family: Style.font.family
  readonly property int title: Style.font.title          // the answer, a heading, the pill
  readonly property int body: Style.font.body            // controls and rows
  readonly property int small: Style.font.bodySmall      // what can be skipped

  readonly property int arrive: Style.duration(180)
  readonly property int leave: Style.duration(120)
  readonly property int fly: Style.duration(320)         // the dog on its way to what it points at

  function mix(top, below, alpha) {
    return Qt.rgba(top.r * alpha + below.r * (1 - alpha), top.g * alpha + below.g * (1 - alpha), top.b * alpha + below.b * (1 - alpha), 1)
  }

  // WCAG contrast of two solid colors.
  function contrast(a, b) {
    var la = Util.luminance(a), lb = Util.luminance(b)
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
  }

  // The least tint from `least` up that keeps `words` readable over anything between these two
  // luminances.
  function readableOver(words, least, dark, light) {
    var alpha = least
    while (alpha < 1) {
      if (Math.min(contrast(words, mix(solid, grey(dark), alpha)), contrast(words, mix(solid, grey(light), alpha))) >= 4.5) break
      alpha += 0.02
    }
    return Math.min(1, alpha)
  }
  function grey(luminance) {
    var part = luminance <= 0.0031308 ? luminance * 12.92 : 1.055 * Math.pow(luminance, 1 / 2.4) - 0.055
    return Qt.rgba(part, part, part, 1)
  }
}
