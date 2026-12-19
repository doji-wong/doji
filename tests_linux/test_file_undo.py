"""Undo for files: what a job did to them is found, and goes back without losing anything newer."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from doji_linux import file_undo, guard_hook
from doji_linux.action_log import ActionLog
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner
from doji_linux.agent.prompt_library import PromptLibrary
from doji_linux.agent.service import AgentRouteService
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.file_undo import FileKeeper
from doji_linux.shell_commands import touched_paths
from doji_linux.usage_ledger import UsageLedger

from .test_action_log import QuietDesktop


class InAHome(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        self.home = self.top / "home"
        self.trash = self.top / "trash"
        self.trash.mkdir()
        allowed = patch.object(file_undo, "folders_allowed_path", return_value=self.top)   # a Mac's user said yes
        allowed.start()
        self.addCleanup(allowed.stop)
        self.keeper = FileKeeper(self.home / ".local/share/doji/undo", self.home, self.to_trash)
        for name, text in {
            "Downloads/a.pdf": "a", "Downloads/b.pdf": "b", "Downloads/c.txt": "c", "Documents/notes.txt": "old notes",
            "Documents/site/index.html": "<p>", "Documents/site/.git/HEAD": "main", "Documents/site/.env": "KEY=1", ".bashrc": "alias", "loose.txt": "loose",
        }.items():
            self.write(name, text)

    def to_trash(self, path: str) -> None:
        shutil.move(path, self.trash / f"{len(list(self.trash.iterdir()))}-{os.path.basename(path)}")

    def write(self, name: str, text: str) -> Path:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def all(self) -> dict[str, Any]:
        """Every file and folder of the user, with what is in it."""
        return {
            str(p.relative_to(self.home)): os.readlink(p) if p.is_symlink() else p.read_text() if p.is_file() else None
            for p in sorted(self.home.rglob("*")) if ".local" not in p.parts
        }

    def job(self, work: Callable[[], Any], request: str = "tidy up", **more: Any) -> dict[str, Any] | None:
        job = self.keeper.begin(request, **more)
        assert job is not None
        work()
        return job.finish(request)


class PutBackTests(InAHome):
    def check(self, work: Callable[[], Any], says: str) -> None:
        before = self.all()
        record = self.job(work)
        assert record is not None
        self.assertNotEqual(self.all(), before)
        self.assertEqual(record["description"], says)
        result = self.keeper.put_back(record["id"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.all(), before)
        self.assertEqual(list(self.keeper.folder.iterdir()), [])

    def test_sorted_into_a_new_folder(self) -> None:
        def work() -> None:
            (self.home / "Downloads/PDFs").mkdir()
            for name in ("a.pdf", "b.pdf"):
                (self.home / "Downloads" / name).rename(self.home / "Downloads/PDFs" / name)

        self.check(work, "Moved 2 files")

    def test_changed_deleted_made_and_renamed(self) -> None:
        def work() -> None:
            self.write("Documents/notes.txt", "new")
            (self.home / "Downloads/a.pdf").unlink()
            self.write("Desktop/new/deep/report.txt", "made")
            (self.home / "loose.txt").rename(self.home / "tight.txt")

        self.check(work, "Moved loose.txt, changed notes.txt, deleted a.pdf and made report.txt")

    def test_a_file_that_moved_and_changed_is_not_called_deleted(self) -> None:
        def work() -> None:
            (self.home / "Documents/notes.txt").unlink()
            self.write("Documents/txt/notes.txt", "new notes")
            (self.home / "Downloads/c.txt").unlink()

        self.check(work, "Changed notes.txt and deleted c.txt")

    def test_one_file_over_another(self) -> None:
        self.check(lambda: (self.home / "Downloads/a.pdf").rename(self.home / "Downloads/b.pdf"), "Changed b.pdf and deleted a.pdf")

    def test_files_that_swap_names(self) -> None:
        def work() -> None:
            a, b = self.home / "Downloads/a.pdf", self.home / "Downloads/b.pdf"
            a.rename(self.home / "Downloads/x")
            b.rename(a)
            (self.home / "Downloads/x").rename(b)

        self.check(work, "Changed 2 files")

    def test_a_folder_moves_with_everything_in_it(self) -> None:
        def work() -> None:
            (self.home / "Sites").mkdir()
            (self.home / "Documents/site").rename(self.home / "Sites/homepage")
            self.write("Sites/homepage/index.html", "<h1>")
            self.write("Sites/homepage/new.css", "x")

        self.check(work, "Moved site, changed index.html and made new.css")

    def test_a_link_and_the_rights_of_a_file(self) -> None:
        os.symlink("c.txt", self.home / "Downloads/link")
        script = self.write("Documents/run.sh", "#!")
        script.chmod(0o750)

        def work() -> None:
            (self.home / "Downloads/link").unlink()
            script.unlink()

        self.check(work, "Deleted 2 files")
        self.assertEqual(script.stat().st_mode & 0o777, 0o750)

    def test_a_new_project_goes_away_whole(self) -> None:
        def work() -> None:
            for name in ("Projects/app/main.py", "Projects/app/.git/HEAD", "Projects/app/node_modules/x/index.js"):
                self.write(name, "x")

        (self.home / "Projects").mkdir()
        self.check(work, "Made main.py")

    def test_nothing_happened_leaves_nothing(self) -> None:
        self.assertIsNone(self.job(lambda: None))
        self.assertIsNone(self.job(lambda: self.write("Documents/notes.txt", "old notes")))   # only saved again
        self.assertIsNone(self.job(lambda: self.write("Downloads/film.mkv.part", "half")))
        self.assertIsNone(self.job(lambda: self.write(".bash_history", "ls")))
        self.assertEqual(list(self.keeper.folder.iterdir()), [])

    def test_only_what_changed_is_kept_and_for_the_user_s_eyes_only(self) -> None:
        record = self.job(lambda: self.write("Documents/notes.txt", "new"))
        assert record is not None
        kept = self.keeper.folder / record["id"]
        self.assertEqual(len(list(kept.iterdir())), 2)   # the old notes, and the record
        self.assertEqual([p.stat().st_mode & 0o077 for p in (self.keeper.folder, kept, *kept.iterdir())], [0] * 4)


class NothingNewerIsLostTests(InAHome):
    def test_what_the_user_did_since_stays(self) -> None:
        def work() -> None:
            self.write("Documents/notes.txt", "by the agent")
            self.write("Documents/made.txt", "by the agent")
            (self.home / "Downloads/a.pdf").rename(self.home / "Downloads/z.pdf")
            (self.home / "Downloads/c.txt").unlink()

        record = self.job(work)
        assert record is not None
        self.write("Documents/notes.txt", "by the user")
        self.write("Downloads/c.txt", "another one")
        result = self.keeper.put_back(record["id"])
        self.assertFalse(result["ok"])
        self.assertIn("2 back as before, 2 left alone", result["summary"])
        self.assertIn("notes.txt (changed since)", result["summary"])
        now = self.all()
        self.assertEqual((now["Documents/notes.txt"], now["Downloads/c.txt"], now["Downloads/a.pdf"]), ("by the user", "another one", "a"))
        self.assertNotIn("Documents/made.txt", now)
        # The user makes way, and the rest goes back too.
        (self.home / "Downloads/c.txt").unlink()
        self.assertIn("1 back as before, 1 left alone", self.keeper.put_back(record["id"])["summary"])
        self.assertEqual(self.all()["Downloads/c.txt"], "c")

    def test_what_it_replaces_goes_to_the_trash(self) -> None:
        record = self.job(lambda: (self.write("Documents/notes.txt", "newer"), self.write("Documents/made.txt", "made")))
        assert record is not None
        self.assertTrue(self.keeper.put_back(record["id"])["ok"])
        self.assertEqual(sorted(p.read_text() for p in self.trash.iterdir()), ["made", "newer"])

    def test_a_trash_that_is_full_costs_nothing(self) -> None:
        record = self.job(lambda: self.write("Documents/notes.txt", "newer"))
        assert record is not None
        with patch.object(self.keeper, "_trash", side_effect=OSError("no room")):
            self.assertFalse(self.keeper.put_back(record["id"])["ok"])
        self.assertEqual(self.all()["Documents/notes.txt"], "newer")
        self.assertTrue(self.keeper.put_back(record["id"])["ok"])

    @unittest.skipIf(file_undo.IS_MAC, "macOS has its own")
    def test_the_real_trash(self) -> None:
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.top / "data")}):
            for _ in range(2):
                file_undo.trash(str(self.write("Documents/a b.txt", "x")))
        trash = self.top / "data/Trash"
        self.assertEqual(sorted(p.name for p in (trash / "files").iterdir()), ["a b.2.txt", "a b.txt"])
        self.assertIn("a%20b.txt\nDeletionDate=", (trash / "info/a b.txt.trashinfo").read_text())


class LimitsTests(InAHome):
    def test_what_was_not_looked_at_is_never_taken_for_new(self) -> None:
        for number in range(20):
            self.write(f"Documents/many/{number}/file.txt", "x")
        with patch.object(file_undo, "LOOK_SECONDS", 0.0):
            record = self.job(lambda: self.write("Documents/many/3/file.txt", "y"))
        self.assertIsNone(record)

    def test_a_look_that_broke_off_never_makes_old_files_new(self) -> None:
        real, calls = file_undo._entry, []

        def breaks(path: str, *rest: Any) -> Any:
            calls.append(path)
            if len(calls) == 3:
                raise RuntimeError("something nobody thought of")
            return real(path, *rest)

        for request in ("tidy up", f"tidy up {self.home}/Downloads"):
            calls.clear()
            before = self.all()
            with patch.object(file_undo, "_entry", side_effect=breaks):
                job = self.keeper.begin(request)
            assert job is not None
            if record := job.finish():
                self.keeper.put_back(record["id"])
            self.assertEqual(self.all(), before)
            self.assertIsNone(record)

    def test_a_folder_opened_to_doji_during_the_job_is_not_new(self) -> None:
        """macOS asks the user, who may say yes while the job runs."""
        real, closed = os.scandir, [str(self.home / "Documents")]

        def scandir(path: Any) -> Any:
            if str(path) in closed:
                raise PermissionError(1, "Operation not permitted")
            return real(path)

        with patch.object(file_undo.os, "scandir", side_effect=scandir):
            record = self.job(closed.clear)
            self.assertIsNone(record)
            # And the other way: closed afterwards, its files are not gone.
            record = self.job(lambda: closed.append(str(self.home / "Documents")))
        self.assertIsNone(record)

    def test_a_folder_that_never_answers_doesn_t_hold_up_the_job(self) -> None:
        real, answer, hung = os.scandir, threading.Event(), str(self.home / "Documents/site")
        self.addCleanup(answer.set)

        def scandir(path: Any) -> Any:
            if str(path) == hung and threading.current_thread().name == "doji-copies":
                answer.wait(10)
            return real(path)

        with patch.object(file_undo.os, "scandir", side_effect=scandir), patch.object(file_undo, "NO_ANSWER_SECONDS", 0.1):
            started = time.monotonic()
            record = self.job(lambda: self.write("Documents/notes.txt", "new"))
        self.assertLess(time.monotonic() - started, 2)
        assert record is not None
        self.assertEqual(record["description"], "Changed notes.txt")   # and nothing in the folder that hung

    def test_a_path_before_a_colon_is_a_path(self) -> None:
        self.assertEqual(self.keeper.named(f"In {self.home}/Documents: sort them"), [str(self.home / "Documents")])

    def test_a_mac_s_media_is_left_alone(self) -> None:
        self.write("Music/Music/Media/a.mp3", "x")
        with patch.object(file_undo, "IS_MAC", True):
            self.assertIsNone(self.job(lambda: self.write("Music/Music/Media/b.mp3", "y")))
            self.assertIsNotNone(self.job(lambda: self.write("Music/mine.mp3", "y")))

    def test_a_mac_isn_t_asked_about_folders_in_the_middle_of_a_job(self) -> None:
        allowed = self.top / "allowed"
        with patch.object(file_undo, "IS_MAC", True), patch.object(file_undo, "folders_allowed_path", return_value=allowed), \
                patch.object(file_undo.os, "scandir", wraps=os.scandir) as looked:
            self.assertIsNone(self.job(lambda: self.write("Documents/notes.txt", "new")))
            self.assertNotIn(str(self.home / "Documents"), [str(c.args[0]) for c in looked.call_args_list])
            self.assertIsNotNone(self.job(lambda: self.write("Documents/notes.txt", "newer"), f"tidy {self.home}/Documents"))
            allowed.touch()
            self.assertIsNotNone(self.job(lambda: self.write("Documents/notes.txt", "newest")))

    def test_an_app_s_own_library_is_left_alone(self) -> None:
        self.write("Pictures/Photos Library.photoslibrary/originals/1.jpg", "x")
        self.assertIsNone(self.job(lambda: self.write("Pictures/Photos Library.photoslibrary/originals/2.jpg", "y")))

    def test_what_had_no_copy_is_said(self) -> None:
        with patch.object(file_undo, "clone", return_value=False), patch.object(file_undo, "PLAIN_FILE_BYTES", 4):
            record = self.job(lambda: (self.write("Documents/notes.txt", "new"), (self.home / "Downloads/a.pdf").unlink()))
        assert record is not None
        self.assertEqual(record["description"], "Deleted a.pdf (1 can't be put back)")

    def test_a_lost_git_folder_is_said(self) -> None:
        record = self.job(lambda: shutil.rmtree(self.home / "Documents/site"))
        assert record is not None
        self.assertEqual(record["description"], "Deleted 2 files (1 can't be put back)")

    def test_old_jobs_go(self) -> None:
        records = [self.job(lambda n=n: self.write("Documents/notes.txt", f"v{n}")) for n in range(3)]
        old = self.keeper.folder / f"{int(time.time()) - 8 * 86400}-aaaaaa"
        (self.keeper.folder / records[0]["id"]).rename(old)
        (self.keeper.folder / f"{int(time.time())}-cutoff").mkdir()
        self.keeper.tidy()
        self.assertEqual({j["id"] for j in self.keeper.jobs()}, {records[1]["id"], records[2]["id"]})
        with patch.object(file_undo, "KEEP_BYTES", 0):
            self.keeper.tidy()
        self.assertEqual(len(self.keeper.jobs()), 1)   # the newest one always stays
        self.keeper.forget()
        self.assertEqual(self.keeper.jobs(), [])

    def test_the_folders_a_request_names(self) -> None:
        (self.home / "Work").mkdir()
        named = lambda text: [os.path.relpath(p, self.home) for p in self.keeper.named(text)]  # noqa: E731
        self.assertEqual(named("sort my downloads folder"), ["Downloads"])
        self.assertEqual(named("fix ~/Documents/site/index.html, please"), ["Documents/site/index.html"])
        self.assertEqual(named("delete /etc/passwd and ~/nothing"), [])


class HookTests(InAHome):
    """Claude Code says before each step what it is about to change, wherever that is."""

    def step(self, job: file_undo.FileJob, tool: str, **given: str) -> None:
        event = {"tool_name": tool, "tool_input": given, "cwd": str(self.home)}
        with (
            patch("sys.stdin", io.StringIO(json.dumps(event))), patch("sys.argv", ["hook", "http://127.0.0.1:1", str(job.folder)]),
            patch("sys.stdout", io.StringIO()) as said, patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, {"HOME": str(self.home)}),
        ):
            guard_hook.main()
        self.assertEqual(said.getvalue(), "")

    def back(self, job: file_undo.FileJob, before: dict[str, Any]) -> str:
        record = job.finish("x")
        assert record is not None
        result = self.keeper.put_back(record["id"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.all(), before)
        return str(record["description"])

    def test_hidden_files_and_new_ones(self) -> None:
        self.write(".config/app/app.conf", "one")
        before = self.all()
        job = self.keeper.begin("change my shell")
        assert job is not None
        self.step(job, "Edit", file_path=str(self.home / ".bashrc"))
        self.write(".bashrc", "changed")
        self.step(job, "Edit", file_path=str(self.home / ".bashrc"))
        self.write(".bashrc", "changed twice")
        self.step(job, "Bash", command="sed -i s/one/two/ ~/.config/app/app.conf && echo x > .config/app/new.conf")
        self.write(".config/app/app.conf", "two")
        self.write(".config/app/new.conf", "x")
        self.assertEqual(self.back(job, before), "Changed 2 files and made new.conf")

    def test_without_looking_around(self) -> None:
        before = self.all()
        job = self.keeper.begin("x", look_around=False)
        assert job is not None
        self.step(job, "Write", file_path=str(self.home / "Documents/notes.txt"), content="new")
        self.write("Documents/notes.txt", "new")
        self.write("Downloads/by-the-user.txt", "theirs")
        self.assertEqual(self.back(job, {**before, "Downloads/by-the-user.txt": "theirs"}), "Changed notes.txt")

    def test_a_deleted_project_comes_back_with_its_history(self) -> None:
        before = self.all()
        job = self.keeper.begin("x")
        assert job is not None
        with patch.object(guard_hook, "decide", return_value=None):
            self.step(job, "Bash", command="rm -rf Documents/site")
        shutil.rmtree(self.home / "Documents/site")
        self.assertEqual(self.back(job, before), "Deleted 3 files")

    def test_what_the_agent_made_and_then_changed_is_new(self) -> None:
        before = self.all()
        job = self.keeper.begin("x")
        assert job is not None
        self.write("Documents/draft.txt", "1")
        self.step(job, "Edit", file_path=str(self.home / "Documents/draft.txt"))
        self.write("Documents/draft.txt", "2")
        self.assertEqual(self.back(job, before), "Made draft.txt")

    def test_the_first_step_waits_for_the_copies(self) -> None:
        real = file_undo.look

        def slow(*args: Any, **more: Any) -> file_undo.Seen:
            if str(self.home) in args[0]:
                time.sleep(0.3)
            return real(*args, **more)

        before = self.all()
        with patch.object(file_undo, "look", side_effect=slow):
            job = self.keeper.begin("x", meanwhile=True)
            assert job is not None
            self.assertFalse((job.folder / "looked.json").exists())
            self.step(job, "Bash", command="python3 tidy.py Documents")
            self.assertTrue((job.folder / "looked.json").exists())
            self.write("Downloads/c.txt", "new")
            self.assertEqual(self.back(job, before), "Changed c.txt")

    def test_a_step_that_is_refused_copies_nothing(self) -> None:
        job = self.keeper.begin("x", look_around=False)
        assert job is not None
        no = {"hookSpecificOutput": {"permissionDecision": "deny"}}
        with patch.object(guard_hook, "decide", return_value=no), patch.object(guard_hook, "keep_copies") as copies, patch("builtins.print"):
            self.step(job, "Bash", command="rm -rf Documents")
        copies.assert_not_called()

    def test_the_paths_in_a_command(self) -> None:
        home = str(self.home)

        def read(text: str) -> tuple[list[str], list[str]]:
            return tuple([os.path.relpath(p, home) for p in part] for part in touched_paths(text, home))  # type: ignore[return-value]

        self.assertEqual(read("cd Downloads && mv *.pdf ../Documents/"), ([], ["Downloads/a.pdf", "Downloads/b.pdf", "Documents"]))
        self.assertEqual(read("ls Documents | grep x > out.txt"), (["out.txt"], []))
        self.assertEqual(read("sudo rm 'my file.txt'")[1], ["my file.txt"])
        self.assertEqual(read("find Downloads -name '*.tmp'"), ([], []))
        self.assertIn("Downloads", read("find Downloads -name '*.tmp' -delete")[1])
        self.assertEqual(read("curl https://example.com/a"), ([], []))

    def test_edits_go_past_the_hook_only_when_copies_are_kept(self) -> None:
        matcher = lambda *a: json.loads(guard_hook.hook_settings("x", *a))["hooks"]["PreToolUse"][0]["matcher"]  # noqa: E731
        self.assertEqual(matcher(), "Bash|Read")
        self.assertIn("Edit", matcher("/copies"))


class InARunTests(InAHome):
    """The job of an agent shows up in the activity, with Undo, also after Doji started again."""

    def setUp(self) -> None:
        super().setUp()
        desktop = QuietDesktop()
        self.planner = CodingAgentPlanner(
            desktop, lambda: "http://127.0.0.1:1",  # type: ignore[arg-type]
            prompts=PromptLibrary(memory_path=self.top / "USER.md"), usage_ledger=UsageLedger(self.top / "usage.json"), files=self.keeper,
        )
        self.log = ActionLog()
        desktop._action_log = self.log  # type: ignore[attr-defined]
        self.work: Callable[[], Any] = lambda: self.write("Documents/notes.txt", "new")
        for patcher in (
            patch.object(self.planner, "_run_agent", side_effect=self.agent),
            patch.object(self.planner, "_start_plan_probe", return_value=None),
            patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True),
            patch("doji_linux.agent.coding_agent_planner.shutil.which", side_effect=lambda name: name),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def agent(self, *_args: Any) -> str:
        if (job := self.planner._local.files) is not None:
            job._looking.join()   # a real agent needs longer than this to start
        self.work()
        return "Done."

    def run_it(self, request: str, **settings: Any) -> dict[str, Any] | None:
        group = self.log.begin_group(request)
        self.planner.run(request, DojiSettings(codingAgent="codex", quickAgent="codex", workspaceDir=str(self.home), planChoice="mine", **settings))
        self.log.end_group(group)
        return next((g for g in self.log.groups() if g["id"] == group), None)

    def test_undo_whichever_agent_did_it(self) -> None:
        group = self.run_it("fix the typos in my notes file")
        assert group is not None
        self.assertEqual((group["undoable"], group["entries"][0]["description"]), (1, "Changed notes.txt"))
        result = self.log.undo_group(group["id"])
        self.assertEqual((result["ok"], result["summary"]), (True, "Undid: put the files back."))
        self.assertEqual(self.all()["Documents/notes.txt"], "old notes")

    def test_a_job_that_failed_or_was_planned(self) -> None:
        def fail() -> None:
            self.write("Documents/notes.txt", "half")
            raise RuntimeError("broken")

        self.work = fail
        group = self.run_it("fix the typos in my notes file")
        assert group is not None
        self.assertEqual(group["undoable"], 1)
        with patch.object(self.keeper, "begin") as begin:
            self.planner.plan("fix the typos in my notes file", DojiSettings(workspaceDir=str(self.home)))
            self.run_it("show me how to rename a file")
            self.run_it("fix the typos in my notes file", keepFiles=False)
            self.run_it("click the blue button", screenEngine="agent")
        begin.assert_not_called()

    def test_after_doji_started_again(self) -> None:
        record = self.job(lambda: self.write("Documents/notes.txt", "new"), "fix my notes")
        assert record is not None
        service = AgentRouteService(
            QuietDesktop(), SettingsStore(self.top / "settings.json"), lambda: "", files=FileKeeper(self.keeper.folder, self.home, self.to_trash),  # type: ignore[arg-type]
        )
        group = service.action_history()["groups"][0]
        self.assertEqual((group["id"], group["label"], group["undoable"]), (record["id"], "fix my notes", 1))
        self.assertTrue(service.undo()["ok"])
        self.assertEqual(self.all()["Documents/notes.txt"], "old notes")
        self.job(lambda: self.write("Documents/notes.txt", "new"))
        service.clear_action_history()
        self.assertEqual(self.keeper.jobs(), [])


if __name__ == "__main__":
    unittest.main()
