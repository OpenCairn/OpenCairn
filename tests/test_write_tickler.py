import os
from pathlib import Path
import subprocess
import tempfile
import unittest
try:
    from session_isolation import isolated_os_environ
except ImportError:  # python -m unittest tests.<module>
    from tests.session_isolation import isolated_os_environ


SCRIPT = Path(__file__).parents[1] / ".claude/scripts/write-tickler.sh"


class WriteTicklerTests(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.state.cleanup)
        self.enterContext(isolated_os_environ(Path(self.state.name), "writer-fixture"))

    def run_writer(self, body: str, date: str) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "Tickler.md"
            target.write_text(body, encoding="utf-8")
            subprocess.run(
                [str(SCRIPT), str(target), date, "- [ ] fixture"],
                check=True,
                capture_output=True,
                text=True,
                env=os.environ.copy(),
            )
            return target.read_text(encoding="utf-8")

    def test_middle_insert_normalises_both_section_seams(self) -> None:
        result = self.run_writer(
            "# Tickler\n\n---\n\n## 2026-08-01\n- [ ] earlier\n\n\n"
            "## 2026-08-03\n- [ ] later\n",
            "2026-08-02",
        )
        self.assertIn(
            "- [ ] earlier\n\n## 2026-08-02\n- [ ] fixture\n\n## 2026-08-03",
            result,
        )

    def test_tail_insert_has_one_blank_before_and_after(self) -> None:
        result = self.run_writer(
            "# Tickler\n\n---\n\n## 2026-08-01\n- [ ] earlier\n\n\n",
            "2026-08-02",
        )
        self.assertTrue(
            result.endswith("- [ ] earlier\n\n## 2026-08-02\n- [ ] fixture\n\n"),
            result,
        )


