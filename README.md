<p align="center">
  <img src="assets/doji.png" alt="Doji" width="84" />
</p>

<h1 align="center">Doji</h1>

<p align="center">
  Ask your computer to do something from anywhere, watch it work, stop it at any moment, and undo file edits if it gets it wrong.
</p>

<p align="center">
  <strong>Omarchy (Linux)</strong> · <strong>macOS 14+</strong> · <em>Windows (in progress)</em> · <strong>MIT</strong>
</p>

Doji is a small blue dog at the top of your screen that controls your desktop with the AI you already run. Press a hotkey, type or speak, and Doji looks at the focused window, clicks and types for you, or hands file and code work to your coding agent.

Blue on screen always means Doji (its mark, cursor edge, and target outline). Move your mouse or start typing and it backs off. Press `Escape` twice and it stops.

## What it can do

| Ask Doji | What happens |
|---|---|
| `"open github, find my latest PR, and summarize the failing check"` | Clicks and reads on screen, or hands code and file tasks to your coding agent |
| *(focus an error or select text, then press Ask about this)* | Explains what is on screen, fixes an error, or drafts a reply from your selection |
| `"how do I turn on dark mode?"` | Flies to the button, outlines it in blue, and waits for you to click while blocking its own clicks and edits |
| `"private mode for Firefox"` | Hides every other window and your clipboard so the agent only sees and acts inside Firefox |
| `"every weekday at 9, open Slack"` | Runs on a schedule or file/app trigger, and saves repeatable flows as skills |
| `"play chess with me"` / `"laro tayo ng dama"` | Shares the mouse and takes turns with you on screen |

Hold the talk hotkey to speak in English, Filipino, or 100+ other languages. Local Whisper transcribes on your machine, and audio is never saved or uploaded.

Before an agent edits files, Doji takes copy-on-write snapshots (btrfs or XFS on Linux, APFS on macOS) and keeps them for 7 days. Press `Ctrl + Z` (`Cmd + Z` on macOS) in Doji's empty field or click Undo on the card to put files back.

## Free software, bring your own brain

Doji is 100% free and open source under the MIT license. There is no Doji account, subscription, or hosted backend, and nothing goes through a Doji server.

You supply the model. Pick one of three setups in Settings (`Ctrl + ,` on Omarchy, `Cmd + ,` on macOS, or right-click the dog):

| Setup | Best for | How it works |
|---|---|---|
| Existing coding agent CLI (recommended) | Full desktop clicks, typing, files, and code | Uses whichever agent you already have installed and signed in to: Claude Code (`claude`), Codex (`codex`), Antigravity (`agy`), or OpenCode (`opencode`). Runs on your existing plan or API key. With Codex signed in, Doji also uses its fast screen engine (`codex app-server`). |
| Local LLM or OpenAI-compatible API | Local Q&A, screen questions, offline fallback | Set `Requests go to` to `My own model` for Ollama (`http://127.0.0.1:11434/v1` by default), LM Studio, vLLM, OpenRouter, or OpenAI. API keys are read from an environment variable you name and never saved to disk. Direct API mode handles questions, screen-context answers, and automatic offline fallback when Ollama is running. To let a local or custom API model click, type, and edit files across multiple steps, configure that model in OpenCode (or another supported CLI) and let Doji drive it. |
| Built-in commands only | Offline shortcuts with zero AI | Set `Requests go to` to `Built-in commands only`. Volume, media, scrolling, browser tabs, opening apps/folders/URLs, Private mode, and pinned skills work with no LLM. |

If you have more than one coding agent installed, Doji tracks your 5-hour and weekly usage limits (for Claude, Codex, and Antigravity) and can route runs to the plan with more room, or stay locked to one agent in Settings.

## Install

| Platform | Status |
|---|---|
| Omarchy (Arch Linux, Hyprland, Quickshell) | Supported |
| macOS 14+ (Apple Silicon and Intel) | Supported |
| Windows | In progress |

### Omarchy (Linux)

```bash
git clone https://github.com/doji-wong/doji ~/.config/omarchy/plugins/doji
~/.config/omarchy/plugins/doji/script/setup_linux.sh
```

The setup script installs required packages (`curl`, `grim`, `wl-clipboard`, `python-pillow`), registers Doji in Omarchy's shell and bar, binds the hotkeys, and checks your setup.

Optional extras:

```bash
# Sharper clicks via AT-SPI button names (plus ydotool fallback)
~/.config/omarchy/plugins/doji/script/setup_linux.sh --install-optional

# Let Doji detect your keyboard and double-Escape stop from any app (log out and in after)
sudo usermod -aG input "$USER"

# Local voice input (downloads Whisper into ~/.local/share/doji/speech)
~/.config/omarchy/plugins/doji/script/setup_speech.sh --languages=en,tl

# Liquid glass effect with hyprglass (optional; frosted glass works without it)
~/.config/omarchy/plugins/doji/script/setup_glass.sh
```

Run `~/.config/omarchy/plugins/doji/script/check_setup.sh` anytime to see what is working or missing.

### macOS 14+ (Apple Silicon and Intel)

Requires Apple Command Line Tools (`xcode-select --install`). Install or update with one command:

```sh
curl -fsSL https://raw.githubusercontent.com/doji-wong/doji/main/script/install_mac.sh | sh
```

