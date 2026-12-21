"""Takes every request: built-in commands, learned skills, the agent, plans, sessions and follow-ups."""

from __future__ import annotations

import functools
import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..action_log import UNDOABLE_TOOLS, ActionLog, instrument
from ..branding import CONTRACT_VERSION
from ..config import SettingsStore, detect_coding_agents
from ..desktop_service import DesktopService
from ..file_undo import FileKeeper
from ..guard import Guard
from ..linux.notifications import notify_desktop
from ..linux.sounds import SpeechOutput
from ..private_mode import PrivateMode
from ..run_gate import YES, RunGate
from .automations import (
    LOCAL_TIERS,
    NO_SUCH_AUTOMATION,
    AutomationEngine,
    AutomationError,
    AutomationStore,
    automation_to_dict,
    describe_trigger,
    parse_automation_request,
)
from .classifier import classify_prompt, needs_the_user
from .coding_agent_planner import FILES_BACK, CodingAgentPlanner
from .fast_engine import FastEngine
from .filipino import in_english
from .follow_up import suggest_follow_ups
from .heuristic_planner import HeuristicAgentPlanner, command_to_replayable_action, parse_compound_commands, parse_single_command
from .screen_context import ScreenContextStore, default_question, public_summary
from .skill_memory import SkillMemory, right_every_time
from .skill_steps import StepError, action_to_line, describe, lines_to_actions
from .yes_no import says_go_on, says_next, says_stop, yes_or_no

LONG_RUN_NOTIFY_SECONDS = 15.0
NO_SUCH_SKILL = "That skill isn't there any more."
_UNDO_RE = re.compile(
    r"(?i)^\s*(?:hey\s+doji[,:]?\s+)?(?:please\s+)?(?:undo|revert|reverse|take\s+back|take\s+(?:that|it)\s+back)"
    r"(?:\s+(?:that|it|this|the\s+last\s+(?:thing|action|run|command|step)|what\s+you\s+(?:just\s+)?did))?\s*(?:please)?[.!]*\s*$"
)
# Plan preview: a held plan waits this long for Run/Cancel (or a typed "yes"/"no").
PLAN_TTL_SECONDS = 120
MAX_PENDING_PLANS = 5
# Steps worth a look before they run, even in a one-step plan.
PREVIEW_ALWAYS_TOOLS = frozenset(
    {"type_in_terminal", "type_text", "clear_and_type", "find_in_app", "press_key", "set_clipboard", "close_window"}
)
# Steps that lose nothing: they only look, move around, or open something you can close again.
_LOSES_NOTHING = frozenset({"scroll", "open_url", "search_web", "search_site", "play_youtube", "open_file", "omarchy_action"})
_KEYS_THAT_LOSE_NOTHING = frozenset({"ctrl+t", "ctrl+shift+t", "ctrl+tab", "ctrl+shift+tab", "ctrl+r"})
# What the plan card calls the browser's tab keys.
_TAB_KEYS = {
    "ctrl+t": "open a new tab", "ctrl+w": "close the current tab", "ctrl+shift+t": "reopen the last closed tab",
    "ctrl+tab": "go to the next tab", "ctrl+shift+tab": "go to the previous tab", "ctrl+r": "reload the page",
}
# Words that stand for the window the user is looking at.
_THIS_WINDOW = frozenset({"", *HeuristicAgentPlanner.DEICTIC})
UNDO_SUGGESTION = {"title": "Undo", "prompt": "undo that", "symbolName": "arrow.uturn.backward"}
SKILL_EXPORT_FORMAT = "doji-skills"
# Steps that type or press keys. A shared skill pack could use them to type a command into a
# terminal, so import holds such skills back until the user allows them after reviewing.
RISKY_SKILL_TOOLS = frozenset({"type_in_terminal", "type_text", "clear_and_type", "press_key", "set_clipboard"})

_TEACH_SHORTCUT_RE = re.compile(
    r"(?i)^(?:remember\s+(?:shortcut|routine|workflow)|save\s+(?:shortcut|routine|workflow)|when\s+i\s+say)\s+[\"']?([^:\"'\n,]{2,60})[\"']?\s*(?::|,|\bdo\b)\s*(.+)$"
)
_WATCH_STOP_RE = re.compile(
    r"(?i)^(?:(?:hey|hi|hello|ok|okay)[\s,]+)?(?:doji[\s,]+)?(?:please\s+)?"
    r"(?:stop\s+(?:watching(?:\s+and\s+taking\s+notes)?|taking\s+notes|course\s+notes)|"
    r"(?:finish|end|done\s+with)\s+(?:watching|taking\s+notes|course\s+notes|the\s+notes|notes))[.!?]*$"
)
_WATCH_STATUS_RE = re.compile(
    r"(?i)^(?:(?:hey|hi|hello|ok|okay)[\s,]+)?(?:doji[\s,]+)?(?:please\s+)?"
    r"(?:watch\s+status|notes\s+status|how\s+(?:are|is)\s+(?:the\s+)?(?:course\s+)?notes(?:\s+going)?)[.!?]*$"
)
_WATCH_START_RE = re.compile(
    r"(?i)^(?:(?:hey|hi|hello|ok|okay)[\s,]+)?(?:doji[\s,]+)?(?:please\s+)?(?:can\s+you\s+|could\s+you\s+|help\s+me\s+)?"
    r"(?:(?:start\s+)?watch(?:ing)?(?:\s+(?:this|my|the))?(?:\s+(?:youtube\s+)?(?:screen|course|video|lecture|lesson|window))?(?:\s+with\s+me)?(?:\s+and\s+tak(?:e|ing)(?:\s+down)?\s+notes)?|"
    r"(?:start\s+)?tak(?:e|ing)(?:\s+down)?\s+notes(?:\s+(?:with\s+me|(?:on|of|for)\s+(?:this|my|the)\s+(?:youtube\s+)?(?:course|video|lecture|lesson|screen|window)(?:\s+i(?:'m|\s+am)\s+watching)?))?)"
    r"(?:\s+(?P<silent>silently|slides\s+only|without\s+audio))?"
    r"(?:\s+(?:and\s+)?(?:save(?:\s+(?:it|them|notes))?\s+)?(?:to|in|at)\s+(?P<path>[^\s,;]+))?[.!?]*$"
)


def parse_watch_command(prompt: str) -> tuple[str, dict[str, Any]] | None:
    """Match natural course-watching commands ('watch this course and take notes', 'stop taking notes')."""
    text = in_english(prompt or "").strip()
    if not text:
        return None
    if _WATCH_STOP_RE.match(text):
        return ("stop", {})
    if _WATCH_STATUS_RE.match(text):
        return ("status", {})
    low = text.lower()
    if ("note" in low or "watch" in low) and any(
        k in low
        for k in ("take notes", "take down notes", "taking notes", "taking down notes", "start watching", "watch this", "watch the", "watch my screen", "slides only")
    ):
        m = _WATCH_START_RE.match(text)
        if m:
            args: dict[str, Any] = {}
            path = (m.group("path") or "").strip().strip("\"'")
            if path:
                args["outputPath"] = path
            if m.group("silent"):
                args["slidesOnly"] = True
            return ("start", args)
    return None


