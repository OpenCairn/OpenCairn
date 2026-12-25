import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).parents[1] / ".claude/scripts/park-files.sh"


class ParkFilesTests(unittest.TestCase):
    def test_codex_skills_are_candidates_but_system_skills_are_pruned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            (vault / "01 Now").mkdir(parents=True)
            (vault / "02 Inbox").mkdir()
            claude = root / "claude"
            (claude / "commands").mkdir(parents=True)
            (claude / "scripts").mkdir()
            codex = root / "codex"
            personal = codex / "skills/park/SKILL.md"
            personal.parent.mkdir(parents=True)
            personal.write_text("personal\n", encoding="utf-8")
            system = codex / "skills/.system/internal/SKILL.md"
            system.parent.mkdir(parents=True)
            system.write_text("system\n", encoding="utf-8")

            env = os.environ.copy()
            env["CLAUDE_CONFIG_DIR"] = str(claude)
            env["CODEX_HOME"] = str(codex)
            result = subprocess.run(
                [str(SCRIPT), str(vault), "-m", "5"],
                check=True,
                capture_output=True,
                text=True,
                env=env,
            )

            self.assertIn(str(personal), result.stdout)
            self.assertNotIn(str(system), result.stdout)

    def test_selected_user_runtime_files_are_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            (vault / "01 Now").mkdir(parents=True)
            (vault / "02 Inbox").mkdir()
            claude = root / "claude"
            (claude / "commands").mkdir(parents=True)
            (claude / "scripts").mkdir()
            codex = root / "codex"
            (codex / "skills").mkdir(parents=True)
            home = root / "home"
            libexec = home / ".local/libexec/task-helper"
            libexec.parent.mkdir(parents=True)
            libexec.write_text("#!/bin/sh\n", encoding="utf-8")
            unit = home / ".config/systemd/user/task.service"
            unit.parent.mkdir(parents=True)
            unit.write_text("[Service]\n", encoding="utf-8")
            unit_link = unit.with_name("default.target.wants-task.service")
            unit_link.symlink_to(unit)
            kwin = home / ".config/kwinoutputconfig.json"
            kwin.write_text("{}\n", encoding="utf-8")

            env = os.environ.copy()
            env["HOME"] = str(home)
            env["CLAUDE_CONFIG_DIR"] = str(claude)
            env["CODEX_HOME"] = str(codex)
            result = subprocess.run(
                [str(SCRIPT), str(vault), "-m", "5"],
                check=True,
                capture_output=True,
                text=True,
                env=env,
            )

            self.assertIn(str(libexec), result.stdout)
            self.assertIn(str(unit), result.stdout)
            self.assertIn(str(unit_link), result.stdout)
            self.assertIn(str(kwin), result.stdout)


    def test_extra_roots_are_scanned_only_when_passed_and_header_lists_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            (vault / "01 Now").mkdir(parents=True)
            (vault / "02 Inbox").mkdir()
            claude = root / "claude"
            (claude / "commands").mkdir(parents=True)
            (claude / "scripts").mkdir()
            codex = root / "codex"
            (codex / "skills").mkdir(parents=True)
            home = root / "home"
            installed = home / ".local/bin/tool"
            installed.parent.mkdir(parents=True)
            installed.write_text("#!/bin/sh\n", encoding="utf-8")
            cache = home / ".local/bin/__pycache__/tool.cpython.pyc"
            cache.parent.mkdir()
            cache.write_bytes(b"\x00")
            default_cache = claude / "commands/__pycache__/cmd.cpython.pyc"
            default_cache.parent.mkdir()
            default_cache.write_bytes(b"\x00")
            setting = home / ".claude/settings.json"
            setting.parent.mkdir()
            setting.write_text("{}\n", encoding="utf-8")

            env = os.environ.copy()
            env["HOME"] = str(home)
            env["CLAUDE_CONFIG_DIR"] = str(claude)
            env["CODEX_HOME"] = str(codex)

            def run(*extra: str) -> str:
                return subprocess.run(
                    [str(SCRIPT), str(vault), "-m", "5", *extra],
                    check=True, capture_output=True, text=True, env=env,
                ).stdout

            # Negative control: without --root the install is invisible, but
            # the header still names the default roots.
            without = run()
            self.assertNotIn(str(installed), without)
            self.assertNotIn(str(default_cache), without, "default roots still prune __pycache__")
            header = [l for l in without.splitlines() if l.startswith("# roots searched:")]
            self.assertEqual(len(header), 1)
            self.assertIn(str(claude / "commands"), header[0])
            self.assertIn(str(vault), header[0])
            self.assertNotIn(str(installed.parent), header[0])
            # The config dir itself is swept only for top-level *.log files: the
            # header names that exact sweep, never the whole directory.
            roots = header[0].split("\t")[1:]
            self.assertIn(str(claude / "*.log"), roots)
            self.assertNotIn(str(claude), roots)

            # Positive control: each --root is scanned and listed in the header.
            with_roots = run("--root", str(installed.parent), "--root", str(setting.parent))
            self.assertIn(f"[root]\t{installed.parent}\t{installed}\n", with_roots)
            self.assertIn(f"[root]\t{setting.parent}\t{setting}\n", with_roots)
            # An explicit root is swept whole: __pycache__ byproducts are a named
            # class of omission, so only .git is pruned there.
            self.assertIn(f"[root]\t{installed.parent}\t{cache}\n", with_roots)
            self.assertNotIn(str(default_cache), with_roots, "default roots still prune __pycache__")
            header = [l for l in with_roots.splitlines() if l.startswith("# roots searched:")]
            self.assertEqual(len(header), 1)
            self.assertIn(str(installed.parent), header[0])
            self.assertIn(str(setting.parent), header[0])
            self.assertIn(str(claude / "commands"), header[0])

            # A single file passed as --root is listed as its own [root] row.
            as_file = run("--root", str(setting))
            self.assertIn(f"[root]\t{setting}\t{setting}\n", as_file)
            header = [l for l in as_file.splitlines() if l.startswith("# roots searched:")]
            self.assertIn(str(setting), header[0].split("\t"))

            # A root that does not exist is reported, never silently skipped.
            missing = run("--root", str(home / "absent"))
            self.assertIn(f"[root]\t{home / 'absent'}\tERROR: not found\n", missing)

    def test_extra_root_that_is_a_symlink_to_a_directory_is_descended(self) -> None:
        # A root given as a symlink to a directory (macOS /etc -> private/etc)
        # must list the files inside it, not just the link itself.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            (vault / "01 Now").mkdir(parents=True)
            (vault / "02 Inbox").mkdir()
            claude = root / "claude"
            (claude / "commands").mkdir(parents=True)
            (claude / "scripts").mkdir()
            codex = root / "codex"
            (codex / "skills").mkdir(parents=True)
            real = root / "private/etc"
            real.mkdir(parents=True)
            inside = real / "hosts"
            inside.write_text("127.0.0.1 localhost\n", encoding="utf-8")
            link = root / "etc"
            link.symlink_to(real, target_is_directory=True)

            env = os.environ.copy()
            env.update({"CLAUDE_CONFIG_DIR": str(claude), "CODEX_HOME": str(codex),
                        "HOME": str(root / "home")})
            result = subprocess.run([str(SCRIPT), str(vault), "-m", "5", "--root", str(link)],
                                    check=True, capture_output=True, text=True, env=env)
            self.assertIn(f"[root]\t{link}\t{link / 'hosts'}\n", result.stdout)


class VaultInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="park-inventory-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.env = os.environ.copy()
        self.env.update({
            "HOME": str(self.root / "home"),
            "CLAUDE_CONFIG_DIR": str(self.root / "claude"),
            "CODEX_HOME": str(self.root / "codex"),
            "OPENCAIRN_SESSION_ID": "synthetic-inventory",
            "CLAUDE_CODE_SESSION_ID": "synthetic-inventory",
            "CODEX_THREAD_ID": "synthetic-inventory",
        })

    def write(self, name: str) -> Path:
        path = self.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture\n", encoding="utf-8")
        return path

    def git(self, *args: str, old: bool = False) -> str:
        env = self.env.copy()
        if old:
            env.update({"GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
                        "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"})
        result = subprocess.run(
            ["git", "-C", str(self.vault), "-c", "commit.gpgsign=false", *args],
            env=env, capture_output=True, text=True, check=True,
        )
        return result.stdout

    def init_git(self) -> None:
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")

    def inventory(self, *repos: Path) -> str:
        result = subprocess.run(
            [str(SCRIPT), str(self.vault), "-m", "5", *map(str, repos)],
            env=self.env, capture_output=True, text=True, check=True,
        )
        return result.stdout

    def run_args(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(SCRIPT), str(self.vault), *args], env=self.env,
            cwd=self.root, capture_output=True, text=True,
        )

    def test_options_after_and_between_repos_honour_window_and_roots(self) -> None:
        repo = self.root / "repo with spaces"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
        (repo / "untracked.txt").write_text("fixture\n")
        extra = self.root / "extra root"
        extra.mkdir()
        candidate = extra / "candidate.txt"
        candidate.write_text("fixture\n")
        config = Path(self.env["CLAUDE_CONFIG_DIR"])
        config.mkdir()
        stamp = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (config / ".sync-receipt").write_text(stamp + "\twindow-control\tfixture\n")
        before = self.run_args("-m", "5", "--root", str(extra), str(repo))
        after = self.run_args(str(repo), "-m", "5", "--root", str(extra))
        between = self.run_args(str(repo), "--root", str(extra), str(repo), "-m", "5")
        for result in (before, after, between):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"[root]\t{extra}\t{candidate}\n", result.stdout)
            self.assertIn(f"[repo]\t{repo}\t?? untracked.txt\n", result.stdout)
            self.assertNotIn("window-control", result.stdout)
            self.assertNotIn("ERROR: not a git repo", result.stdout)
        self.assertEqual(before.stdout, after.stdout)
        default = self.run_args(str(repo))
        self.assertIn("window-control", default.stdout, "receipt must be inside the default window")
        self.assertNotIn(str(candidate), default.stdout)

    def test_repo_path_with_sed_metacharacters_is_printed_literally(self) -> None:
        for name in ("R&D", "a|b", "back\\new"):
            with self.subTest(name=name):
                repo = self.root / name
                repo.mkdir()
                subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
                (repo / "untracked.txt").write_text("fixture\n")
                result = self.run_args("-m", "5", str(repo))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"[repo]\t{repo}\t?? untracked.txt\n", result.stdout)

    def test_double_dash_preserves_option_shaped_repo_names(self) -> None:
        result = self.run_args("--", "-m", "5", "--root", "other")
        self.assertEqual(result.returncode, 0, result.stderr)
        for repo in ("-m", "5", "--root", "other"):
            self.assertIn(f"[repo]\t{repo}\tERROR: not a git repo\n", result.stdout)
        self.assertNotIn("[root]", result.stdout)

    def test_invalid_options_fail_before_inventory(self) -> None:
        for args in (("repo", "-m"), ("repo", "--root"),
                     ("-m", "nonsense"), ("repo", "-m", "-1"),
                     ("repo", "-m", "1.5"), ("--unknown",),
                     ("repo", "--root", ""), ("--root", "--", "repo")):
            with self.subTest(args=args):
                result = self.run_args(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Usage:", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_vault_body_candidates_reach_deep_notes_and_prune_metadata(self) -> None:
        for name in ("03 Projects/Example/deep/note.md", "04 Areas/Example.md",
                     "05 Resources/source.txt", "06 Archive/Example/note.md",
                     "07 System/Context.md", "Clippings/article.md", "root-note.md"):
            path = self.write(name)
            self.assertIn("[vault]\t" + str(path) + "\n", self.inventory())
        hidden = self.write(".git/objects/metadata.md")
        state = self.write("04 Areas/.session-state/internal.md")
        transient = self.write("01 Now/day.md")
        output = self.inventory()
        self.assertNotIn(str(hidden), output)
        self.assertNotIn(str(state), output)
        self.assertIn("[transient]\t" + str(transient), output)
        self.assertIn("[vault]\t" + str(transient), output)

    def test_transient_roots_include_binary_and_deep_text_work(self) -> None:
        paths = [self.write("02 Inbox/source/report.pdf"),
                 self.write("01 Now/working/deep/result.txt")]
        output = self.inventory()
        for path in paths:
            self.assertIn("[vault]\t" + str(path) + "\n", output)

    def test_working_tree_deletes_and_staged_moves_keep_old_paths(self) -> None:
        self.init_git()
        deleted = self.write("04 Areas/deleted.md")
        self.write("03 Projects/old.md")
        self.git("add", ".")
        self.git("commit", "-qm", "Baseline", old=True)
        deleted.unlink()
        self.git("mv", "03 Projects/old.md", "03 Projects/new.md")
        output = self.inventory()
        self.assertIn(f"[git-diff]\t{self.vault}\tD\t04 Areas/deleted.md\n", output)
        self.assertIn(f"[git-diff]\t{self.vault}\tR100\t03 Projects/old.md\t03 Projects/new.md\n", output)

    def test_recent_autosaves_preserve_intermediate_move_and_delete_candidates(self) -> None:
        self.init_git()
        self.write("04 Areas/old.md")
        self.git("add", ".")
        self.git("commit", "-qm", "Baseline", old=True)
        self.git("mv", "04 Areas/old.md", "04 Areas/intermediate.md")
        self.git("commit", "-qm", "Auto-save move")
        self.git("rm", "04 Areas/intermediate.md")
        self.git("commit", "-qm", "Auto-save delete")
        self.assertEqual(self.git("status", "--short"), "")
        output = self.inventory()
        self.assertIn(f"[git-history]\t{self.vault}\tD\t04 Areas/intermediate.md\n", output)
        self.assertIn(f"[git-history]\t{self.vault}\tR100\t04 Areas/old.md\t04 Areas/intermediate.md\n", output)
        # The old baseline's creation falls outside the requested window.
        self.assertNotIn(f"[git-history]\t{self.vault}\tA\t04 Areas/old.md", output)

    def test_auto_window_spans_the_session_ledger_and_is_printed(self) -> None:
        state = Path(self.env["CLAUDE_CONFIG_DIR"]) / ".session-state"
        state.mkdir(parents=True)
        stamp = lambda minutes: (datetime.now(timezone.utc) - timedelta(minutes=minutes)
                                 ).strftime("%Y-%m-%dT%H:%M:%SZ")
        start = stamp(310)
        (state / "synthetic-inventory.tsv").write_text(f"{start}\tWrite\t{self.vault}/a.md\tmain\n")
        (state.parent / ".sync-receipt").write_text(stamp(320) + "\tauto-window-control\tfixture\n")
        default = self.run_args()
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertNotIn("auto-window-control", default.stdout)
        self.assertNotIn("# window:", default.stdout)
        result = self.run_args("-m", "auto")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertTrue(lines[0].startswith("# roots searched:"))
        self.assertRegex(lines[1], rf"^# window: -m [0-9]+ from {start} \(ledger")
        self.assertGreaterEqual(int(lines[1].split()[3]), 340)
        self.assertIn("auto-window-control", result.stdout)


if __name__ == "__main__":
    unittest.main()
