# Doji in clear liquid glass

## Problem statement

How might Doji feel like a piece of real glass on the screen, while its words stay easy to read over anything?

## Direction

The pill, the small labels and the cards become clear glass with a bright edge that bends what is behind it, softened behind
the words. [hyprglass](https://github.com/hyprnux/hyprglass), an optional Hyprland plugin, does the bending. Without it Doji uses
frosted glass, which needs only Hyprland's own blur. The round blue dog stays solid, so it is always easy to spot.

Fully clear glass was drawn and looked at first. It passes the contrast check, but over a page the text behind reads like a
second sentence.

## Key assumptions, checked on a hidden desktop on the user's graphics card

- [x] hyprglass runs well on the user's computer and graphics card.
- [x] One blur strength for the whole pill gets close enough to "clear edge, soft middle".
- [x] Doji can switch between light and dark glass while it runs, without reloading Hyprland.
- [x] The glass follows the pill smoothly when it changes width.

## First version

- Pill and labels: clear edge, soft behind the words.
- Cards: the same edge with a more solid middle, for long answers.
- Light or dark: how bright the place behind Doji is when it opens decides. That look stays on the computer and is not saved.
- Blur off in Hyprland: solid, as before.

## Not doing (and why)

- **The control panel:** too much small text for clear glass.
- **The dock, menu and windows:** only Doji gets this glass.
- **An edge that lights up with the voice:** a second step, once the glass itself is right.
- **Making hyprglass required:** other people should be able to install Doji without it.
