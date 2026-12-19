# Security

Doji controls a live desktop: it clicks, types, opens apps and can send, buy or delete when you ask it to. A flaw here can
do real harm, so please report one privately first.

## How to report

Use **Report a vulnerability** on the Security tab of this repository (GitHub private vulnerability reporting). Please do not
open a public issue for a flaw that is not fixed yet. Say what you did, what happened, and what you expected.

You will get an answer within a week. A fix comes first, then a note about it in the release.

## What counts

- A way around the **gate** (stop, pause, the user taking over) or the **guard** (what Doji refuses, or asks you about before
  it sends, buys or deletes). Both are described in [AGENTS.md](AGENTS.md).
- A way for a web page, another program or another user to reach the daemon on port 4747 and act on your desktop. The daemon
  listens on `127.0.0.1` only.
- Doji clicking, typing or changing anything while it only **shows** the user where something is.
- **Private mode** showing an agent anything from a window, the clipboard or a title of an app that isn't shared. What it
  doesn't cover is in the README.
- A secret, such as a token, a key or your `USER.md`, written to a log, a file others can read, or the screen.
- Doji sending your screen, your voice or your words somewhere you did not choose. The README says what goes where.

## What does not count

- Something Doji does because you told it to, with the guard set to a mode that allows it.
- A flaw in a coding agent (Claude Code, Codex, opencode, Antigravity) or in Hyprland itself. Report those to their projects.
- Needing access to your own account on your own computer.

## Which versions

The latest release and the main branch.
