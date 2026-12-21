"""Pre-write instructions for Park drafts, routes and repairs."""
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
PARKS = (ROOT / ".claude/commands/park.md", ROOT / "codex/skills/park/SKILL.md")
CLOSEOUTS = (ROOT / ".claude/commands/_closeout.md", ROOT / "codex/skills/_closeout.md")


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

    def test_each_pass_is_compared_with_evidence_for_a_rival_cause(self):
        for path in PARKS:
            with self.subTest(path=path):
                gate = section(path.read_text(encoding="utf-8"), "**Authored-check gate:**", "\n(c) ")
                negative = section(gate, "| under-negative:", "| fail:")
                self.assertIn("rival cause per clause", negative)
                self.assertIn("observed result or isolation proof", negative)
                self.assertIn("cite the source or producer branch", gate)
                self.assertIn("For unchanged behaviour, retain an independent pre-change pass", gate)
                self.assertIn("Predictions alone", gate)
                self.assertRegex(gate, r"same pass.*missing evidence or control.*save only a limitation")

    def test_producer_outcomes_have_clause_specific_actions(self):
        for path in PARKS:
            with self.subTest(path=path):
                gate = section(path.read_text(encoding="utf-8"), "**Authored-check gate:**", "\n(c) ")
                row = section(gate, "`check:", "| control:")
                self.assertIn("pass: <clause → observation → action>", row)
                for field in ("fail", "not-yet"):
                    self.assertIn(f"{field}: <observation → action", row)
                outcomes = section(gate, "Trace each clause", "Keep the saved item")
                for case in ("progress", "empty output", "before a first match", "missing input",
                             "dead process", "hung process", "failure after a success marker",
                             "partial output", "Confirm completion against final status"):
                    self.assertIn(case, outcomes)
                self.assertIn("producer", outcomes)
                self.assertIn("each component’s result to its own input", outcomes)
                self.assertIn("one input supply another’s success row", outcomes)
                self.assertIn("independent per-input evidence in the saved pass or state the limitation", outcomes)
                self.assertIn("every allowed exception", outcomes)
                self.assertIn("deadline day", outcomes)
                self.assertIn("limitation", outcomes)

    def test_saved_check_survives_routing_and_deduplication(self):
        for path in PARKS:
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                gate = section(text, "**Authored-check gate:**", "\n(c) ")
                self.assertIn("Write the gated wording into the item before Step 3", gate)
                self.assertIn("observations and actions, or just the limitation", gate)
                routing = section(text, "### 7. Route open loops", "Output: `✓ Routed:")
                self.assertIn("Step 2(b)’s authored-check gate before saving", routing)
                readback = section(routing, "After routing or deduplication", "`✓ Covered:")
                self.assertIn("re-read the saved line", readback)
                self.assertIn("open its linked record", readback)
                self.assertIn("compare with the gated item", readback)
                for field in ("host", "version", "component", "alternative", "limitation",
                              "recovery", "trigger", "branch", "qualifier", "caveat"):
                    self.assertIn(field, readback)
                self.assertIn("repair omissions and re-read", readback)

    def test_each_park_repair_is_gated_before_writing_and_rebuilding(self):
        for path in CLOSEOUTS:
            with self.subTest(path=path):
                review = section(path.read_text(encoding="utf-8"), "## Independent review", "## Completion evidence")
                loop = section(review, "**A coverage finding", "Rerun the saved assembly script")
                gate = loop[:loop.index("normal locked")]
                self.assertIn("**Park only.**", gate)
                self.assertIn("Before saving remediation in each fix round", gate)
                self.assertIn("rerun Step 2(b)’s authored-check gate", gate)
                self.assertIn("every added or revised check", gate)
                self.assertIn("print its `check:` line", gate)
                self.assertIn("wording or limitation", gate)
                self.assertIn("before rebuilding the brief", gate)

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
