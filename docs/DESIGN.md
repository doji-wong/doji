# Doji design

How Doji looks, moves and speaks on Omarchy. Goals and scope are in [PRD.md](PRD.md).

## The idea

**A small companion at the top of the screen, and one blue hand.**

The interaction style follows OpenAI's Skydive: one floating mark, one short pill under it, and
everything else stays out of the way. The identity is Doji's own: the dog, the blue, and the
user's Omarchy theme for every surface.

Blue means *Doji is here*: its mark and its cursor. When nothing is in that blue, Doji isn't doing
anything.

That only works if Doji's blue is rare. Buttons, tabs, borders and headings in it make it
decoration, and the signal is lost.

### What we take from Skydive, and what we don't

Seen in OpenAI's demo videos and a hands-on recording, December 2026.

| Skydive | Doji |
|---|---|
| Floating mark at the top center; can be dragged to a top corner | Same |
| Short pill under the mark: "Listening", then the task's name | Same |
| Round Stop button always in the pill | Same |
| Pill opens into a "Talk or type" field | Same |
| Small chips below for context and warnings | Same |
| Answers as short text on the screen | A card under the mark, with Undo |
| Circles things on screen | Blue outline around the target; the dog goes there when it shows the user something |
| Blue glowing flower with an arrow | **Not copied.** The Doji dog in a blue disc: flat, no flower, and it glows only while it listens or works |
| White glass | Clear glass in the theme's two colors: light over a light page, dark over a dark window |
| Name, icon, artwork, sounds | **Not copied** |

## Taste

| We like | We avoid |
|---|---|
| Looking like Omarchy made it | Looking like an app on top of Omarchy |
| One strong element per surface | Cards inside cards |
| Space and weight for hierarchy | Extra colors, boxes and dividers |
| Motion that explains where something went | Motion that shows the app is alive |
| Staying where the user put it | Chasing the pointer |
| Saying what happened | Cheerfulness, sparkles, "AI" styling |

Test for any new element: *if it disappeared, would the user lose information or control?* If
not, remove it.

## Color

Take everything from `qs.Commons`. Doji adds four values, all in `qml/DojiStyle.qml`:

| Token | Value | Use |
|---|---|---|
| `blue` | `#408FF4` | Mark, cursor, target outline |
| `ink` | `#171514` | Text and icons on the blue (5.6:1), the dog's outline, eyes and nose |
| `white` | `#FFFFFF` | The dog |
| `asleep` | `#7F8894` | The mark while Doji is paused |

- **Never put white text on the blue.** It is 3.3:1; readable text needs 4.5:1.
- **Never use Doji's blue for text.** It fails on light themes. The mark carries the color; words stay in the theme's.
- Always pair the blue with a shape or words, so it never carries meaning alone.
- The pill, the labels and the card are glass (see Glass). Without blur they are solid `Color.popups`.
- Surfaces use `Color.popups`, errors `Color.urgent`, cautions `Color.warning`.
- Main buttons use the theme's control styles. Run is not Doji's blue: the user is acting, not Doji.
- Secondary text is the surface's text color at 70%, or more where 4.5:1 needs it (`quietText`). Don't use
  `Color.muted` for text; on some themes it is too dark to read.
- A browser can't see the theme, so the web panel has its own neutral colors, light or dark like the system: text at
  4.5:1, the outline of a control at 3:1.

## Glass

Only what floats under the dog is glass: the pill, the labels and the card (`DojiGlass.qml`). The dog stays solid and
flat, so it is always easy to spot. The control panel is solid: too much small text.

| Kind | Needs | Look |
|---|---|---|
| Liquid | hyprglass and `script/hyprglass.lua` | Clear; the edge bends and lights up what is behind it |
| Frosted | Hyprland's blur | More tint, soft blur, a lit edge |
| Solid | Nothing | The theme's surface and a thin edge |

Doji looks for the best kind it can have every time it comes up, so an update that stops hyprglass only costs the bend.

- **Clear at the edge, calm behind the words.** Fully clear glass passes the contrast check, but over a page the text
  behind it reads like a second sentence.
- **Light or dark by what is behind it,** not by the theme: the theme's two colors swap places. Use `look.text` and
  `look.solid`, never `Color.popups` directly, or words end up white on white.
