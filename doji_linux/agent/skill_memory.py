"""Self-learning procedural skill memory (v2) for Doji.

Records successful desktop tool recipes (exact, canonical intent, typed parameterized
templates, and cross-run auto-generalized patterns) to ~/.config/doji/learned_skills.json
so repeated or similar tasks replay locally in <30 ms without an LLM call — online or offline.

A replay doesn't look at the screen. So Doji learns by itself only what right_every_time() lets
through; pinned skills, which the user wrote or chose, may use every replayable tool.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..branding import CONTRACT_VERSION, learned_skills_path
from ..desktop_service import DesktopService
from ..linux.hyprland import names_app
from .classifier import action_clauses, is_desktop_observation_prompt, is_follow_up_reply, strip_wake_prefix
from .filipino import in_english

# Safe, deterministic desktop actions that can be replayed directly without an LLM.
REPLAYABLE_TOOLS: frozenset[str] = frozenset(
    {
        "open_app",
        "open_file",
        "open_url",
        "search_web",
        "search_site",
        "play_youtube",
        "omarchy_action",
        "volume_control",
        "music_control",
        "switch_workspace",
        "move_to_workspace",
        "toggle_fullscreen",
        "close_window",
        "highlight_window",
        "fetch_window",
        "press_key",
        "type_text",
        "clear_and_type",
        "find_in_app",
        "type_in_terminal",
        "scroll",
        "set_window_frame",
        "drag",
        "resize",
        "set_clipboard",
    }
)

# What these do is the same whatever is on the screen. Keys, typing and scrolling go to the window in front, and
# text was written for one occasion.
LEARNABLE_TOOLS: frozenset[str] = REPLAYABLE_TOOLS - {
    "press_key", "type_text", "clear_and_type", "find_in_app", "type_in_terminal", "scroll", "set_clipboard",
}

# Observation tools and transient waits are stripped when distilling a replayable recipe.
OBSERVATION_TOOLS: frozenset[str] = frozenset(
    {"observe_desktop", "get_window_state", "list_apps", "list_windows", "screenshot_screen", "get_clipboard", "wait"}
)

MAX_LEARNED_SKILLS = 120
MAX_STEPS_PER_SKILL = 6

_CURL_ENDPOINT_RE = re.compile(r"https?://(?:127\.0\.0\.1|localhost):\d+/v1/([a-zA-Z0-9_]+)")
_SLOT_SKIP_VALUES = frozenset(
    {"true", "false", "up", "down", "left", "right", "on", "off", "in", "to", "a", "an", "the", "of", "for", "at"}
)
_FILLER_TOKENS = frozenset(
    {"the", "a", "an", "bit", "little", "slightly", "enough", "just", "some", "my", "right", "now", "please", "pls", "kindly"}
)
_SETUP_ONLY_TOOLS = frozenset({"open_app", "open_url"})
_PAGES = frozenset({"open_url", "open_file", "search_web", "search_site"})
_CONTEXT_PRONOUN_RE = re.compile(r"\b(?:it|that|this|them|that one|this one|the other one)\b")
_WINDOW_ID_RE = re.compile(r"hypr:([^:]+):\d+:[0-9a-fx]+", re.IGNORECASE)
# The user wants to be told something. Repeating the steps would open the page and say nothing.
_WANTS_ANSWER_RE = re.compile(
    r"^(?:what|which|who|whose|where|when|why|how|is|are|was|were|does|did|list|read|check|compare|count|explain|summari[sz]e|translate)\b"
    r"|\b(?:tell me|let me know|list me|work out|calculate|how (?:much|many|long|far)|what (?:is|are|s)|"
    r"ano|anong|sino|saan|nasaan|kailan|bakit|paano|ilan|ilang|magkano|alin|aling)\b"
)


def portable_action(action: dict[str, Any]) -> dict[str, Any]:
    """The step with the app's name in place of one window's id, which is gone when the window is closed."""
    args = dict(action.get("args") or {})
    if one_window := _WINDOW_ID_RE.fullmatch(str(args.get("window") or "")):
        args["window"] = one_window.group(1)
    return {"tool": action.get("tool"), "args": args}


def right_every_time(request: str, actions: list[dict[str, Any]]) -> bool:
    """Whether the request alone says all that these steps need, so they are right the next time too."""
    numbers = re.findall(r"\d+", in_english(request))
    for action in actions:
        args = action.get("args") or {}
        window, workspace = str(args.get("window") or ""), str(args.get("workspace") or "")
        if action.get("tool") not in LEARNABLE_TOOLS or (window and not names_app(request, window)):
            return False
        if workspace.isdigit() and workspace not in numbers:
            return False  # "put it here" meant the workspace of that moment
    return not _WANTS_ANSWER_RE.search(normalize_skill_prompt(request))


def _told_something(summary: str, request: str, actions: list[dict[str, Any]]) -> bool:
    """Whether the agent read something on a page it opened: its last words say more than that it is done."""
    if not any(a["tool"] in _PAGES for a in actions):
        return False
    known = set(re.findall(r"\d+", request + json.dumps(actions)))
    return len(summary) > 200 or "\n" in summary.strip() or any(n not in known for n in re.findall(r"\d+", summary))


def normalize_skill_prompt(prompt: str) -> str:
    """Canonical lowercase form used as exact-match key and template base."""
    text = strip_wake_prefix(prompt)
    text = re.sub(r"^(?:please|pls|kindly)\s+", "", text)
    text = re.sub(r"\s+(?:for me|please|pls)$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def canonical_intent_key(prompt: str) -> str:
    """Filler-insensitive intent signature so minor phrasing tweaks still hit learned skills.

    Example: 'can you increase the volume a bit enough' -> 'increase volume'
             'increase volume a little'                 -> 'increase volume'
    """
    norm = normalize_skill_prompt(prompt)
    if not norm:
        return ""
    tokens = [tok for tok in norm.split() if tok not in _FILLER_TOKENS]
    # Keep at least 2 meaningful tokens so we never collapse distinct prompts into 1 generic word.
    if len(tokens) < 2:
        return norm
    return " ".join(tokens)


def extract_curl_doji_action(command_line: str) -> tuple[str, dict[str, Any]] | None:
    """If a shell command is a curl POST to Doji's own /v1/<tool>, return (tool, args_dict)."""
    if not command_line or "curl" not in command_line:
        return None
    m = _CURL_ENDPOINT_RE.search(command_line)
    if not m:
        return None
    tool = m.group(1)
    if tool not in REPLAYABLE_TOOLS:
        return None
    try:
        tokens = shlex.split(command_line)
    except ValueError:
        return None
    body_str = "{}"
    for i, tok in enumerate(tokens):
        if tok in ("-d", "--data", "--data-raw", "--data-binary") and i + 1 < len(tokens):
            body_str = tokens[i + 1]
            break
        if tok.startswith("-d") and len(tok) > 2:
            body_str = tok[2:]
            break
    try:
        args = json.loads(body_str)
    except json.JSONDecodeError:
        return None
    if not isinstance(args, dict):
        return None
    return tool, args


