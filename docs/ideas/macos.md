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

1. **The core runs.** Starts on the Mac, passes the shared tests there, file jobs with Undo, plans, browser panel.
2. **It is a Mac app.** The dog, the pill, the card, the hotkeys, the menu bar, and the two permissions asked for in plain words.
3. **It sees and acts.** Windows, pictures, clicks, typing, Stop, the user's hands, the guard's questions, private mode.
4. **The rest.** Voice, the pointing guide, games, automations at login, sounds.
5. **Others can install it.** Signed and checked by Apple, with an installer and updates.

A stage is done when it was tried on the real Mac, not when it compiles.

## To check

- [ ] Permissions stay after an update: macOS ties them to the app's signature, so development builds need a fixed one too.
- [ ] The user's own mouse and Doji's can be told apart in an event tap.
- [ ] The agents' command-line programs are found: an app started from the Dock doesn't have the terminal's PATH.
- [ ] Screen Recording asks again from time to time on newer macOS versions. How often, and does a run survive it?

## Not doing

- **Using Aspi's Swift code.** Doji's Mac app is written new.
- **The Mac App Store.** Its sandbox doesn't let an app control other apps.
- **A second copy of the core in Swift.** Every fix would have to be made twice.
