<p align="center">
  <img src="assets/doji.png" alt="Doji open-source desktop AI agent" width="88" />
</p>

<h1 align="center">Doji</h1>

<p align="center">
  <strong>Give Claude Code, Codex, or local LLMs hands on your macOS and Linux desktop.</strong><br />
  Local-first computer use with instant human takeover, 7-day file undo, a "show me how" pointer, and an MCP server you can fork or plug into any project.
</p>

<p align="center">
  <a href="https://github.com/doji-wong/doji/actions/workflows/ci.yml"><img src="https://github.com/doji-wong/doji/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/platforms-macOS%2014%2B%20%7C%20Omarchy%20Linux-171514.svg" alt="macOS 14+ and Omarchy Linux" />
  <img src="https://img.shields.io/badge/MCP-compatible-408FF4.svg" alt="MCP compatible" />
  <a href="https://github.com/doji-wong/doji/stargazers"><img src="https://img.shields.io/github/stars/doji-wong/doji?style=social" alt="GitHub stars" /></a>
</p>

<p align="center">
  <a href="#install">Install</a> &middot;
  <a href="#why-doji">Why Doji</a> &middot;
  <a href="#try-these-first">Try it</a> &middot;
  <a href="#architecture">Architecture</a> &middot;
  <a href="#benchmarks">Benchmarks</a> &middot;
  <a href="#mcp-server">MCP</a> &middot;
  <a href="#hotkeys">Hotkeys</a> &middot;
  <a href="#contributing">Contribute</a>
</p>

---

Say **"Turn on dark mode"** and Doji changes the setting for you. Ask **"How do I turn on dark mode?"** and a small blue dog points to the switch and waits for you to click.

Speak or type from any app. When Doji moves the pointer, its edge turns blue. Move the mouse or touch the keyboard yourself and Doji steps aside. No Doji account, no cloud relay, and no lock-in: bring the coding agent or local model you already use.

## Why Doji

- **Act or guide.** Hand off repetitive clicks across apps, or ask *"How do I..."* to get a live on-screen pointer that never clicks without you.
- **Bring your own agent or model.** Connect **Claude Code**, **Codex** (including a persistent `codex app-server` fast screen engine), **Antigravity**, **OpenCode**, **Ollama**, or any OpenAI-compatible API. Common commands (open apps, switch tabs, volume, scroll, shortcuts) run offline in `< 1 ms` with no model at all.
- **Instant human takeover.** Move your mouse or type and Doji yields automatically. Press `Escape` twice (or the Stop hotkey) to halt any run from any app.
- **Guardrails enforced in code.** Every desktop action passes through a gate and a guard. Irreversible actions are previewed; sending messages, buying, and permanent deletes wait for your explicit approval.
- **7-day File Undo.** Copy-on-write snapshots (APFS clones on macOS, btrfs/XFS reflinks on Linux) back up files before an agent edits them so `Cmd/Ctrl + Z` reverts changes in place.
- **Private Mode.** Restrict screenshots, window lists, and accessibility reads to a single app.
- **Local voice, local data.** Hold-to-talk speech input runs Whisper on your machine (with optional local Piper/Kokoro neural TTS). Zero telemetry.
- **Native speed on both OSes.** Single-IPC Swift cursor glides, drags, and batch typing with cached `ScreenCaptureKit` capture on macOS; native Hyprland, `grim`, AT-SPI, and virtual Wayland input on Omarchy Linux. Repeated routines auto-learn into local skills that replay without an LLM call.

| Capability | Doji | Cloud computer-use agents | Terminal coding agents |
|---|---|---|---|
| Works across native GUI apps & browsers | Yes | Yes | Terminal / files only |
| Interactive "show me how" guide mode | Yes | No | No |
| Bring your own agent / local LLM (Ollama) | Yes | Hosted only | Provider-specific |
| Instant mouse/keyboard takeover + double-Esc stop | Yes | Limited | N/A |
| Copy-on-write File Undo (APFS / btrfs / XFS) | Yes | No | Git only |
| Single-app Private Mode | Yes | No | N/A |
| Exposes desktop tools over MCP | Yes | No | Consumer only |
| Open source (MIT), zero telemetry | Yes | Closed | Varies |

