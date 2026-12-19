# Doji on the Mac

## Problem

How might we give Mac users the same Doji (ask, watch, stop, undo) without building and maintaining two separate apps?

## Direction

One Doji, two bodies. The Python core stays shared: agents, plans, undo, safety, skills, automations and the browser panel. The
Mac gets its own small native app, written in Swift, for what only macOS can do. The core talks to it the way it talks to Hyprland now.

| Part | On Omarchy | On the Mac |
|---|---|---|
| Windows and apps | Hyprland | Accessibility and the window list |
| Pictures of the screen | grim | ScreenCaptureKit |
| What the buttons are called | AT-SPI | Accessibility |
| Mouse and keyboard | Wayland virtual devices | CGEvent |
| Noticing the user's hands | evdev | an event tap that leaves out Doji's own events |
| Instant copies for Undo | btrfs, XFS | APFS clones |
| The dog, pill, card, pointing | QML in Omarchy's shell | SwiftUI in a panel above all windows |
| Control panel | Shell and browser | Browser panel inside the app's own window |
| Voice | local speech model | the same model first, checked on Apple chips |
| Workspaces, Omarchy menu | yes | hidden; macOS has no public way to switch Spaces |

Everything is in the first public version, but it is built in stages and each one can be tried:

1. **The core runs.** Starts on the Mac, passes the shared tests there, file jobs with Undo, plans, browser panel. *Works on an Intel
   Mac with macOS 15 (December 2026), with Antigravity as the agent.*
2. **It is a Mac app.** The dog, the pill, the card, the hotkeys, the menu bar. *Built (`mac/`) and running; the user has to say
   whether it looks and feels right.* Control+Option+A asks, Control+Option+Escape stops. The two permissions for the screen are
   asked for in stage 3, when Doji can use them.
3. **It sees and acts.** Windows, pictures, clicks, typing, Stop, the user's hands, the guard's questions, private mode. *Tried in
   TextEdit: windows, pictures, elements, typing, shortcuts, the clipboard, clicks, scrolling. A job by Antigravity on the
   screen worked, and private mode hid everything else. Escape twice stops it, and a hand on the mouse is
   noticed (both tried with a stand-in). Still to try by hand: the hotkeys, the outline, "ask about this".*
4. **The rest.** Voice, the pointing guide, games, automations at login, sounds. *Built (`Voice.swift`, `Overlay.swift`,
   `automations.py`, `notifications.py`): Whisper speech input through the app's microphone (`Control+Option+S`), the Mac's
   own voice (`say`), the pointing dog and outline, game turns, window-open and idle/return automations, Open at login,
   Doji-named notifications, and in-app chimes. Still to try on the real Mac after a restart: live microphone, speech
   speed without a stuck sound service, reading aloud, chimes, Open at login, and a real pointing guide.*
5. **Others can install it.** Free and open source, for Omarchy and macOS from one repository. On a Mac one command downloads
   the source and builds Doji there, so no paid Apple account is needed and macOS doesn't warn about an app from elsewhere.
   A ready-made download signed by Apple can come later. Updates build it again; the permissions must stay, with a signature
   that another program can't copy. Port 4747 needs a key first, or any program could act through Doji's permissions.
   *Built and tried on the real Mac (`script/install_mac.sh`, `mac/sign.sh`, `mac/build.sh --bundle`, port 4747 Bearer/cookie
   key across `server.py`, `DojiService.qml`, `Service.swift`, `Windows.swift`, `mcp_server.py`, `guard_hook.py`, `panel.js`).
   First install and update both pinned the same per-Mac Keychain `certificate leaf` designated requirement (rejecting an
   ad-hoc spoof app with the same bundle id), and the bundled daemon rejected unauthenticated requests with 401 while
   accepting `curl-auth` and `HttpOnly` `SameSite=Strict` browser sessions. Still to try by hand in Mac Terminal: running
   `script/install_mac.sh` against the user's real login keychain into `/Applications`.*

A stage is done when it was tried on the real Mac, not when it compiles.

## Found on the real Mac

- **Folders can be closed.** macOS asks the user before a program may read Desktop, Documents, Downloads or the trash. If the user says
  yes during a job, everything in them would look new, and Undo would have thrown it away. A folder Doji couldn't read now counts as
  unknown.
- **Music, TV and Photo Booth keep their libraries in the user's folders**, and macOS stops a program that looks there until the
  user answers. Doji leaves them out, and no folder can hold up a job for more than a few seconds.
- **Agents keep their sign-in in the keychain**, which a session over SSH can't open. Try agents through the app.
- **New programs start slowly once.** macOS checks each one the first time, about a second, one after the other.
- **The newer way to take pictures can hang** (ScreenCaptureKit asks the sound service, and that can be stuck). After 3 seconds Doji
  takes the older way, and only asks the new one again once it has answered.
- **macOS corrects what Doji types** ("umaga" became "usage"), so in text areas of Mac apps Doji puts each word in whole.
- **A window that is still opening says yes to a move and stays.** Doji looks, and asks again.
- **Limits.** Windows on other Spaces aren't listed, and no app can switch Spaces. An agent's own commands have Doji's permissions too
  (`screencapture`, `osascript`); only its instructions keep it from them, so private mode is no wall there.
- **The system's Python is too old** (3.9), so Doji brings its own.
- **Many short sound programs leave `coreaudiod` stuck** (hundreds of `afplay` calls during tests left it taking over two
  cores until restart). On a Mac the app plays chimes itself (`AudioServicesPlaySystemSound`, one at a time), and tests
  never start a sound program (`tests_linux/__init__.py`).
- **Notifications from `osascript` show under Script Editor**, so Doji's app posts them through `UNUserNotificationCenter`
  under its own name.
- **macOS doesn't expose other apps' notifications**, so notification automations are refused with an explanation.
  Window-open automations watch `CGWindowListCopyWindowInfo` (only while one is enabled) and idle/return reads
  `CGEventSource.secondsSinceLastEventType`.
- **The pointer's soft shadow made the blue edge look too large**, so Doji masks out semi-transparent pixels before drawing
  the 1.4 pt edge around the cursor's shape.
- **Self-signed local code-signing works without trusting a custom CA**: `security find-identity -p codesigning` (without
  `-v`) finds the per-Mac identity's SHA-1 hash, and `codesign --sign <SHA-1>` automatically pins `designated => identifier
  "io.github.doji-wong.doji" and certificate leaf = H"<SHA-1>"`, passing `codesign --verify --deep --strict` even with
  standalone Python bundled inside `Contents/Resources/python`.

## To check

- [x] Permissions stay after an update: `mac/sign.sh` signs with a per-Mac Keychain certificate (`certificate leaf = H"..."`), keeping an identical designated requirement across updates while rejecting ad-hoc binaries claiming the same bundle id.
- [x] The user's own mouse and Doji's can be told apart: Doji marks what it sends, and how far the pointer went is measured, because the event's own number can be empty.
- [x] The agents' command-line programs are found (`mac/shell_path.py` asks the user's shell; to be tried from the Dock): an app started from the Dock doesn't have the terminal's PATH.
- [ ] Screen Recording asks again from time to time on newer macOS versions. How often, and does a run survive it?

## Not doing

- **Using Aspi's Swift code.** Doji's Mac app is written new.
- **The Mac App Store.** Its sandbox doesn't let an app control other apps.
- **A second copy of the core in Swift.** Every fix would have to be made twice.