- The tint is as weak as the words allow: 4.5:1 against the darkest and lightest parts around the pill. A card has more of
  it, because long text over a moving page is tiring.
- `script/hyprglass.lua` stays neutral in color. hyprglass can't change it while it runs, so Doji paints the tint itself.

## Type, space, shape

- Font: `Style.font.family` everywhere.
- Three sizes per surface at most: `title` for the answer or heading, `body` for controls and
  rows, `bodySmall` for metadata. Nothing smaller than `bodySmall`.
- Two weights: normal and bold.
- Spacing: only `Style.spacing` tokens.
- Corners: `Style.cornerRadius`, which follows the user's Hyprland rounding. The mark and the pill are the
  exceptions: always fully round, so they are recognisable.
- Use `qs.Ui` controls (`Button`, `TextField`, `ToggleSwitch`, `Dropdown`) before making one.
- No drop shadows, gradients or glow, except the light on the glass and the soft blue glow around the mark. The glow shows that
  Doji is listening or working, so it is off at rest.

## Motion

- Every duration goes through `Style.duration()`, including loops, so Omarchy's animation
  switch turns all of it off.
- In 180 ms, out 120 ms, ease out. No bounce. The dog's flight to what it points at takes 320 ms (`fly`): it has to be
  followed by the eye.
- The pill appears at once. People open it many times a day.
- Loop only while Doji is listening or working: the mark's glow, the dog's eyes and the cursor. Nothing moves at
  rest.
- The dog moves to say something, never to fill time. Each state is one pose it takes and keeps (see Surfaces).
- The pill changes width smoothly as its text changes. It never jumps or wraps.

## Surfaces

**Companion.** The mark (46 px) with the pill tucked under it, at the top center of the screen the
user is on, just below the bar. It can be dragged to either top corner and remembers the choice. It
never follows the pointer, and it never covers the bar.

| State | Mark | Pill | Goes away |
|---|---|---|---|
| Hidden | None | None | This is the resting state |
| Ready | Still | "Talk or type" field, microphone once talking is set up | Esc, or a click elsewhere |
| Listening | Glow follows the voice | "Listening", Stop | When the key is released; after a tap, when the user pauses |
| Writing it down | Glow pulses | "Writing it down", Stop | After about a second |
| Heard | Still | The words in the field | Sent after 0.6 to 1.8 s by length; typing or a click keeps them |
| Working | Glow pulses | The task in a few words, Stop | When done |
| Showing | Away, next to the target | "Your turn", Next, Stop | When the user did the step, or after 3 minutes |
| A game | Still | "Your turn", Done, Stop; then the task again | When the game is over, or after 15 minutes |
| The user's hands are busy | Still | "Waiting for you", Stop | When they have rested for 2 seconds, or it pauses after 30 |
| Asking first | Still | Card: the question or plan, Run or Send, Cancel | On a choice, or after 2 minutes |
| Paused | Grey | "Paused", Resume, Stop | On a choice |
| Done | Still | Card: the answer; Undo if something changed | After 6 to 20 s by length; never while hovered or focused |
| Failed | Still | Card: what failed, what to do next; `urgent` edge | When dismissed |

**How the dog holds its head.** The poses are in `DojiMark.qml`, the parts that move in `DojiDog.qml`.

| State | Dog |
|---|---|
| Comes up, or has an answer | Both ears go up once |
| Listening | Ears rise with the voice, head tilted a little |
| Working | Looks left and right, blinks |
| Asking first | Head tilted, looks up at the user |
| Showing | Ears up, next to the target, then still |
| Paused | Eyes closed, ear down |
| Failed | Ear down, looks down |

- The pill names the task ("Draft email to Ana"), not the mechanics ("Clicking...").
- Chips sit under the pill: the app and selected text for "ask about this", or one warning such as
  "Slow connection". Two at most. In private mode one of them is "Only Firefox", as long as the pill is there: the user must
  see what the agent sees, also when they forgot that they turned it on.
- A question is one line ending in "?", with the exact message or command in a box under it. The button says what
  happens ("Send", "Delete"); "Yes" and "No" only when there is no better verb. Cancel is always selected.
- Spoken words always show before anything happens, also a "yes". With a question open, words that don't answer it wait in
  the field.
- When another agent than the chosen one did the job, one quiet line under the answer says which and why. Otherwise the card
  never names an agent.
