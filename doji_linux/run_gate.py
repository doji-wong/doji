"""The gate every desktop action passes: it goes ahead, waits, or is refused.

Stop, the user taking over, and Doji's own pill being open all work here, so they hold whoever
asked for the action: the fast engine, built-in commands, learned skills, or a coding agent calling
over HTTP. action_log.py asks the gate before each action; the input backend asks it in the middle
of long ones (typing, dragging).

Taking over: once Doji has started acting, a deliberate mouse movement or key press by the user comes first. Between two
steps Doji waits until their hands have rested, then looks at the screen again and goes on. In the middle of a step that uses
the mouse or keyboard, or when the hands don't rest, it pauses until they press Resume: they may be stopping a mistake. With
the setting "pause" it always pauses. Before its first action Doji only waits for the hand to rest, because people often
move the mouse right after asking. takeover.py reports what the user does.

Asking: guard.py puts a question here before Doji sends, buys or deletes something, and everything
waits for the answer. No answer in two minutes is a no.

Showing: in a guide (classifier.py says which requests are one) Doji only points at things. Every action is refused, and
between two steps it waits here until the user has done the step themselves.

Taking turns: in a game the user and Doji share the mouse. The user's hand doesn't pause such a run. Doji waits until it
rests, and when the user clicked or typed, it looks again instead of doing what it had planned.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterator

STOPPED = "The user stopped Doji. Do nothing else on the desktop; just say briefly what was done so far."
LOOK_AGAIN = (
    "The user took over for a moment and has now let Doji go on. This step was not done. "
    "Look at the screen again, then carry on with the task."
)
INTERRUPTED = (
    "The user took over in the middle of this step and has now let Doji go on. The step may be half done. "
    "Look at the screen again, then carry on with the task."
)
STILL_PAUSED = "The user has paused Doji. The task isn't over: wait a moment, look at the screen again and carry on."

# The same in a run that shares the mouse with the user: nobody had to press Resume.
GAVE_WAY = "The user clicked or typed just now, so this step was not done. Look at the screen again, then carry on."
BUMPED = "The user used the mouse or keyboard in the middle of this step. It may be half done. Look at the screen again, then carry on."

# The same in normal work, where the user may have changed something on purpose.
STEPPED_ASIDE = (
    "The user used the mouse or keyboard just now, so this step was not done. Look at the screen again, then carry on. "
    "Leave what they changed as it is."
)

GUIDE_ONLY = (
    "Not done: this request asks how or where, so you show the user and they do it. Nothing but pointing and looking works. "
    "Point at the next thing instead, or answer in words. Don't look for another way to do it."
)

# What ask() answers.
YES, NO, LATE, WAITING, ENDED = "yes", "no", "late", "waiting", "stopped"
# What hand_over() answers, next to WAITING and ENDED.
DONE, NOBODY = "done", "nobody"
# What wait_for_step() answers, next to DONE, LATE, NOBODY, WAITING and ENDED.
NEXT = "next"

# An agent outside any of Doji's runs stays refused this long after Stop, so it hears about it.
STOP_HOLD_SECONDS = 20.0
# How long a call over HTTP may wait for the user: agents give up on a tool after about a minute.
REMOTE_WAIT_SECONDS = 45.0
# A pause nobody answers ends the run.
MAX_PAUSE_SECONDS = 10 * 60.0
# The user's hand counts as resting after this long without input.
REST_SECONDS = 0.35
FIRST_ACTION_REST_SECONDS = 0.6
FIRST_ACTION_MAX_WAIT = 4.0
UNATTENDED_REST_SECONDS = 2.0
UNATTENDED_MAX_WAIT = 30.0
# After the start of a run or Resume, the hand that pressed the button gets this long to settle.
MAX_SETTLE_SECONDS = 2.5
# The pill tells us when it closes; if the shell dies instead, the hold ends by itself.
MAX_HOLD_SECONDS = 90.0
# No answer in this time is a no.
MAX_QUESTION_SECONDS = 120.0
# An answer is kept this long for an agent that asks again instead of waiting.
ANSWER_KEPT_SECONDS = 60.0
# A step of a guide that nobody does in this time ends the guide.
MAX_STEP_SECONDS = 180.0
# The user has done a step when they clicked, scrolled or typed, and then did nothing for this long.
STEP_REST = {"click": 0.6, "wheel": 1.0, "keyboard": 2.0}
# The user's turn in a game: how long Doji waits for it, and how long the hand rests after a whole move. A click on a
# piece is half a move, so it gets longer. A button held this long was dragging.
MAX_TURN_SECONDS = 15 * 60.0
TURN_REST = {"click": 0.7, "keyboard": 2.0, "pointer": 1.5}
HALF_MOVE_SECONDS = 20.0
DRAG_SECONDS = 0.3
# A run that shares the mouse acts once the hand has rested this long, and pauses when it doesn't rest.
SHARED_REST_SECONDS = 1.0
SHARED_MAX_WAIT = 30.0
# The same in normal work: somebody who stops for a moment is often not done yet.
YIELD_REST_SECONDS = 2.0
# After a yes, the card gets this long to give the keyboard back.
LET_GO_SECONDS = 2.0


@dataclass
class Run:
    """One request being carried out."""

    id: str
    label: str
    unattended: bool = False
    # An agent can look at the screen again after a pause; a fixed list of steps just goes on.
    can_look: bool = False
    acted: bool = False
    stopped: bool = False
    request: str = ""  # all of what the user asked for
    approved: bool = False  # the user has seen these exact steps and said yes
    declined: str = ""  # why a step wasn't done: the user said no, or Doji doesn't do such things
    said_no: bool = False
    guide: bool = False  # Doji only shows where things are; the user does it all
    sharing: bool = False  # they take turns, so the user's hand doesn't pause it
    # The user did something since Doji last looked: in a game a click or a key, in normal work also moving the mouse.
    touched: bool = False

    def cut_short(self) -> tuple[str, str] | None:
        """(status, words for the user) when the user or Doji itself ended this run early."""
        if self.stopped:
            return "stopped", "Stopped."
        if self.declined:
            return "cancelled" if self.said_no else "failed", self.declined
        return None


@dataclass
class Question:
    """Something Doji waits for a yes to."""

    id: str
    text: str
    detail: str
    yes: str
    run: Run | None
    deadline: float
    expires_at: float

    def shown(self) -> dict[str, Any]:
        """As the shell gets it."""
        return {"id": self.id, "text": self.text, "detail": self.detail, "yes": self.yes, "expiresAt": self.expires_at}


@dataclass
class Step:
    """One step of a guide, or one turn in a game, that the user is to do now."""

    text: str
    run: Run | None
    deadline: float
    done_at: float | None = None  # from when on it counts as done, if nothing else comes
    skipped: bool = False
    clicks: int = 0  # in a game: how many clicks one move takes; 0 in a guide
    clicked: int = 0
    pressed_at: float | None = None
    dragged: bool = False

    def noticed(self, what: str, now: float) -> None:
        """The user did something: from when on is that the whole step?"""
        if not self.clicks:
            if what in STEP_REST:  # moving the mouse there is only the way to the step
                self.done_at = now + STEP_REST[what]
        elif what == "click":
            self.clicked, self.pressed_at, self.dragged, self.done_at = self.clicked + 1, now, False, None
        elif what == "mouse":
            self.dragged = self.dragged or self.pressed_at is not None
        elif what == "release":
            if self.pressed_at is None:
                return
            if self.dragged or now - self.pressed_at >= DRAG_SECONDS:
                self.clicked = self.clicks
            self.pressed_at = None
            self.done_at = now + (TURN_REST["click"] if self.clicked >= self.clicks else HALF_MOVE_SECONDS)
        elif what in TURN_REST:
            self.done_at = now + TURN_REST[what]


@dataclass(eq=False)
class _Action:
    """What was true when the action running on this thread began."""

    stops: int
    pauses: int
    started: float
    touches: int = 0
    hands: bool = True  # it uses the mouse or keyboard


class RunGate:
    """Knows which runs are on and whether Doji may act right now. Thread-safe."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._cond = threading.Condition(threading.RLock())
        self._local = threading.local()
        self._runs: dict[str, Run] = {}
        self._stops = 0
        self._stopped_at: float | None = None
        self._pauses = 0
        self._paused = ""  # why Doji is paused, in words for the user; empty when it isn't
        self._paused_at = 0.0
        self._pause_next = ""  # the same, for a pause that starts with the next action
        self._held_until = 0.0
        self._question: Question | None = None
        self._answers: dict[tuple[str, str], tuple[str, float]] = {}  # answers nobody has picked up yet
        self._step: Step | None = None
        self._touches = 0  # how often the user used the mouse or keyboard
        self._pressed = False  # the user holds a mouse button
        self._waiting: Run | None = None  # the run that waits for the user's hands to rest
        self._now: set[_Action] = set()  # the actions that go on now
        # True: wait for the user's hands and go on. False: pause as soon as they use them (a setting).
        self.waits: Callable[[], bool] = lambda: False
        self.actions = 0  # how many actions went ahead
        self._last_input = float("-inf")
        self._armed = True
        self._disarmed_at = 0.0
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        # Called when the first run starts and the last one ends (the input watcher).
        self.on_busy: Callable[[bool], None] | None = None

    # -- runs ----------------------------------------------------------------------

    @contextlib.contextmanager
    def run(self, label: str, *, unattended: bool = False, can_look: bool = False, approved: bool = False) -> Iterator[Run]:
        """Everything this thread does on the desktop in here belongs to one run."""
        current = Run(uuid.uuid4().hex[:12], label[:200], unattended=unattended, can_look=can_look, request=label, approved=approved)
        with self._cond:
            first = not self._runs
            self._runs[current.id] = current
            self._stopped_at = None
            self._settle_locked()
            if first:
                self._paused = self._pause_next = ""
                self._pressed = False
                self._now.clear()
        before = getattr(self._local, "run", None)
        self._local.run = current
        if first and self.on_busy is not None:
            self.on_busy(True)
        self._announce("working", current)
        try:
            yield current
        finally:
            self._local.run = before
            with self._cond:
                self._runs.pop(current.id, None)
                last = not self._runs
                if self._question is not None and self._question.run is current:
                    self._question = None
                if self._step is not None and (last or self._step.run is current):
                    self._step = None
                if last:
                    self._paused = self._pause_next = ""
                self._cond.notify_all()
            if last and self.on_busy is not None:
                self.on_busy(False)
            self._announce("idle" if last else "working", current)

    def current(self) -> Run | None:
        """The run this thread works for, or None for an action that came in over HTTP."""
        return getattr(self._local, "run", None)

    def owner(self) -> Run | None:
        """The run this thread works for; for an action over HTTP, the newest run an agent carries out."""
        with self._cond:
            return self.current() or next((r for r in reversed(self._runs.values()) if r.can_look), None)

    def said_no(self) -> bool:
        """The run on this thread ended because the user said no. That is no failure."""
        run = self.current()
        return run is not None and run.said_no and not run.stopped

    @property
    def busy(self) -> bool:
        with self._cond:
            return bool(self._runs)

    @property
    def paused(self) -> bool:
        with self._cond:
            return bool(self._paused)

    @property
    def waiting_for_user(self) -> bool:
        """True while paused, asking or in the user's step of a guide: an agent that is quiet now isn't stuck."""
        with self._cond:
            self._expire_question_locked(self._clock())
            return bool(self._paused or self._question or self._step or self._waiting)

    @property
    def showing(self) -> str:
        """The words of the step that a guide waits for the user to do, or ""."""
        with self._cond:
            return self._step.text if self._step is not None else ""

    @property
    def sharing(self) -> bool:
        """True while a game goes on: it takes as long as the user likes."""
        with self._cond:
            return any(run.sharing and not run.stopped for run in self._runs.values())

    @property
    def guiding(self) -> bool:
        """True when the run this thread works for may only show things."""
        owner = self.owner()
        return owner is not None and owner.guide

    @property
    def question(self) -> Question | None:
        with self._cond:
            self._expire_question_locked(self._clock())
            return self._question

    def snapshot(self) -> dict[str, Any]:
        """The state as the shell shows it."""
        with self._cond:
            self._expire_question_locked(self._clock())
            run = next(reversed(self._runs.values()), None)
            state = (
                "asking" if self._question else "paused" if self._paused else "waiting" if self._waiting
                else "showing" if self._step else "working" if self._runs else "idle"
            )
            return self._event(state, run, self._paused if state == "paused" else "")

    def _event(self, state: str, run: Run | None, reason: str = "") -> dict[str, Any]:
        question = self._question if state == "asking" else None
        return {
            "state": state, "reason": reason, "prompt": run.label if run else "", "runId": run.id if run else "",
            "question": question.shown() if question else None,
            "turn": bool(self._step is not None and self._step.clicks),
        }

    def listen(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(callback)

    def _announce(self, state: str, run: Run | None = None, reason: str = "") -> None:
        event = self._event(state, run, reason)
        for callback in list(self._listeners):
            try:
                callback(event)
            except Exception:  # noqa: BLE001 - showing the state must never break the run
                pass

    # -- what the user does -----------------------------------------------------------

    def stop(self, run_id: str | None = None) -> bool:
        """Refuse everything from now on. With run_id only that run. True when a run was going."""
        with self._cond:
            targets = [r for r in self._runs.values() if run_id in (None, r.id)]
            for run in targets:
                run.stopped = True
            if run_id is None or targets:
                self._stops += 1
                self._stopped_at = self._clock()
                self._paused = self._pause_next = ""
                if self._question is not None and (run_id is None or self._question.run in targets):
                    self._question = None
                self._step = None
            self._cond.notify_all()
        if targets:
            self._announce("stopped", targets[-1])
        return bool(targets)

    def pause(self, reason: str = "") -> bool:
        """Hold Doji until resume() or stop(). True when there was something to pause.

        An agent stops at once, even halfway through typing. Built-in commands and skills can't
        pick up a half-done step, so they finish it and wait before the next one.
        """
        reason = reason or "You paused Doji."
        with self._cond:
            going = [r for r in self._runs.values() if not r.stopped]
            if not going or self._paused:
                return False
            if not any(r.can_look for r in going):
                self._pause_next = reason
                return True
        return self._pause_now(reason)

    def _pause_now(self, reason: str) -> bool:
        with self._cond:
            run = next(reversed(self._runs.values()), None)
            if run is None or self._paused:
                return False
            self._pauses += 1
            self._pause_next = ""
            self._paused = reason
            self._paused_at = self._clock()
            self._cond.notify_all()
        self._announce("paused", run, self._paused)
        return True

    def resume(self) -> bool:
        with self._cond:
            if not self._paused:
                return False
            self._paused = ""
            self._settle_locked()
            for run in self._runs.values():
                run.touched = run.touched and run.sharing  # it looks again anyway
            run = next(reversed(self._runs.values()), None)
            self._cond.notify_all()
        self._announce("working", run)
        return True

    def hold(self, on: bool) -> None:
        """While Doji's own field has the keyboard, nothing may be typed: it would land in the field."""
        with self._cond:
            self._held_until = self._clock() + MAX_HOLD_SECONDS if on else 0.0
            self._settle_locked()
            self._cond.notify_all()

    def user_input(self, what: str) -> None:
        """The user deliberately used the "mouse" or "keyboard", or more exactly: a "click", its "release", the "wheel", or
        "pointer" where only the pointer's place is known (see takeover.py)."""
        with self._cond:
            now = self._clock()
            if what == "release":
                if self._pressed and not self.sharing:
                    self._last_input = now
                self._pressed = False
                if self._step is not None:
                    self._step.noticed(what, now)
                    self._cond.notify_all()
                return
            self._pressed = self._pressed or what == "click"
            rested = now - self._last_input > REST_SECONDS
            self._last_input = now
            self._expire_question_locked(now)
            if self._held_until > now or self._question is not None:
                return  # typing to Doji or answering it isn't taking over
            if self._step is not None:
                self._step.noticed(what, now)
                self._cond.notify_all()
                return
            self._touches += 1
            if what != "mouse":
                for run in self._runs.values():
                    run.touched = run.touched or run.sharing
            if not self._armed:
                if not rested and now - self._disarmed_at < MAX_SETTLE_SECONDS:
                    return  # still the movement that pressed Enter or Resume
                self._armed = True
            reason = "You used the keyboard." if what == "keyboard" else "You moved the mouse."
            driving = [r for r in self._runs.values() if r.acted and not r.stopped and not r.unattended and not r.sharing]
            if self._paused:
                return
            if self.waits() and not any(action.hands for action in self._now):
                for run in driving:
                    run.touched = run.touched or run.can_look
                driving = [r for r in driving if not r.can_look]  # a fixed list of steps can't look again
            if not driving:
                return
        self.pause(reason)

    def _settle_locked(self) -> None:
        self._armed = False
        self._disarmed_at = self._clock()

    # -- questions and handing over --------------------------------------------------------

    def ask(self, text: str, *, detail: str = "", yes: str = "Yes") -> str:
        """Put a question to the user and wait: YES, NO, LATE when nobody answered, or ENDED after Stop.

        A call over HTTP that can't wait any longer gets WAITING; asking the same again goes on
        waiting for the same question.
        """
        run, key = self.current(), (text, detail)
        started = self._action_started()
        with self._cond:
            while True:
                now = self._clock()
                self._expire_question_locked(now)
                if self._refusal_locked(run, now):
                    return ENDED
                if key in self._answers:
                    answer, _until = self._answers.pop(key)
                    if answer == YES:
                        self._wait_for_keyboard_locked(run)
                    return answer
                if self._question is None:
                    owner = self.owner()
                    self._question = Question(
                        uuid.uuid4().hex[:10], text, detail, yes, owner, now + MAX_QUESTION_SECONDS, time.time() + MAX_QUESTION_SECONDS
                    )
                    self._announce("asking", owner)
                    continue
                if run is None and now - started > REMOTE_WAIT_SECONDS:
                    return WAITING
                self._cond.wait(0.5)

    def answer(self, yes: bool, question_id: str = "") -> bool:
        """The user's answer. False when that question isn't open any more."""
        with self._cond:
            self._expire_question_locked(self._clock())
            if self._question is None or question_id not in ("", self._question.id):
                return False
            self._close_question_locked(YES if yes else NO)
        return True

    def _close_question_locked(self, answer: str) -> None:
        question, self._question = self._question, None
        if question is None:
            return
        self._answers[(question.text, question.detail)] = (answer, self._clock() + ANSWER_KEPT_SECONDS)
        self._settle_locked()
        self._cond.notify_all()
        self._announce("working" if self._runs else "idle", question.run)

    def _expire_question_locked(self, now: float) -> None:
        self._answers = {key: kept for key, kept in self._answers.items() if kept[1] > now}
        if self._question is not None and now >= self._question.deadline:
            self._close_question_locked(LATE)

    def _wait_for_keyboard_locked(self, run: Run | None) -> None:
        """The card has the keyboard while it is open; what Doji types next must not land in it."""
        until = self._clock() + LET_GO_SECONDS
        while self._clock() < min(until, self._held_until) and not (run is not None and run.stopped):
            self._cond.wait(0.1)

    def hand_over(self, reason: str) -> str:
        """Let the user do one step themselves: pause until they press Resume.

        Returns DONE, WAITING for a call over HTTP that can't wait longer, ENDED after Stop, or
        NOBODY when no one is there to do it.
        """
        run, started = self.current(), self._action_started()
        with self._cond:
            owner = self.owner()
            if owner is None or owner.unattended:
                return NOBODY
            if not self._paused:
                self._pause_now(reason)
            answered = self._wait_for_resume_locked(run, started)
            if self._refusal_locked(run, self._clock()):
                return ENDED
            return DONE if answered else WAITING

    # -- guides -------------------------------------------------------------------------------

    def wait_for_step(self, text: str, *, clicks: int = 0, seconds: float | None = None) -> str:
        """The user is to do one step now. Returns DONE once they did something and their hands rest, NEXT when they
        skip it, LATE when nothing happened for minutes, NOBODY when no one is there, or ENDED after Stop.

        A call over HTTP that can't wait any longer gets WAITING; the same again goes on waiting.

        With `clicks` it is the user's turn in a game: a move takes that many clicks, or one drag. The run shares the mouse
        with the user from then on.
        """
        run, started = self.current(), self._clock()
        with self._cond:
            owner = self.owner()
            if owner is None or owner.unattended:
                return NOBODY
            if clicks:
                owner.sharing = True
            elif not owner.acted:
                owner.guide = True  # the user has started doing it themselves, so they do the rest too
            step = self._step
            if step is None or step.text != text or step.run is not owner:
                step = self._step = Step(text, owner, started + (MAX_STEP_SECONDS if seconds is None else seconds), clicks=clicks)
                if clicks and owner.touched:  # they moved while Doji was still thinking
                    step.done_at = started + TURN_REST["click"]
                owner.touched = False
                self._announce("showing", owner)
            while True:
                now = self._clock()
                if self._refusal_locked(run, now) or self._step is not step:
                    return ENDED
                if self._paused:
                    step.done_at = None
                    if not self._wait_for_resume_locked(run, started):
                        return WAITING
                    continue
                if step.skipped or now >= step.deadline or (step.done_at is not None and now >= step.done_at):
                    self._step = None
                    self._settle_locked()
                    self._announce("working", owner)
                    return NEXT if step.skipped else DONE if step.done_at is not None and now >= step.done_at else LATE
                if run is None and now - started > REMOTE_WAIT_SECONDS:
                    return WAITING
                self._cond.wait(min(0.5, max(0.02, (step.done_at or step.deadline) - now)))

    def next_step(self) -> bool:
        """The user goes on to the next step without doing this one. False when no step waits."""
        with self._cond:
            if self._step is None:
                return False
            self._step.skipped = True
            self._cond.notify_all()
        return True

    def _action_started(self) -> float:
        action: _Action | None = getattr(self._local, "action", None)
        return action.started if action is not None else self._clock()

    # -- asked by the actions ------------------------------------------------------------

    def enter(self, *, hands: bool = True) -> str | None:
        """May the next action start? Waits while paused or while the user's hands are busy. Returns why not, or None to go
        ahead. `hands`: the action uses the mouse or keyboard."""
        try:
            return self._enter(hands)
        finally:
            with self._cond:
                if (waited := self._waiting) is not None:
                    self._waiting = None
                    if waited.id in self._runs and not waited.stopped and not self._paused:
                        self._announce("working", waited)

    def _enter(self, hands: bool) -> str | None:
        run = self.current()
        started = hands_since = self._clock()
        with self._cond:
            paused, pauses = bool(self._paused), self._pauses
            while True:
                now = self._clock()
                if refusal := self._refusal_locked(run, now):
                    return refusal
                if self.guiding:
                    return GUIDE_ONLY
                if self._pause_next and (run is None or not run.unattended):
                    self._pause_now(self._pause_next)
                if self._paused:
                    if not self._wait_for_resume_locked(run, started):
                        return STILL_PAUSED
                    hands_since = self._clock()
                    continue
                self._expire_question_locked(now)
                if self._held_until > now or self._question is not None:
                    if run is None and now - started > REMOTE_WAIT_SECONDS:
                        return STILL_PAUSED
                    self._cond.wait(0.5)
                    continue
                owner = self.owner()
                if owner is not None and (left := self._hands_left_locked(owner, now)) > 0:
                    if now - hands_since > SHARED_MAX_WAIT:
                        self._pause_now("You are using the mouse or keyboard.")
                        continue
                    if not owner.sharing and self._waiting is None:
                        self._waiting = owner
                        self._announce("waiting", owner)
                    self._cond.wait(min(left, 0.1))
                    continue
                if (left := self._rest_left_locked(now, started)) > 0:
                    self._cond.wait(min(left, 0.1))
                    continue
                break
            touched = owner is not None and owner.touched
            if owner is not None:
                owner.touched = False
            # Counted, because a short pause can be over before this thread wakes up.
            if (paused or self._pauses != pauses) and (owner is None or owner.can_look):
                return LOOK_AGAIN
            if touched:
                return GAVE_WAY if owner is not None and owner.sharing else STEPPED_ASIDE
            if owner is not None:
                owner.acted = True
            self.actions += 1
            self._local.action = action = _Action(self._stops, self._pauses, started, self._touches, hands)
            self._now.add(action)
        return None

    def _hands_left_locked(self, owner: Run, now: float) -> float:
        """Seconds until the user's hands have rested long enough for a run that waits for them."""
        if owner.sharing:
            return self._last_input + SHARED_REST_SECONDS - now
        if not owner.touched:
            return 0.0
        return YIELD_REST_SECONDS if self._pressed else self._last_input + YIELD_REST_SECONDS - now

    def _wait_for_resume_locked(self, run: Run | None, started: float) -> bool:
        """Wait while paused. False when a call over HTTP has waited as long as it can."""
        while self._paused:
            now = self._clock()
            if now - self._paused_at > MAX_PAUSE_SECONDS:
                self.stop()  # nobody answered
            elif run is None and now - started > REMOTE_WAIT_SECONDS:
                return False
            elif run is not None and run.stopped:
                return True
            else:
                self._cond.wait(0.5)
        return True

    def _refusal_locked(self, run: Run | None, now: float) -> str | None:
        if run is not None:
            return STOPPED if run.stopped else None
        # Over HTTP an action doesn't say which run it belongs to.
        if self._runs:
            return STOPPED if all(r.stopped for r in self._runs.values()) else None
        if self._stopped_at is not None and now - self._stopped_at < STOP_HOLD_SECONDS:
            return STOPPED
        return None

    def _rest_left_locked(self, now: float, started: float) -> float:
        """Seconds to wait for the user's hand to rest before acting; 0 to go ahead."""
        owner = self.owner()
        if owner is None:
            return 0.0
        if owner.unattended:
            rest, longest = UNATTENDED_REST_SECONDS, UNATTENDED_MAX_WAIT
        elif owner.can_look and not owner.acted:
            rest, longest = FIRST_ACTION_REST_SECONDS, FIRST_ACTION_MAX_WAIT
        else:
            return 0.0
        if now - started > longest:
            return 0.0
        return self._last_input + rest - now

    def leave(self) -> str | None:
        """The action ended. Returns a text when the user stopped it or took over meanwhile.

        After a takeover it returns only once the user lets Doji go on: an agent that hears about
        it earlier takes the task for cancelled.
        """
        action: _Action | None = getattr(self._local, "action", None)
        self._local.action = None
        if action is None:
            return None
        with self._cond:
            self._now.discard(action)
            if self._pauses == action.pauses and not self._stopped_since_locked(action):
                owner = self.owner()
                if owner is not None and owner.sharing and self._touches != action.touches:
                    owner.touched = False
                    return BUMPED
                return None
            answered = self._wait_for_resume_locked(self.current(), action.started)
            if self._stopped_since_locked(action):
                return STOPPED
            return INTERRUPTED if answered else STILL_PAUSED

    def may_go_on(self) -> bool:
        """Asked in the middle of an action, such as between two typed characters."""
        action: _Action | None = getattr(self._local, "action", None)
        if action is None:
            return True
        with self._cond:
            return not self._stopped_since_locked(action) and self._pauses == action.pauses

    def _stopped_since_locked(self, action: _Action) -> bool:
        run = self.current()
        return run.stopped if run is not None else self._stops != action.stops

    def sleep(self, seconds: float) -> None:
        """Like time.sleep, but Stop ends it."""
        run = self.current()
        deadline = self._clock() + seconds
        with self._cond:
            stops = self._stops
            while (left := deadline - self._clock()) > 0:
                if (run is not None and run.stopped) or (run is None and self._stops != stops):
                    return
                self._cond.wait(left)
