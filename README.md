# Doji

Ask your computer to do something from anywhere, watch it happen, and take it back if it's wrong. Doji looks at your
screen, clicks and types, and hands files and code to the agent you already use (Claude, Codex, Antigravity or OpenCode).

Doji is for **Omarchy** (Arch Linux, Hyprland and Quickshell) and **macOS 14+** (Apple Silicon and Intel).

## Quickstart

### Omarchy (Linux)

```bash
git clone https://github.com/doji-wong/doji ~/.config/omarchy/plugins/doji
~/.config/omarchy/plugins/doji/script/setup_linux.sh
```

### macOS 14+ (Apple Silicon and Intel)

```sh
curl -fsSL https://raw.githubusercontent.com/doji-wong/doji/main/script/install_mac.sh | sh
```

One command: it downloads the source, fetches Doji's own Python 3.12 (SHA-256 verified), builds `Doji.app` locally into
`/Applications` (or `~/Applications`), and signs it with a per-Mac certificate in your login keychain so macOS doesn't warn
about an app from elsewhere and keeps your permissions across updates. Run the same command again to update.

| Hotkey (Omarchy) | Hotkey (macOS) | Does |
|---|---|---|
| `Super + Shift + A` | `Control + Option + A` | **Ask Doji.** Opens a field at the top of the screen. While a plan waits or Doji is paused, it goes to the buttons instead |
| `Super + Alt + A` | `Control + Option + D` | **Ask about this.** Looks at the focused window, its text and what you selected first: "explain this", "fix this error", "reply to this". `Enter` without words explains it |
| `Super + Alt + D` | `Control + Option + S` | **Talk to Doji** while you hold it, after a one-time speech setup. See [Talking to Doji](#talking-to-doji) |
| `Super + Shift + Escape` | `Control + Option + Escape` | **Stop Doji** at once, from any app. `Escape` twice does the same while Doji works |

- **Something doesn't work?** `script/check_setup.sh` says what Doji needs, what is missing and how to fix it. The settings
  show the same list.
- **Which agent?** Doji starts with the first one that is installed and signed in, and uses your plan with it. Change it in
  the settings. A server of your own with an OpenAI-compatible API (Ollama, for example) works too.
- **Sharper clicks** (`script/setup_linux.sh --install-optional`): apps then tell Doji what their buttons are called. It also
  installs `ydotool`, a fallback for clicking that Hyprland doesn't need.
- **Restart Doji** after changing its code with `script/start.sh`, and the shell with `omarchy-restart-shell`.
- **Run the tests** with `python3 -m unittest discover -t . -s tests_linux`.

### What you see

One small dog at the top of the screen you are on, with a pill under it. It comes when you call it or when Doji works, and
goes away by itself. The pill names the task and has a Stop button; answers, plans and problems show on a small card.

| Key, while Doji has the keyboard | Does |
|---|---|
| `Enter` | Sends the request, or presses the selected button |
| `Tab`, arrow keys | Move between the buttons |
| `Up`, `Down`, `Page Up`, `Page Down` | Scroll a long answer |
| `Ctrl + Z` in an empty field | Undo the last run |
| `Ctrl + ,` | Settings |
| `Esc` | Close. On a plan or a question: cancel it |

Doji takes the keyboard only after one of its hotkeys or a click on it. A click anywhere else gives it back.

- **Drag the dog** to the left or right corner if it is in your way. It remembers the place (`companionPosition`).
- **Colors, font and corners** follow your Omarchy theme. Only the dog, its arrow and its outline are blue: blue on the
  screen means Doji.
- **Bar widget**: left click asks, right click opens the control panel, middle click pauses automations. It is blue while
  Doji works.
- **Suggestions after an answer** ("Want a next move?") are off. Turn them on in the settings.

### Liquid glass

The pill and the cards are frosted glass, as long as Hyprland's blur is on. They are light over a light page and dark over a
dark window. For that Doji looks at the screen around itself when it comes up; the picture isn't saved or sent anywhere.

For real liquid glass, with an edge that bends what is behind it, add the [hyprglass](https://github.com/hyprnux/hyprglass)
plugin for Hyprland:

```bash
./script/setup_glass.sh
```

It builds the plugin and prints the lines for your `hyprland.lua`. Run it again after an update of Hyprland; until then Doji
goes back to frosted glass by itself.

### Control panel

Right-click the dog in the bar, press `Ctrl + ,` in Doji's field, or run `omarchy-shell doji openControl`. It has five
sections:

| Section | What is there |
|---|---|
| Ask | A field for longer requests, and what you asked before: read it again, copy it or ask again |
| Activity | Everything Doji changed on your desktop and in your files, with Undo |
| Automations | "Every weekday at 9, open Slack": things Doji does on its own. Switch, run or delete them |
| Skills | What Doji learned or you taught it: the words that start it and its steps. Edit, pin, share as a file |
| Settings | What Doji still needs, the agent and its models, when to ask first, voice and sounds, how much of your plan is used, and connections |

Doji learns a skill by itself only when its steps are right whatever is on the screen: opening, searching, playing, sound,
workspaces, and windows you name. Keys, typing and clicks depend on what is in front, so for those it looks again each
time. Skills you write, pin or change yourself may press keys and type.

`Tab` goes through a section, `Ctrl + Tab` to the next one, `Esc` closes. Changes are saved at once. Doji waits with its
next click or key while the panel is open, because the panel has the keyboard.

The same panel opens in a browser at http://127.0.0.1:4747/control, with its own light and dark colors. It answers only to
this computer and requires Doji's per-run local key (`${TMPDIR:-/tmp}/doji/api-token`, readable only by you; Doji's Mac app
unlocks its own panel window automatically). Set `DOJI_PORT` to use another port (`0` picks a random one); if 4747 is taken,
Doji uses a free port and writes it to `${TMPDIR:-/tmp}/doji/runtime-manifest.json`.

### What Doji looks at

Doji pictures only the window it needs, without its own pill, unless a floating window covers it or a menu is open. When it
clicks on something under the pill, the pill lets the click through.

### Let Doji show you

Ask "where is the dark mode switch?", "how do I add a bookmark?" or "ituro mo kung paano mag-print", and Doji shows you instead
of doing it. The dog goes to the place on your screen, draws a blue outline around it and says what to do there in a few words.

- **You do the step.** Doji notices your click, scroll or typing, looks again and shows the next one. The pill says
  "Your turn". **Next** goes on without doing the step, Stop ends it.
- **It can't act.** While it shows you something, Doji's code refuses every click, key and app it would open, whatever the
  agent tries. A coding agent works in its own read-only mode then, so it can't change your files.
- **"How do I" can also be a plain question.** "How do I get to Cebu?" gets an answer, or a map.
- It waits three minutes for each step.

To have it done for you, say what you want: "turn on dark mode".

### Play against Doji

Say "play chess with me", "let's play tic-tac-toe" or "laro tayo ng dama", and Doji is the other player, on the board that is on
your screen or on one it opens. You share the mouse and take turns:

- **Your turn**: the pill says so, and Doji waits up to 15 minutes. It notices your move by itself. If it doesn't, press **Done**.
- **Doji's turn**: you can move the mouse, it doesn't pause the game. Doji waits until your hand has rested for a second. If you
  clicked something, it looks at the board again before it moves. If you keep going for 30 seconds it pauses after all.
- **Stop** or `Escape` twice ends the game at once.

The agent plays, not a chess engine, so it can blunder. Each of its moves uses some of your plan. Picking up a piece and
putting it back doesn't: Doji compares two small pictures of the board on your computer before it asks the agent. It plays
only against you, not for you against other people.

### Private mode

Say or type "private mode" and the agent sees only the app in front. "Private mode for Firefox" picks another open one, "turn
off private mode" ends it, and "The agent sees" in the settings does the same. The pill shows "Only Firefox" while it is on,
and it stays on until you turn it off, also after a restart.

| | With private mode on |
|---|---|
| Pictures | Put together from that app's own windows on black. The screen itself is never pictured, so a notification or a window on top can't slip in |
| Window names and text | Only that app's |
| Clipboard and selected text | Not given: they may come from any app |
| Mouse and keyboard | Only in that app. A step that would land in another window or in a menu is refused |
| Opening | Only that app. A web page still opens in your browser, but the agent can't see it unless the browser is the shared app |
| What it saw before | Turning it on starts a new conversation and deletes Doji's older pictures |

Built-in commands ("close this window", "volume up") and your skills send nothing to a model, so they keep working everywhere.

What it doesn't do: a whole app is shared, so every tab and window of a shared browser can be seen. Whatever is pasted into the
app can be read there. And a coding agent can still read your files: it runs on your computer as you.
Doji keeps the screen, the window list and the clipboard out of reach of its shell, but that stops habits, not a program that
sets out to get around it.

### Talking to Doji

Hold `Super + Alt + D`, say what you want, and let go. The words show in the pill first and are sent a moment later. Type
to change them, press `Enter` to send them at once or `Esc` to throw them away. If you tap the key instead, or click the
microphone in the field, Doji listens until you pause.

- **Answers work too.** "Yes", "send it" or "no" answers an open question or plan, "stop" ends a run, "continue" goes on
  after a pause. Anything that isn't a clear yes is not a yes.
- **It stays here.** What you say becomes words on this computer, and only the words go to the agent, like a typed request.
  The microphone is open only while the pill says "Listening", a minute at most, and the recording is never saved.
- **English, Filipino and both in one sentence** are tested. "Buksan mo ang Firefox at i-search ang weather" is as quick as the
  English command. The model knows about 100 languages.

Set it up once (no admin password needed):

```bash
script/setup_speech.sh                     # picks the model that suits this computer
script/setup_speech.sh --languages=en,tl   # the languages you speak; default: the system's
```

It downloads the speech model into `~/.local/share/doji/speech`, tries it out, and adds the hotkey. Measured on 19 December
2026 on a GTX 1660 SUPER and a Ryzen 5 3500X:

| Model | Runs on | Download | Time for a sentence | Wrong words: English, Filipino |
|---|---|---|---|---|
| Whisper large-v3-turbo | A graphics card | 620 MB | about 1 s | 6%, 18% |
| Whisper small | The processor | 270 MB | about 1.7 s | 14%, 36% |

(Public recordings of people reading news sentences, 40 in English and 24 in Filipino. Short commands in a computer voice
with the large model: 6% in English, 23% mixed.)

Change the languages in the settings, up to four. Fewer is better: with one language Doji doesn't have to guess.

### Two engines

| | Fast engine | Coding agent |
|---|---|---|
| Does | Work on the screen and plain questions | Files, code, long writing and research |
| Uses | One Codex conversation kept open (`codex app-server`, `gpt-6.1-terra` unless you pick another) with your ChatGPT login | Your chosen CLI: `claude`, `agy`, `codex` or `opencode` |
| Sees | A picture of the focused window (the whole screen when a menu is open or it asks) | What it asks Doji's tools for |
| Speed | First step after about 1.2 s, a typical request done in about 4 s | About 8 to 18 s for the same requests |

Measured on 19 December 2026 on a fixed set of 20 desktop tasks: the fast engine finished 20 of 20. Claude finished
all 7 of the same tasks it was given.

The fast engine needs Codex installed and signed in (`codex login`). Without it, or when it can't start, every request goes
to the coding agent. It can also hand a request over by itself. In the settings you choose
[which model works on the screen](#which-model-does-what), and whether to use Codex's faster lane ("Faster replies": quicker,
but uses up your ChatGPT plan sooner; never used with an API key).

### Stopping, pausing and taking over

- **Stop** ends the run from any app. No desktop action starts after it; measured in a typing run, the last letter landed
  50 ms after the key press. A run that was cut short says how many steps it finished, and Undo still works on them.
- **Take turns** by simply using your mouse or keyboard. Before its next step Doji says "Waiting for you", and once your
  hands have rested for 2 seconds it looks at the screen again and goes on.
- **Take over** by doing that while Doji is clicking or typing, or by going on for 30 seconds: then it pauses and offers
  Resume and Stop. A pause nobody answers ends the run after 10 minutes. With "When I use the mouse: Pause" in the settings
  (`whenInterrupted`) it always pauses.
- Built-in commands and learned skills finish the step they are in and pause before the next one. Automations don't pause:
  they wait until your hands have rested for 2 seconds, and Stop works on them as on any other run.
- Doji types nothing while its own field has the keyboard.

To notice you, Doji reads your mouse and keyboard devices, only while a run is on. It uses that something was pressed or
moved, and whether it was `Escape` twice or one of Doji's hotkeys. Which keys you press is never stored, logged or sent.
This needs your user in the `input` group (`sudo usermod -aG input $USER`, then log in again). Without it Doji notices
the mouse but not the keyboard, and `Escape` twice doesn't stop it; the hotkey always does.

### Undo for files

When an agent moves, renames, changes, deletes or makes files, Undo puts them back, whichever agent it was. Undo is on the
answer card, and for a week in the Activity section, also after a restart. `Ctrl + Z` in the empty field undoes the last run.

- Before a job Doji copies the files in the folders you name, then in Downloads, Documents, Desktop, Pictures, Videos, Music,
  Projects, the agent's folder and the rest of your home folder, for about a second. On btrfs (what Omarchy uses) and XFS
  such a copy shares its data with the original, so it takes no extra space until one of the two changes. On other disks only
  files under 20 MB are copied.
- Claude also says before each step what it is about to change, so with Claude this covers hidden files and other folders too.
- After the job, copies of files that stayed the same are removed at once. The others stay in `~/.local/share/doji/undo/` for
  a week, at most 10 GB, readable only by you. "Clear this list" in Activity removes them. A file you delete through Doji
  therefore takes up its space until then.
- Undo never destroys anything. What it replaces or takes away goes to the trash, and a file you changed after the job stays
  as it is.

What it doesn't cover: messages, websites and other programs' data; hidden folders such as `.git` when another agent than
Claude deletes them; folders that can be made again, such as `node_modules`; and folders Doji had no time to look at. When Doji
knows that something can't come back, the Activity says so. If you or another program changed a file in those folders during
the job, Undo takes that back too, because Doji can't tell who it was; the newer version is then in the trash.

"Copy files before a job" in the settings (`keepFiles`) turns it off.

### Before something you can't take back

**Plans.** A built-in command or skill that takes several steps, or does something Undo can't reverse, shows its steps on
the card first. "Show the steps first" in the settings changes that (`previewMode`: `multi_step`, `always` or `off`).

**Questions.** Doji asks and waits before it

1. sends or posts something, buys something, deletes for good, shuts down or logs out;
2. runs a command as administrator, installs or removes software, runs a script from the internet, throws away changes
   in a project, or opens a file with passwords or keys.

The card shows the exact message or command, with Cancel selected. No answer in 2 minutes is a no, and after a no Doji
doesn't look for another way. "Ask me before" in the settings (`safetyMode`) changes the first group. With "Also moving and
closing" (`confirm_destructive`) Doji also asks before it closes a window, and tells the agent to ask before it moves or
overwrites files or changes system settings; automations always work that way. With "Nothing" (`unrestricted`) it stops
asking. The second group is asked about in every mode, unless you typed the command yourself.

**Never.** Doji doesn't delete a home or system folder, erase a disk, type on the lock screen, or answer its own questions.
It leaves passwords, card numbers and keys to you: it pauses, you type, then you press Resume.

Part of this is checked by Doji's own code (`doji_linux/guard.py`). The rest depends on the agent following its instructions:

| Doji's code checks | Depends on the agent |
|---|---|
| Commands typed into a terminal, also when split over steps, pasted, or inside another command | What a script or program does that its command doesn't say |
| Commands and file reads Claude Code does itself | The same for Codex, agy and opencode, besides their own sandbox and permission modes |
| Buttons of apps that tell assistive software their names | Buttons on web pages; browsers usually don't tell |
| `Enter` in chat and mail windows: the agent has to say whether it sends | Other places where `Enter` sends |
| Password prompts in terminals, password windows, the lock screen | Password fields on web pages |

In a test on 19 December 2026 the fast engine asked in all 8 tasks that sent, bought or deleted something on a web page, and
once in 22 others (before submitting a table booking).

`Open`, `search` and `play` commands use a new browser tab, so they never replace a page you are working on. Add "in this
tab" to use the current one. Web pages can't reach Doji: it answers only to programs on this computer and its own page.

### How Doji decides what to do

Every request is sorted into a tier before anything starts. Each run result carries it as `tier`, and who did the work as `engine`.

| Tier | Example | What Doji does |
|---|---|---|
| `instant` | "volume down", "open YouTube" | Built-in fast path, no AI call. |
| `answer` | "who invented Linux?" | No desktop snapshot, fresh session, up to 90 s, `quickModel` if set. |
| `quick` | "open Firefox and maximize it", "what's on my screen?" | App and window list; screenshot only for visual requests. Fresh session, up to 150 s, `quickModel` if set. |
| `task` | "find yesterday's PDF, rename it and open it" | Full snapshot, plan then verify each step, resumes the shared session, full `timeoutSeconds`. |

**Instant commands** (no AI, about a millisecond of Doji's own time; they go through the same gate and guard as everything else):

| Say | What happens |
|---|---|
| "scroll down", "scroll up a bit", "scroll down a lot", "scroll down 3 pages", "page down" | Scrolls the window; "a bit" is half a page, "a lot" three. |
| "scroll to the top", "scroll to the bottom" | Presses Home or End in the window. |
| "again", "once more", "a little more" | Repeats the last scroll, volume step, skip or tab switch from the last 15 seconds; "a little more" is half as far. |
| "type hello", `type "see you at 5, ok"` | Types into the window that has the focus, but only in a terminal or where the app says a text box has the keyboard (a web page can answer letters with shortcuts); otherwise the agent looks at the screen first. Up to four plain words, or anything in quotes; "type up a report" is a task, not typing. Name the window ("type hello in kitty") and it types there. |
| "pause the music", "skip this song", "play the next song" | Controls whatever player is running. |
| "volume up", "mute", "set volume to 30" | Changes the volume. |
| "next tab", "new tab", "reload" | Browser tabs. |
| "zoom in", "zoom out", "reset zoom" | Zooms the window that has the focus. |
| "open the downloads folder", "open firefox", "open github.com" | Opens a folder in your home folder, an app, or a page. |
| "private mode", "private mode for Firefox", "turn off private mode" | Shows the agent only one app (see [Private mode](#private-mode)). |
| "take a screenshot" | Starts Omarchy's screenshot, which asks what to capture. |

The sorting rules are in `doji_linux/agent/classifier.py` (`classify_tier`). If a quick request turns out bigger, the agent switches to the plan-and-verify method on its own in the same run.

**Instructions are plain markdown** in `doji_linux/prompts/`:

| File | Purpose |
|---|---|
| `AGENT.md` | Who Doji is, how it works, the final-summary format |
| `SAFETY.md` | Guardrails; only the section for your `safetyMode` is sent |
| `TOOLS.md` | How to use the desktop tools (not sent for `answer`) |
| `FAST.md` | Everything the fast engine is told, besides the safety section and your saved facts |
| `tiers/answer.md`, `tiers/quick.md`, `tiers/task.md` | Per-tier method |
| `MEMORY.md` | When and how Doji saves facts about you |

To change one without editing the plugin, copy it to the same path under `~/.config/doji/prompts/` and edit the copy. Edits apply to the next request; no restart needed.

**MCP in your coding agents**: `script/register_mcp.sh` adds Doji's desktop tools (`observe_desktop`, `list_windows`, `click`, `type_text` and more) as the `doji` MCP server in Claude Code (user scope), Codex, opencode and Antigravity, whichever are installed. Any session can then see and control the desktop while the Doji daemon runs. Run it again after moving the plugin folder; `--remove` takes it out.

**Memory**: `~/.config/doji/USER.md` is sent with every request. Edit it yourself, or say "remember that …" and Doji appends a line.

### Which model does what

Three lists in the settings, under "Agent". Each one has the models of every agent on this computer, so one kind of work can
go to Claude and another to Codex, Antigravity or OpenCode:

| Setting | For | In `settings.json` |
|---|---|---|
| Model for the screen | Clicking, games, showing you things, and most short questions | `screenEngine` and `fastModel`, or `screenAgent` and `screenModel` |
| Model for bigger jobs | Files, code and research | `codingAgent`, `codingAgentModel` |
| Model for short jobs | Small requests about files or this computer | `quickAgent`, `quickModel` |

For the screen, a Codex model runs on the fast engine, which is the quickest. Any other agent works there too, with Doji's
tools, but takes longer for each step. "By size, as below" leaves the screen to the other two.

**When a plan runs low.** Doji knows how full the plans of Claude, Codex and Antigravity are. "Use another plan" in the settings
(`planChoice`) says what it does with that:

| Choice | A job goes to another agent on this computer |
|---|---|
| When it has more room (`most`) | when its plan has at least 15 points more left than the one you chose |
| When mine runs low (`low`) | when the plan you chose has less than 10% left |
| Never (`mine`) | never |

The fuller of the 5-hour and the weekly limit counts. A line on the answer card says who did the job and why. Doji doesn't switch
in the middle of a conversation, unless the plan is used up. When a plan runs out during a job, another agent goes on with it.
Your request then goes to that agent's company, so choose "Never" if it should only ever go to one. OpenCode's plan can't be
read, so it only steps in when another one is used up.

A short job starts with the model for short jobs. When that model sees that the job is too big for it, the one for bigger jobs
does it instead.

A change counts from the next request. Each agent keeps its own conversation, so one doesn't know what another did before; a
short answer like "yes" goes back to the one that asked. An agent that isn't installed any more is replaced by one that is. A
model that isn't in a list can be written in `settings.json`.

## Contributing

Issues and pull requests are welcome. Run the tests first; they never touch your desktop or ask a real agent.
[CONTRIBUTING.md](CONTRIBUTING.md) says how we work, [AGENTS.md](AGENTS.md) where everything is, and
[docs/DESIGN.md](docs/DESIGN.md) how Doji looks and speaks. A security problem goes to [SECURITY.md](SECURITY.md), not to an issue.

**Speed**: `python3 script/bench_speed.py` measures Doji's own part of a request, offline. The numbers are in
[docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## License

[MIT](LICENSE).