The installer clones Doji, downloads a SHA-256 verified standalone Python 3.12 with Pillow, builds `Doji.app` into `/Applications` (or `~/Applications`), and signs it with a per-Mac certificate in your login keychain so macOS permissions survive updates. Run the same command again to update.

Building from a local clone instead:

```sh
sh script/install_mac.sh --local
```

After Doji opens:

1. Right-click the dog in the menu bar and pick `Allow the screen` to grant Accessibility and Screen Recording permissions.
2. For voice input, press `Control + Option + S` once so Doji downloads the local Whisper model.
3. Optional: turn on `Open at login` from the menu bar icon.

### Windows

Windows support is in progress and not ready yet. Watch the repository for updates, or open an issue if you want to help build the Windows backend.

### Optional: add Doji to your coding agent via MCP

```bash
# Omarchy
~/.config/omarchy/plugins/doji/script/register_mcp.sh

# macOS
/Applications/Doji.app/Contents/Resources/core/script/register_mcp.sh
```

This registers Doji's desktop tools (`observe_desktop`, `list_windows`, `click`, `type_text`, and more) as the `doji` MCP server in Claude Code, Codex, OpenCode, and Antigravity. Pass `--remove` to unregister.

## Hotkeys

| Omarchy | macOS | Action |
|---|---|---|
| `Super + Shift + A` | `Control + Option + A` | Ask Doji (opens the field at the top of the screen) |
| `Super + Alt + A` | `Control + Option + D` | Ask about the focused window and selected text (`Enter` alone explains it) |
| `Super + Alt + D` | `Control + Option + S` | Hold to talk (or tap to speak until you pause) |
| `Super + Shift + Escape` | `Control + Option + Escape` | Stop Doji at once from any app (`Escape` twice also stops a run) |

While Doji's field has focus: `Ctrl + Z` (`Cmd + Z` on macOS) on an empty field undoes the last run, `Ctrl + ,` (`Cmd + ,` on macOS) opens Settings, and `Esc` closes or cancels. You can also open the control panel at `http://127.0.0.1:4747/control` (locked to localhost with a per-run 256-bit key in `${TMPDIR:-/tmp}/doji/api-token`; the Mac app unlocks its built-in panel window automatically).

## Rules for using Doji carefully

Doji moves your mouse, presses keys, runs terminal commands, and edits files. Treat it like a fast pair programmer sitting at your keyboard, not an unattended bot.

1. Memorize the stop key first. Press `Escape` twice or hit your Stop hotkey (`Super + Shift + Escape` on Omarchy, `Control + Option + Escape` on macOS) to halt a run immediately. Moving your mouse or typing also makes Doji wait or pause.
2. Start on a scratch window or throwaway repo. Try new prompts on test files before running them near production dashboards, live git branches, or client accounts.
3. Turn on Private mode around sensitive apps. Say `private mode for Firefox` (or whichever app you want to share) whenever banking tabs, password managers, private chats, or `.env` files are open. Private mode hides all other windows and your clipboard from the agent, though a CLI coding agent still runs under your OS user and can read files on disk.
4. Keep confirmations on. By default Doji pauses and asks before sending messages, posting, buying, deleting permanently, running `sudo`, installing or removing packages, running scripts piped from the web, or opening credential files. Keep `Ask me before` at `Sending, buying, deleting` (or `Also moving and closing`); do not switch to `Nothing` (`unrestricted`) unless you accept the full risk.
5. Keep file Undo on, and still commit to git. Snapshot Undo covers local file edits for 7 days, not sent emails, website clicks, external app databases, or `node_modules`. Commit clean checkpoints before large coding runs.
6. Never pass passwords, 2FA codes, API keys, or card numbers through Doji. Doji pauses on detected password prompts so you can type them yourself. Do not store secrets in prompts or `~/.config/doji/USER.md`.
7. Treat open web pages and shared skills as untrusted input. Text visible on screen can contain prompt injection trying to redirect an agent. Read imported skills before pinning or running them, especially any that type or press keys.
8. Know where your screen goes. Screenshots and window text go to whichever agent or API you configured. If you do not want screen captures leaving your computer, use a local model or stick to built-in commands.

## Disclaimer

Doji controls live input devices, terminal commands, and local files on your machine. Language models misclick, misread screens, hallucinate commands, and can be misled by untrusted content visible on screen. Doji's stop gate, confirmation prompts, Private mode, and file Undo reduce risk, but they cannot guarantee safety.

You are responsible for reviewing actions taken under your accounts, keeping backups of important files, covering any API or subscription usage costs, and following the terms of service of the model providers and websites you use with Doji.

Doji is provided "as is" under the [MIT License](LICENSE), without warranty of any kind.

If you find a security vulnerability (such as bypassing Stop, the safety guard, Private mode, or port 4747 local auth), report it privately through [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Customize and contribute

- Prompts are plain markdown in `doji_linux/prompts/`. Copy any file to `~/.config/doji/prompts/` to customize without editing the repo; changes apply on the next request.
- Persistent memory lives in `~/.config/doji/USER.md` (edit directly, or tell Doji "remember that ...").
- Run tests offline without touching your desktop or real agents: `python3 -m unittest discover -t . -s tests_linux`
- More docs: [AGENTS.md](AGENTS.md) (architecture), [docs/DESIGN.md](docs/DESIGN.md) (UI and voice), [docs/BENCHMARKS.md](docs/BENCHMARKS.md) (offline speed), [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), and [LICENSE](LICENSE).
