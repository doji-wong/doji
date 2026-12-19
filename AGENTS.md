# Doji

Local desktop-control bridge for Omarchy (Hyprland + Quickshell). A Python daemon runs each
request through a fast path or a coding-agent CLI; QML draws the UI.

## Where things are

- `doji_linux/`: the daemon.
  - `server.py`: HTTP + SSE on port 4747 (requires per-run Bearer token or `HttpOnly` `SameSite=Strict` session cookie;
    writes `0600` `runtime-manifest.json`, `api-token`, `curl-auth` inside a `0700` temp dir). `desktop_service.py`: every desktop action.
  - `run_gate.py`: the gate every desktop action passes (stop, pause, the user taking over).
    `linux/takeover.py` notices the user's mouse and keyboard, only while a run is on. In a guide ("how do I…",
    `classifier.asks_to_be_shown`) the gate refuses every action, and `wait_for_step` waits until the user did the step.
    In normal work it waits between two steps until the user's hands rest; in the middle of a step that uses the mouse or
    keyboard (`HANDS` in `action_log.py`) it pauses.
    In a game (`classifier.asks_to_play`) the run is `sharing`: the user's mouse makes it wait and look again, not pause.
    `point_at` and `your_turn` are left out of `INSTRUMENTED` on purpose: there the user's mouse is what they wait for.
  - `guard.py`: judges every desktop action after the gate: refuse, ask the user, leave it to them, or go on.
    `shell_commands.py` reads commands, `linux/terminals.py` sees what runs in a terminal, and `guard_hook.py`
    sends Claude Code's own commands through the same rules.
  - `file_undo.py`: copies the user's files before an agent's job, finds what changed after it, and puts it back. `guard_hook.py`
    copies what Claude is about to change. Only the real daemon has a `FileKeeper`; a test gives it a home folder of its own.
  - `plan_router.py`: another agent for a job when its plan has more room (`_another_plan` and `_step_in` in the planner).
    `reads_plans` is on only in the real daemon, because reading a plan starts the agent's program.
  - `private_mode.py`: the agent sees and uses one app only. It limits what `hyprland.py`, `screenshot.py` and `atspi.py` give
    out, and `action_log.py` asks it before each step. Anything new that can reach a model (a title, text, a picture) has to go
    through those, or ask `privacy.only()`; `tests_linux/test_private_mode.py` tries every route.
  - `mac/`: what stands in for `linux/` on a Mac (the plan and what is missing: `docs/ideas/macos.md`). macOS gives its
    permissions only to Doji's app, so `windows.py`, `pictures.py`, `elements.py`, `hands.py`, `microphone.py` and the sounds ask
    it over `app_line.py`. `IS_MAC` in `branding.py` chooses; `clones.py` makes instant copies on both. What the prompts say
    differently there is `ON_A_MAC` in `prompt_library.py`: change it with the sentence it replaces.
  - `linux/`: wrappers for hyprctl, grim, AT-SPI, TTS. `virtual_pointer.py` and
    `virtual_keyboard.py` are Doji's own mouse and keyboard (wtype/ydotool are fallbacks).
    `stt.py` records while the talk key is held, `stt_worker.py` turns it into words in its own process and venv.
  - `agent/service.py`: run orchestration. `agent/classifier.py`: picks the tier
    (instant, answer, quick, task) and the engine (`wants_screen`). `filipino.py` and `yes_no.py` read Filipino
    commands and spoken answers. `skill_memory.py`: skills; `right_every_time` is what Doji may learn by itself.
  - `agent/fast_engine.py`: work on the screen, in one Codex conversation that stays open;
    `agent/screen_hands.py` is its picture and its steps. `agent/coding_agent_planner.py`:
    drives claude/agy/codex/opencode and falls back to them.
  - `mcp_server.py`: stdio MCP server that forwards tool calls to the daemon over HTTP.
  - `models.py`: the models the user can pick in the settings. Each kind of work has an agent and a
    model of its own (`AGENT_AND_MODEL` in `config.py`, `who_works` in the planner), one choice in the settings.
  - `setup_check.py`: what Doji needs on a computer and the command that fixes it, for the settings, `script/check_setup.sh`
    and the end of `script/setup_linux.sh`.
  - `web_panel.py` and `web/`: the control panel in a browser.
  - `prompts/*.md`: runtime instructions for Doji's own agent. They are product content,
    not rules for you while editing this repo.
- `qml/`: the shell plugin. `DojiService.qml` starts and reconnects to the daemon, and holds the state.
  `DojiCompanion.qml` is the dog, the pill and the card. `DojiControlPanel.qml` is the control panel, `Panel*.qml` its
  sections. `DojiStyle.qml` has every color and size that isn't Omarchy's own. `DojiMark.qml` says how
  the dog moves in each state, `DojiDog.qml` draws it, `DojiPointing.qml` is the dog next to what it points at; the logo is `assets/doji.svg` (`doji.png` is made from it).
  `DojiGlass.qml` is what the pill, labels and card are made of; `script/hyprglass.lua` is the optional liquid part, and
  `look_behind` in `companion.py` says if the glass must be light or dark.
  - Shared with the web panel, so a change shows in both: `i18n/en.json` (words), `settings.json` (every setting and how it is
    shown) and `panel.js` (logic).
