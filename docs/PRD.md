# Doji PRD

Status: all six stages are built, 2026-12-19. Covers the Omarchy (Linux) version.
Items marked **(proposed)** are judgement calls, not facts from the code.

## Goal

**Ask your computer to do something from anywhere, watch it happen, and take it back if it's wrong.**

The reference is OpenAI's Skydive (ChatGPT for Mac, December 2026): talk or type, and the
computer acts almost as fast as you ask. Doji brings that to Omarchy, through agents the user
already pays for. See [Skydive as a reference](#skydive-as-a-reference).

Doji 1.0 is done when someone can use it daily without opening the control panel, and
trust it enough not to hover over it.

## Who it's for (proposed)

Omarchy users who already have a coding agent CLI (Claude Code, Codex, Antigravity or
opencode). They work from the keyboard, care how their desktop looks, and will uninstall
anything that feels foreign or gets in the way.

## Problem

Coding agents are strong in a terminal but can't see or use the rest of the desktop. Handing
an agent the desktop raises three questions, and Doji has to answer each at a glance:

1. What is it doing right now?
2. What is it about to do?
3. Can I undo that?

## Principles

When two conflict, the higher one wins.

1. **Control before speed.** The user can see, stop and reverse.
2. **Speed before completeness.** Use the cheapest path that does the job.
3. **Quiet before helpful.** No unrequested suggestions, sounds or windows.
4. **Native before branded.** Doji looks like part of Omarchy.

## The core loop

| Step | Surface | Today | Needed for 1.0 |
|---|---|---|---|
| Ask | Field under the mark, or hold to talk | Done: readable text, stays still | |
| Preview | Plan card, question card | Done: everything that can't be undone | |
| Watch | Blue cursor, pill | Done | |
| Stop | Hotkey, Stop button, Escape twice | Done: from any app | |
| Result | Answer card | Done: stays 6 to 20 s by length | |
| Undo | Answer card, Activity | Done: `Ctrl + Z` in the empty field | |

| Pay | Any agent's plan | Done: the plan with the most room does the job, and the card says so | |

Undo covers files too, whichever agent changed them (`doji_linux/file_undo.py`). The promise behind both: Doji spends your plans
wisely, and what it changes in your files can be undone.

Also built, and staying: skills, automations, "ask about this", voice output, usage tracking,
the MCP server and the web control panel.

## 1.0 requirements

**R1. Every surface follows DESIGN.md.**
Done when no QML file hardcodes a color, font or corner radius except Doji's blue and its
ink, and switching the Omarchy theme restyles every surface without a restart.

**R2. The core loop works without a mouse.**
Done when ask, run or cancel a plan, stop, undo and dismiss each have a key, focus is always
visible, and Doji never takes keyboard focus unless the user pressed a Doji hotkey.

**R3. Stop always works.**
Done when one hotkey stops the active run from any app, and no desktop action starts more than
500 ms after the press **(proposed)**.

**R4. Nothing irreversible is a surprise.**
Done when, in the default mode, every built-in command or skill step that can't be undone and
types, presses keys, closes a window or replaces the clipboard is previewed, and steps that
can't be undone say so.

**R5. The "never" rules are enforced in code.**
The rules in `SAFETY.md` (no broad deletes, no passwords, no sending) are mostly
instructions to the agent; the CLIs' own permission modes and sandboxes catch only some of them.
Done when Doji's own desktop tools refuse what can be detected reliably, with tests, and
the docs state plainly what still depends on the agent. A learned skill runs without a look at the screen, so Doji
learns by itself only steps that are right whatever is there: no keys, no typing, no clicks.

**R6. The control panel is for settings and history.**
Done when the nine sections become five: Ask, Activity, Automations, Skills, Settings. Local API,
Permissions, Agent Modes, Voice Output and Token Usage move into Settings.

**R7. First run takes one step.**
Done when setup finishes by checking each requirement and giving the exact fix for anything
missing, and a first request works without opening Settings.

**R8. A fast engine for work on screen.**
Today each Codex request starts a new process. Add an engine that keeps one `codex app-server`
conversation open and uses `gpt-6.1-terra`, with actions going through Doji's own tools so undo,
preview and Stop still apply. Done when a warm step (screen in, first action out) has a median
under 1.5 s, a short group of actions can run from one reply, and a fixed set of 20 desktop tasks
succeeds at least as often as the current engine. Claude and the others keep working.

**R9. Talk to Doji.**
Done when holding a hotkey records, releasing it sends, the words show in the pill before
anything runs, and speech is transcribed on this machine by default. Always-on listening is out.

**R10. The user can always take over.**
Done when Doji never acts while the user uses the mouse or keyboard, and its own input never counts as theirs. Between two
steps it waits until their hands rest, looks again and goes on. In the middle of a step, or when they go on for 30 seconds, it
pauses and the pill offers Resume and Stop. A setting makes it always pause. In a game they take turns.

**R11. Sending and deleting wait for a yes.**
Done when Doji asks before it sends a message, buys something or permanently deletes, in every
mode except `unrestricted`. Skydive pauses a few seconds and carries on; Doji waits.

## Skydive as a reference

| Skydive | Doji |
|---|---|
| GPT-6.1 Terra | Same model, through the user's Codex login (R8) |
| Live video of the whole desktop | Not available: the public model takes text and images only. Doji sends a fresh screenshot after each group of actions, plus window and accessibility data |
| Live audio straight into the model | Not available on this model. Hold to talk, with local transcription (R9) |
| Starts acting while you are still talking | Not possible without the two above |
| Its own cursor | Already there |
| One mark and pill at the top of the screen | Same layout with Doji's own identity (DESIGN.md) |
| Esc twice stops; moving the mouse takes over | R3 and R10 |
| Pauses before sending or deleting | R11 |
| Draws notes on screen | Later, not 1.0 |
| Streams every visible window to OpenAI | Doji should send only the target window when that is enough |

We match the behaviour and layout, not the brand: no Skydive name, icon, artwork or sounds.

Test on 2026-12-19, `gpt-6.1-terra` through the local Codex login, finding a named button in a
made-up 1280x720 screenshot. Small sample, easy images, no actions performed:

| | Time per step | Correct |
|---|---|---|
| New process each time (as today) | 4.1 and 5.5 s | 2 of 2 |
| Open conversation, first step | 2.9 s | 1 of 1 |
| Open conversation, later steps | 1.3 to 1.6 s | 5 of 5 |

## Not in 1.0

- macOS
- Desktops other than Hyprland on Omarchy
- A hosted service, accounts or telemetry
- Always-on listening
- New triggers, or agents beyond the four supported today
- Translations (but new text goes in one place, so they can be added later)

## How we'll know (proposed targets)

Measured on the user's own machine. Nothing is sent anywhere.

| Measure | Target |
|---|---|
| Hotkey to a pill that accepts typing | under 100 ms |
| Instant commands, Enter to done | under 300 ms |
| Agent step, once warm | median under 1.5 s |
| Runs that need a correction or undo | under 1 in 10 |
| Core loop actions possible by keyboard | all |
| Text contrast | at least 4.5:1 on every stock Omarchy theme |

Measured on 2026-12-19 in a test desktop on the user's machine: hotkey to a field that accepts typing 87 to 108 ms,
mostly about 90; instant commands 27 ms; agent step 1.2 to 1.6 s; text at least 4.55:1 on all 24 stock themes. The share of
runs that need a correction needs daily use to measure.

## Order of work

1. **Engine:** the fast Codex engine, behind a setting, measured against today's (R8). *Done 2026-12-19;
   it finished all 20 test tasks, so it is the default.*
2. **Control:** stop hotkey, takeover, keyboard path (R2, R3, R10). A faster agent needs this first.
   *Done 2026-12-19; the keyboard path came with the companion.*
3. **Look:** shared style file, then the companion that replaces the pill and bubble (R1). *Done 2026-12-19.*
4. **Trust:** preview gaps, enforced rules, waiting for a yes (R4, R5, R11). *Done 2026-12-19; README.md says
   what still depends on the agent.*
5. **Voice:** hold to talk (R9). *Done 2026-12-19 with Whisper on this computer; tried with computer voices and public
   recordings, not yet with a person at the microphone.*
6. **Panel and first run:** five sections, web panel, setup check (R1, R6, R7). *Done 2026-12-19; in a new home folder
   setup took one command, and the first request worked without opening the settings.*

Each stage ships on its own and leaves the tests passing.

## Decisions made on 2026-12-19

1. The Skydive-style companion in DESIGN.md goes ahead: one mark and pill at the top center,
   replacing the pill at the pointer, the orange answer bubble and the cursor label.
2. 1.0 is for other Omarchy users too, so R7 stays.
3. The "Want a next move?" panel is off by default, with a setting to bring it back.