- A question goes before every other card. The card it replaced comes back after the answer.
- The companion isn't in Doji's own pictures of a window. In a picture of the whole screen it is, and the agent is
  told to ignore it.
- A click that has to reach what is under the pill goes through it: the pill steps aside for a moment.

**Cursor.** A blue arrow around the system pointer, only while acting. No label beside it: the pill already says
what is happening. On a Mac it is a thin blue edge around whatever shape the pointer has, and it stays with the pointer.

In a game the arrow goes away when it is the user's turn: the board is theirs then.

**Pointing.** When the user asks where something is or how to do it, Doji shows and never acts. The dog (40 px) leaves its
place, flies to the target and stays next to it with the words for this step, at most eight. The outline closes in on the target
once and then keeps still. This is the one time there are words away from the pill: the user looks there, not at the top.

- There is one dog. While it points, its place above the pill is empty; then it flies back.
- The words and the dog never cover the target. The pill moves aside when the target is under it. Next to something as
  wide as the screen it takes a corner, and the dog sits on the other side.
- The outline is blue with a thin light edge, so it shows on a blue page too. Clicks go through all of it.
- A window that moves or a workspace that changes takes the outline away: a wrong one is worse than none.

**Bar widget.** The dog, not a gear: a gear means settings. Theme color at rest, blue
while running. Left click asks, right click opens the control panel, middle click pauses automations.

**Control panel.** One card over the dimmed screen: the mark, the names of the five sections, one column. No slogans under
section names.

- Something in a list is its name and one quiet line, with at most one control at the end. A click shows the rest.
- A setting shows its name, its control, and a line of help only if the name isn't enough. It is saved when it changes. A
  setting that does nothing right now isn't there.
- A plan's bar shows everything that is used in the faded color, and Doji's part of it in the full one. The words say the same:
  "77% used, 27% by Doji", both of the whole plan. Opening Settings reads the plans again, because the user uses them too.
- What can't be undone asks once more on the same button: "Really?".
- What just happened shows at the bottom for a few seconds. Why Doji can't work stays there until it can.
- What Doji needs comes first in Settings, each with the exact command that fixes it and a Copy button.
- The panel has the keyboard, so Doji waits with its next step while it is open. A question from Doji closes it.

**Web panel.** The same sections, words and settings as the one in the shell, from the same files (`qml/i18n/en.json`,
`qml/settings.json`, `qml/panel.js`). Whatever Doji says goes in as text, never as HTML.

## Keyboard

- Doji takes focus only after a Doji hotkey.
- The hotkey while a plan or question waits moves focus to it. Run is selected, unless a step can't be
  undone; then Cancel is.
- Tab moves, Enter activates, Esc goes back one level. Focus is always visible: a ring in the text color.
- While Doji listens, Enter ends the recording and Esc throws it away.
- In the empty field Ctrl+Z undoes the last run. Ctrl+, opens the settings.
- In the control panel the keyboard starts on the section's first control. Ctrl+Tab goes to the next section, Page Up and
  Page Down scroll, Esc closes. When the control that has the keyboard goes away, its row gets it, never nothing.

## Words

- Say what happened, in past tense: "Moved Firefox to workspace 2."
- Failures name the problem and the next step: "Couldn't find Slack. Is it installed?"
- Buttons are verbs: Run, Stop, Undo. Sentence case everywhere.
- Use the user's words, not ours:

| Don't write | Write |
|---|---|
| Cowork, coding agent CLI | agent, or its name ("Claude") |
| Loopback & MCP | Connections |
| SFX | Sounds |
| Doji (Attention) | the problem itself |
| Clicking..., Moving window... | the task ("Draft email to Ana") |
| Session | conversation |

## Where we are now

Every surface follows this document since 2026-12-19. `tests_linux/test_qml_rules.py` and
`tests_linux/test_web_panel.py` check the parts that can be read from the code. Looked at on Catppuccin Latte, Gruvbox with
square corners and Tokyo Night.

## Review checklist

1. Is everything in Doji's blue either Doji itself or Doji working?
2. Does it look right on one dark theme, one light theme, and with square corners?
3. Does it work with animations off and without a mouse?
4. Is there a color, size, radius or duration that isn't a token?
5. Would removing anything lose information or control?
