import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / ".claude/scripts/park-search-compare.py"
A = b"./docs/a.md\x003:alpha one\n"
B = b"./docs/b.md\x007:alpha two\n"


class SearchCompareTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def capture(self, name: str, phase: str, raw: bytes, scope: bytes = b"whole",
                command: bool = True) -> tuple:
        out, err = self.root / (name + ".out"), self.root / (name + ".err")
        out.write_bytes(raw)
        err.write_bytes(b"")
        digests = hashlib.sha256(scope + b"alpha").hexdigest()
        if command:
            digests += "\ncommand_sha256: " + hashlib.sha256(scope).hexdigest()
        Path(str(out) + ".receipt").write_text(
            "phase: %s\nmatch_mode: fixed\nexit_status: %d\nscope_sha256: %s\nstdout_sha256: %s\n"
            "stderr_sha256: %s\nrecords: %d\nneedle: alpha\n" % (
                phase, 0 if raw else 1, digests, hashlib.sha256(raw).hexdigest(),
                hashlib.sha256(b"").hexdigest(), raw.count(b"\n")), encoding="utf-8")
        return out, err

    def compare(self, before: tuple, after: tuple) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, before + after)],
                              capture_output=True, text=True, check=False)

    def test_order_is_no_delta_and_changed_text_at_one_line_is(self) -> None:
        initial = self.capture("initial", "initial", A + B)
        result = self.compare(initial, self.capture("reordered", "final", B + A))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("equal: 2 records", result.stdout)
        result = self.compare(initial, self.capture("edited", "final", A.replace(b"one", b"1") + B))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("removed 1x b'./docs/a.md':3 b'alpha one'", result.stdout)
        self.assertIn("added 1x b'./docs/a.md':3 b'alpha 1'", result.stdout)

    def test_receipts_with_and_without_the_command_digest_compare(self) -> None:
        old = self.capture("old", "initial", A + B, command=False)
        for command in (False, True):
            result = self.compare(old, self.capture("new", "final", B + A, command=command))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_readable_copies_are_written_beside_the_raw_output(self) -> None:
        long = b"./docs/c.pdf\x001:" + b"alpha" + b"Q" * 50_000 + b"\n"
        odd = b"./docs/d.md\x002:alpha \xff\xfe\x1b[31m caf\xc3\xa9\r\n"
        before = self.capture("initial", "initial", A + long + odd)
        after = self.capture("final", "final", A + long + odd)
        evidence = {p: p.read_bytes() for p in self.root.iterdir()}
        result = self.compare(before, after)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for out in (before[0], after[0]):
            copy = Path(str(out) + ".readable.txt")
            self.assertIn("readable copy: %s\n" % copy, result.stdout)
            head, first, cut, shown = copy.read_text(encoding="utf-8").splitlines()
            self.assertIn(hashlib.sha256(evidence[out]).hexdigest(), head)
            self.assertEqual(first, "./docs/a.md\t3:alpha one")
            self.assertTrue(cut.startswith("./docs/c.pdf\t1:alphaQQ"), cut[:80])
            self.assertTrue(cut.endswith(" [line cut: 50020 characters in all]"), cut[-80:])
            self.assertLess(len(cut), 500)
            self.assertEqual(shown, "./docs/d.md\t2:alpha \\xff\\xfe\\x1b[31m caf\u00e9\\x0d")
        self.assertEqual(evidence, {p: p.read_bytes() for p in evidence})
        copies = {p: p.read_bytes() for p in self.root.glob("*.readable.txt")}
        self.assertEqual(self.compare(before, after).returncode, 0)
        self.assertEqual(copies, {p: p.read_bytes() for p in self.root.glob("*.readable.txt")})
        self.assertEqual(len(list(self.root.iterdir())), len(evidence) + 2)

    def test_readable_copy_is_bounded_and_counts_what_it_leaves_out(self) -> None:
        raw = b"".join(b"./docs/a.md\x00%d:alpha %s\n" % (n, b"x" * 100) for n in range(1, 10_001))
        before, after = self.capture("initial", "initial", raw), self.capture("final", "final", raw)
        self.assertEqual(self.compare(before, after).returncode, 0)
        copy = Path(str(after[0]) + ".readable.txt")
        self.assertLessEqual(copy.stat().st_size, 200_000)
        lines = copy.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-1], "[%d more lines]" % (10_000 - len(lines[1:-1])))

    def test_readable_copy_never_replaces_a_file_it_did_not_write(self) -> None:
        before, after = self.capture("initial", "initial", A), self.capture("final", "final", A)
        other = Path(str(after[0]) + ".readable.txt")
        other.write_text("something else\n", encoding="utf-8")
        result = self.compare(before, after)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(other.read_text(encoding="utf-8"), "something else\n")
        self.assertIn("no readable copy", result.stderr)
        self.assertNotIn("readable copy: %s" % other, result.stdout)

    def test_a_repeat_final_compares_with_the_previous_final(self) -> None:
        first = self.capture("final-1", "final", A + B)
        result = self.compare(first, self.capture("final-2", "final", B + A))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.compare(first, self.capture("final-3", "final", A))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("removed 1x b'./docs/b.md':7", result.stdout)
        # Still inconclusive: another scope, or an initial search in the final position.
        self.assertEqual(self.compare(first, self.capture("other", "final", A + B, b"subset")).returncode, 2)
        self.assertEqual(self.compare(first, self.capture("late", "initial", A + B)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
