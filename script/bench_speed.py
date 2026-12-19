#!/usr/bin/env python3
"""How long Doji itself takes, offline: no model, no network, no real desktop, no real input.

It sends requests through the same code a real request takes (the gate, the guard, the action log and the
tiers) against the fake desktop and the fake Codex the tests use. What it measures is Doji's own share of the wait.
The model's time comes on top of it, and so does the speech-to-text time.

    python3 script/bench_speed.py                  # a table
    python3 script/bench_speed.py --runs 100       # more runs
    python3 script/bench_speed.py --markdown       # the page for docs/BENCHMARKS.md
    python3 script/bench_speed.py --json out.json  # every run, in milliseconds
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from doji_linux.agent.coding_agent_planner import CodingAgentPlanner  # noqa: E402
from doji_linux.agent import screen_hands  # noqa: E402
from doji_linux.agent.fast_engine import FastEngine  # noqa: E402
from doji_linux.agent.prompt_library import PromptLibrary  # noqa: E402
from doji_linux.config import DojiSettings  # noqa: E402
from doji_linux.cursor_hub import CursorHub  # noqa: E402
from doji_linux.usage_ledger import UsageLedger  # noqa: E402
from tests_linux.fake_codex import FakeCodex  # noqa: E402
from tests_linux.fake_desktop import FakeDesktop  # noqa: E402
from tests_linux.test_plan_preview import Desktop, make_service  # noqa: E402

# Every desktop action the instant tier can take. Here each one only says it worked, so nothing touches a real screen.
ACTIONS = (
    "press_key", "open_app", "scroll", "switch_workspace", "volume_control", "type_text", "trigger_omarchy_action",
    "toggle_fullscreen", "set_window_frame", "resize_window", "move_to_workspace", "close_window", "open_url", "open_file",
    "highlight_window", "search_web", "search_site", "play_youtube", "music_control", "drag_window", "fetch_window",
    "focus_takes_text",
)


def _worked(name: str) -> Callable[..., Any]:
    if name == "focus_takes_text":
        return lambda self, *args, **kwargs: True
    return lambda self, *args, **kwargs: {"ok": True, "summary": f"{name} worked"}


class Silent:
    """In place of the sound player."""

    def play(self, kind: str) -> bool:
        return False


class BenchDesktop(Desktop):
    """The test desktop, with every action answering at once, no sounds and no look at the real pointer."""

    def __init__(self) -> None:
        super().__init__()
        self.state.focused = "calc"
        self.cursor = CursorHub(sound_player=Silent())  # type: ignore[arg-type]
        self.cursor.set_cursor_position_provider(lambda: {"x": 960.0, "y": 540.0})


for _name in ACTIONS:
    setattr(BenchDesktop, _name, _worked(_name))

# What a person says, and the tier it must take. A request that takes another tier is not measured as that one.
INSTANT = (
    "scroll down", "scroll up a bit", "press ctrl+t", "open firefox", "switch to workspace 2", "volume up", "pause the music",
    "type hello", "take a screenshot", "buksan ang firefox",
)
TIERS = (
    ("scroll down", "instant"),
    ("who invented linux?", "answer"),
    ("click the blue button", "quick"),
    ("accept only the needed cookies, then open Pricing", "task"),
)
CLICK = {"do": "click", "x": 10, "y": 20}
WARM_UP = 3


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def timed(call: Callable[[], Any], runs: int) -> list[float]:
    """Milliseconds for each of `runs` calls, after a few that are not counted."""
    for _ in range(WARM_UP):
        call()
    out = []
    for _ in range(runs):
        start = time.perf_counter()
        call()
        out.append((time.perf_counter() - start) * 1000)
    return out


def instant_runs(runs: int, dir: Path) -> dict[str, list[float]]:
    """From the request reaching the agent service to its answer, for requests that need no model."""
    service = make_service(dir, BenchDesktop())
    found: dict[str, list[float]] = {}
    for prompt in INSTANT:
        answer = service.run({"prompt": prompt})
        if answer.get("tier") != "instant" or not answer.get("ok"):
            raise SystemExit(f'"{prompt}" did not take the instant tier: {answer.get("tier")}, {answer.get("summary")}')
        found[prompt] = timed(lambda prompt=prompt: service.run({"prompt": prompt}), runs)
    return found


def tier_runs(runs: int, dir: Path) -> dict[str, list[float]]:
    """How long it takes to say which tier a request is."""
    service = make_service(dir, BenchDesktop())
    found: dict[str, list[float]] = {}
    for prompt, tier in TIERS:
        if service.predict_tier({"prompt": prompt}) != tier:
            raise SystemExit(f'"{prompt}" is no longer a {tier} request; change TIERS in {Path(__file__).name}')
        found[prompt] = timed(lambda prompt=prompt: service.predict_tier({"prompt": prompt}), runs)
    return found


def screen_runs(runs: int, dir: Path, wait: bool) -> list[float]:
    """Work on the screen when the model answers at once: Doji's part of "click the blue button".

    After a step the engine waits for the screen to react (screen_hands.SETTLE) before it looks again. `wait` False
    leaves that out, to show what is Doji's own code.
    """
    desktop = FakeDesktop()
    total = runs + WARM_UP
    codex = FakeCodex(*[[("act", [CLICK]), ("say", "Clicked the button.")] for _ in range(total)])
    engine = FastEngine(command=["codex"], server_factory=codex.factory, is_signed_in=lambda: True, work_dir=dir / "work")  # type: ignore[arg-type]
    planner = CodingAgentPlanner(
        desktop, lambda: "http://127.0.0.1:1",  # type: ignore[arg-type]
        prompts=PromptLibrary(memory_path=dir / "USER.md"), usage_ledger=UsageLedger(dir / "usage.json"), fast_engine=engine,
    )

    def run() -> None:
        answer = planner.run("click the blue button", DojiSettings())
        if answer.get("engine") != "fast" or not answer.get("ok"):
            raise SystemExit(f"The screen engine did not answer: {answer.get('summary')}")

    patches = [
        patch.object(planner, "_run_agent", side_effect=lambda *a: "The agent did it."),
        patch.object(planner, "_start_plan_probe", side_effect=lambda *a: None),
        patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True),
        patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/claude"),
    ]
    if not wait:
        patches.append(patch.dict(screen_hands.SETTLE, {name: 0.0 for name in screen_hands.SETTLE}))
        patches.append(patch.object(screen_hands, "SUBMIT_SETTLE", 0.0))
    for item in patches:
        item.start()
    try:
        found = timed(run, runs)
    finally:
        for item in patches:
            item.stop()
        engine.close()
        for thread in threading.enumerate():
            if thread.name == "doji-plan-after":
                thread.join(5)
    return found


def no_process(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError(f"The benchmark started a program: {args[:1]}. It must stay offline and away from the real desktop.")


def _cpu() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown CPU"


def measure(runs: int) -> dict[str, Any]:
    machine = f"{platform.machine()}, {_cpu()}, Python {platform.python_version()}"
    # Anything that would start a program (hyprctl, a sound, a coding agent) stops the run instead.
    with tempfile.TemporaryDirectory() as tmp, patch("subprocess.Popen", side_effect=no_process):
        base = Path(tmp)
        for name in ("instant", "tiers", "screen", "screen-no-wait"):
            (base / name).mkdir()
        return {
            "runs": runs,
            "machine": machine,
            "instant": instant_runs(runs, base / "instant"),
            "tiers": tier_runs(runs, base / "tiers"),
            "screen": {
                f"click the blue button, with the {screen_hands.SETTLE['click'] * 1000:.0f} ms wait for the screen to react": screen_runs(runs, base / "screen", True),
                "click the blue button, without that wait": screen_runs(runs, base / "screen-no-wait", False),
            },
        }


def cells(values: list[float]) -> str:
    return f"{statistics.median(values):.2f} ms | {percentile(values, 0.95):.2f} ms"


def table(rows: list[tuple[str, list[float]]], first: str) -> list[str]:
    lines = [f"| {first} | p50 | p95 |", "|---|---:|---:|"]
    lines += [f"| {name} | {cells(values)} |" for name, values in rows]
    return lines


def markdown(result: dict[str, Any]) -> str:
    runs = result["runs"]
    out = [
        "# Benchmarks",
        "",
        "How long Doji itself takes, offline. No model, no network, no real desktop and no real input: the requests go through",
        "the same gate, guard, action log and tiers as a real one, against the fake desktop and the fake Codex of the tests.",
        "The model's own time is added to these numbers, and so is the speech-to-text time.",
        "",
        "```sh",
        "python3 script/bench_speed.py              # a table",
        "python3 script/bench_speed.py --markdown   # this page",
        "```",
        "",
        f"{runs} runs each after {WARM_UP} that are not counted, on {result['machine']}. Rerunning measures the code you have:",
        "numbers from another computer differ.",
        "",
        "## Instant: no model",
        "",
        "From the request reaching the agent service to its answer, with the actions themselves answering at once. Not in",
        "these numbers: the real calls to Hyprland (one `hyprctl` call takes about 10 ms on this computer), the real mouse or",
        "key event, and the time to turn speech into words.",
        "",
        *table(list(result["instant"].items()), "Request"),
        "",
        "## Choosing the tier",
        "",
        "How long it takes to say whether a request is instant, an answer, a quick task or a task.",
        "",
        *table([(f"{prompt} ({tier})", result["tiers"][prompt]) for prompt, tier in TIERS], "Request"),
        "",
        "## Work on the screen: Doji's part",
        "",
        "A model that answers at once, so this is only what Doji adds to the wait: the engine, one click through the gate and",
        "the guard, the wait after the click and the answer. A real model's time to first token comes on top.",
        "",
        *table(list(result["screen"].items()), "Request"),
        "",
        "The wait is on purpose: after a click the engine gives the screen time to react before it takes the next picture",
        "(`SETTLE` in `doji_linux/agent/screen_hands.py`). It is most of Doji's part of every step on the screen.",
        "",
    ]
    return "\n".join(out)


def text(result: dict[str, Any]) -> str:
    rows = [(f"instant  {p}", v) for p, v in result["instant"].items()]
    rows += [(f"tier     {p}", result["tiers"][p]) for p, _ in TIERS]
    rows += [(f"screen   {name}", values) for name, values in result["screen"].items()]
    width = max(len(name) for name, _ in rows)
    head = f"{'':{width}}   {'p50':>10}  {'p95':>10}"
    body = [f"{name:{width}}   {statistics.median(v):8.2f} ms  {percentile(v, 0.95):8.2f} ms" for name, v in rows]
    return "\n".join([f"{result['runs']} runs each, {result['machine']}", head, *body])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--runs", type=int, default=30, help="runs for each request (default 30)")
    parser.add_argument("--markdown", action="store_true", help="print the page for docs/BENCHMARKS.md")
    parser.add_argument("--json", metavar="FILE", help="write every run, in milliseconds")
    args = parser.parse_args()
    if args.runs < 2:
        parser.error("--runs must be at least 2")
    result = measure(args.runs)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(markdown(result) if args.markdown else text(result))


if __name__ == "__main__":
    main()