## Install

### macOS 14+ (Apple Silicon and Intel)

Install Apple Command Line Tools (`xcode-select --install`), then run the installer (also updates existing installs):

```sh
curl -fsSL https://raw.githubusercontent.com/doji-wong/doji/main/script/install_mac.sh | sh
```

From a local checkout:

```sh
sh script/install_mac.sh --local
```

Right-click the dog in the menu bar and choose **Allow the screen** to grant Accessibility and Screen Recording. Press `Control + Option + S` once to set up local Whisper voice input.

### Omarchy Linux (Arch, Hyprland, Quickshell)

```bash
git clone https://github.com/doji-wong/doji ~/.config/omarchy/plugins/doji
~/.config/omarchy/plugins/doji/script/setup_linux.sh
```

Run `~/.config/omarchy/plugins/doji/script/check_setup.sh` to verify keyboard takeover and double-`Escape`. For local Whisper voice input (English and Filipino supported out of the box):

```bash
~/.config/omarchy/plugins/doji/script/setup_speech.sh --languages=en,tl
```

### Windows

Windows support is in progress. See [Contributing](#contributing) if you want to help build the Windows backend.

## Try these first

| Prompt | What happens |
|---|---|
| `Select an error in your terminal` → **Ask about this screen** → `"What went wrong?"` | Reads the active window and explains the error without touching your screen. |
| `"How do I fix it?"` or `"How do I turn on dark mode?"` | Enters Guide Mode: the blue dog points to each step and waits for you to do it. |
| `"Open YouTube using Edge"` or `"Volume up"` | Runs offline through the instant fast path (`~0.3 ms`, zero LLM call). |
| `"Scroll this page, highlight the key quote, copy it, and paste it into Notes"` | Runs through the persistent screen engine, batching predictable steps and showing the blue cursor. |
| `Cmd + Z` / `Ctrl + Z` in Doji's empty field | Reverts the last file edit from Doji's copy-on-write snapshot. |

## Choose a model

Doji is free under the [MIT License](LICENSE). You don't need a Doji account; your chosen model provider may charge for usage.

- **Coding agents:** Connect **Claude Code**, **Codex**, **Antigravity**, or **OpenCode** to work across desktop apps and edit files.
- **Fast screen engine:** Keeps one `codex app-server` conversation warm (`gpt-6.1-terra`) and batches multi-step UI actions so visual tasks skip cold starts.
- **Local LLM or custom API:** Choose *My own model* in Settings to ask questions about your screen with **Ollama** or any OpenAI-compatible API. For desktop actions with a local model, connect it through OpenCode.
- **Built-in commands (offline):** Open apps, open URLs in specific browsers, search sites, scroll, press shortcuts, control media, and adjust volume with no model configured.

## MCP server

Give Claude Code, Codex, OpenCode, or Antigravity direct desktop tools (`observe_desktop`, `screenshot_screen`, `get_window_state`, `click`, `drag`, `scroll`, `type_text`, `press_key`, `open_app`, `open_url`, `point_at`, and more), all routed through Doji's gate, guard, Private Mode, and action log:

```bash
# Omarchy Linux
~/.config/omarchy/plugins/doji/script/register_mcp.sh

# macOS
/Applications/Doji.app/Contents/Resources/core/script/register_mcp.sh
```

## Architecture

One local Python daemon (`127.0.0.1:4747`, per-run Bearer token) powers both platforms. Native OS bridges handle windows, screenshots, accessibility trees, and virtual input.

```mermaid
flowchart TD
  User["Voice (Whisper) · Hotkey · Text · MCP"] --> Daemon["Shared Python Core (127.0.0.1:4747)"]
  Daemon --> Router["Classifier & Skill Memory"]
  Router -- "~0.3 ms instant / ~5 ms skill" --> Gate
  Router -- "visual task" --> Fast["Fast Screen Engine\n(persistent app-server)"]
  Router -- "complex task" --> Agents["Claude · Codex · Antigravity\nOpenCode · Ollama"]
  Fast --> Gate["Run Gate\n(takeover & double-Esc)"]
  Agents --> Gate
  Gate --> Guard["Guard & File Undo\n(confirmations · APFS / reflink)"]
  Guard --> Mac["macOS Bridge\nSwift · ScreenCaptureKit · AX"]
  Guard --> Linux["Omarchy Bridge\nHyprland · grim · AT-SPI · QML"]
```

## Benchmarks

Offline overhead measured with `python3 script/bench_speed.py` (gate, guard, action log, and tiers against test fakes; model inference and real compositor/IPC latency come on top):

| Path | Example | p50 | p95 |
|---|---|---:|---:|
| Instant (no model) | `open firefox` / `scroll down` | **0.33 ms** | 0.34 ms |
| Tier classification | `accept only the needed cookies, then open Pricing` | **0.38 ms** | 0.39 ms |
| Screen step (Doji overhead only) | `click the blue button` (without UI settle wait) | **1.57 ms** | 1.64 ms |
| Screen step (with UI settle wait) | `click the blue button` (250 ms settle) | **252.18 ms** | 252.80 ms |

See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for the full table and methodology, or run `python3 script/bench_speed.py` on your own machine.

## Hotkeys

| Omarchy Linux | macOS | Action |
|---|---|---|
| `Super + Shift + A` | `Control + Option + A` | Ask Doji |
| `Super + Alt + A` | `Control + Option + D` | Ask about this screen |
| `Super + Alt + D` | `Control + Option + S` | Hold to talk |
| `Super + Shift + Escape` | `Control + Option + Escape` | Stop now (or press `Escape` twice) |

In Doji's text field, use `Ctrl + ,` for Settings and `Ctrl + Z` for Undo (`Cmd` on macOS).

## Safety

1. **Start in a scratch folder.** Keep confirmations enabled and the double-`Escape` stop shortcut handy.
2. **Close sensitive windows.** Screenshots can be sent to your chosen model provider. Use **Private Mode** to restrict Doji to one app (note that external coding-agent CLIs still inherit your user file permissions).
3. **Keep secrets manual.** Enter passwords and 2FA codes yourself. Review shared skills before running them, as untrusted web content can contain prompt injections.
4. **Commit before large edits.** File Undo keeps snapshots for seven days, but it cannot unsend a message or undo remote side effects.

Report security issues privately via [SECURITY.md](SECURITY.md).

## Contributing

Forks and pull requests are welcome. Doji is stdlib-first Python (`doji_linux/`), Swift (`mac/`), and QML (`qml/`), with a hermetic test suite that never touches your live desktop, real agents, or `~/.config/doji`:

```bash
python3 -m unittest discover -t . -s tests_linux
```

High-impact areas to jump into:

- **Windows backend:** port `linux/` / `mac/` window, capture, accessibility, and virtual input adapters.
- **More Linux compositors:** bring Sway, Niri, or GNOME Wayland support alongside Hyprland.
- **New desktop tools:** follow the 7-point checklist in [AGENTS.md](AGENTS.md) so new actions automatically inherit the gate, guard, MCP server, and tests.
- **Skills & themes:** add reusable workflows or polish UI details following [docs/DESIGN.md](docs/DESIGN.md).

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) before opening a PR.

## Documentation

- [Interactive Handbook](docs/index.html): install, architecture, safety, and tech stack
- [Architecture & Repo Map](AGENTS.md): module layout, conventions, and tool checklist
- [Design Notes](docs/DESIGN.md): visual rules, contrast, motion, and voice
- [Product Requirements](docs/PRD.md): scope, principles, and targets
- [Benchmarks](docs/BENCHMARKS.md): reproducible offline latency numbers
- [Security Policy](SECURITY.md): private vulnerability reporting

## Disclaimer & License

Doji acts on your computer and can make mistakes. You are responsible for what it does under your accounts. Released under the [MIT License](LICENSE) without warranty.