- `mac/`: Doji's Mac app in Swift, the counterpart of `qml/`: `Service.swift` starts the daemon and talks to it, `Companion.swift`
  and `CompanionView.swift` are the dog, the pill and the card, `Windows.swift` their windows, `Overlay.swift` the blue edge
  around the pointer and the dog that points, `Rules.swift` what can be tested without a screen. `Line.swift` answers what the
  daemon asks, with `Desktop.swift`, `Elements.swift`, `Hands.swift` and `Voice.swift` (the microphone, the sounds).
  `mac/build.sh` builds it (`--bundle` for standalone `Doji.app`, or dev mode), `mac/sign.sh` signs it with a per-Mac
  Keychain certificate (`certificate leaf` requirement so permissions stay across updates and can't be spoofed),
  `script/install_mac.sh` is the one-command installer and updater, `mac/test.sh` checks it (on a Mac, with Apple's command
  line tools only), and `Doji --draw <folder>` makes a picture of every state. It shares `qml/i18n/en.json`.
- `tests_linux/`: the tests. `__init__.py` takes away the names of the running Wayland and Hyprland sessions, so no test can
  reach the real desktop, keeps them from making a sound, and gives them settings of their own. `script/bench_speed.py`
  measures Doji's own speed offline (`docs/BENCHMARKS.md` is its output).
- `assets/`: the logo and the sounds. `script/make_sounds.py` makes the sounds; don't add ones from elsewhere.

README.md covers user-facing behaviour.

Before changing anything the user sees, read `docs/DESIGN.md`; for scope and priorities,
`docs/PRD.md`. `tests_linux/test_qml_rules.py` checks some of the design rules, not all.

## Commands

Tests (unittest; pytest is not installed):

```bash
python3 -m unittest discover -t . -s tests_linux
```

For one file, replace the `discover` arguments with `tests_linux.test_plan_preview`. `CONTRIBUTING.md` and `SECURITY.md` are
for people outside; `.github/` has the CI.
`ResourceWarning: subprocess ... still running` lines are normal.

Restart the daemon to load Python changes: `./script/start.sh` (log:
`${TMPDIR:-/tmp}/doji/doji-daemon.log`). This stops any run in progress, so ask first. Prompt
edits need no restart.

Load QML changes: `omarchy-restart-shell`. Saving a file does reload the plugin, but the shell keeps the old code of
its background part (`DojiService.qml` and everything it shows). Ask first here too: the whole shell restarts. The web
panel's files need only a reload of the page.

## Conventions

- Python standard library first; optional packages must degrade gracefully when missing.
- Each module starts with a docstring and `from __future__ import annotations`; type hints
  throughout. JSON and settings keys are camelCase, Python names snake_case.
- Get paths from `branding.py`, never hardcode `~/.config/doji` or `/tmp/doji`.
- Desktop methods return a dict with `ok` and a plain-English `summary`.
- Tests never touch the real desktop or a real agent: inject fakes (`MockHyprRunner` in
  `test_linux_bridge.py`, `QuietDesktop` in `test_action_log.py`, `fake_desktop.py`,
  `fake_codex.py`, `fake_compositor.py`, `fake_voice.py`, `fake_mac_app.py`) and temp-dir stores. A test that calls
  `CodingAgentPlanner.run` must pass a temp `usage_ledger`, or it adds fake runs to the user's
  real usage.

## Adding a desktop tool

Update all of these; a missed one usually fails silently:

1. Method in `desktop_service.py`
2. `/v1/<name>` handler in `server.py`
3. `ROUTE_SPECS` in `route_catalog.py`
4. `TOOLS` and `TOOL_TO_PATH` in `mcp_server.py`
5. `INSTRUMENTED` or `_IRREVERSIBLE` in `action_log.py`, if it changes anything. Only these pass the gate and the
   guard; add a rule in `guard.py` if it can type, send, buy or delete
6. Status label in `agent/coding_agent_planner.py`, and a step in `agent/screen_hands.py` if the
   fast engine should have it too
7. `prompts/TOOLS.md` if the agent needs guidance, plus a test

A new setting needs the `DojiSettings` field, validation in both `_load` and `update` (`config.py`), a row in
`qml/settings.json` and its words in `qml/i18n/en.json`.

## Boundaries

- The daemon controls the user's live desktop. Don't call action routes or `mcp__doji__*`
  action tools to check a change unless asked; use tests.
- Don't edit the user's data in `~/.config/doji/` (settings, skills, automations, `USER.md`).
- Don't push or open PRs unless asked.
- The project was renamed from Aspi. Keep the `aspi` migration code in `branding.py`.