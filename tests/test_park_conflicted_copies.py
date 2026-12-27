import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).parents[1] / ".claude/scripts/park-verify.sh"
TODAY = date.today()


class ConflictedCopyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name) / "vault"
        self.write("01 Now/This Week.md")
        self.write("01 Now/Tickler.md")
        self.write("docs/Plan (draft).md")
        self.log = self.write_log(TODAY)

    def write(self, name: str, text: str = "body\n") -> Path:
        path = self.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_log(self, day: date) -> Path:
        return self.write(f"logs/{day}.md", "\n".join((
            "## Session 1 - Fixture", "### Summary", "Done.", "### Files Created", "None", "### Files Updated",
            "- `docs/Plan (draft).md` - edited", "### Pickup Context", "**Project:** None", "")))

    def verify(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(SCRIPT), str(self.vault), str(self.log), "1", "--touched", "docs/Plan (draft).md",
                               *args], check=False, capture_output=True, text=True)

    def lines(self, result: subprocess.CompletedProcess, verdict: str) -> list:
        return [line for line in result.stdout.splitlines() if line.startswith(verdict + " conflicts: ")]

    def aged(self, path: Path, day: date) -> Path:
        stamp = time.mktime(day.timetuple())
        os.utime(path, (stamp, stamp))
        return path

    def broken_python(self) -> dict:
        bindir = self.vault.parent / "bin"
        bindir.mkdir(exist_ok=True)
        stub = bindir / "python3"
        stub.write_text("#!/bin/sh\necho python-startup-failure >&2\nexit 42\n")
        stub.chmod(0o755)
        return dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ["PATH"])

    def test_no_copy_passes_without_python_and_a_copy_then_fails_closed(self) -> None:
        env = self.broken_python()
        # No Files row and no --touched path: nothing else in the verifier needs python3 either.
        self.log.write_text("\n".join((
            "## Session 1 - Fixture", "### Summary", "Done.", "### Files Created", "None", "### Files Updated", "None",
            "### Pickup Context", "**Project:** None", "")), encoding="utf-8")
        command = [str(SCRIPT), str(self.vault), str(self.log), "1"]
        clean = subprocess.run(command, check=False, capture_output=True, text=True, env=env)
        self.assertEqual(len(self.lines(clean, "PASS")), 1, clean.stdout + clean.stderr)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.write(f"logs/{TODAY} (Conflicted copy laptop {TODAY:%Y%m%d}1405).md")
        unchecked = subprocess.run(command, check=False, capture_output=True, text=True, env=env)
        self.assertEqual(self.lines(unchecked, "FAIL"), ["FAIL conflicts: check could not run"], unchecked.stdout)
        self.assertEqual(unchecked.returncode, 1)

    def test_copy_beside_the_log_or_a_touched_file_fails_and_names_both(self) -> None:
        day = f"{TODAY:%Y%m%d}"
        for name, live in (
            (f"logs/{TODAY} (Conflicted copy laptop {day}1405).md", self.log),
            (f"docs/Plan (draft) (Conflicted copy laptop {day}1405).md", self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft) (conflicted copy phone (2) {day}1405).md", self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft) (Someone's conflicted copy {TODAY}).md", self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft) (Desk (2)\u2019s Conflicted Copy {TODAY}).md", self.vault / "docs/Plan (draft).md"),
            ("docs/Plan (draft) (Conflicted copy).md", self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft).sync-conflict-{day}-140501-ABCDEFG.md", self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft).sync-conflict-{day}-140501.md", self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft) (Conflicted copy a {day}1405) (Conflicted copy b {day}1406).md",
             self.vault / "docs/Plan (draft).md"),
            (f"docs/Plan (draft) (Conflicted copy a {day}1405).sync-conflict-{day}-140501-ABCDEFG.md",
             self.vault / "docs/Plan (draft).md"),
        ):
            with self.subTest(name=name):
                copy = self.write(name)
                result = self.verify()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                (line,) = self.lines(result, "FAIL")
                self.assertIn(str(copy), line)
                self.assertIn(f"compare it with the live file {live}", line)
                copy.unlink()
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.lines(result, "PASS")), 1, result.stdout)

    def test_copies_of_other_files_and_lock_files_do_not_count(self) -> None:
        for name in ("docs/Other (Conflicted copy laptop).md", "docs/Plan (Conflicted copy laptop).md",
                     "docs/Plan (draft) (Conflicted copy laptop).md.lock", "docs/Conflicted copy notes.md",
                     "elsewhere/Plan (draft) (Conflicted copy laptop).md"):
            self.write(name)
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.lines(result, "FAIL"), [])

    def test_ordinary_names_that_mention_a_conflict_are_silent(self) -> None:
        day = f"{TODAY:%Y%m%d}"
        for name in ("Plan (draft) (not a conflicted copy).md", "Plan (draft) (old conflicted copy).md",
                     "Plan (draft) (conflicted copying).md", "Plan (draft) (Conflicted copy a) (final).md",
                     "Plan (draft) (Conflicted copy a) notes.md", "Plan (draft).sync-conflict-resolution.md",
                     "Plan (draft).sync-conflict-1.md", f"Plan (draft).sync-conflict-{day}-notes.md",
                     f"Plan (draft).sync-conflict-{day}-140501-ABCDEFG merged.md"):
            with self.subTest(name=name):
                other = self.write("docs/" + name)
                # The live names the looser patterns derived from the last two forms.
                result = self.verify("--touched", "docs/Plan (draft) notes.md")
                self.assertEqual([line for line in result.stdout.splitlines() if " conflicts: " in line],
                                 self.lines(result, "PASS"), result.stdout)
                self.assertEqual(len(self.lines(result, "PASS")), 1, result.stdout)
                other.unlink()

    def test_each_folder_is_listed_once_and_only_candidates_are_resolved(self) -> None:
        source = SCRIPT.read_text(encoding="utf-8").split("CONFLICT_LINES=$(python3 -c '", 1)[1].split("' \\\n", 1)[0]
        targets = [self.write(f"docs/note {n}.md") for n in range(80)]
        bystanders = [self.write(f"docs/other {n}.md") for n in range(15)]
        copy = self.write(f"docs/note 7 (Conflicted copy laptop {TODAY:%Y%m%d}1405).md")
        listed, resolved = [], []
        listdir, realpath = os.listdir, os.path.realpath

        def counted(calls, function):
            return lambda path, *args, **kwargs: (calls.append(str(path)), function(path, *args, **kwargs))[1]

        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.object(sys, "argv", ["-c", "0", str(self.log), *map(str, targets)]), \
                mock.patch.object(sys, "stdout", out), \
                mock.patch.object(os, "listdir", counted(listed, listdir)), \
                mock.patch.object(os.path, "realpath", counted(resolved, realpath)):
            exec(compile(source, "conflicts", "exec"), {})
        report = out.buffer.getvalue().decode()
        self.assertIn(f"FAIL conflicts: possible lost edit in {copy}: ", report)
        self.assertEqual(len(report.splitlines()), 1, report)
        self.assertEqual(sorted(map(realpath, listed)), sorted(realpath(p) for p in (self.log.parent, copy.parent)))
        self.assertEqual(set(resolved) & set(map(str, targets + bystanders)), set())
        self.assertLessEqual(len(resolved), 5)

    def test_the_shell_filter_looks_into_each_folder_once(self) -> None:
        real, bindir, log = shutil.which("find"), self.vault.parent / "bin", self.vault.parent / "find-calls"
        bindir.mkdir()
        stub = bindir / "find"
        stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{log}'\nexec '{real}' \"$@\"\n", encoding="utf-8")
        stub.chmod(0o755)
        touched = [arg for n in range(5) for arg in ("--touched", str(self.write(f"docs/note {n}.md")))]
        subprocess.run([str(SCRIPT), str(self.vault), str(self.log), "1", *touched], check=False, capture_output=True,
                       env=dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ["PATH"]))
        calls = [line for line in log.read_text(encoding="utf-8").splitlines() if "sync-conflict" in line]
        self.assertEqual(len(calls), 2, calls)

    def test_a_symlinked_touched_file_is_checked_beside_its_target(self) -> None:
        real = self.write("real/Plan.md")
        link = self.vault / "docs/link.md"
        link.symlink_to(real)
        copy = self.write(f"real/Plan (Conflicted copy laptop {TODAY:%Y%m%d}1405).md")
        (line,) = self.lines(self.verify("--touched", str(link)), "FAIL")
        self.assertIn(str(copy), line)

    def test_a_copy_inside_a_symlinked_folder_fails(self) -> None:
        real = self.vault.parent / "elsewhere"
        real.mkdir()
        (real / "Plan.md").write_text("body\n", encoding="utf-8")
        copy = real / f"Plan.sync-conflict-{TODAY:%Y%m%d}-140501-ABCDEFG.md"
        copy.write_text("other\n", encoding="utf-8")
        (self.vault / "linked").symlink_to(real, target_is_directory=True)
        result = self.verify("--touched", "linked/Plan.md")
        (line,) = self.lines(result, "FAIL")
        self.assertIn(copy.name, line)

    def test_a_touched_path_that_is_not_a_regular_file_is_not_read(self) -> None:
        fifo = self.vault / "docs" / "pipe"
        os.mkfifo(fifo)
        result = subprocess.run([str(SCRIPT), str(self.vault), str(self.log), "1", "--touched", "docs/Plan (draft).md",
                                 "--touched", "docs/pipe"], check=False, capture_output=True, text=True, timeout=30)
        self.assertEqual(len(self.lines(result, "PASS")), 1, result.stdout + result.stderr)

    def test_a_copy_of_the_same_file_under_another_spelling_fails(self) -> None:
        # Two names for one file, as on a filesystem that ignores letter case.
        real = self.write("docs/Report.md")
        os.link(real, self.vault / "docs/report.md")
        copy = self.write(f"docs/Report.sync-conflict-{TODAY:%Y%m%d}-140501-ABCDEFG.md")
        result = self.verify("--touched", "docs/report.md")
        (line,) = self.lines(result, "FAIL")
        self.assertIn(copy.name, line)
        # A different file whose name differs only in case is not a match.
        other = self.write("docs/Notes.md")
        self.write("docs/notes.md", "another file\n")
        self.write(f"docs/Notes.sync-conflict-{TODAY:%Y%m%d}-140501-ABCDEFG.md")
        clean = subprocess.run([str(SCRIPT), str(self.vault), str(self.log), "1", "--touched", "docs/notes.md"],
                               check=False, capture_output=True, text=True)
        self.assertEqual(self.lines(clean, "FAIL"), [], clean.stdout)
        self.assertTrue(other.exists())

    def test_a_checked_copy_passes_and_a_later_one_still_fails(self) -> None:
        day = f"{TODAY:%Y%m%d}"
        first = self.write(f"docs/Plan (draft) (Conflicted copy laptop {day}1405).md")
        self.assertEqual(self.verify().returncode, 1)
        checked = ("--conflict-checked", str(first.relative_to(self.vault)))
        result = self.verify(*checked)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(first), self.lines(result, "INFO")[0])
        second = self.write(f"docs/Plan (draft) (Conflicted copy laptop {day}1406).md")
        result = self.verify(*checked)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        (line,) = self.lines(result, "FAIL")
        self.assertIn(str(second), line)

    def test_only_a_copy_dated_well_before_the_log_is_left_alone(self) -> None:
        old, recent = TODAY - timedelta(days=30), TODAY - timedelta(days=2)
        copy = self.aged(self.write(f"docs/Plan (draft).sync-conflict-{old:%Y%m%d}-140501-ABCDEFG.md"), old)
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(copy), self.lines(result, "INFO")[0])
        # A recent write, a recent name, or a name without a date may still be this session's edit.
        self.aged(copy, recent)
        self.assertEqual(self.verify().returncode, 1)
        copy.unlink()
        for name in (f"docs/Plan (draft) (Conflicted copy laptop {recent:%Y%m%d}1405).md",
                     "docs/Plan (draft) (Conflicted copy laptop).md"):
            with self.subTest(name=name):
                copy = self.aged(self.write(name), old)
                self.assertEqual(self.verify().returncode, 1)
                copy.unlink()
        # Age counts from the log's own day, so checking an old log later does not excuse its copies.
        self.aged(self.write(f"docs/Plan (draft) (Conflicted copy laptop {old:%Y%m%d}1405).md"), old)
        self.log = self.write_log(old)
        self.assertEqual(self.verify().returncode, 1)


if __name__ == "__main__":
    unittest.main()