class AgentRouteService:
    """Routes Doji agent runs, Q&A streams, session history, cancellation, and availability."""

    def __init__(
        self,
        desktop: DesktopService,
        settings_store: SettingsStore,
        base_url_provider: Callable[[], str | None],
        skill_memory: SkillMemory | None = None,
        speech_output: SpeechOutput | None = None,
        automation_store: AutomationStore | None = None,
        fast_engine: FastEngine | None = None,
        files: FileKeeper | None = None,
        reads_plans: bool = False,
        watcher: Any = None,
    ) -> None:
        self._desktop = desktop
        self.watcher = watcher
        # Stop, pause and the user taking over (run_gate.py).
        self.gate = desktop.gate if isinstance(getattr(desktop, "gate", None), RunGate) else RunGate()
        self._settings = settings_store
        self._heuristic = HeuristicAgentPlanner(desktop)
        self._coding = CodingAgentPlanner(
            desktop,
            base_url_provider,
            fast_engine=fast_engine,
            files=files,
            watch_context_provider=lambda: (self.watcher.live_context() if self.watcher is not None else ""),
        )
        self._coding.reads_plans = reads_plans
        self._skills = skill_memory or SkillMemory()
        self._speech = speech_output or SpeechOutput()
        self._lock = threading.RLock()
        self._history: list[dict[str, Any]] = []
        self.screen = ScreenContextStore(desktop)
        # Record every desktop action (ours, skills', and the coding agent's tool calls) for undo.
        self.actions = ActionLog()
        self._files = files
        for job in files.jobs() if files is not None else []:
            self.actions.bring_back(
                job["id"], job["label"], job["at"], "files", job["description"], functools.partial(files.put_back, job["id"]), FILES_BACK,
            )
        # What Doji refuses, or asks about before it does it (guard.py).
        self.gate.waits = lambda: self._settings.get().whenInterrupted == "wait"
        self.guard = Guard(desktop, self.gate, safety_mode=lambda: self._settings.get().safetyMode)
        desktop.guard = self.guard
        if isinstance(privacy := getattr(desktop, "privacy", None), PrivateMode):
            privacy.setting = lambda: self._settings.get().privateApp
            privacy.save = lambda app: self.update_settings({"privateApp": app})
        instrument(desktop, self.actions)
        # Plan previews waiting for Run/Cancel: id -> {"payload", "plan", "window", "createdAt"}.
        self._pending_plans: dict[str, dict[str, Any]] = {}
        self._plans_lock = threading.Lock()
        self.automations = AutomationEngine(
            automation_store or AutomationStore(),
            runner=self.run,
            tier_predictor=self.predict_tier,
            busy_provider=self._has_active_run,
            every_window=getattr(getattr(desktop, "hyprland", None), "every_window", None),
            shares=self._shares,
        )

    def _shares(self, app: str) -> bool:
        """May the agent know what this app shows? (private_mode.py)"""
        privacy = getattr(self._desktop, "privacy", None)
        return not isinstance(privacy, PrivateMode) or not privacy.app() or privacy.names(app)

    def availability(self) -> dict[str, Any]:
        s = self._settings.get()
        agents = detect_coding_agents()
        installed = [a for a in agents if a["available"]]
        active_agent = next((a for a in installed if a["id"] == s.codingAgent), installed[0] if installed else None)
        api_ready = bool(s.apiEnabled and s.apiBaseURL and s.apiModel)

        return {
            "contractVersion": CONTRACT_VERSION,
            "available": True,
            "unavailableReason": None,
            "recovery": [],
            "defaultMode": s.backend,
            "codingAgent": active_agent["id"] if active_agent else None,
            "codingAgentAvailable": active_agent is not None,
            "detectedCodingAgents": agents,
            "apiEnabled": s.apiEnabled,
            "apiReady": api_ready,
            "screenEngine": s.screenEngine,
            "fastEngine": self._coding.fast.status() if self._coding.fast is not None else None,
            "notes": [
                f"Bigger jobs go to {active_agent['name']} ({active_agent['path']})."
                if active_agent
                else "No agent is installed. Built-in commands still work."
            ],
        }

    def warm(self) -> dict[str, Any]:
        """The user opened Doji: get the fast engine (or warm worker) ready in the background while they type."""
        settings = self._settings.get()
        if self._coding.fast is not None or self._coding.reads_plans or settings.warmWorker:
            threading.Thread(target=self._coding.warm, args=(settings,), name="doji-warm", daemon=True).start()
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "summary": "Getting ready."}

    def close(self) -> None:
        """Stop helper processes when the daemon exits."""
        if self._coding.fast is not None:
            self._coding.fast.close()

    def predict_tier(self, payload: dict[str, Any]) -> str:
        """The tier a run of this payload will use, for UIs that show it before the run finishes."""
        if payload.get("planId"):
            with self._plans_lock:
                held = self._pending_plans.get(str(payload["planId"]))
            source = held["plan"]["source"] if held else "instant"
            return "task" if source == "agent" else source
        prompt = str(payload.get("prompt") or "").strip()
        mode_override = payload.get("mode")
        if mode_override == "instant" or (mode_override is None and self._settings.get().backend == "instant"):
            return "instant"
        # Same order as run(): pinned shortcuts, then built-in commands, then other learned skills.
        matched = self._skills.match(prompt) if (mode_override is None and prompt and not payload.get("contextId")) else None
        if matched is not None and matched.skill.pinned:
            return "learned"
        if mode_override is None and prompt and (
            self._heuristic.can_handle_fast_path(prompt) or (self.watcher is not None and parse_watch_command(prompt) is not None)
        ):
            return "instant"
        if matched is not None and not needs_the_user(prompt):
            return "learned"
        return self._coding.effective_tier(prompt)

    # -- screen context ("ask about this") ---------------------------------

    def capture_context(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        ctx = self.screen.capture(
            include_selection=bool(payload.get("includeSelection", True)),
            include_screenshot=bool(payload.get("includeScreenshot", True)),
        )
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "context": public_summary(ctx), "notes": ctx.get("notes", [])}

    def drop_context_selection(self, context_id: str) -> dict[str, Any]:
        ctx = self.screen.drop_selection(context_id)
        if ctx is None:
            return {"contractVersion": CONTRACT_VERSION, "ok": False, "summary": "That screen capture has expired."}
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "context": public_summary(ctx)}

    # -- skills (editor) -------------------------------------------------

    @staticmethod
    def _skill_view(skill: dict[str, Any]) -> dict[str, Any]:
        actions = skill.get("actions") or []
        return {
            **skill,
            "steps": [action_to_line(a) for a in actions],  # to edit: exactly what it replays
            "does": [describe(a) for a in actions],  # to read
            "used": bool(skill.get("pinned")) or right_every_time(str(skill.get("promptKey") or ""), actions),
            "risky": any(str(a.get("tool")) in RISKY_SKILL_TOOLS for a in actions),
        }

    def list_skills(self) -> dict[str, Any]:
        skills = [self._skill_view(s) for s in self._skills.list_skills()]
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "count": len(skills), "skills": skills}

    def _skill_reply(self, ok: bool, summary: str, **extra: Any) -> dict[str, Any]:
        return {"contractVersion": CONTRACT_VERSION, "ok": ok, "summary": summary, **extra}

    def create_skill(self, trigger: str, steps: list[str] | str) -> dict[str, Any]:
        trigger = str(trigger or "").strip()
        if not trigger:
            return self._skill_reply(False, "Give the skill a phrase to say.")
        try:
            actions = lines_to_actions(steps)
        except StepError as exc:
            return self._skill_reply(False, str(exc))
        skill = self._skills.remember_shortcut(trigger, actions, example_prompt=trigger)
        if skill is None:
            return self._skill_reply(False, "Could not save that skill.")
        return self._skill_reply(True, f'Saved "{trigger}" ({len(actions)} step{"s" if len(actions) != 1 else ""}).', skill=self._skill_view(asdict(skill)))

    def update_skill(self, skill_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            actions = None if payload.get("steps") is None else lines_to_actions(payload["steps"])
            trigger = payload.get("trigger")
            pinned = payload.get("pinned")
            skill = self._skills.update(
                skill_id,
                trigger=None if trigger is None else str(trigger),
                actions=actions,
                pinned=None if pinned is None else bool(pinned),
            )
        except KeyError:
            return self._skill_reply(False, NO_SUCH_SKILL)
        except (StepError, ValueError) as exc:
            return self._skill_reply(False, str(exc))
        return self._skill_reply(True, f'Updated "{skill.examplePrompt}".', skill=self._skill_view(asdict(skill)))

    def run_skill(self, skill_id: str, preview: bool = False, *, approved: bool = False) -> dict[str, Any]:
        """Replay a skill. With preview, its steps are shown first when they can't be taken back."""
        matched = self._skills.as_match(skill_id)
        if matched is None:
            return self._skill_reply(False, NO_SUCH_SKILL)
        if preview and not approved:
            plan = self._plan_of(matched.actions, "learned", matched.skill.examplePrompt)
            if self._wants_preview(plan):
                return self._hold_plan({"prompt": matched.skill.examplePrompt, "skillId": skill_id}, plan)
        group = self.actions.begin_group(f"skill: {matched.skill.examplePrompt}", "skill")
        try:
            with self.gate.run(matched.skill.examplePrompt, approved=approved) as current:
                result = self._skills.replay(matched, self._desktop)
                if not result.get("ok") and (ended := current.cut_short()):
                    result.update(status=ended[0], summary=ended[1])
        finally:
            self.actions.end_group(group)
        result.setdefault("contractVersion", CONTRACT_VERSION)
        result["tier"] = "learned"
        return result

    def export_skills(self, path: str | None = None, ids: list[str] | None = None) -> dict[str, Any]:
        wanted = set(ids or [])
        skills = [s for s in self._skills.list_skills() if not wanted or s["id"] in wanted]
        doc = {
            "format": SKILL_EXPORT_FORMAT,
            "version": 1,
            "exportedAt": datetime.now().isoformat(timespec="seconds"),
            "skills": [
                {
                    "trigger": s["examplePrompt"],
                    "steps": [action_to_line(a) for a in s["actions"]],
                    "actions": s["actions"],
                    "pinned": bool(s.get("pinned")),
                }
                for s in skills
            ],
        }
        if path:
            target = Path(os.path.expanduser(str(path)))
        else:
            downloads = Path(os.environ.get("XDG_DOWNLOAD_DIR") or Path.home() / "Downloads")
            target = (downloads if downloads.is_dir() else Path.home()) / f"doji-skills-{datetime.now():%Y%m%d-%H%M}.json"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as exc:
            return self._skill_reply(False, f"Could not write {target}: {exc}")
        return self._skill_reply(True, f"Exported {len(skills)} skill{'s' if len(skills) != 1 else ''} to {target}.", path=str(target), count=len(skills))

    def import_skills(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Import a skill pack from {path} or {data}. Steps that type or press keys are held back
        until the request repeats with allowRisky, since a shared pack could type into a terminal."""
        data = payload.get("data")
        if data is None:
            raw_path = str(payload.get("path") or "").strip()
            if not raw_path:
                return self._skill_reply(False, "Give a file path to import.")
            path = Path(os.path.expanduser(raw_path))
            try:
                if path.stat().st_size > 1_000_000:
                    return self._skill_reply(False, "That file is too large to be a skill pack.")
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                return self._skill_reply(False, f"Could not read {path}: {exc}")
        if not isinstance(data, dict) or data.get("format") not in (SKILL_EXPORT_FORMAT, "aspi-skills") or not isinstance(data.get("skills"), list):
            return self._skill_reply(False, "That file has no Doji skills in it.")
        allow_risky = bool(payload.get("allowRisky"))
        replace = bool(payload.get("replace"))
        counts = {"added": 0, "replaced": 0, "skipped": 0}
        errors: list[str] = []
        held: list[dict[str, Any]] = []
        for i, item in enumerate(data["skills"][:200], start=1):
            trigger = str((item or {}).get("trigger") or "").strip() if isinstance(item, dict) else ""
            try:
                if not trigger:
                    raise ValueError("It has no words that start it.")
                raw_actions = item.get("actions")
                actions = (
                    [{"tool": str(a.get("tool")), "args": dict(a.get("args") or {})} for a in raw_actions if isinstance(a, dict)]
                    if isinstance(raw_actions, list) and raw_actions
                    else lines_to_actions(item.get("steps") or [])
                )
                if not allow_risky and any(a["tool"] in RISKY_SKILL_TOOLS for a in actions):
                    held.append({"trigger": trigger, "steps": [action_to_line(a) for a in actions]})
                    continue
                counts[self._skills.add_imported(trigger, actions, pinned=bool(item.get("pinned")), replace=replace)] += 1
            except (StepError, ValueError, TypeError, AttributeError) as exc:
                name = f'"{trigger}"' if trigger else f"number {i}"
                errors.append(f"{name}: {exc}")
        parts = [f"{counts['added']} added"]
        if counts["replaced"]:
            parts.append(f"{counts['replaced']} replaced")
        if counts["skipped"]:
            parts.append(f"{counts['skipped']} already there")
        summary = ", ".join(parts) + "."
        if errors:
            summary += f" {len(errors)} not understood. The first is {errors[0]}"
        if held:
            summary += f" {len(held)} not added yet, because {'it types or presses' if len(held) == 1 else 'they type or press'} keys: look at the steps first."
        return self._skill_reply(True, summary, counts=counts, held=held, errors=errors[:20])

    def clear_skills(self) -> dict[str, Any]:
        cleared = self._skills.clear()
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "cleared": cleared, "summary": f"Cleared {cleared} learned skills."}

    def delete_skill(self, skill_id: str) -> dict[str, Any]:
        skill = self._skills.get(skill_id)
        removed = self._skills.delete(skill_id)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": removed,
            "id": skill_id,
            "summary": f'Deleted "{skill.examplePrompt}".' if removed and skill else NO_SUCH_SKILL,
        }

    def _try_teach_shortcut(self, prompt: str) -> dict[str, Any] | None:
        m = _TEACH_SHORTCUT_RE.match(prompt.strip())
        if not m:
            return None
        trigger = m.group(1).strip()
        rhs = m.group(2).strip()
        single = parse_single_command(rhs)
        cmds = [single] if single is not None else parse_compound_commands(rhs)
        actions: list[dict[str, Any]] = []
        if cmds:
            for c in cmds:
                act = command_to_replayable_action(c)
                if act is None:
                    return None
                actions.append(act)
        else:
            matched = self._skills.match(rhs)
            if matched is None:
                return None
            actions = list(matched.actions)
        skill = self._skills.remember_shortcut(trigger, actions, example_prompt=trigger)
        if skill is None:
            return None
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "status": "completed",
            "summary": f'Saved shortcut "{trigger}" ({len(actions)} step{"s" if len(actions) != 1 else ""}).',
            "steps": [],
            "warnings": [],
            "suggestedActions": [],
            "tier": "learned",
            "learnedSkillId": skill.id,
        }

    # -- automations ------------------------------------------------------

    def _has_active_run(self) -> bool:
        try:
            return bool(self._coding.session_snapshot().get("activeRunIds"))
        except Exception:
            return False

    def _automation_response(self, ok: bool, summary: str, **extra: Any) -> dict[str, Any]:
        return {"contractVersion": CONTRACT_VERSION, "ok": ok, "summary": summary, **extra}

    def list_automations(self) -> dict[str, Any]:
        items = [automation_to_dict(a) for a in self.automations.store.all()]
        return self._automation_response(
            True,
            f"{len(items)} automation{'s' if len(items) != 1 else ''}.",
            count=len(items),
            paused=self.automations.paused,
            engineRunning=self.automations.started,
            runningId=self.automations.running_id,
            wantsIdle=self.automations.wants_idle(),
            idle=self.automations.idle_state["idle"],
            automations=items,
        )

    def create_automation(self, spec: dict[str, Any]) -> dict[str, Any]:
        text = str(spec.get("text") or "").strip()
        if text and not spec.get("trigger"):
            # Plain-language form ("every weekday at 9am open my mail"), used by the control panel.
            try:
                parsed = parse_automation_request(text)
            except AutomationError as exc:
                return self._automation_response(False, str(exc))
            if parsed is None:
                return self._automation_response(
                    False,
                    'Doji can\'t tell when to do that. Start with "Every weekday at 9", "Every 30 minutes", '
                    '"When Firefox opens" or "When a PDF lands in Downloads".',
                )
            spec = {**{k: v for k, v in spec.items() if k != "text"}, **parsed}
        try:
            a = self.automations.store.create(spec)
        except (AutomationError, TypeError, ValueError) as exc:
            return self._automation_response(False, str(exc))
        tier = self.predict_tier({"prompt": a.prompt})
        saved = f"Saved: {a.prompt}, {describe_trigger(a.trigger)}."
        if tier not in LOCAL_TIERS and a.budget != "allow_llm":
            saved += " It needs the agent, so allow that in the control panel, or it won't run."
        return self._automation_response(True, saved, automation=automation_to_dict(a), tier=tier)

    def delete_automation(self, automation_id: str) -> dict[str, Any]:
        a = self.automations.store.get(automation_id)
        removed = self.automations.store.delete(automation_id)
        return self._automation_response(removed, f'Deleted "{a.name}".' if removed and a else NO_SUCH_AUTOMATION, id=automation_id)

    def allow_agent(self, automation_id: str, allowed: bool) -> dict[str, Any]:
        a = self.automations.store.allow_agent(automation_id, allowed)
        if a is None:
            return self._automation_response(False, NO_SUCH_AUTOMATION, id=automation_id)
        return self._automation_response(True, "It may use the agent now." if allowed else "It runs without the agent now.", automation=automation_to_dict(a))

    def toggle_automation(self, automation_id: str, enabled: bool | None = None) -> dict[str, Any]:
        current = self.automations.store.get(automation_id)
        if current is None:
            return self._automation_response(False, NO_SUCH_AUTOMATION, id=automation_id)
        a = self.automations.store.set_enabled(automation_id, (not current.enabled) if enabled is None else bool(enabled))
        assert a is not None
        return self._automation_response(True, f"{'Enabled' if a.enabled else 'Disabled'} \"{a.name}\".", automation=automation_to_dict(a))

    def run_automation_now(self, automation_id: str) -> dict[str, Any]:
        result = self.automations.fire(automation_id, source="manual", manual=True)
        return {"contractVersion": CONTRACT_VERSION, **result}

    def report_idle(self, idle: bool, idle_seconds: float = 0.0) -> dict[str, Any]:
        queued = self.automations.set_idle(bool(idle), float(idle_seconds or 0.0))
        return self._automation_response(True, f"Idle={bool(idle)}; queued {queued}.", queued=queued, **self.automations.idle_state)

    def pause_automations(self, paused: bool | None = None) -> dict[str, Any]:
        self.automations.paused = (not self.automations.paused) if paused is None else bool(paused)
        return self._automation_response(True, "Automations paused." if self.automations.paused else "Automations resumed.", paused=self.automations.paused)

    def _try_create_automation(self, prompt: str) -> dict[str, Any] | None:
        try:
            parsed = parse_automation_request(prompt)
        except AutomationError:
            return None
        if parsed is None:
            return None
        created = self.create_automation(parsed)
        if not created.get("ok"):
            return self._plan_reply(False, created["summary"])
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "status": "completed",
            "summary": created["summary"],
            "steps": [],
            "warnings": [],
            "suggestedActions": [],
            "tier": "learned",
            "automationId": created["automation"]["id"],
        }

    def _run_coding(
        self,
        prompt: str,
        settings: Any,
        *,
        local_only: bool,
        selected_window: Any,
        cursor: Any,
        on_delta: Callable[[str], None] | None,
        screen_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        run = self.gate.current()
        if run is not None and (ended := run.cut_short()):
            # Stopped, or a step refused, during a built-in command or skill: don't let the agent carry on instead.
            return self._plan_reply(False, ended[1], status=ended[0])
        if local_only:
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "blocked",
                "summary": "This needs the agent, and this run may not use it.",
                "steps": [],
                "warnings": ["Local-only run: no LLM call was made."],
                "suggestedActions": [],
                "tier": "blocked",
            }
        selected_window = self._desktop.privacy.shared(selected_window)
        if screen_context is not None:
            return self._coding.run(
                prompt, settings=settings, selected_window=selected_window, cursor=cursor, on_delta=on_delta, screen_context=screen_context
            )
        return self._coding.run(prompt, settings=settings, selected_window=selected_window, cursor=cursor, on_delta=on_delta)

    def ensure_user_files(self) -> None:
        """Create ~/.config/doji/USER.md (Doji's memory) so the user can find and edit it."""
        self._coding.prompts.ensure_memory_file()

    def usage(self) -> dict[str, Any]:
        return {"contractVersion": CONTRACT_VERSION, **self._coding.usage_ledger.summary()}

    def refresh_usage(self) -> dict[str, Any]:
        """The same, after asking each plan Doji has used what it says now."""
        self._coding.refresh_plan_limits(self._settings.get())
        return self.usage()

    def reset_usage(self) -> dict[str, Any]:
        self._coding.usage_ledger.reset()
        return self.usage()

    def update_settings(self, patch: dict[str, Any]) -> None:
        before = self._settings.get().privateApp
        now = self._settings.update(patch).privateApp
        if now and now != before:
            # What the agent saw before stays out of what it sees from here on.
            self._coding.reset_sessions()
            self._desktop.screenshots.forget()
        self._desktop.cursor.emit("settings")  # the shell and the web page show them both

    def sessions(self) -> dict[str, Any]:
        with self._lock:
            snap = self._coding.session_snapshot()
            return {
                "contractVersion": CONTRACT_VERSION,
                "activeRun": snap["activeRun"],
                "activeRunIds": snap["activeRunIds"],
                "activeRuns": snap.get("activeRuns", []),
                "sessions": snap["sessions"],
                "recentRuns": list(self._history[-20:]),
            }

    def reset_sessions(self) -> dict[str, Any]:
        self._coding.reset_sessions()
        with self._lock:
            self._history.clear()
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "summary": "Started a new conversation."}

    def cancel(self, run_id: str | None = None) -> dict[str, Any]:
        """Stop one run by its runId, or everything Doji is doing when no id is given."""
        stopped = self.gate.stop(run_id or None)  # first: from here on no action starts
        stopped = self._coding.cancel_active(run_id or None) or stopped
        self._let_go()
        self._speech.stop()
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "cancelled": stopped,
            "summary": "Stopped." if stopped else "Nothing is running.",
        }

    def _let_go(self) -> None:
        """Release mouse buttons Doji is holding."""
        release = getattr(getattr(self._desktop, "input", None), "release_buttons", None)
        if callable(release):
            release()

    def pause(self) -> dict[str, Any]:
        paused = self.gate.pause()
        if paused:
            self._let_go()
        return {"contractVersion": CONTRACT_VERSION, "ok": paused, "summary": "Paused." if paused else "Nothing is running.", **self.gate.snapshot()}

    def resume(self) -> dict[str, Any]:
        resumed = self.gate.resume()
        return {"contractVersion": CONTRACT_VERSION, "ok": resumed, "summary": "Carrying on." if resumed else "Nothing is paused.", **self.gate.snapshot()}

    def next_step(self) -> dict[str, Any]:
        """A guide goes on without waiting for the user to do the step it shows."""
        going = self.gate.next_step()
        return {"contractVersion": CONTRACT_VERSION, "ok": going, "summary": "Next step." if going else "Doji isn't showing anything."}

    def hold(self, on: bool) -> dict[str, Any]:
        """The shell tells us while Doji's own text field has the keyboard (see RunGate.hold)."""
        self.gate.hold(on)
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "summary": "Waiting." if on else "Carrying on."}

    def state(self) -> dict[str, Any]:
        return {"contractVersion": CONTRACT_VERSION, "ok": True, **self.gate.snapshot()}

    # -- questions ------------------------------------------------------

    def answer(self, yes: bool, question_id: str = "") -> dict[str, Any]:
        """The user answered the question Doji is waiting for."""
        taken = self.gate.answer(yes, question_id)
        summary = ("Going on." if yes else "Cancelled.") if taken else "That question isn't open any more."
        return {"contractVersion": CONTRACT_VERSION, "ok": taken, "summary": summary}

    def ask_user(self, question: str, detail: str = "") -> dict[str, Any]:
        """For coding agents: the user's yes before something that can't be taken back."""
        if not question.strip():
            raise ValueError("Give a question for the user.")
        if blocked := self.actions.block_reason:
            return {"contractVersion": CONTRACT_VERSION, "ok": False, "blocked": True, "summary": blocked}
        answer, told = self.guard.ask_user(question, detail)
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "approved": answer == YES, "answer": answer, "summary": told}

    # -- action log / undo ----------------------------------------------

    def action_history(self, limit: int = 30) -> dict[str, Any]:
        groups = self.actions.groups(limit)
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "count": len(groups), "groups": groups}

    def undo(self, group_id: str | None = None) -> dict[str, Any]:
        result = self.actions.undo_group(group_id or None)
        return {
            "contractVersion": CONTRACT_VERSION,
            "status": "completed" if result["ok"] else "failed",
            "steps": [],
            "warnings": [],
            "suggestedActions": [],
            "tier": "instant",
            **result,
        }

    def clear_action_history(self) -> dict[str, Any]:
        self.actions.clear()
        if self._files is not None:
            self._files.forget()
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "summary": "Cleared the action history."}

    # -- plan preview ----------------------------------------------------

    @staticmethod
    def _describe_action(action: dict[str, Any], this_window: str = "") -> str:
        """One step as the plan card shows it. "this window" becomes the name of the window that is meant."""
        tool, args = str(action.get("tool") or "step"), dict(action.get("args") or {})
        key = str(args.get("key") or "").lower()
        if tool == "press_key" and args.get("window") == "browser" and key in _TAB_KEYS:
            return _TAB_KEYS[key]
        if this_window and "window" in args and str(args["window"]).lower() in _THIS_WINDOW:
            args["window"] = f"“{this_window}”"
            action = {"tool": tool, "args": args}
        return describe(action)

    def _undoable(self, action: dict[str, Any]) -> bool | None:
        """Whether Undo can take a step back; None when nothing is lost by it."""
        tool, args = str(action.get("tool") or ""), action.get("args") or {}
        if tool in _LOSES_NOTHING or (tool == "press_key" and str(args.get("key") or "").lower() in _KEYS_THAT_LOSE_NOTHING):
            return None
        if tool in ("drag", "resize", "set_window_frame"):
            try:  # a tiled window can't be put back among the others
                return bool(self._desktop.hyprland.resolve_window(str(args.get("window") or "")).get("floating"))
            except (LookupError, RuntimeError, OSError):
                return False
        return tool in UNDOABLE_TOOLS

    def _active_window(self) -> dict[str, Any]:
        try:
            return self._desktop.hyprland.resolve_window("")
        except (LookupError, RuntimeError, OSError):
            return {}

    def _plan_of(self, actions: list[dict[str, Any]], source: str, trigger: str = "", this_window: str = "") -> dict[str, Any]:
        steps = [
            {"text": self._describe_action(a, this_window), "tool": str(a.get("tool") or ""), "undoable": self._undoable(a)} for a in actions
        ]
        return {"source": source, "skillTrigger": trigger, "steps": steps}

    def _known_plan(self, prompt: str, this_window: str = "", skills: bool = True) -> dict[str, Any] | None:
        """The steps this prompt will take, when they are known without running anything.

        Mirrors run()'s order: pinned shortcuts, then built-in commands, then learned skills
        (which "ask about this" leaves out). Returns None for anything that goes to the coding agent
        (its steps aren't known yet) or that run() handles before routing (teaching a shortcut,
        creating an automation).
        """
        if _TEACH_SHORTCUT_RE.match(prompt):
            return None
        try:
            if parse_automation_request(prompt) is not None:
                return None
        except AutomationError:
            return None
        matched = self._skills.match(prompt) if skills else None
        if matched is not None and not matched.skill.pinned and needs_the_user(prompt):
            return None
        actions: list[dict[str, Any]] | None = None
        source = ""
        trigger = ""
        if matched is not None and matched.skill.pinned:
            actions, source, trigger = list(matched.actions), "learned", matched.skill.examplePrompt
        elif self._heuristic.can_handle_fast_path(prompt):
            single = parse_single_command(prompt)
            cmds = [single] if single is not None else (parse_compound_commands(prompt) or [])
            converted = [command_to_replayable_action(c) for c in cmds]
            if not cmds or any(a is None for a in converted):
                return None
            actions, source = [a for a in converted if a is not None], "instant"
        elif matched is not None:
            actions, source, trigger = list(matched.actions), "learned", matched.skill.examplePrompt
        return self._plan_of(actions, source, trigger, this_window) if actions else None

    def _wants_agent_plan(self, payload: dict[str, Any], prompt: str) -> bool:
        settings = self._settings.get()
        if not getattr(settings, "agentPlanPreview", False) or getattr(settings, "previewMode", "multi_step") == "off":
            return False
        if _TEACH_SHORTCUT_RE.match(prompt):
            return False
        try:
            if parse_automation_request(prompt) is not None:
                return False
        except AutomationError:
            return False
        # Only multi-step tasks: answers and quick one-offs don't act enough to be worth a plan.
        return self.predict_tier(payload) == "task"

    def _agent_plan(self, payload: dict[str, Any], prompt: str) -> dict[str, Any]:
        settings = self._settings.get()
        with self.actions.blocking("Planning only: Doji doesn't act until you approve the plan."):
            planned = self._coding.plan(prompt, settings, selected_window=payload.get("selectedWindow"), cursor=payload.get("cursor"))
        if not planned.get("ok"):
            reply = self._plan_reply(False, "Couldn't get a plan from the agent, so nothing ran. " + str(planned.get("summary") or "")[:300])
            reply["warnings"] = planned.get("warnings") or []
            return reply
        steps = planned["steps"]
        held = self._hold_plan(
            {**payload, "approvedPlan": [s["text"] + ("" if s["undoable"] is not False else " (can't undo)") for s in steps]},
            {"source": "agent", "skillTrigger": "", "steps": steps},
        )
        n = len(steps)
        held["summary"] = f"Here's the agent's plan ({n} step{'s' if n != 1 else ''}). Run it?"
        held["tier"] = "task"
        return held

    def _wants_preview(self, plan: dict[str, Any]) -> bool:
        mode = getattr(self._settings.get(), "previewMode", "multi_step")
        if mode == "always":
            return True
        if mode == "off":
            return False
        steps = plan["steps"]
        return len(steps) >= 2 or any(s["tool"] in PREVIEW_ALWAYS_TOOLS and s["undoable"] is not None for s in steps)

    def _hold_plan(self, payload: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        plan_id = uuid.uuid4().hex[:10]
        plan = {**plan, "id": plan_id, "expiresAt": now + PLAN_TTL_SECONDS, "prompt": str(payload.get("prompt") or "")}
        with self._plans_lock:
            self._expire_plans_locked(now)
            while len(self._pending_plans) >= MAX_PENDING_PLANS:
                oldest = min(self._pending_plans, key=lambda k: self._pending_plans[k]["createdAt"])
                del self._pending_plans[oldest]
            self._pending_plans[plan_id] = {
                "payload": {**payload, "preview": False}, "plan": plan, "window": self._active_window().get("windowID"), "createdAt": now,
            }
        n = len(plan["steps"])
        not_undoable = sum(1 for s in plan["steps"] if s["undoable"] is False)
        summary = f"Ready to run {n} step{'s' if n != 1 else ''}"
        if not_undoable:
            summary += f" ({not_undoable} can't be undone)"
        summary += ". Run it?"
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "status": "needs_confirmation",
            "summary": summary,
            "plan": plan,
            "steps": [],
            "warnings": [],
            "suggestedActions": [],
            "tier": plan["source"],
        }

    def _expire_plans_locked(self, now: float) -> None:
        for pid in [k for k, v in self._pending_plans.items() if v["plan"]["expiresAt"] <= now]:
            del self._pending_plans[pid]

    def _latest_plan_id(self) -> str | None:
        with self._plans_lock:
            self._expire_plans_locked(time.time())
            if not self._pending_plans:
                return None
            return max(self._pending_plans, key=lambda k: self._pending_plans[k]["createdAt"])

    def pending_plans(self) -> dict[str, Any]:
        with self._plans_lock:
            self._expire_plans_locked(time.time())
            plans = [v["plan"] for v in sorted(self._pending_plans.values(), key=lambda v: -v["createdAt"])]
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "count": len(plans), "plans": plans}

    def run_plan(self, plan_id: str | None, on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
        plan_id = plan_id or self._latest_plan_id()
        with self._plans_lock:
            self._expire_plans_locked(time.time())
            held = self._pending_plans.pop(plan_id, None) if plan_id else None
        if held is None:
            return self._plan_reply(False, "That plan expired or was already handled. Ask again to get a fresh one.")
        payload, exact = held["payload"], held["plan"]["source"] != "agent"
        if exact and held["window"] and held["window"] != self._active_window().get("windowID"):
            try:  # pressing Run moved the mouse, and the focus may have followed it
                self._desktop.hyprland.focus_window(held["window"])
            except (LookupError, RuntimeError, OSError):
                pass
        if payload.get("skillId"):
            return self.run_skill(str(payload["skillId"]), approved=True)
        return self._start(payload, on_delta, approved=exact)

    def cancel_plan(self, plan_id: str | None) -> dict[str, Any]:
        plan_id = plan_id or self._latest_plan_id()
        with self._plans_lock:
            held = self._pending_plans.pop(plan_id, None) if plan_id else None
        if held is None:
            return self._plan_reply(False, "No plan is waiting.")
        return self._plan_reply(True, "Cancelled. Nothing was changed.", status="cancelled")

    @staticmethod
    def _plan_reply(ok: bool, summary: str, status: str | None = None) -> dict[str, Any]:
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": ok,
            "status": status or ("completed" if ok else "failed"),
            "summary": summary,
            "steps": [],
            "warnings": [],
            "suggestedActions": [],
            "tier": "instant",
        }

    def run(self, payload: dict[str, Any], on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
        if payload.get("planId"):
            # Run (stream) a previewed plan: the shell's Run button goes through /v1/agent/ask.
            return self.run_plan(str(payload["planId"]), on_delta)
        prompt = str(payload.get("prompt") or "").strip()
        about_this = bool(payload.get("contextId"))
        attended = not payload.get("unattended") and not about_this
        if attended and _UNDO_RE.match(in_english(prompt)):
            return self.undo()
        if attended and self.watcher is not None and (watch_cmd := parse_watch_command(prompt)) is not None:
            action, args = watch_cmd
            if action == "start":
                res = self.watcher.start(
                    window=payload.get("selectedWindow"),
                    output_path=args.get("outputPath"),
                    slides_only=bool(args.get("slidesOnly", False)),
                )
            elif action == "stop":
                res = self.watcher.stop()
            else:
                snap = self.watcher.status()
                if snap.get("active"):
                    res = {**snap, "summary": f"Watching '{snap.get('title')}' ({snap.get('slideCount', 0)} slides, {snap.get('transcriptCount', 0)} transcript segments, saving to {snap.get('outputPath')})."}
                else:
                    res = {**snap, "summary": "Doji isn't watching anything right now."}
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": bool(res.get("ok", True)),
                "status": "completed" if res.get("ok", True) else "failed",
                "summary": str(res.get("summary") or ""),
                "tier": "instant",
                "steps": [],
                "warnings": [],
                "suggestedActions": [],
                "watch": res,
            }
        means, waiting = self._meaning(prompt) if attended else ("", None)
        if means == "stop":
            return self._plan_reply(True, self.cancel()["summary"], status="stopped")
        if means == "resume":
            return self._plan_reply(True, self.resume()["summary"])
        if means == "next":
            return self._plan_reply(True, self.next_step()["summary"])
        if waiting is not None:  # a typed "yes" or "no" answers the question or the plan that waits for one
            kind, which = waiting
            if kind == "question":
                answered = self.answer(means == "yes", which)
                return self._plan_reply(answered["ok"], answered["summary"])
            return self.run_plan(which, on_delta) if means == "yes" else self.cancel_plan(which)
        if payload.get("preview") and not payload.get("unattended") and payload.get("mode") is None and prompt and not payload.get("approvedPlan"):
            # "this window" is pinned to the window that is meant now: it may lose the focus while the card is open.
            context = self.screen.get(str(payload["contextId"])) if about_this else None
            with self._desktop.privacy.for_doji():
                this = (context or {}).get("window") or (self._window_of(payload.get("selectedWindow")) or self._active_window())
            plan = self._known_plan(prompt, str(this.get("title") or ""), skills=not about_this)
            if plan is not None and self._wants_preview(plan):
                return self._hold_plan({**payload, "selectedWindow": payload.get("selectedWindow") or this.get("windowID")}, plan)
            if plan is None and attended and self._wants_agent_plan(payload, prompt):
                return self._agent_plan(payload, prompt)
        return self._start(payload, on_delta)

    def _meaning(self, words: str) -> tuple[str, tuple[str, str] | None]:
        """What a few words mean right now: "yes" or "no" and what they answer, "stop", "resume", "next", or nothing special."""
        question = self.gate.question
        waiting = ("question", question.id) if question is not None else ("plan", plan) if (plan := self._latest_plan_id()) else None
        if waiting is not None:
            yes = yes_or_no(words, question.yes if question is not None else "Run")
            return ("", None) if yes is None else ("yes" if yes else "no", waiting)
        if self.gate.paused and says_go_on(words):
            return "resume", None
        if self.gate.showing and says_next(words):
            return "next", None
        return ("stop" if self.gate.busy and says_stop(words) else "", None)

    def meaning_of(self, words: str) -> str:
        """"yes", "no", "stop", "resume" or "next" when that is what the user just said to Doji, else ""."""
        return self._meaning(words)[0]

    def _window_of(self, ref: Any) -> dict[str, Any] | None:
        try:
            return self._desktop.hyprland.resolve_window(str(ref)) if ref else None
        except (LookupError, RuntimeError, OSError):
            return None

    def _start(self, payload: dict[str, Any], on_delta: Callable[[str], None] | None = None, *, approved: bool = False) -> dict[str, Any]:
        """Carry a request out. `approved` means the user has seen these exact steps on the plan card."""
        prompt = str(payload.get("prompt") or "").strip()
        source = "automation" if payload.get("automationId") else "run"
        group = self.actions.begin_group(prompt or "ask about this", source)
        try:
            with self.gate.run(prompt or "About this window", unattended=bool(payload.get("unattended")), approved=approved) as current:
                response = self._run_payload(payload, on_delta)
        finally:
            summary = self.actions.group_summary(group)
            self.actions.end_group(group)
        if current.stopped and not response.get("ok"):
            done = summary["actions"] if summary else 0
            response["status"] = "stopped"
            response["summary"] = f"Stopped after {done} step{'s' if done != 1 else ''}." if done else "Stopped."
        if summary and summary["actions"]:
            response["actionGroupId"] = summary["groupId"]
            response["undoable"] = summary["undoable"]
            if summary["undoable"] and not payload.get("unattended"):
                response["suggestedActions"] = [UNDO_SUGGESTION, *(response.get("suggestedActions") or [])]
        return response

    def _run_payload(self, payload: dict[str, Any], on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
        prompt = str(payload.get("prompt") or "").strip()
        context_id = str(payload.get("contextId") or "").strip()
        screen_ctx = self.screen.get(context_id) if context_id else None
        if screen_ctx is not None and not prompt:
            prompt = default_question(screen_ctx)
        if not prompt:
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "failed",
                "summary": "Type what Doji should do.",
                "steps": [],
                "warnings": ["The agent prompt was empty."],
                "suggestedActions": [],
            }

        selected_window = payload.get("selectedWindow")
        if screen_ctx is not None and (screen_ctx.get("window") or {}).get("windowID"):
            # "this" means the window the user was looking at when they pressed the hotkey.
            selected_window = screen_ctx["window"]["windowID"]
        cursor = payload.get("cursor")
        mode_override = payload.get("mode")
        settings = self._settings.get()
        effective_mode = str(mode_override or settings.backend)
        unattended = bool(payload.get("unattended"))
        local_only = bool(payload.get("localOnly"))
        if unattended and settings.safetyMode != "confirm_destructive":
            # Nobody is watching an unattended run, so destructive steps must stop rather than proceed.
            settings.safetyMode = "confirm_destructive"

        started_at = time.time()
        t0 = time.perf_counter()
        response: dict[str, Any]

        taught_direct = False
        if mode_override is None and not unattended and screen_ctx is None and (taught := self._try_create_automation(prompt)) is not None:
            response = taught
            taught_direct = True
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            response["timings"] = {"learnedSkillMs": ms, "totalMs": ms}
        elif mode_override is None and not unattended and screen_ctx is None and (taught := self._try_teach_shortcut(prompt)) is not None:
            response = taught
            taught_direct = True
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            response["timings"] = {"learnedSkillMs": ms, "totalMs": ms}
        elif effective_mode == "instant":
            response = self._heuristic.run(prompt, selected_window=selected_window, cursor=cursor)
            response["tier"] = "instant"
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            response["timings"] = {"fastPathMs": ms, "totalMs": ms}
        elif screen_ctx is not None and mode_override is None:
            # Asking about a captured screen: plain commands ("close this") still take the fast path;
            # everything else goes to the agent with the capture. Learned skills are skipped, since
            # a recipe for "summarize this" would replay without the context it needs.
            fast = self._heuristic.run(prompt, selected_window=selected_window, cursor=cursor) if self._heuristic.can_handle_fast_path(prompt) else None
            if fast is not None and fast.get("ok"):
                response = fast
                response["tier"] = "instant"
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                response["timings"] = {"fastPathMs": ms, "totalMs": ms}
            else:
                response = self._run_coding(
                    prompt, settings, local_only=local_only, selected_window=selected_window, cursor=cursor, on_delta=on_delta, screen_context=screen_ctx
                )
        elif mode_override is None and (matched_skill := self._skills.match(prompt)) is not None and matched_skill.skill.pinned:
            # Explicit user-pinned shortcuts take precedence over generic heuristics.
            replayed = self._skills.replay(matched_skill, self._desktop, cursor=cursor)
            if replayed.get("ok"):
                response = replayed
                response["tier"] = "learned"
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                response["timings"] = {"learnedSkillMs": ms, "totalMs": ms}
            else:
                response = self._run_coding(prompt, settings, local_only=local_only, selected_window=selected_window, cursor=cursor, on_delta=on_delta)
        elif mode_override is None and self._heuristic.can_handle_fast_path(prompt):
            fast = self._heuristic.run(prompt, selected_window=selected_window, cursor=cursor)
            if fast.get("ok") or fast.pop("final", False):
                response = fast
                response["tier"] = "instant"
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                response["timings"] = {"fastPathMs": ms, "totalMs": ms}
            else:
                # Fall back to coding agent for recovery
                response = self._run_coding(prompt, settings, local_only=local_only, selected_window=selected_window, cursor=cursor, on_delta=on_delta)
                response["warnings"] = [
                    "Fast path could not complete the step; delegated to coding agent.",
                    *(response.get("warnings") or []),
                ]
        elif mode_override is None and not needs_the_user(prompt) and (matched_skill := self._skills.match(prompt)) is not None:
            replayed = self._skills.replay(matched_skill, self._desktop, cursor=cursor)
            if replayed.get("ok"):
                response = replayed
                response["tier"] = "learned"
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                response["timings"] = {"learnedSkillMs": ms, "totalMs": ms}
            else:
                # Self-heal: if replayed recipe failed, fall back to coding agent (which can learn a fresh recipe).
                response = self._run_coding(prompt, settings, local_only=local_only, selected_window=selected_window, cursor=cursor, on_delta=on_delta)
                response["warnings"] = [
                    "Learned skill could not replay cleanly; re-solved with coding agent.",
                    *(response.get("warnings") or []),
                ]
                if response.get("ok") and response.get("steps"):
                    learned = self._skills.learn(prompt, response["steps"], summary=str(response.get("summary") or ""))
                    if learned is not None:
                        response["learnedSkillId"] = learned.id
        else:
            if mode_override == "api":
                settings.backend = "api"
            elif mode_override in ("claude", "agy", "codex", "opencode"):
                settings.backend = "coding_agent"
                settings.use_only(mode_override)
            agent_prompt = prompt
            approved = [str(x) for x in (payload.get("approvedPlan") or []) if str(x).strip()]
            if approved:
                # The user reviewed the agent's own plan; hold it to that plan.
                agent_prompt = (
                    f"{prompt}\n\nThe user reviewed and approved this plan. Carry it out. If the screen turns out "
                    "different, adapt the steps to reach the same result, but don't do anything the plan doesn't cover; "
                    "stop and explain instead.\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(approved, 1))
                )
            response = self._run_coding(agent_prompt, settings, local_only=local_only, selected_window=selected_window, cursor=cursor, on_delta=on_delta)
            if response.get("ok") and response.get("steps") and not response.get("withUser"):
                learned = self._skills.learn(prompt, response["steps"], summary=str(response.get("summary") or ""))
                if learned is not None:
                    response["learnedSkillId"] = learned.id

        if context_id and screen_ctx is None:
            response["warnings"] = ["The screen capture had expired, so Doji answered without it.", *(response.get("warnings") or [])]

        # Enrich with follow-up suggestions
        response["suggestedActions"] = []
        if settings.nextMoves:
            try:
                frontmost = self._desktop.list_apps().get("frontmostApp")
            except Exception:
                frontmost = None
            response["suggestedActions"] = suggest_follow_ups(prompt, response, frontmost_app=frontmost)
        response["promptKind"] = classify_prompt(prompt)

        # Direct returns (like teaching a shortcut) bypass CursorHub.finish_run,
        # so narrate their summary here when voice output is enabled.
        if taught_direct and response.get("ok") and settings.voiceMode != "off" and response.get("summary"):
            self._speech.speak(
                response["summary"],
                engine=settings.ttsEngine,
                voice=settings.ttsVoice,
                speed=settings.ttsSpeed,
                is_action=False,
            )

        # A notification after a long task, in case the user went on with something else. Not when
        # they stopped it themselves.
        elapsed_s = time.time() - started_at
        stopped = response.get("status") in ("stopped", "cancelled")
        if elapsed_s >= LONG_RUN_NOTIFY_SECONDS and response.get("summary") and not unattended and not stopped:
            # Unattended (automation) runs are reported by the automation engine instead.
            ok_flag = bool(response.get("ok"))
            notify_desktop(
                "Doji finished" if ok_flag else "Doji couldn't finish",
                str(response["summary"]),
                urgency="normal" if ok_flag else "critical",
            )

        # Record in session history
        with self._lock:
            self._history.append(
                {
                    "timestamp": started_at,
                    "durationMs": round(elapsed_s * 1000.0, 1),
                    "prompt": prompt,
                    "ok": bool(response.get("ok")),
                    "status": response.get("status"),
                    "summary": str(response.get("summary") or "")[:600],
                    "stepCount": len(response.get("steps") or []),
                    "tier": response.get("tier"),
                    "timings": response.get("timings") or {},
                    **({"automationId": payload.get("automationId")} if payload.get("automationId") else {}),
                    **({"screenContext": True} if screen_ctx is not None else {}),
                }
            )
            if len(self._history) > 50:
                self._history = self._history[-50:]

        return response
