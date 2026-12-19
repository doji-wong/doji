# Taking turns

## Problem

How might we let the user and Doji share one mouse, without Doji stopping each time the user touches it, and without losing
the user's way to stop it?

## Direction

**Games.** "Play chess with me": Doji moves, the pill says "Your turn", the user moves, and Doji answers until the game ends. If
the user picked up a piece and put it back, Doji sees on this computer that the board hasn't changed and doesn't ask the model.

**Normal work.** When the user uses the mouse or keyboard, the pill says "Waiting for you". Once their hands have rested for 2
seconds, Doji drops the step it had planned, looks at the screen again and goes on. Automations already wait like this.

The risk is in normal work: sometimes the user grabs the mouse because Doji is doing something wrong, and then it must not carry on.
So it still pauses fully, with Resume, when the user interrupts it in the middle of a step, or keeps working for more than 30
seconds. Stop and Escape twice end everything at once. Sending, buying and deleting still ask first.

**Built differently from the plan.** Doji pauses in the middle of a step only when that step uses the mouse or keyboard. While an
app is opening, a nudge of the mouse is no reason to stop: it finishes the step and then waits.

## To check

- [ ] Doji reads the board correctly late in a game: play one full game and count the wrong moves.
- [ ] The cost is fine: measure how much of the plan a 30-move game uses.
- [ ] 2 seconds feels right: try it for a day of normal work.

## First version

- Turn-taking for any game on the screen, in English and Filipino. Built first: it is the safer place to find problems.
- "Your turn" and "Waiting for you" in the pill.
- A setting, "When I use the mouse": wait and go on, or pause.
- Doji waits 15 minutes for a move, then it ends the game.

## Not doing

- **Two cursors at once.** Hyprland gives a window one cursor; both hands would pull on the same one.
- **A chess engine.** The agent plays. An engine can come later if it plays badly.
- **Fast games with a clock.** Doji needs time to look and think.
- **Helping against real people online.** That is cheating.