class TicklerPublicationTests(unittest.TestCase):
    date = "2027-01-01"
    prefix = b"# Tickler\n\nNotes  \n\n\n---\n"
    heading = b"## 2027-01-01\n"
    earlier = b"## 2026-12-31\n- [ ] earlier\n"
    later = b"## 2027-01-02\n- [ ] later\n"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.enterContext(isolated_os_environ(root, "writer-fixture"))
        self.ledger = root / ".session-state/writer-fixture.tsv"
        self.target = root / "fixture notes/Tickler.md"
        self.target.parent.mkdir()

    @property
    def command(self):
        return [str(SCRIPT), str(self.target), self.date]

    def seed(self, data, mode=0o600):
        self.target.write_bytes(data)
        self.target.chmod(mode)

    def write(self, item="- [ ] fixture", **env):
        return subprocess.run(
            [*self.command, item], env={**os.environ, **env}, umask=0o022,
            capture_output=True, text=True, timeout=15,
        )

    def check_file(self, expected, mode, rows):
        if expected is not None:
            self.assertEqual(self.target.read_bytes(), expected)
        self.check_publication(mode if expected is not None else None, rows)

    def check_publication(self, mode, rows):
        if mode is None:
            self.assertFalse(self.target.exists())
        else:
            self.assertEqual(self.target.stat().st_mode & 0o7777, mode)
        names = {p.name for p in self.target.parent.iterdir()}
        allowed = {"Tickler.md"} if mode is not None else set()
        self.assertEqual(names - {".Tickler.md.lock"}, allowed)
        entries = self.ledger.read_text().splitlines() if self.ledger.exists() else []
        self.assertEqual(len(entries), rows)
        for entry in entries:
            timestamp, *fields = entry.split("\t")
            self.assertRegex(timestamp, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertEqual(fields, ["write-tickler", str(self.target), "?"])

    def check_success(self, status, stdout, stderr):
        self.assertEqual(status, 0, stderr)
        self.assertEqual(stdout, f"Tickler item added: {self.date}\n")
        self.assertEqual(stderr, "")

    def check_failure(self, result, reason):
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, f"Error: {reason}\n")

    def test_invalid_targets_preserve_note_and_ledger(self):
        impossible = (
            "2027-02-29", "1900-02-29", "2100-02-29", "2028-02-30", "2027-04-31",
            "0000-01-01", "2027-00-01", "2027-01-00", "2027-13-01",
        )
        malformed = (
            "2028-2-29", "2028-02-9", "028-02-29", "2028/02/29", "20280229",
            "2028-W09-2", " 2028-02-29", "2028-02-29 ", "2028-02-29\n", "２０２８-02-29",
        )
        existing = self.prefix + b"\n## 2027-02-29\n- [ ] old\n"
        row = f"2026-01-01T00:00:00Z\twrite-tickler\t{self.target}\t?\n".encode()
        self.ledger.parent.mkdir(exist_ok=True)
        for date in impossible + malformed:
            for data in (None, existing):
                with self.subTest(date=date, populated=data is not None):
                    self.date = date
                    self.ledger.write_bytes(row)
                    self.target.unlink(missing_ok=True)
                    if data is not None:
                        self.seed(data, 0o640)
                        inode = self.target.stat().st_ino
                    result = self.write()
                    if date in impossible:
                        self.check_failure(result, f"Invalid calendar date: {date}")
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("Date must be YYYY-MM-DD", result.stdout)
                    self.assertEqual(self.ledger.read_bytes(), row)
                    self.check_file(data, 0o640, 1)
                    if data is not None:
                        self.assertEqual(self.target.stat().st_ino, inode)

    def test_valid_dates_publish_once_in_order(self):
        # Existing impossible headings are historical content, not input to validate.
        start = self.prefix + b"\n## 1900-02-29\n- [ ] old\n\n"
        end = b"## 2100-03-01\n- [ ] later\n"
        for date in ("2000-02-29", "2028-02-29", "2027-04-30"):
            for populated in (False, True):
                with self.subTest(date=date, populated=populated):
                    self.date = date
                    self.ledger.unlink(missing_ok=True)
                    self.target.unlink(missing_ok=True)
                    if populated:
                        self.seed(start + end, 0o640)
                    result = self.write()
                    self.check_success(result.returncode, result.stdout, result.stderr)
                    section = f"## {date}\n- [ ] fixture\n\n".encode()
                    if populated:
                        self.check_file(start + section + end, 0o640, 1)
                    else:
                        note = self.target.read_bytes()
                        self.assertTrue(note.endswith(b"\n---\n\n" + section))
                        self.assertEqual(note.count(b"- [ ] fixture"), 1)
                        self.check_publication(0o644, 1)

    def test_ambiguous_layout_never_publishes(self):
        existing = self.heading + b"- [ ] old\n"
        for body, reason in (
            (existing + b"\n" + self.heading + b"- [ ] other\n", "Duplicate Tickler sections"),
            (self.later + b"\n" + existing, "Tickler sections out of order"),
            (existing + b"\n" + self.earlier, "Tickler sections out of order"),
            (self.later + b"\n" + self.earlier, "Tickler sections out of order"),
        ):
            with self.subTest(body=body):
                data = self.prefix + b"\n" + body
                self.seed(data)
                self.check_failure(self.write(), f"{reason} for {self.date}")
                self.check_file(data, 0o600, 0)

    def test_existing_section_preserves_literal_identical_task_and_unterminated_tail(self):
        item = r"- [ ] literal \n \t \\ -> [[fixture]]"
        line = item.encode() + b"\n"
        start = self.prefix + b"\n\t\n" + self.heading
        end = line + b" \t\n\n" + self.later.rstrip(b"\n")
        self.seed(start + end)
        result = self.write(item)
        self.check_success(result.returncode, result.stdout, result.stderr)
        self.check_file(start + line + end, 0o600, 1)

    def test_new_section_replaces_only_blank_seam_and_retains_group_read(self):
        start = self.prefix + b"\n" + self.earlier
        end = self.later + b"\n\n\t\n"
        self.seed(start + b" \t\n\n\n" + end, 0o640)
        result = self.write()
        self.check_success(result.returncode, result.stdout, result.stderr)
        self.check_file(start + b"\n" + self.heading + b"- [ ] fixture\n\n" + end, 0o640, 1)

    def test_bare_crlf_heading_without_terminal_newline(self):
        data = self.earlier.replace(b"\n", b"\r\n") + self.heading.rstrip()
        self.seed(data)
        result = self.write()
        self.check_success(result.returncode, result.stdout, result.stderr)
        self.check_file(data + b"\r\n- [ ] fixture\r\n", 0o600, 1)

    def check_visible_write(self, original, expected):
        self.seed(original, 0o640)
        result = self.write("- [ ] real")
        self.check_success(result.returncode, result.stdout, result.stderr)
        self.check_file(expected, 0o640, 1)

    def test_tilde_example_before_later_heading(self):
        start = b"# Tickler\n---\n~~~\n## 2027-01-01\n~~~\n"
        end = b"## 2027-01-02\n"
        self.check_visible_write(start + end, start + b"\n" + self.heading + b"- [ ] real\n\n" + end)

    def test_bare_list_ignores_fenced_divider_and_duplicate(self):
        start = self.heading + b"- [ ] old\n"
        example = b"\n```md\n---\n" + self.heading + self.earlier + b"```"
        self.check_visible_write(start + example, self.heading + b"- [ ] real\n- [ ] old\n" + example)

    def test_quoted_duplicate_does_not_hide_real_target(self):
        start = self.prefix + b"```md\n" + self.heading + b"```\n\n" + self.heading
        end = b"- [ ] old\n\n" + self.later
        self.check_visible_write(start + end, start + b"- [ ] real\n" + end)

    def test_fenced_divider_cannot_hide_real_duplicate(self):
        data = self.heading + b"```\n---\n```\n" + self.heading
        self.seed(data)
        self.check_failure(self.write(), f"Duplicate Tickler sections for {self.date}")
        self.check_file(data, 0o600, 0)

    def test_inline_backticks_do_not_open_a_fence(self):
        start = self.prefix + b"```inline code```\n" + self.heading
        self.check_visible_write(start, start + b"- [ ] real\n")

    def test_first_real_divider_still_excludes_preamble(self):
        start = b"# Tickler\n~~~\n---\n~~~\n" + self.heading + b"---\n" + self.heading
        self.check_visible_write(start + self.later, start + b"- [ ] real\n" + self.later)

    def test_long_backtick_fence_requires_matching_closer_crlf(self):
        # Short, mixed, annotated and over-indented runs are all example text.
        start = (b"   ````markdown\r\n```\r\n~~~~\r\n```` text\r\n    ````\r\n"
                 b"## 2027-01-03\r\n  ````` \t\r\n")
        end = b"## 2027-01-02"
        self.check_visible_write(start + end, start + b"\r\n## 2027-01-01\r\n- [ ] real\r\n\r\n" + end)

    def test_append_after_unterminated_closing_line(self):
        data = self.earlier + b"\n~~~~ `md`\n~~~\n" + self.later + b"~~~~~"
        self.check_visible_write(data, data + b"\n\n" + self.heading + b"- [ ] real\n\n")

    def test_unclosed_fence_refuses_unsafe_append(self):
        for tail in (b"```md\n", b"~~~~\n~~~\n" + self.heading + b"\n", b"```\n~~~\n" + self.later):
            with self.subTest(tail=tail):
                data = self.prefix + self.earlier + tail
                self.seed(data)
                self.check_failure(self.write(), "Cannot append inside an unclosed Tickler code fence")
                self.check_file(data, 0o600, 0)

    def test_unclosed_fence_after_safe_slot(self):
        tail = self.later + b"~~~\n" + self.heading
        self.check_visible_write(self.prefix + tail,
                                 self.prefix + b"\n" + self.heading + b"- [ ] real\n\n" + tail)

    def test_reject_empty_or_multiline_item(self):
        self.seed(self.prefix)
        for item in ("  ", "- [ ] a\n- [ ] b", "- [ ] a\r## 2027-01-01"):
            with self.subTest(item=item):
                self.check_failure(self.write(item), "Expected one non-empty Tickler item line")
                self.check_file(self.prefix, 0o600, 0)

    def test_publication_failure_cleans_up_and_does_not_install_template(self):
        # Fail at the real publication boundary, after staging the complete item.
        root = self.target.parent.parent
        (root / "sitecustomize.py").write_text(
            "import os, pathlib\n"
            "def fail(src, dst):\n"
            "    staged = pathlib.Path(src)\n"
            "    assert staged.parent == pathlib.Path(dst).parent\n"
            "    if pathlib.Path(dst).exists():\n"
            "        assert staged.stat().st_mode & 0o777 == 0o600\n"
            "    assert staged.read_bytes().count(b'- [ ] fixture') == 1\n"
            "    raise OSError('forced replace failure')\n"
            "os.replace = fail\n"
        )
        for data in (None, self.prefix + b"\n" + self.heading + b"- [ ] old\n"):
            with self.subTest(data=data):
                if data is not None:
                    self.seed(data)
                result = self.write(PYTHONPATH=str(root))
                self.check_failure(result, "Tickler write failed: forced replace failure")
                self.check_file(data, 0o600, 0)

    def test_concurrent_writers_share_one_new_section(self):
        self.check_competing_writers(self.prefix)

    def test_concurrent_writers_leave_example_intact(self):
        self.check_competing_writers(self.prefix + b"```\n" + self.heading + b"```\n")

    def check_competing_writers(self, prefix):
        self.seed(prefix + b"\n" + self.later)
        items = ["- [ ] alpha", "- [ ] beta"]
        writers = [subprocess.Popen([*self.command, item], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, umask=0o022)
                   for item in items]
        for writer in writers:
            stdout, stderr = writer.communicate(timeout=15)
            self.check_success(writer.returncode, stdout, stderr)
        start = prefix + b"\n" + self.heading
        bullets = [item.encode() + b"\n" for item in items]
        if self.target.read_bytes().startswith(start + bullets[1]):
            bullets.reverse()
        self.check_file(start + b"".join(bullets) + b"\n" + self.later, 0o600, 2)


if __name__ == "__main__":
    unittest.main()
