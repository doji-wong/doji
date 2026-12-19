# Contributing to Doji

Thank you. Doji is a small project that controls a live desktop, so changes are kept small and checked with tests.

## Before you start

Doji needs Omarchy (Hyprland and Quickshell). You do not need it to run the tests.

1. Read [AGENTS.md](AGENTS.md): where everything is, the conventions, and how to add a desktop tool.
2. Before changing anything the user sees, read [docs/DESIGN.md](docs/DESIGN.md). For scope, read [docs/PRD.md](docs/PRD.md).
3. For anything bigger than a fix, open an issue first so we can agree on it.

## Tests

```bash
python3 -m unittest discover -t . -s tests_linux   # all of them
python3 -m unittest tests_linux.test_guard             # one file
```

Keep the `-t .`: it is what keeps the tests away from your own desktop and from `~/.config/doji`.

The only package they need is Pillow (`python-pillow` on Arch, `pip install pillow` elsewhere). Pytest is not used.

**Tests never touch the real desktop, a real agent or the real network.** Give them fakes (`fake_desktop.py`, `fake_codex.py`,
`fake_compositor.py`, `fake_voice.py`) and temporary folders. A test that calls `CodingAgentPlanner.run` must pass a temporary
`usage_ledger`. Never use `ydotool` in a test: it reaches the real mouse and keyboard.

A change that affects the user is not done until a test shows it.

## How we work

- Python standard library first. An optional package must do nothing worse than turn its feature off when it is missing.
- Every module starts with a docstring and `from __future__ import annotations`, and has type hints.
- JSON and settings keys are camelCase, Python names are snake_case.
- Get paths from `branding.py`, never write `~/.config/doji` or `/tmp/doji` in code.
- A desktop method returns a dict with `ok` and a plain-English `summary`.
- A new desktop tool touches seven places; the list is in [AGENTS.md](AGENTS.md). A missed one fails silently.
- Words for people are short and plain. See "Voice" in [docs/DESIGN.md](docs/DESIGN.md).

## Safety is not optional

Every desktop action passes the gate and then the guard. If your change can type, send, buy or delete, add a rule in
`guard.py` and a test for it. A change that makes Doji ask less often needs a reason in the pull request.

## Speed

`python3 script/bench_speed.py` measures Doji's own part of a request offline. If your change touches the instant path, the
tiers or the screen engine, run it before and after, and say what changed.

## Pull requests

- One change for one pull request, with its tests.
- Say what changed and how you checked it. Screenshots help for anything the user sees.
- Do not include anything private: keys, tokens, paths from your home folder, or your own settings and skills.
- Pull requests are reviewed by the maintainer, who may port the change with its tests and name you as a co-author.

## Credit

If a change takes an idea from another project, say so in the pull request and keep that project's license
notice if any of its code is copied.

## Reporting a security problem

Not here: see [SECURITY.md](SECURITY.md).
