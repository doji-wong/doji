// Doji documentation content. Home page, chapters, and slideshow slides are rendered from this file.
window.DOJI_DOCS = {
  title: 'Doji Docs',
  cover: 'How to install, understand, and safely run **Doji** on **Omarchy Linux** and **macOS 14+** with your own LLM or coding agent.',
  author: {
    name: 'Built by Vin Baldove',
    label: 'vinbaldove.online',
    url: 'https://vinbaldove.online',
    photo: 'assets/doji.png',
  },
  thanks: {
    messages: [
      'Sometimes you want a hand. Sometimes you just want to know where to click.',
      'This is the **Doji Docs** handbook: how to install Doji on **Omarchy Linux** or **macOS 14+** (Windows is in progress), connect your own LLM or coding agent, and understand every layer under the hood.',
      'Doji is free under the **MIT License**. Nothing runs on a Doji server, and every chapter below can also be viewed as slides.',
    ],
    replies: [
      { text: 'Install & get started', href: 'chapter.html?c=install', icon: 'book' },
      { text: 'Architecture & tech stack', href: 'chapter.html?c=architecture', icon: 'arch' },
      { text: 'Watch as slides', href: 'chapter.html?c=install&present=1', icon: 'slides' },
    ],
  },
  chapters: [
    {
      slug: 'install',
      title: 'Install & setup',
      summary: 'Get Doji running on Omarchy Linux or macOS 14+ in minutes, and connect the model you already use.',
      sections: [
        {
          title: 'Choose your platform',
          body: [
            'Doji ships from one repository with a shared Python core and a native desktop body for each operating system.',
            'Omarchy Linux (Arch Linux, Hyprland, Quickshell) and macOS 14+ (Apple Silicon and Intel) are ready today. Windows support is in progress.',
          ],
          figures: [
            {
              visual: 'platform-map',
              caption: 'One shared Python core handles routing, safety, Private mode, Undo snapshots, and MCP across platforms.',
            },
          ],
          takeaway: 'One codebase, two native desktop bodies today, and Windows in progress.',
        },
        {
          title: 'Omarchy (Linux)',
          body: [
            'Clone Doji into your Omarchy plugins folder and run the setup script. It installs required packages (`curl`, `grim`, `wl-clipboard`, `python-pillow`), registers Doji in Omarchy’s shell and bar, binds the hotkeys, and checks your setup.',
          ],
          template: [
            {
              title: 'Install on Omarchy Linux',
              text: `git clone https://github.com/doji-wong/doji ~/.config/omarchy/plugins/doji
~/.config/omarchy/plugins/doji/script/setup_linux.sh`,
            },
            {
              title: 'Optional extras on Omarchy',
              text: `# Sharper clicks via AT-SPI button names (plus ydotool fallback)
~/.config/omarchy/plugins/doji/script/setup_linux.sh --install-optional

# Keyboard takeover and double-Escape stop from any app (log out and in after)
sudo usermod -aG input "$USER"

# Local Whisper voice input (downloads into ~/.local/share/doji/speech)
~/.config/omarchy/plugins/doji/script/setup_speech.sh --languages=en,tl

# Liquid glass effect via hyprglass (frosted glass works without it)
~/.config/omarchy/plugins/doji/script/setup_glass.sh

# Diagnose missing requirements anytime
~/.config/omarchy/plugins/doji/script/check_setup.sh`,
            },
          ],
        },
        {
          title: 'macOS 14+ (Apple Silicon and Intel)',
          body: [
            'Install Apple Command Line Tools first (`xcode-select --install`), then run the one-command installer. It clones Doji, downloads a SHA-256 verified standalone Python 3.12 with Pillow, builds a self-contained `Doji.app` into `/Applications` (or `~/Applications`), and signs it with a per-Mac certificate in your login keychain so macOS permissions survive updates.',
          ],
          template: [
            {
              title: 'Install or update on macOS 14+',
              text: `curl -fsSL https://raw.githubusercontent.com/doji-wong/doji/main/script/install_mac.sh | sh`,
            },
            {
              title: 'Build from a local git checkout instead',
              text: `sh script/install_mac.sh --local`,
            },
          ],
          steps: {
            title: 'First launch on macOS',
            items: [
              { t: 'Allow the screen', d: 'Right-click the blue dog in the menu bar and choose `Allow the screen` to grant Accessibility and Screen Recording.' },
              { t: 'Set up voice (optional)', d: 'Press `Control + Option + S` once to download the local Whisper model using Doji’s bundled Python.' },
              { t: 'Open at login (optional)', d: 'Toggle `Open at login` from the menu bar icon if you want Doji ready after restarts.' },
            ],
          },
        },
        {
          title: 'Free software, bring your own model',
          body: [
            'Doji is free under the MIT License. There is no Doji account, subscription, or hosted backend. Your model provider or local hardware does the thinking, and you choose which one in Settings (`Ctrl + ,` on Omarchy, `Cmd + ,` on macOS).',
          ],
          list: {
            title: 'Three ways to power Doji',
            items: [
              '**Coding agent CLI (recommended):** Claude Code (`claude`), Codex (`codex`), Antigravity (`agy`), or OpenCode (`opencode`). Uses your existing plan or API key for full desktop control, files, and code. Codex also unlocks the fast screen engine (`codex app-server`).',
              '**Local LLM or OpenAI-compatible API:** Pick `My own model` in Settings for Ollama (`http://127.0.0.1:11434/v1`), LM Studio, vLLM, OpenRouter, or OpenAI. API keys are read from an environment variable you name and never saved to disk. Direct API mode handles Q&A, screen context, and automatic offline Ollama fallback; for multi-step clicks and file edits on a local or custom API model, wire it through OpenCode or another supported CLI.',
              '**Built-in commands only:** Open apps, folders, and URLs, control volume and media, scroll, switch browser tabs, toggle Private mode, and run pinned skills offline with zero AI.',
            ],
          },
          takeaway: 'Doji never charges a fee or proxies your traffic. Pick an installed coding agent, a local LLM, an API, or built-in commands only.',
        },
        {
          title: 'Optional: expose Doji via MCP',
          body: [
            'You can register Doji’s desktop tools (`observe_desktop`, `list_windows`, `click`, `type_text`, and more) as the `doji` MCP server inside Claude Code, Codex, OpenCode, and Antigravity. Pass `--remove` to unregister.',
          ],
          template: {
            title: 'Register Doji as an MCP server',
            text: `# Omarchy
~/.config/omarchy/plugins/doji/script/register_mcp.sh

# macOS
/Applications/Doji.app/Contents/Resources/core/script/register_mcp.sh`,
          },
        },
      ],
      actions: [
        'Install Doji on Omarchy Linux or macOS 14+',
        'Run `check_setup.sh` (Omarchy) or grant Accessibility + Screen Recording (macOS)',
        'Connect your coding agent, local LLM, or API in Settings',
        'Test the Stop shortcut (`Escape` twice) before your first real job',
      ],
    },
    {
      slug: 'daily',
      title: 'Daily use & hotkeys',
      summary: 'Ask Doji to act, ask it to point, speak offline, or open the control panel from any app.',
      sections: [
        {
          title: 'Hotkeys across platforms',
          body: [
            'Doji stays out of the way until you call it. One small blue dog appears at the top of the screen with a pill under it. Drag the dog to the left or right corner if you prefer; Doji remembers the position.',
          ],
          compare: {
            left: {
              label: 'Omarchy Linux',
              items: [
                '`Super + Shift + A` — Ask Doji',
                '`Super + Alt + A` — Ask about this screen',
                '`Super + Alt + D` — Hold to talk (local Whisper)',
                '`Super + Shift + Escape` — Stop immediately',
                '`Ctrl + Z` (empty field) — Undo last run',
                '`Ctrl + ,` — Open Settings / Control panel',
              ],
            },
            right: {
              label: 'macOS 14+',
              items: [
                '`Control + Option + A` — Ask Doji',
                '`Control + Option + D` — Ask about this screen',
                '`Control + Option + S` — Hold to talk (local Whisper)',
                '`Control + Option + Escape` — Stop immediately',
                '`Cmd + Z` (empty field) — Undo last run',
                '`Cmd + ,` — Open Settings / Control panel',
              ],
            },
          },
          body_note: '',
          takeaway: 'Pressing `Escape` twice stops a running job on both platforms. Moving your mouse or typing makes Doji wait or pause.',
        },
        {
          title: 'Act vs. show me',
          body: [
            'Say "Turn on dark mode" and Doji clicks through the setting for you. Ask "How do I turn on dark mode?" and the dog flies to the button, draws a blue outline around it, and waits while you click it yourself.',
            'While Doji is showing you where to click, `run_gate.py` blocks every click, key press, and app launch in code, and coding agents run in read-only mode so nothing changes behind your back.',
          ],
          steps: {
            title: 'How a guided walkthrough runs',
            items: [
              { t: 'Ask how or where', d: 'Prompts like "how do I add a bookmark?" or "ituro mo kung paano mag-print" trigger guide mode.' },
              { t: 'Follow the blue outline', d: 'Doji marks the target on screen and tells you what to click in a few words.' },
              { t: 'Do the step yourself', d: 'Doji detects your click, scroll, or typing, looks again, and points to the next step.' },
            ],
          },
        },
        {
          title: 'Voice, games, skills & automations',
          body: [
            'Local Whisper turns your speech into text on your own machine across English, Filipino, and 100+ other languages. The microphone opens only while the pill says "Listening" and audio is never saved or uploaded.',
            'You can also play turn-based board games ("play chess with me", "laro tayo ng dama"), schedule automations ("every weekday at 9, open Slack", "when a PDF lands in Downloads, open it"), and teach repeatable skills.',
          ],
          list: {
            title: 'Control panel sections (also at http://127.0.0.1:4747/control)',
            items: [
              '**Ask:** Longer prompts, conversation history, copy, and re-run.',
              '**Activity:** Every desktop action and file edit with one-click Undo (kept for 7 days).',
              '**Automations:** Time-based, file-arrival, app-open, and return-from-idle routines.',
              '**Skills:** Learned and user-written routines. Auto-learned skills only cover deterministic actions; pinned skills you review can type and press keys.',
              '**Settings:** Setup status, agent and model routing, safety confirmations, Private mode, voice, usage limits, and MCP connections.',
            ],
          },
        },
      ],
      actions: [
        'Select an error in a terminal and press `Ask about this screen`',
        'Try a guided question like "How do I change the wallpaper?"',
        'Open the control panel with `Ctrl + ,` or `Cmd + ,` and review Activity & Settings',
      ],
    },
    {
      slug: 'architecture',
      title: 'Architecture',
      summary: 'One Python core, two native OS bodies, four request tiers, and a strict gate in front of every desktop action.',
      sections: [
        {
          title: 'One core, two bodies',
          body: [
            'Doji avoids maintaining two separate agents. All orchestration, classification, plan routing, safety rules, Private mode filtering, file Undo, skills, automations, and the web panel live in `doji_linux/`.',
            'Each operating system provides a thin native layer for windows, screenshots, accessibility, pointer/keyboard events, and the floating companion UI: Quickshell QML + Hyprland on Omarchy, and a native SwiftUI app (`Doji.app`) speaking to the daemon over `app_line.py` on macOS.',
          ],
          figures: [
            {
              visual: 'architecture-flow',
              caption: 'Every request enters the localhost daemon on port 4747, picks the right engine, and passes the Safety Layer before touching the OS bridge.',
            },
          ],
        },
        {
          title: 'Request tiers & plan routing',
          body: [
            'Before calling any model, `doji_linux/agent/classifier.py` sorts each request into one of four tiers so simple commands stay instant and heavy tasks get full verification.',
            'When multiple coding agents are installed, `plan_router.py` reads 5-hour and weekly usage limits (for Claude, Codex, and Antigravity) and can route work to the plan with more room (`most`), switch only when your chosen plan drops below 10% (`low`), or stay locked to one agent (`mine`).',
          ],
          figures: [
            {
              visual: 'tier-routing',
              caption: 'Tier classification runs locally in ~0.3 ms. Instant commands finish without ever calling an LLM.',
            },
          ],
        },
        {
          title: 'Two execution engines',
          body: [
            'Screen tasks and coding tasks have different latency profiles, so Doji pairs a persistent fast screen engine with full coding-agent CLIs.',
          ],
          compare: {
            left: {
              label: 'Fast engine (screen work)',
              items: [
                'Uses one persistent Codex conversation (`codex app-server`)',
                'Optimized for clicking, typing, guides, games, and quick visual questions',
                'Captures the focused window (or full screen when a menu is open)',
                'First step typically lands in ~1.2 s; full action in ~4 s',
                'Falls back cleanly to your coding agent if Codex is not signed in',
              ],
            },
            right: {
              label: 'Coding agent CLI (files & code)',
              items: [
                'Drives `claude`, `agy`, `codex`, or `opencode` directly',
                'Best for multi-file edits, git workflows, terminal work, and research',
                'Calls Doji’s desktop tools over HTTP / MCP when it needs the screen',
                'Resumes shared sessions on `task` tier with plan-and-verify steps',
                'Wrapped by `file_undo.py` snapshots (plus `guard_hook.py` for Claude Code)',
              ],
            },
          },
        },
        {
          title: 'Measured offline benchmarks',
          body: [
            'Run `python3 script/bench_speed.py` anytime to measure Doji’s own overhead offline (excluding model inference and speech-to-text). These numbers come from `docs/BENCHMARKS.md` (50 runs, Ryzen 5 3500X, Python 3.14).',
          ],
          evidence: {
            title: 'Doji overhead (docs/BENCHMARKS.md)',
            note: 'Measured offline against fake desktop and fake Codex fixtures.',
            items: [
              { stat: '0.30 ms', text: 'Instant command median latency (`scroll down`, `open firefox`, `press ctrl+t`, no AI call).', source: 'docs/BENCHMARKS.md' },
              { stat: '0.10–0.33 ms', text: 'Tier classifier median latency across instant, answer, quick, and task prompts.', source: 'docs/BENCHMARKS.md' },
              { stat: '1.11 ms', text: 'Screen engine step overhead through gate, guard, and action log (excluding settle wait).', source: 'docs/BENCHMARKS.md' },
              { stat: '351.7 ms', text: 'Screen step with the intentional 350 ms UI settle wait before the next screenshot.', source: 'docs/BENCHMARKS.md' },
            ],
          },
        },
        {
          title: 'Repository layout',
          body: [
            'The codebase is organized so core logic, OS bridges, UI, and offline tests stay cleanly separated.',
          ],
          template: {
            title: 'Directory map',
            text: `doji_linux/
  server.py           HTTP + SSE daemon on 127.0.0.1:4747 (Bearer / cookie auth)
  desktop_service.py  Unified desktop actions across Linux and macOS
  run_gate.py         Stop, pause, user-hand takeover, and read-only guide lock
  guard.py            Confirmation and refusal rules + shell_commands.py + guard_hook.py
  private_mode.py     Single-app visibility, clipboard, and input filter
  file_undo.py        Copy-on-write snapshots (btrfs/XFS/APFS) and 7-day Undo
  plan_router.py      Multi-agent 5h/weekly usage routing
  mcp_server.py       Stdio MCP server forwarding to the local daemon
  agent/              service.py, classifier.py, fast_engine.py, coding_agent_planner.py,
                      automations.py, skill_memory.py, prompt_library.py
  linux/              hyprland.py, virtual_pointer.py, virtual_keyboard.py, grim, AT-SPI, evdev, stt
  mac/                app_line.py bridge to Doji.app (windows, pictures, elements, hands, mic)
  prompts/            Plain-markdown agent instructions (overridable in ~/.config/doji/prompts/)
  web/                Browser control panel UI (shared panel.js + settings.json + i18n/en.json)

qml/                  Omarchy Quickshell companion, pill, card, glass, and control panel
mac/                  Native Swift / SwiftUI Mac app, build.sh (--bundle), sign.sh, test.sh
script/               setup_linux.sh, install_mac.sh, setup_speech.sh, register_mcp.sh, bench_speed.py
tests_linux/          786+ offline unittest tests using fake desktop, fake Codex, and temp dirs`,
          },
        },
      ],
    },
    {
      slug: 'tech-stack',
      title: 'Tech stack',
      summary: 'Python standard library first, native UI on each OS, local Whisper speech, and zero hosted backend.',
      sections: [
        {
          title: 'Core daemon & runtime',
          body: [
            'The daemon is written in Python 3.12+ using the standard library first (`http.server`, `threading`, `subprocess`, `urllib`, `dataclasses`, `unittest`). Pillow is the only required third-party Python package; optional features degrade cleanly when missing.',
            'Runtime state and user configuration live in XDG-aware paths managed by `branding.py`: persistent settings, skills, automations, and `USER.md` in `~/.config/doji/`, Undo snapshots and Whisper models in `~/.local/share/doji/`, and ephemeral `0600` auth tokens inside a `0700` temp directory.',
          ],
          list: {
            title: 'Core stack',
            items: [
              '**Language:** Python 3.12+ with `from __future__ import annotations` and full type hints.',
              '**Transport:** Localhost HTTP + Server-Sent Events (SSE) on `127.0.0.1:4747`, plus stdio JSON-RPC for MCP (`mcp_server.py`).',
              '**Imaging:** Pillow (`PIL`) for window cropping, Private mode masking, and board-change diffs.',
              '**Web panel:** Zero-framework HTML, CSS, and vanilla JS sharing `qml/settings.json`, `qml/i18n/en.json`, and `qml/panel.js`.',
              '**Speech input:** Isolated venv running `transcribe-cpp` (Whisper `large-v3-turbo` on GPU or `small` on CPU) with Silero VAD.',
              '**Voice output (optional):** macOS `say`, Piper, Kokoro, or eSpeak-NG.',
            ],
          },
        },
        {
          title: 'Omarchy Linux vs. macOS 14+',
          body: [
            'Each desktop subsystem maps directly to the native API of its operating system, keeping latency low and permissions clean.',
          ],
          compare: {
            left: {
              label: 'Omarchy Linux stack',
              items: [
                'UI: Quickshell QML (`DojiCompanion.qml`, `DojiGlass.qml`)',
                'Windows & workspaces: Hyprland (`hyprctl`)',
                'Screenshots: `grim` (focused window or screen)',
                'Input: Wayland virtual pointer & keyboard (`ydotool`/`wtype` fallback)',
                'Button names: AT-SPI accessibility bus',
                'User hands & double-Esc: `evdev` input devices',
                'Instant Undo copies: `btrfs` / `XFS` reflinks',
                'Glass effect: Hyprland blur + optional `hyprglass`',
              ],
            },
            right: {
              label: 'macOS 14+ stack',
              items: [
                'UI: Native Swift + SwiftUI floating panels & menu bar (`mac/Sources/`)',
                'Windows: `CGWindowListCopyWindowInfo` + Accessibility API',
                'Screenshots: `ScreenCaptureKit` with automatic fallback',
                'Input: `CGEvent` + whole-word paste to prevent autocorrect mangling',
                'Button names: macOS Accessibility (`AXUIElement`)',
                'User hands & double-Esc: Event tap filtering out Doji’s own events',
                'Instant Undo copies: `APFS` clones (`clonefile`)',
                'Packaging & signing: Bundled CPython 3.12 + per-Mac Keychain `codesign`',
              ],
            },
          },
          takeaway: 'No Electron, no Node runtime required for the daemon, and no cloud relay between you and your computer.',
        },
      ],
    },
    {
      slug: 'safety',
      title: 'Safety, privacy & rules',
      summary: 'Every desktop action passes a gate, a privacy filter, a confirmation guard, and a snapshot layer.',
      sections: [
        {
          title: 'The four-stage safety pipeline',
          body: [
            'Before any click, key press, or terminal command executes, it passes through four layers in Python code. No prompt instruction can bypass the run gate or the refusal rules.',
          ],
          figures: [
            {
              visual: 'safety-pipeline',
              caption: 'Every instrumented action passes Run Gate -> Private Mode -> Action Guard -> File Undo before reaching the OS.',
            },
          ],
        },
        {
          title: 'Localhost auth & macOS code signing',
          body: [
            'Because Doji holds desktop permissions, port 4747 is locked down against both web pages and other local processes.',
          ],
          list: {
            title: 'Hardening built in',
            items: [
              '**Localhost-only daemon:** Binds to `127.0.0.1` only and validates `Host`, `Origin`, and `Sec-Fetch-Site` headers to block browser DNS rebinding and CSRF.',
              '**Per-run 256-bit local key:** Every `/v1/*` call requires a `Bearer` token or an `HttpOnly; SameSite=Strict` session cookie backed by `0600` files (`api-token`, `curl-auth`, `runtime-manifest.json`) inside a `0700` temp directory.',
              '**Per-Mac Keychain signing:** `mac/sign.sh` creates a per-Mac code-signing identity and binds `Doji.app`’s designated requirement to its `certificate leaf` hash. Updates keep macOS permissions intact while rejecting spoofed ad-hoc binaries claiming the same bundle ID.',
              '**Read-only guide lock:** When Doji shows you where to click, `run_gate.py` refuses all clicks, keystrokes, and app launches regardless of what the model asks for.',
            ],
          },
        },
        {
          title: 'What code checks vs. what depends on the agent',
          body: [
            'Being clear about security boundaries matters. Part of Doji’s safety is enforced deterministically in `guard.py`; the rest depends on the AI model following its instructions.',
          ],
          compare: {
            left: {
              label: 'Enforced by Doji’s code',
              items: [
                'Commands typed or pasted into a terminal (even split across steps)',
                'Commands and file reads made by Claude Code via `guard_hook.py`',
                'Native app buttons exposed through AT-SPI / Accessibility',
                'Sending with `Enter` inside recognized chat and mail windows',
                'Password prompts in terminals, password dialogs, and lock screens',
                'Hard refusals: deleting home/system folders, wiping disks, answering own prompts',
              ],
            },
            right: {
              label: 'Depends on the agent',
              items: [
                'Hidden side effects inside an opaque script or compiled binary',
                'Shell commands inside Codex, Antigravity, or OpenCode (beyond their own sandboxes)',
                'Buttons inside web pages when the browser does not expose accessibility labels',
                'Web password fields not tagged as secure system dialogs',
                'Local files read directly by a CLI coding agent during Private mode',
              ],
            },
          },
        },
        {
          title: 'Rules for safe use',
          body: [
            'Doji moves your real mouse, presses real keys, runs terminal commands, and edits files. Treat it like a fast pair programmer sitting at your keyboard.',
          ],
          steps: {
            title: 'Operating rules',
            items: [
              { t: 'Memorize the stop key first', d: 'Press `Escape` twice or hit your Stop hotkey to halt immediately. Moving your mouse or typing also makes Doji wait or pause.' },
              { t: 'Start in a scratch window or test branch', d: 'Try new prompts on throwaway files before pointing Doji at production dashboards, live git branches, or client accounts.' },
              { t: 'Turn on Private mode near sensitive apps', d: 'Say `private mode for Firefox` when banking, password managers, or private chats are open so other windows and your clipboard stay hidden.' },
              { t: 'Keep confirmations enabled', d: 'Leave `Ask me before` at `Sending, buying, deleting` (or `Also moving and closing`). Avoid `Nothing` (`unrestricted`) unless you accept the full risk.' },
              { t: 'Keep Undo on and commit to git', d: '7-day snapshot Undo restores local files, not sent emails, website clicks, external databases, or `node_modules`.' },
              { t: 'Never feed secrets or untrusted skills', d: 'Type passwords, 2FA codes, and keys yourself. Read shared skills before pinning them, and remember that text visible on web pages can contain prompt injection.' },
            ],
          },
        },
        {
          title: 'Disclaimer & security reporting',
          body: [
            'Doji automates live input devices, terminal commands, and files on your computer. Language models misclick, misread screens, hallucinate, and can be misled by untrusted text on screen. Doji’s gate, confirmations, Private mode, and file Undo reduce risk, but they cannot guarantee safety.',
            'You are responsible for actions taken under your accounts, keeping backups, managing your model/API costs, and following the terms of service of your model providers and websites. Doji is provided "as is" under the MIT License, without warranty of any kind.',
            'If you find a security vulnerability (bypassing Stop, the guard, Private mode, or port 4747 local auth), report it privately through GitHub’s Security tab as described in `SECURITY.md` rather than opening a public issue.',
          ],
        },
      ],
      actions: [
        'Confirm `Ask me before` is enabled in Settings',
        'Verify `Copy files before a job` (7-day Undo) is turned on',
        'Practice saying "private mode for <App>" and pressing `Escape` twice',
      ],
    },
    {
      slug: 'contributing',
      title: 'Customize & contribute',
      summary: 'Override prompts without editing the repo, add new desktop tools cleanly, and run the offline test suite.',
      sections: [
        {
          title: 'Prompts & persistent memory',
          body: [
            'Doji’s runtime instructions are plain markdown files in `doji_linux/prompts/` (`AGENT.md`, `SAFETY.md`, `TOOLS.md`, `FAST.md`, `MEMORY.md`, and `tiers/*.md`).',
            'To customize any prompt without modifying the repository, copy it to the same relative path under `~/.config/doji/prompts/`. Changes apply on the very next request with no restart required.',
            'Persistent personal context lives in `~/.config/doji/USER.md`. Edit it directly, or tell Doji "remember that ..." to append a line.',
          ],
        },
        {
          title: 'Adding a desktop tool (7 places)',
          body: [
            'Adding a new desktop capability touches seven files across the daemon, MCP bridge, safety layer, and prompts. Missing one usually fails silently.',
          ],
          checklist: {
            title: 'New desktop tool checklist (from AGENTS.md)',
            items: [
              '1. Add the method returning `{ok, summary}` in `doji_linux/desktop_service.py`',
              '2. Add the `/v1/<name>` HTTP handler in `doji_linux/server.py`',
              '3. Register the route spec in `doji_linux/route_catalog.py`',
              '4. Add `TOOLS` schema and `TOOL_TO_PATH` entry in `doji_linux/mcp_server.py`',
              '5. Add to `INSTRUMENTED` or `_IRREVERSIBLE` in `doji_linux/action_log.py` (and a rule in `guard.py` if it can type, send, buy, or delete)',
              '6. Add a status label in `agent/coding_agent_planner.py` (and a step in `agent/screen_hands.py` if the fast engine should expose it)',
              '7. Document usage in `doji_linux/prompts/TOOLS.md` and add an offline unit test in `tests_linux/`',
            ],
          },
        },
        {
          title: 'Testing & local development',
          body: [
            'Tests use Python’s built-in `unittest` (no pytest). `tests_linux/__init__.py` strips live Wayland/Hyprland session variables, silences audio, and isolates settings so tests never touch your real desktop, real agents, or `~/.config/doji/`.',
          ],
          template: [
            {
              title: 'Run tests & benchmarks',
              text: `# Full offline Python test suite (786+ tests)
python3 -m unittest discover -t . -s tests_linux

# Single test module
python3 -m unittest tests_linux.test_guard

# Offline speed benchmarks
python3 script/bench_speed.py

# macOS Swift rules & bundle tests (on a Mac)
./mac/test.sh`,
            },
            {
              title: 'Reload after local edits (Omarchy)',
              text: `# Reload Python daemon changes (stops any active run)
./script/start.sh

# Reload QML shell plugin changes
omarchy-restart-shell`,
            },
          ],
          links: {
            title: 'Project documents',
            items: [
              { name: 'GitHub repository', url: 'https://github.com/doji-wong/doji', d: 'Source code, issues, and pull requests.' },
              { name: 'AGENTS.md', url: 'https://github.com/doji-wong/doji/blob/main/AGENTS.md', d: 'Full module map, conventions, and contributor boundaries.' },
              { name: 'DESIGN.md', url: 'https://github.com/doji-wong/doji/blob/main/docs/DESIGN.md', d: 'Visual rules, contrast requirements, glass, motion, and voice.' },
              { name: 'SECURITY.md', url: 'https://github.com/doji-wong/doji/blob/main/SECURITY.md', d: 'Threat model and private vulnerability reporting.' },
              { name: 'CONTRIBUTING.md', url: 'https://github.com/doji-wong/doji/blob/main/CONTRIBUTING.md', d: 'Testing rules, PR guidelines, and code conventions.' },
              { name: 'BENCHMARKS.md', url: 'https://github.com/doji-wong/doji/blob/main/docs/BENCHMARKS.md', d: 'Measured offline latency tables.' },
            ],
          },
        },
      ],
    },
  ],
}