def extract_replayable_actions(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Distill recorded run steps into a clean list of replayable {'tool': ..., 'args': ...} actions."""
    actions: list[dict[str, Any]] = []
    for step in steps or []:
        if not isinstance(step, dict) or step.get("ok") is False:
            continue
        if step.get("asked"):
            return []  # the user's yes was for that one time
        tool = str(step.get("tool") or "").split("__")[-1]
        if tool in OBSERVATION_TOOLS:
            continue

        # Direct Doji MCP tool call with structured args
        if tool in REPLAYABLE_TOOLS:
            raw_args = step.get("args")
            if isinstance(raw_args, dict):
                args = dict(raw_args)
            else:
                req = step.get("request")
                if isinstance(req, str) and req.strip().startswith("{"):
                    try:
                        parsed = json.loads(req)
                        args = parsed if isinstance(parsed, dict) else {}
                    except json.JSONDecodeError:
                        args = {}
                else:
                    args = {}
            actions.append({"tool": tool, "args": args})
            continue

        # Shell command calling Doji's local HTTP API via curl (e.g. from agy)
        if tool in ("run_command", "Bash", "bash", "shell"):
            cmd = ""
            raw_args = step.get("args")
            if isinstance(raw_args, dict):
                cmd = str(raw_args.get("CommandLine") or raw_args.get("command") or "")
            elif isinstance(step.get("request"), str):
                cmd = step["request"]
            parsed = extract_curl_doji_action(cmd)
            if parsed is not None:
                actions.append({"tool": parsed[0], "args": parsed[1]})
            else:
                # Non-Doji arbitrary shell command: do not record a partial/incomplete desktop recipe.
                return []
        else:
            # Unknown or non-replayable tool (e.g. click by pixel coords, file edit): skip learning.
            return []

    if not actions or len(actions) > MAX_STEPS_PER_SKILL:
        return []
    return [portable_action(a) for a in actions]


def _coerce_slot_value(raw: str, kind: str) -> Any:
    if kind == "int":
        return int(raw)
    if kind == "float":
        return float(raw)
    return raw


def _build_template(
    norm_prompt: str, actions: list[dict[str, Any]]
) -> tuple[str | None, list[dict[str, Any]] | None, dict[str, str]]:
    """Derive a typed parameterized template from string AND numeric/1-char argument values."""
    candidates: list[tuple[str, str]] = []  # (value_text, type_name)
    for act in actions:
        for val in (act.get("args") or {}).values():
            if isinstance(val, bool) or val is None:
                continue
            if isinstance(val, int):
                sval = str(val)
                if sval != norm_prompt:
                    candidates.append((sval, "int"))
            elif isinstance(val, float):
                sval = str(int(val)) if val.is_integer() else str(val)
                if sval != norm_prompt:
                    candidates.append((sval, "float"))
            elif isinstance(val, str):
                v = re.sub(r"\s+", " ", val.strip().lower())
                if v and v not in _SLOT_SKIP_VALUES and v != norm_prompt:
                    # Allow 1-char values if alphanumeric (e.g. workspace "1"), otherwise len >= 2.
                    if len(v) >= 2 or v.isdigit():
                        candidates.append((v, "str"))
    if not candidates:
        return None, None, {}

    # Deduplicate (keep longest values first; prefer int/float over str for identical text).
    dedup: dict[str, str] = {}
    for sval, kind in candidates:
        if sval not in dedup or kind in ("int", "float"):
            dedup[sval] = kind
    unique = sorted(dedup.items(), key=lambda item: len(item[0]), reverse=True)[:2]

    pattern = norm_prompt
    replacements: list[tuple[str, str, str]] = []  # (raw_val, slot_token, kind)
    slot_types: dict[str, str] = {}
    for sval, kind in unique:
        slot_name = f"arg{len(replacements)}"
        slot_tok = f"{{{slot_name}}}"
        pat_re = re.compile(r"(?<!\w)" + re.escape(sval) + r"(?!\w)")
        if pat_re.search(pattern):
            pattern = pat_re.sub(slot_tok, pattern, count=1)
            replacements.append((sval, slot_tok, kind))
            slot_types[slot_name] = kind

    if not replacements:
        return None, None, {}

    if "} {" in pattern:
        return None, None, {}  # nothing says where the first one ends: "find in my documents the invoice"

    # Require at least 2 anchor words so templates don't over-match unrelated prompts.
    anchors = re.sub(r"\{arg\d+\}", "", pattern).strip()
    if len(anchors.split()) < 2:
        return None, None, {}

    templated_actions: list[dict[str, Any]] = []
    for act in actions:
        new_args: dict[str, Any] = {}
        for k, v in (act.get("args") or {}).items():
            if isinstance(v, bool) or v is None:
                new_args[k] = v
            elif isinstance(v, (int, float)):
                sv = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
                replaced: Any = v
                for raw_val, slot_tok, _ in replacements:
                    if sv == raw_val:
                        replaced = slot_tok
                        break
                new_args[k] = replaced
            elif isinstance(v, str):
                nv = v
                for raw_val, slot_tok, _ in replacements:
                    nv = re.sub(r"(?<!\w)" + re.escape(raw_val) + r"(?!\w)", slot_tok, nv, flags=re.IGNORECASE)
                new_args[k] = nv
            else:
                new_args[k] = v
        templated_actions.append({"tool": act["tool"], "args": new_args})

    return pattern, templated_actions, slot_types


def _auto_generalize_pair(
    prompt_a: str,
    actions_a: list[dict[str, Any]],
    prompt_b: str,
    actions_b: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]] | None, dict[str, str]]:
    """Auto-learn a template by diffing two prompts that executed the exact same tool sequence."""
    if len(actions_a) != len(actions_b):
        return None, None, {}
    if [a["tool"] for a in actions_a] != [b["tool"] for b in actions_b]:
        return None, None, {}

    toks_a = prompt_a.split()
    toks_b = prompt_b.split()
    if not toks_a or not toks_b:
        return None, None, {}

    # Find common prefix and suffix tokens.
    pref = 0
    while pref < min(len(toks_a), len(toks_b)) and toks_a[pref] == toks_b[pref]:
        pref += 1
    suff = 0
    while suff < min(len(toks_a) - pref, len(toks_b) - pref) and toks_a[len(toks_a) - 1 - suff] == toks_b[len(toks_b) - 1 - suff]:
        suff += 1

    # Must have at least 2 anchor words shared and a single differing span in both prompts.
    if pref + suff < 2:
        return None, None, {}
    span_a = " ".join(toks_a[pref : len(toks_a) - suff])
    span_b = " ".join(toks_b[pref : len(toks_b) - suff])
    if not span_a or not span_b or span_a == span_b:
        return None, None, {}

    # Verify the differing arg values across actions correspond cleanly to span_a vs span_b.
    templated_actions: list[dict[str, Any]] = []
    slot_kind = "str"
    matched_any = False
    for act_a, act_b in zip(actions_a, actions_b):
        args_a = act_a.get("args") or {}
        args_b = act_b.get("args") or {}
        if set(args_a.keys()) != set(args_b.keys()):
            return None, None, {}
        new_args: dict[str, Any] = {}
        for k in args_a:
            va, vb = args_a[k], args_b[k]
            if va == vb:
                new_args[k] = va
            elif isinstance(va, int) and isinstance(vb, int) and str(va) == span_a and str(vb) == span_b:
                new_args[k] = "{arg0}"
                slot_kind = "int"
                matched_any = True
            elif isinstance(va, str) and isinstance(vb, str) and span_a in va.lower() and span_b in vb.lower():
                replaced_a = re.sub(re.escape(span_a), "{arg0}", va, flags=re.IGNORECASE)
                replaced_b = re.sub(re.escape(span_b), "{arg0}", vb, flags=re.IGNORECASE)
                if replaced_a.lower() != replaced_b.lower():
                    return None, None, {}
                new_args[k] = replaced_a
                matched_any = True
            else:
                return None, None, {}
        templated_actions.append({"tool": act_a["tool"], "args": new_args})

    if not matched_any:
        return None, None, {}

    prefix_part = " ".join(toks_a[:pref])
    suffix_part = " ".join(toks_a[len(toks_a) - suff :]) if suff else ""
    parts = [p for p in (prefix_part, "{arg0}", suffix_part) if p]
    return " ".join(parts), templated_actions, {"arg0": slot_kind}


@dataclass
class LearnedSkill:
    id: str
    promptKey: str
    examplePrompt: str
    actions: list[dict[str, Any]]
    intentKey: str = ""
    templatePattern: str | None = None
    templateActions: list[dict[str, Any]] | None = None
    slotTypes: dict[str, str] = field(default_factory=dict)
    pinned: bool = False
    hitCount: int = 0
    createdAt: float = field(default_factory=time.time)
    lastUsedAt: float = field(default_factory=time.time)


@dataclass
class SkillMatch:
    skill: LearnedSkill
    actions: list[dict[str, Any]]
    matchType: str  # "exact" | "intent" | "template"


class SkillMemory:
    """Thread-safe JSON-backed procedural skill store for Doji."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or learned_skills_path()
        self._lock = threading.RLock()
        self._skills: list[LearnedSkill] = self._load()

    def _load(self) -> list[LearnedSkill]:
        if not self._path.exists():
            return []
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return []
        if not isinstance(raw, list):
            return []
        loaded: list[LearnedSkill] = []
        upgraded = False
        for item in raw:
            if not isinstance(item, dict) or not item.get("promptKey") or not item.get("actions"):
                continue
            pkey = str(item["promptKey"])
            actions = [portable_action(a) for a in item["actions"] if isinstance(a, dict)]
            tpl_pat = item.get("templatePattern")
            tpl_act = [portable_action(a) for a in item.get("templateActions") or [] if isinstance(a, dict)] or None
            slot_types = dict(item.get("slotTypes") or {})
            intent_key = str(item.get("intentKey") or canonical_intent_key(pkey))
            # Auto-upgrade older v1 entries (e.g. numeric args like workspace=1) on load.
            if not tpl_pat or "} {" in tpl_pat:
                tpl_pat, tpl_act, slot_types = _build_template(pkey, actions)
                if tpl_pat:
                    upgraded = True
            loaded.append(
                LearnedSkill(
                    id=str(item.get("id") or uuid.uuid4().hex[:10]),
                    promptKey=pkey,
                    examplePrompt=str(item.get("examplePrompt") or pkey),
                    actions=actions,
                    intentKey=intent_key,
                    templatePattern=tpl_pat,
                    templateActions=tpl_act,
                    slotTypes=slot_types,
                    pinned=bool(item.get("pinned", False)),
                    hitCount=int(item.get("hitCount") or 0),
                    createdAt=float(item.get("createdAt") or time.time()),
                    lastUsedAt=float(item.get("lastUsedAt") or time.time()),
                )
            )
        loaded = loaded[:MAX_LEARNED_SKILLS]
        if upgraded:
            self._skills = loaded
            try:
                self._save_locked()
            except Exception:
                pass
        return loaded

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps([asdict(s) for s in self._skills], indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def list_skills(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(s) for s in self._skills]

    def delete(self, skill_id: str) -> bool:
        with self._lock:
            before = len(self._skills)
            self._skills = [s for s in self._skills if s.id != skill_id]
            if len(self._skills) != before:
                self._save_locked()
                return True
            return False

    def clear(self) -> int:
        with self._lock:
            count = len(self._skills)
            self._skills.clear()
            self._save_locked()
            return count

    def remember_shortcut(self, trigger: str, actions: list[dict[str, Any]], *, example_prompt: str | None = None) -> LearnedSkill | None:
        """Explicitly pin a user-defined multi-step shortcut routine."""
        key = normalize_skill_prompt(trigger)
        if not key or not actions or len(actions) > MAX_STEPS_PER_SKILL:
            return None
        actions = [portable_action(a) for a in actions]
        tpl_pat, tpl_act, slot_types = _build_template(key, actions)
        intent_key = canonical_intent_key(key)
        now = time.time()
        with self._lock:
            for existing in self._skills:
                if existing.promptKey == key:
                    existing.actions = actions
                    existing.examplePrompt = example_prompt or trigger.strip()
                    existing.intentKey = intent_key
                    existing.templatePattern = tpl_pat
                    existing.templateActions = tpl_act
                    existing.slotTypes = slot_types
                    existing.pinned = True
                    existing.lastUsedAt = now
                    self._save_locked()
                    return existing
            skill = LearnedSkill(
                id=uuid.uuid4().hex[:10],
                promptKey=key,
                examplePrompt=example_prompt or trigger.strip(),
                actions=actions,
                intentKey=intent_key,
                templatePattern=tpl_pat,
                templateActions=tpl_act,
                slotTypes=slot_types,
                pinned=True,
                hitCount=0,
                createdAt=now,
                lastUsedAt=now,
            )
            self._skills.insert(0, skill)
            self._save_locked()
            return skill

    # -- editing (skill editor) ---------------------------------------------

    def get(self, skill_id: str) -> LearnedSkill | None:
        with self._lock:
            for s in self._skills:
                if s.id == skill_id:
                    return LearnedSkill(**asdict(s))
        return None

    def update(
        self,
        skill_id: str,
        *,
        trigger: str | None = None,
        actions: list[dict[str, Any]] | None = None,
        pinned: bool | None = None,
    ) -> LearnedSkill:
        """Edit a skill's trigger phrase, steps or pin. Matching keys and templates are rebuilt.

        Raises KeyError for an unknown id and ValueError for an invalid edit.
        """
        with self._lock:
            skill = next((s for s in self._skills if s.id == skill_id), None)
            if skill is None:
                raise KeyError(skill_id)
            new_key = skill.promptKey
            if trigger is not None:
                new_key = normalize_skill_prompt(trigger)
                if not new_key:
                    raise ValueError("The trigger phrase is empty.")
                if any(o.promptKey == new_key and o.id != skill_id for o in self._skills):
                    raise ValueError(f'Another skill already uses "{trigger.strip()}".')
            new_actions = skill.actions if actions is None else [portable_action(a) for a in actions]
            if not new_actions or len(new_actions) > MAX_STEPS_PER_SKILL:
                raise ValueError(f"A skill needs 1 to {MAX_STEPS_PER_SKILL} steps.")
            if any(str(a.get("tool")) not in REPLAYABLE_TOOLS for a in new_actions):
                raise ValueError("A step uses a tool skills can't replay.")
            if trigger is not None or actions is not None:
                skill.promptKey = new_key
                if trigger is not None:
                    skill.examplePrompt = trigger.strip()
                skill.actions = new_actions
                skill.intentKey = canonical_intent_key(new_key)
                skill.templatePattern, skill.templateActions, skill.slotTypes = _build_template(new_key, new_actions)
                skill.pinned = skill.pinned or not right_every_time(new_key, new_actions)  # the user's own words and steps
            if pinned is not None:
                skill.pinned = bool(pinned)
            self._save_locked()
            return LearnedSkill(**asdict(skill))

    def as_match(self, skill_id: str) -> SkillMatch | None:
        """A match for replaying a skill directly (the editor's Run button)."""
        skill = self.get(skill_id)
        if skill is None:
            return None
        return SkillMatch(skill=skill, actions=[dict(a) for a in skill.actions], matchType="exact")

    def add_imported(self, trigger: str, actions: list[dict[str, Any]], *, pinned: bool, replace: bool) -> str:
        """Add one imported skill. Returns 'added', 'replaced' or 'skipped' (trigger taken, replace off)."""
        key = normalize_skill_prompt(trigger)
        if not key or not actions or len(actions) > MAX_STEPS_PER_SKILL:
            raise ValueError("needs a trigger and 1 to %d steps" % MAX_STEPS_PER_SKILL)
        if any(str(a.get("tool")) not in REPLAYABLE_TOOLS for a in actions):
            raise ValueError("uses a tool skills can't replay")
        with self._lock:
            existing = next((s for s in self._skills if s.promptKey == key), None)
            if existing is not None and not replace:
                return "skipped"
        skill = self.remember_shortcut(trigger, actions, example_prompt=trigger.strip())
        if skill is None:
            raise ValueError("could not be saved")
        if not pinned and right_every_time(key, actions):
            self.update(skill.id, pinned=False)
        with self._lock:
            if len(self._skills) > MAX_LEARNED_SKILLS:
                self._skills = self._skills[:MAX_LEARNED_SKILLS]
                self._save_locked()
        return "replaced" if existing is not None else "added"

    def learn(self, prompt: str, steps: list[dict[str, Any]], *, summary: str = "") -> LearnedSkill | None:
        """Learn a replayable desktop recipe from a completed agent run."""
        if not prompt or is_desktop_observation_prompt(prompt):
            return None
        # Guard 1: Never cache runs where the agent paused to ask a clarifying question.
        if (summary or "").strip().endswith("?"):
            return None
        # Guard 1b: Never cache context-dependent follow-ups or pronoun commands ("so open it", "change it to ...").
        if is_follow_up_reply(prompt):
            return None

        key = normalize_skill_prompt(prompt)
        if not key or len(key) > 160:
            return None
        actions = extract_replayable_actions(steps)
        if not actions:
            return None

        if not right_every_time(key, actions) or _told_something(summary or "", prompt, actions):
            return None

        clauses = action_clauses(prompt)
        # Reject short pronoun-only commands ("open it", "close that"), while allowing multi-clause
        # internal back-references ("open calendar and maximize it") where every app target is named.
        if _CONTEXT_PRONOUN_RE.search(key) and len(key.split()) <= 5:
            targets = [t for a in actions for k in ("app", "window") if (t := str((a.get("args") or {}).get(k) or ""))]
            if len(clauses) < 2 or not targets or not all(names_app(key, t) for t in targets):
                return None

        # Guard 2: Don't cache half-finished multi-clause tasks that only did 1 generic open_app/open_url.
        if len(clauses) >= 2 and len(actions) == 1 and actions[0]["tool"] in _SETUP_ONLY_TOOLS:
            return None

        intent_key = canonical_intent_key(key)
        tpl_pattern, tpl_actions, slot_types = _build_template(key, actions)
        now = time.time()

        with self._lock:
            # Cross-run auto-pattern generalization: compare against existing skills with same tool sequence.
            if not tpl_pattern:
                for other in self._skills:
                    if other.promptKey == key:
                        continue
                    pat, tact, stypes = _auto_generalize_pair(other.promptKey, other.actions, key, actions)
                    if pat and tact:
                        tpl_pattern, tpl_actions, slot_types = pat, tact, stypes
                        # Also upgrade the peer skill if it had no template yet.
                        if not other.templatePattern:
                            other.templatePattern = pat
                            other.templateActions = tact
                            other.slotTypes = stypes
                        break

            for existing in self._skills:
                if existing.promptKey == key:
                    existing.actions = actions
                    existing.examplePrompt = prompt.strip()
                    existing.intentKey = intent_key
                    existing.templatePattern = tpl_pattern
                    existing.templateActions = tpl_actions
                    existing.slotTypes = slot_types
                    existing.lastUsedAt = now
                    self._save_locked()
                    return existing

            skill = LearnedSkill(
                id=uuid.uuid4().hex[:10],
                promptKey=key,
                examplePrompt=prompt.strip(),
                actions=actions,
                intentKey=intent_key,
                templatePattern=tpl_pattern,
                templateActions=tpl_actions,
                slotTypes=slot_types,
                pinned=False,
                hitCount=0,
                createdAt=now,
                lastUsedAt=now,
            )
            self._skills.insert(0, skill)
            if len(self._skills) > MAX_LEARNED_SKILLS:
                # Keep pinned skills; evict least recently used unpinned skills beyond cap.
                pinned = [s for s in self._skills if s.pinned]
                unpinned = sorted((s for s in self._skills if not s.pinned), key=lambda s: s.lastUsedAt, reverse=True)
                self._skills = (pinned + unpinned)[:MAX_LEARNED_SKILLS]
            self._save_locked()
            return skill

    def match(self, prompt: str) -> SkillMatch | None:
        """Find an exact, canonical-intent, or typed-template learned skill matching `prompt`."""
        if not prompt or is_desktop_observation_prompt(prompt):
            return None
        key = normalize_skill_prompt(prompt)
        if not key:
            return None
        ikey = canonical_intent_key(key)

        with self._lock:
            skills = [s for s in self._skills if s.pinned or right_every_time(s.promptKey, s.actions)]
            # 1. Exact match first
            for s in skills:
                if s.promptKey == key:
                    return SkillMatch(skill=s, actions=[dict(a) for a in s.actions], matchType="exact")

            # 2. Parameterized template match (before fuzzy intent so "switch workspace to 3" binds 3, not 1!)
            for s in skills:
                if not s.templatePattern or not s.templateActions:
                    continue
                regex_parts = re.split(r"(\{arg\d+\})", s.templatePattern)
                regex_str = "^"
                slot_names: list[str] = []
                for part in regex_parts:
                    if re.fullmatch(r"\{arg\d+\}", part):
                        name = part[1:-1]
                        slot_names.append(name)
                        kind = (s.slotTypes or {}).get(name, "str")
                        if kind == "int":
                            regex_str += f"(?P<{name}>-?\\d+)"
                        elif kind == "float":
                            regex_str += f"(?P<{name}>-?\\d+(?:\\.\\d+)?)"
                        else:
                            regex_str += f"(?P<{name}>.+?)"
                    else:
                        regex_str += re.escape(part)
                regex_str += "$"
                m = re.match(regex_str, key)
                if not m:
                    continue
                bindings: dict[str, tuple[str, Any]] = {}
                valid = True
                for name in slot_names:
                    raw_val = m.group(name).strip()
                    if not raw_val:
                        valid = False
                        break
                    kind = (s.slotTypes or {}).get(name, "str")
                    try:
                        typed_val = _coerce_slot_value(raw_val, kind)
                    except ValueError:
                        valid = False
                        break
                    bindings[f"{{{name}}}"] = (raw_val, typed_val)
                if not valid:
                    continue

                bound_actions: list[dict[str, Any]] = []
                for act in s.templateActions:
                    new_args: dict[str, Any] = {}
                    for k, v in (act.get("args") or {}).items():
                        if isinstance(v, str):
                            if v in bindings:
                                new_args[k] = bindings[v][1]
                            else:
                                nv = v
                                for slot, (raw_val, _) in bindings.items():
                                    nv = nv.replace(slot, raw_val)
                                new_args[k] = nv
                        else:
                            new_args[k] = v
                    bound_actions.append({"tool": act["tool"], "args": new_args})
                return SkillMatch(skill=s, actions=bound_actions, matchType="template")

            # 3. Canonical filler-insensitive intent match (only for non-templated or same-digit prompts)
            key_digits = re.findall(r"\d+", key)
            for s in skills:
                s_ikey = s.intentKey or canonical_intent_key(s.promptKey)
                if s_ikey and s_ikey == ikey and re.findall(r"\d+", s.promptKey) == key_digits:
                    return SkillMatch(skill=s, actions=[dict(a) for a in s.actions], matchType="intent")
        return None

    def record_hit(self, skill_id: str) -> None:
        with self._lock:
            for s in self._skills:
                if s.id == skill_id:
                    s.hitCount += 1
                    s.lastUsedAt = time.time()
                    self._save_locked()
                    return

    def replay(
        self,
        matched: SkillMatch,
        desktop: DesktopService,
        *,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Replay a matched learned skill directly against DesktopService."""
        from .skill_steps import describe  # it builds on this module
        session = desktop.cursor.begin_run(cursor)
        cid = session["id"]
        steps: list[dict[str, Any]] = []
        last_summary = "Completed."
        try:
            for idx, act in enumerate(matched.actions, start=1):
                tool = str(act["tool"])
                args = dict(act.get("args") or {})
                words = describe(act)
                desktop.cursor.status(cid, f"Step {idx}: {words[:1].upper()}{words[1:]}")
                res = _dispatch_desktop_tool(desktop, tool, args, cursor=cursor)
                ok = bool(res.get("ok", True))
                summary = str(res.get("summary") or f"Ran {tool}.")
                steps.append(
                    {
                        "index": idx,
                        "tool": tool,
                        "ok": ok,
                        "summary": summary,
                        "targetWindow": res.get("windowID") or (res.get("window") or {}).get("windowID"),
                        "request": json.dumps(args, ensure_ascii=False)[:240],
                        "args": args,
                        "responsePreview": summary,
                    }
                )
                if not ok:
                    raise RuntimeError(summary)
                last_summary = summary

            self.record_hit(matched.skill.id)
            desktop.cursor.finish_run(cid, ok=True, summary=last_summary)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "status": "completed",
                "summary": last_summary,
                "steps": steps,
                "warnings": [],
                "suggestedActions": [],
                "learnedSkillId": matched.skill.id,
                "learnedMatchType": matched.matchType,
            }
        except Exception as exc:
            msg = str(exc)
            if not (cancelled := desktop.gate.said_no()):
                desktop.cursor.failure(cid, msg)
            desktop.cursor.finish_run(cid, ok=False, summary=msg, cancelled=cancelled)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": False,
                "status": "failed",
                "summary": msg,
                "steps": steps,
                "warnings": [msg],
                "suggestedActions": [],
                "learnedSkillId": matched.skill.id,
            }


def _dispatch_desktop_tool(
    desktop: DesktopService,
    tool: str,
    args: dict[str, Any],
    *,
    cursor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one allowlisted replayable tool directly against DesktopService."""
    if tool == "open_app":
        res = desktop.open_app(str(args.get("app") or args.get("query") or ""))
        res.setdefault("summary", f"Opened {res.get('appName') or args.get('app')}.")
        return res
    if tool == "open_file":
        return desktop.open_file(str(args.get("path") or ""))
    if tool == "open_url":
        return desktop.open_url(
            url=str(args.get("url") or ""),
            browser=args.get("browser"),
            cursor=cursor,
            new_tab=bool(args.get("newTab", True)),
        )
    if tool == "search_web":
        return desktop.search_web(
            query=str(args.get("query") or ""),
            browser=args.get("browser"),
            cursor=cursor,
            new_tab=bool(args.get("newTab", True)),
        )
    if tool == "search_site":
        return desktop.search_site(
            site=str(args.get("site") or "YouTube"),
            query=str(args.get("query") or ""),
            browser=args.get("browser"),
            cursor=cursor,
            new_tab=bool(args.get("newTab", True)),
        )
    if tool == "play_youtube":
        return desktop.play_youtube(
            query=str(args.get("query") or ""),
            browser=args.get("browser"),
            cursor=cursor,
            new_tab=bool(args.get("newTab", True)),
        )
    if tool == "omarchy_action":
        return desktop.trigger_omarchy_action(str(args.get("action") or ""))
    if tool == "volume_control":
        return desktop.volume_control(str(args.get("action") or "get"), amount=int(args.get("amount") or 5))
    if tool == "music_control":
        return desktop.music_control(str(args.get("action") or "playPause"), app_hint=args.get("appHint"))
    if tool == "switch_workspace":
        return desktop.switch_workspace(str(args.get("workspace") or ""))
    if tool == "move_to_workspace":
        return desktop.move_to_workspace(
            str(args.get("window") or ""),
            str(args.get("workspace") or ""),
            follow=bool(args.get("follow", False)),
            cursor=cursor,
        )
    if tool == "toggle_fullscreen":
        return desktop.toggle_fullscreen(
            str(args.get("window") or ""),
            mode=str(args.get("mode") or "maximized"),
            cursor=cursor,
        )
    if tool == "close_window":
        return desktop.close_window(str(args.get("window") or ""), cursor=cursor)
    if tool == "highlight_window":
        res = desktop.highlight_window(str(args.get("window") or ""), cursor=cursor)
        res.setdefault("summary", f"Highlighted {(res.get('window') or {}).get('title') or 'window'}.")
        return res
    if tool == "fetch_window":
        res = desktop.fetch_window(str(args.get("window") or ""), cursor=cursor)
        res.setdefault("summary", f"Brought {(res.get('window') or {}).get('title') or 'window'} to your cursor.")
        return res
    if tool == "press_key":
        return desktop.press_key(str(args.get("window") or ""), str(args.get("key") or ""), cursor=cursor)
    if tool == "type_text":
        return desktop.type_text(
            str(args.get("window") or ""), str(args.get("text") or ""), cursor=cursor, submit=bool(args.get("submit", False))
        )
    if tool == "clear_and_type":
        return desktop.clear_and_type(
            str(args.get("window") or ""),
            str(args.get("text") or ""),
            element_index=args.get("elementIndex"),
            submit=bool(args.get("submit", False)),
            cursor=cursor,
        )
    if tool == "find_in_app":
        return desktop.find_in_app(str(args.get("window") or ""), str(args.get("query") or ""), cursor=cursor)
    if tool == "type_in_terminal":
        return desktop.type_in_terminal(
            str(args.get("text") or ""),
            submit=bool(args.get("submit", False)),
            cursor=cursor,
        )
    if tool == "scroll":
        return desktop.scroll(
            str(args.get("window") or ""),
            direction=str(args.get("direction") or "down"),
            pages=int(args.get("pages") or 1),
            cursor=cursor,
        )
    if tool == "set_window_frame":
        res = desktop.set_window_frame(
            str(args.get("window") or ""),
            float(args.get("x") or 0),
            float(args.get("y") or 0),
            float(args.get("width") or 800),
            float(args.get("height") or 600),
            cursor=cursor,
        )
        res.setdefault("summary", "Arranged window.")
        return res
    if tool == "drag":
        res = desktop.drag_window(str(args.get("window") or ""), float(args.get("toX") or 0), float(args.get("toY") or 0), cursor=cursor)
        res.setdefault("summary", "Moved window.")
        return res
    if tool == "resize":
        res = desktop.resize_window(
            str(args.get("window") or ""), "bottomRight", float(args.get("width") or 800), float(args.get("height") or 600), cursor=cursor
        )
        res.setdefault("summary", "Resized window.")
        return res
    if tool == "set_clipboard":
        return desktop.set_clipboard(str(args.get("text") or ""))
    raise ValueError(f"Tool '{tool}' is not replayable.")
