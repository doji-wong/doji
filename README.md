<p align="center">
  <img src="assets/doji.png" alt="Doji open-source desktop AI agent" width="84" />
</p>

<h1 align="center">Doji</h1>

<p align="center">
  An open-source AI agent for macOS and Omarchy Linux.
</p>

Sometimes you want a hand. Sometimes you just want to know where to click.

Say "Turn on dark mode" and Doji changes the setting for you. Ask how, and a little blue dog points to the switch and waits for you to click.

You can speak or type from any app. When Doji moves the pointer, its edge turns blue. Move the mouse yourself and Doji steps aside.

## Try it

Select an error in your terminal and press `Ask about this screen`. Ask "What went wrong?" If you'd like to try the fix yourself, ask "How do I fix it?"

## Choose a model

Doji is free under the [MIT License](LICENSE). You don't need a Doji account. Your model provider may charge for usage.

- **Coding agent.** Connect Claude Code, Codex, Antigravity, or OpenCode to work across apps and edit files.
- **Local LLM or API.** Choose *My own model* in Settings to ask questions about your screen with Ollama or an OpenAI-compatible API. For desktop actions, connect the model through OpenCode.
- **Built-in commands only.** Open apps, switch tabs, and adjust the volume offline without a model.

## Install

### Omarchy (Arch Linux, Hyprland, Quickshell)

```bash
git clone https://github.com/doji-wong/doji ~/.config/omarchy/plugins/doji
~/.config/omarchy/plugins/doji/script/setup_linux.sh
```

Run `~/.config/omarchy/plugins/doji/script/check_setup.sh` to check keyboard takeover and the double-`Escape` shortcut. For local voice input with Whisper, run `~/.config/omarchy/plugins/doji/script/setup_speech.sh --languages=en,tl`.

### macOS 14+ (Apple Silicon and Intel)

Install Apple Command Line Tools with `xcode-select --install`, then run the installer to install or update Doji.

```sh
curl -fsSL https://raw.githubusercontent.com/doji-wong/doji/main/script/install_mac.sh | sh
```

From a local checkout, run `sh script/install_mac.sh --local`. Then right-click the dog in the menu bar and choose `Allow the screen` (Accessibility + Screen Recording). Press `Control + Option + S` once to set up local Whisper voice.

### Windows

Windows support is in progress.

### MCP server (optional)

Give Claude Code, Codex, OpenCode, or Antigravity direct desktop tools (`observe_desktop`, `click`, `type_text`):

```bash
# Omarchy
~/.config/omarchy/plugins/doji/script/register_mcp.sh

# macOS
/Applications/Doji.app/Contents/Resources/core/script/register_mcp.sh
```

## Hotkeys

| Omarchy | macOS | Action |
|---|---|---|
| `Super + Shift + A` | `Control + Option + A` | Ask Doji |
| `Super + Alt + A` | `Control + Option + D` | Ask about this screen |
| `Super + Alt + D` | `Control + Option + S` | Hold to talk |
| `Super + Shift + Escape` | `Control + Option + Escape` | Stop now (or press `Escape` twice) |

In Doji's text field, use `Ctrl + ,` for Settings and `Ctrl + Z` for Undo. On macOS, use `Cmd` in place of `Ctrl`.

## Rules for safe use

1. Try Doji in a scratch project first. Keep the stop shortcut handy and confirmations on.
2. Close sensitive windows. Screenshots can go to your model provider. Private mode limits what Doji sees to one app. Coding agents still have your file permissions.
3. Enter passwords and verification codes yourself. Review shared skills before running them. Even text on a web page can mislead an agent.
4. Commit your work before a large edit. Undo can restore backed-up files for seven days. It can't unsend a message.

## Documentation

Open [docs/index.html](docs/index.html) in a browser (or enable GitHub Pages from `/docs`) for the interactive handbook covering install, architecture, tech stack, safety, and contributing.

## Disclaimer

Doji acts on your computer and can make mistakes. You're responsible for what it does under your accounts. The [MIT License](LICENSE) provides Doji without warranty.

[Handbook](docs/index.html) · [Report a security issue privately](SECURITY.md) · [Contribute](CONTRIBUTING.md) · [Design notes](docs/DESIGN.md) · [Benchmarks](docs/BENCHMARKS.md)
