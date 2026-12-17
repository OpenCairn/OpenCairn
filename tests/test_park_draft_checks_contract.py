"""Pre-write instructions for the paired Park session-log writers."""
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
PARKS = (ROOT / ".claude/commands/park.md", ROOT / "codex/skills/park/SKILL.md")


def section(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin + len(start))]


class ParkDraftChecksContractTests(unittest.TestCase):
    def test_counts_are_recomputed_before_the_log_write(self):
        for path in PARKS:
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                gate = section(text, "### 3. Write the session log", "**Metadata:**")
                self.assertIn("Before every write or revision", gate)
                self.assertIn("each derived count in the draft Summary and Key Insights", gate)
                self.assertIn("Exclude dates and identifiers", gate)
                self.assertIn("recompute from raw producer output", gate)
                self.assertIn("distinct proofs by proof ID", gate)
                self.assertIn("unit | producer | recomputed value", gate)
                self.assertIn("Correct discrepancies", gate)
                self.assertIn("qualify or omit unsupported counts", gate)

    def test_command_evidence_precedes_the_authored_check_disposition(self):
        for path in PARKS:
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                gate = section(text, "**Authored-check gate:**", "\n(c) ")
                command = gate.split("Enumerate the checks", 1)[0]
                self.assertIn("Before saving a read-only check", command)
                self.assertIn("only if local, safe, authorised and read-only", command)
                self.assertIn("exact command text on the intended host", command)
                self.assertIn("stated working directory", command)
                self.assertIn("observed exit status, discriminating stdout/stderr", command)
                self.assertIn("same-run positive control", command)
                self.assertIn("Never auto-execute prose, remote operations or mutations", command)
                self.assertIn("unsafe or the context is unavailable", command)
                self.assertIn("save a stated limitation", command)
                self.assertIn("host, working directory, exact command", gate)
                draft = section(text, "### 3. Write the session log", "**Metadata:**")
                self.assertIn("Apply Step 2(b)’s authored-check gate throughout the draft", draft)

    def test_alternate_writers_gate_the_draft_before_saving(self):
        for path in PARKS:
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                merge = section(text, "### 1. Merge-continuation check", "update-session-section.sh")
                quick = section(text, "#### Quick success path", "write-session.sh")
                for branch in (merge, quick):
                    self.assertIn("Step 3's draft gates", branch)
                self.assertIn("revised merged entry", merge)
                self.assertIn("before any replacement", quick)


if __name__ == "__main__":
    unittest.main()
