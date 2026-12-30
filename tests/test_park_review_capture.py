"""End-to-end regression fixtures for completion and captured review evidence."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).parents[1] / "codex/skills/park/scripts/park-review.py"


class TargetedCompletionTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="park-review-targeted-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.vault = self.base / "vault"
        self.vault.mkdir()
        self.config = self.base / "config"
        self.env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.base),
                    "VAULT_PATH": str(self.vault), "CLAUDE_CONFIG_DIR": str(self.config),
                    "OPENCAIRN_SESSION_ID": "targeted-fixture"}
        begun = self.run_review("begin-run")
        self.assertEqual(begun.returncode, 0, begun.stderr)
        self.root = Path(json.loads(begun.stdout)["root"])
        self.target = self.vault / "reference.txt"
        self.target.write_text("A retained reference passage.\n", encoding="utf-8")
        self.log = self.vault / "log.md"
        self.log.write_text(
            "## Session 1 - Fixture\n\n### Summary\nRetained a source.\n\n"
            "### Files Created\nNone\n\n"
            f"### Files Updated\n- `{self.target}` - reference\n- `{self.log}` - record\n\n"
            "### Pickup Context\n**For next session:** None.\n**Project:** None\n",
            encoding="utf-8")
        for path in (self.target, self.log):
            result = self.run_review("classify", "--vault", str(self.vault), "--path", str(path),
                                     "--semantic", "--targeted", "--inspection-target", "session delta")
            self.assertEqual(result.returncode, 0, result.stderr)
        for kind, text in (("propagation", "Checked empty enumeration."),):
            result = self.run_review("capture", "--kind", kind, "--label", "fixture", stdin=text)
            self.assertEqual(result.returncode, 0, result.stderr)
        verifier = self.run_review("run-verifier", "--", sys.executable, "-c", "print('RESULT: PASS')")
        self.assertEqual(verifier.returncode, 0, verifier.stderr)
        self.build()

    def run_review(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HELPER), *args], env=self.env, input=stdin,
                              text=True, capture_output=True, timeout=60)

    def build(self) -> None:
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log),
                                 "--number", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.brief = self.root / "review-brief.md"
        self.report = f"COMPLETE {hashlib.sha256(self.brief.read_bytes()).hexdigest()}\nTerminal state: clean\n"

    def record(self, report: str | None = None) -> subprocess.CompletedProcess:
        return self.run_review("record-audit", "--reviewer", "fixture", "--from-brief",
                               stdin=self.report if report is None else report)

    def receipts(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in
                (self.config / ".session-state/.park-audit-receipts").glob("*.json")]

    def test_all_targeted_clean_review_writes_completion_without_full_read_reuse(self):
        result = self.record()
        self.assertEqual(result.returncode, 0, result.stderr)
        receipts = self.receipts()
        self.assertEqual(len(receipts), 1, result.stdout)
        self.assertEqual(receipts[0]["status"], "clean")
        self.assertEqual(receipts[0]["schema"], 3)
        self.assertEqual(receipts[0]["kind"], "completion")
        self.assertTrue(receipts[0]["completion"])
        self.assertEqual(receipts[0]["files"], [])
        self.assertEqual(receipts[0]["reviewed_files"], [])
        self.assertEqual({p["path"] for p in receipts[0]["completion_files"]},
                         {str(self.target), str(self.log)})

    def test_all_targeted_rejects_wrong_or_missing_completion_digest(self):
        for report in ("Terminal state: clean\n", "COMPLETE " + "0" * 64 + "\nTerminal state: clean\n"):
            with self.subTest(report=report):
                result = self.record(report)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("completion attestation", result.stderr)
        self.assertEqual(self.receipts(), [])

    def test_terminal_state_must_be_the_exact_final_line_lookup_reads(self):
        complete = self.report.splitlines()[0]
        for tail in ("**Terminal state:** clean.", "- `Terminal state: clean`",
                     "## Terminal state — clean", "Terminal state: clean\nTrailing note."):
            with self.subTest(tail=tail):
                result = self.record(f"{complete}\n{tail}\n")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("terminal state is not clean", result.stderr)
        self.assertEqual(self.receipts(), [])
        result = self.record(f"{complete}\nTerminal state: clean\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        # The completion retention/lookup predicate accepts what record-audit accepted.
        self.assertTrue(all(r["report"].rstrip().endswith("Terminal state: clean")
                            for r in self.receipts()))

    def test_targeted_source_change_rejects_old_completion(self):
        self.target.write_text("Changed after review.\n", encoding="utf-8")
        result = self.record()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed after review", result.stderr)
        self.assertEqual(self.receipts(), [])

    def targeted_second_session(self) -> bytes:
        self.log.write_bytes(self.log.read_bytes() +
            b"\n\n## Session 2 - Earlier owned work\n\n### Summary\nOWNED wording.\n")
        classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", "--inspection-target", "Session 2 Summary: OWNED wording")
        self.assertEqual(classified.returncode, 0, classified.stderr)
        self.build()
        return self.log.read_bytes()

    def test_targeted_work_in_another_existing_session_cannot_be_overwritten(self):
        original = self.targeted_second_session()
        self.log.write_bytes(original.replace(b"OWNED wording", b"OVERWRITTEN wording"))
        rejected = self.record()
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("changed after review", rejected.stderr)
        self.assertEqual(self.receipts(), [])

    def test_targeted_existing_sessions_allow_a_fresh_session_append(self):
        original = self.targeted_second_session()
        writer = Path(__file__).parents[1] / ".claude/scripts/write-session.sh"
        appended = subprocess.run(["bash", str(writer), str(self.log), "--auto-number", "Concurrent work", "09:00am"],
            input="### Summary\nIndependent fixture work.\n", text=True, capture_output=True,
            env={**self.env, "OPENCAIRN_SESSION_ID": "concurrent-fixture"})
        self.assertEqual(appended.returncode, 0, appended.stderr)
        self.assertIn("Session number assigned: 3", appended.stdout)
        self.assertTrue(self.log.read_bytes().startswith(original))
        accepted = self.record()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.receipts()[0]["kind"], "completion")
        self.assertEqual(self.receipts()[0]["files"], [])

    def test_targeted_last_session_allows_only_a_new_session_append(self):
        original = self.log.read_bytes()
        writer = Path(__file__).parents[1] / ".claude/scripts/write-session.sh"
        appended = subprocess.run(["bash", str(writer), str(self.log), "--auto-number", "Concurrent work", "09:00am"],
            input="### Summary\nIndependent fixture work.\n", text=True, capture_output=True,
            env={**self.env, "OPENCAIRN_SESSION_ID": "concurrent-fixture"})
        self.assertEqual(appended.returncode, 0, appended.stderr)
        self.assertIn("Session number assigned: 2", appended.stdout)
        self.assertTrue(self.log.read_bytes().startswith(original))
        accepted = self.record()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_targeted_existing_session_tail_change_requires_rebuild(self):
        original = self.targeted_second_session()
        self.log.write_bytes(original + b"\nAn unproved addendum inside the owned Session 2.\n")
        rejected = self.record()
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("changed after review", rejected.stderr)
        self.assertEqual(self.receipts(), [])

    def test_targeted_append_cannot_duplicate_an_existing_session_heading(self):
        original = self.targeted_second_session()
        self.log.write_bytes(original + b"\n\n## Session 2 - Duplicate locator\n\n### Summary\nAmbiguous.\n")
        rejected = self.record()
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("changed after review", rejected.stderr)
        self.assertEqual(self.receipts(), [])

    def assigned_beside_other_entry(self, *targets: str) -> bytes:
        self.log.write_bytes(b"# Day log\n\n" + self.log.read_bytes() +
            b"\n## Session 2 - Other writer\n\n### Summary\nOTHER wording.\n")
        classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", *[arg for target in targets for arg in ("--inspection-target", target)])
        self.assertEqual(classified.returncode, 0, classified.stderr)
        self.build()
        return self.log.read_bytes()

    def test_fenced_entry_edits_require_rebuild_but_other_writers_can_continue(self):
        example = (b"```markdown\n## Session 8 - example\n### Files Updated\n"
                   b"- `decoy.md` - example\n```\nAfter example.")
        self.log.write_bytes(self.log.read_bytes().replace(b"Retained a source.", example)
                             .replace(b" - record\n", b" - record\n~~~\n- `hidden.md` - sample\n~~~\n"))
        original = self.assigned_beside_other_entry("Session 1 Summary and Files rows")
        self.assertIn(example, self.brief.read_bytes())
        self.assertNotIn(b"OTHER wording.", self.brief.read_bytes())
        for changed in (original.replace(b"decoy.md", b"changed.md"),
                        original.replace(b"After example.", b"Revised."),
                        original.replace(b" - record", b" - revised record"),
                        original.replace(b"```\nAfter", b"``\nAfter"),
                        original + b"\n## Session 01 - Duplicate\n"):
            with self.subTest(change=changed):
                self.log.write_bytes(changed)
                rejected = self.record()
                self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
                self.assertEqual(self.receipts(), [])
        self.log.write_bytes(original.replace(b"OTHER wording.", b"Other writer revised.") +
                             b"\n## Session 8 - Genuine\n~~~\n## Session 1 - example\n~~~\n")
        accepted = self.record()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_pure_append_uses_only_structural_session_numbers(self):
        original = self.targeted_second_session()
        for tail in (b"\n```\n## Session 3 - example\n```\n",
                     b"\n## Session 3 - New\n~~~\n## Session 2 - example\n"):
            self.log.write_bytes(original + tail)
            rejected = self.record()
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(self.receipts(), [])
        self.log.write_bytes(original + b"\n## Session 3 - New\n~~~\n## Session 2 - example\n~~~\n")
        accepted = self.record()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_targeted_log_tolerates_edits_inside_another_existing_entry(self):
        original = self.assigned_beside_other_entry("Session 1 Summary and Files rows")
        self.log.write_bytes(original.replace(b"OTHER wording.", b"OTHER wording, revised by its own writer.") +
            b"\n## Session 3 - Later writer\n\n### Summary\nAppended.\n")
        accepted = self.record()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.receipts()[0]["kind"], "completion")

    def test_targeted_log_refuses_edits_to_the_assigned_entry_or_preamble(self):
        original = self.assigned_beside_other_entry("Session 1 Summary and Files rows")
        # Text edits to the assigned entry trip the session-block hash first. A
        # line-ending change inside it survives that text-level hash, so only the
        # byte comparison of the assigned entry can refuse it; the preamble is
        # outside the block, so it also reaches the entry-level comparison.
        session_block = "session block changed after review"
        entry_level = "completion file changed after review"
        assigned = original.split(b"\n## Session 2", 1)[0].split(b"# Day log\n\n", 1)[1]
        for old, new, message in (
                (b"Retained a source.", b"Retained a different source.", session_block),
                (b"### Pickup Context", b"### Pickup Context\nUnreviewed addendum.", session_block),
                (assigned, assigned.replace(b"\n", b"\r\n"), entry_level),
                (b"# Day log", b"# Day log, edited", entry_level)):
            with self.subTest(edit=new[:40], message=message):
                self.log.write_bytes(original.replace(old, new, 1).replace(b"OTHER wording", b"OTHER revised"))
                rejected = self.record()
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn(message, rejected.stderr)
        self.assertEqual(self.receipts(), [])

    def test_targeted_log_without_inspection_targets_fails_closed(self):
        self.log.write_bytes(b"# Day log\n\n" + self.log.read_bytes() +
            b"\n## Session 2 - Other writer\n\n### Summary\nOTHER wording.\n")
        classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
                                     "--reference", "--reason", "fixture log")
        self.assertEqual(classified.returncode, 0, classified.stderr)
        self.build()
        manifest = json.loads((self.root / "review-brief-manifest.json").read_text())
        entry = next(item for item in manifest["targeted_review"] if item["path"] == str(self.log))
        self.assertEqual(entry["inspection_targets"], [])
        self.log.write_bytes(self.log.read_bytes().replace(b"OTHER wording.", b"OTHER revised."))
        rejected = self.record()
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("completion file changed after review", rejected.stderr)
        self.assertEqual(self.receipts(), [])

    def test_targeted_log_other_entry_edit_needs_targets_scoped_to_the_assigned_entry(self):
        base = self.log.read_bytes()
        for targets in (("session delta",), ("Session 1 Summary", "Session 2 Summary: OTHER wording")):
            with self.subTest(targets=targets):
                self.log.write_bytes(base)
                original = self.assigned_beside_other_entry(*targets)
                self.log.write_bytes(original.replace(b"OTHER wording.", b"OTHER revised."))
                rejected = self.record()
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("changed after review", rejected.stderr)
        self.assertEqual(self.receipts(), [])

    def test_targeted_snapshot_and_brief_tampering_are_rejected(self):
        manifest = json.loads((self.root / "review-brief-manifest.json").read_text())
        snapshot = Path(manifest["targeted_review"][0]["source_snapshot"])
        snapshot.write_text("tampered snapshot", encoding="utf-8")
        result = self.record()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("snapshot missing or corrupt", result.stderr)
        self.assertEqual(self.receipts(), [])
        self.brief.write_text("replacement brief", encoding="utf-8")
        result = self.record()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("brief changed", result.stderr)

    def test_targeted_report_cannot_fake_a_full_read_attestation(self):
        report = "ATTEST " + hashlib.sha256(self.target.read_bytes()).hexdigest() + f" {self.target}\n" + self.report
        result = self.record(report)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected attestation", result.stderr)

    def test_added_capture_requires_rebuild(self):
        captured = self.run_review("capture", "--kind", "evidence", "--label", "late",
                                   "--source", "fixture", "--provenance", "primary", "--passage", "Late evidence.", stdin="Late evidence.")
        self.assertEqual(captured.returncode, 0, captured.stderr)
        result = self.record()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inputs changed", result.stderr)

    def test_stale_generation_remains_rejected(self):
        path = self.root / "review-brief-manifest.json"
        manifest = json.loads(path.read_text())
        manifest["run_generation"] = "0" * 32
        path.write_text(json.dumps(manifest))
        result = self.record()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("different park generation", result.stderr)

    def test_standalone_source_attestation_is_not_same_generation_completion(self):
        digest = hashlib.sha256(self.target.read_bytes()).hexdigest()
        imported = self.run_review("record-audit", "--reviewer", "fixture", "--file", str(self.target),
                                   stdin=f"ATTEST {digest} {self.target}\nTerminal state: clean\n")
        self.assertEqual(imported.returncode, 0, imported.stderr)
        source_receipt = self.receipts()[0]
        self.assertEqual(source_receipt["kind"], "source-attestation")
        self.assertFalse(source_receipt["completion"])
        self.assertNotIn("session_log", source_receipt)
        completed = self.record()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        completion = next(item for item in self.receipts() if item["kind"] == "completion")
        self.assertEqual(source_receipt["run_generation"], completion["run_generation"])
        self.assertTrue(completion["completion"])
        self.assertEqual(completion["session_log"], str(self.log))
        self.assertEqual(completion["session_number"], 1)
        self.assertEqual(hashlib.sha256(Path(completion["manifest_snapshot"]).read_bytes()).hexdigest(),
                         completion["manifest_sha256"])
        self.assertEqual(hashlib.sha256(Path(completion["brief_snapshot"]).read_bytes()).hexdigest(),
                         completion["brief_sha256"])

    def test_full_read_report_replay_cannot_accept_new_packet_with_unchanged_sources(self):
        for path in (self.target, self.log):
            classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(path), "--semantic")
            self.assertEqual(classified.returncode, 0, classified.stderr)
        self.build()
        first = json.loads((self.root / "review-brief-manifest.json").read_text())
        attest = "".join(f"ATTEST {item['sha256']} {item['path']}\n" for item in first["full_read"])
        old_report = attest + self.report
        captured = self.run_review("capture", "--kind", "evidence", "--label", "new packet fact",
                                   "--source", "fixture", "--provenance", "primary", "--passage", "A new review input.", stdin="A new review input.")
        self.assertEqual(captured.returncode, 0, captured.stderr)
        self.build()
        second = json.loads((self.root / "review-brief-manifest.json").read_text())
        self.assertEqual({x["path"]: x["sha256"] for x in first["full_read"]},
                         {x["path"]: x["sha256"] for x in second["full_read"]})
        self.assertNotEqual(first["brief_sha256"], second["brief_sha256"])
        stale = self.record(old_report)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("stale completion attestation", stale.stderr)
        unbound = self.record(attest + "Terminal state: clean\n")
        self.assertNotEqual(unbound.returncode, 0)
        self.assertIn("completion attestation", unbound.stderr)
        accepted = self.record(attest + self.report)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_full_read_report_replay_across_new_generation_is_rejected(self):
        for path in (self.target, self.log):
            self.assertEqual(self.run_review("classify", "--vault", str(self.vault),
                "--path", str(path), "--semantic").returncode, 0)
        self.build()
        first = json.loads((self.root / "review-brief-manifest.json").read_text())
        attest = "".join(f"ATTEST {item['sha256']} {item['path']}\n" for item in first["full_read"])
        old_report = attest + self.report
        self.root = Path(json.loads(self.run_review("begin-run").stdout)["root"])
        for path in (self.target, self.log):
            self.assertEqual(self.run_review("classify", "--vault", str(self.vault),
                "--path", str(path), "--semantic").returncode, 0)
        self.assertEqual(self.run_review("capture", "--kind", "propagation", "--label", "nil",
            stdin="Checked empty enumeration.").returncode, 0)
        self.assertEqual(self.run_review("run-verifier", "--", sys.executable, "-c",
            "print('RESULT: PASS')").returncode, 0)
        self.build()
        second = json.loads((self.root / "review-brief-manifest.json").read_text())
        self.assertNotEqual(first["run_generation"], second["run_generation"])
        self.assertEqual({x["path"]: x["sha256"] for x in first["full_read"]},
                         {x["path"]: x["sha256"] for x in second["full_read"]})
        replay = self.record(old_report)
        self.assertNotEqual(replay.returncode, 0)
        self.assertIn("stale completion attestation", replay.stderr)
        self.assertEqual(self.record(attest + self.report).returncode, 0)

    def test_removed_new_manifest_binding_cannot_downgrade_to_legacy(self):
        path = self.root / "review-brief-manifest.json"
        manifest = json.loads(path.read_text())
        manifest.pop("completion_binding")
        manifest["schema"] = 2
        path.write_text(json.dumps(manifest))
        (self.root / "completion-binding.json").unlink()
        result = self.record()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("completion binding", result.stderr)

    def test_partial_standalone_import_does_not_shrink_a_multifile_report(self):
        report = (f"ATTEST {hashlib.sha256(self.target.read_bytes()).hexdigest()} {self.target}\n"
                  f"ATTEST {hashlib.sha256(self.log.read_bytes()).hexdigest()} {self.log}\nTerminal state: clean\n")
        result = self.run_review("record-audit", "--reviewer", "fixture", "--file", str(self.target), stdin=report)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected attestation", result.stderr)
        self.assertEqual(self.receipts(), [])

    def test_cited_companion_requires_attribution_or_captured_source(self):
        companion = self.vault / "companion - evidence.md"
        companion.write_text("A supporting pre-state passage.\n")
        classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(self.target),
            "--semantic", "--targeted", "--inspection-target", f"Source passage in `{companion}`")
        self.assertEqual(classified.returncode, 0, classified.stderr)
        args = ["build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1", "--check-dependencies"]
        missing = self.run_review(*args)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(str(companion), missing.stderr)
        self.assertIn("Dependency coverage", missing.stderr)
        captured = self.run_review("capture", "--kind", "prestate", "--source", str(companion),
                                   "--label", "companion", "--passage", "A supporting pre-state passage.", stdin=companion.read_text())
        self.assertEqual(captured.returncode, 0, captured.stderr)
        covered = self.run_review(*args)
        self.assertEqual(covered.returncode, 0, covered.stderr)
        manifest = json.loads((self.root / "review-brief-manifest.json").read_text())
        self.assertIn(str(companion), manifest["dependency_coverage"]["covered"])
        self.assertEqual(manifest["dependency_coverage"]["missing"], [])

    def test_remote_row_needs_exact_mutation_command_in_strict_dependency_mode(self):
        remote = "fixture-host:/opt/tool"
        self.log.write_text(self.log.read_text().replace("### Pickup Context", f"- `{remote}` (remote) - simulated fixture\n\n### Pickup Context"))
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", "--inspection-target", "Session 1").returncode, 0)
        args = ["build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1", "--check-dependencies"]
        missing = self.run_review(*args)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("missing_remote_mutation", missing.stderr)
        captured = self.run_review("capture", "--kind", "record", "--source", "simulated fixture",
            "--provenance", "unverified", "--label", "remote transfer fixture", "--mutation-for", remote,
            "--command", "scp local-fixture fixture-host:/opt/tool", "--cwd", str(self.base), "--exit-status", "0",
            stdin="A simulated command receipt for the isolated fixture; no remote action is executed.")
        self.assertEqual(captured.returncode, 0, captured.stderr)
        self.assertEqual(self.run_review(*args).returncode, 0)

    def test_rejected_mutation_capture_leaves_no_receipt(self):
        before = sorted((self.root / "captures").iterdir())
        rejected = self.run_review("capture", "--kind", "propagation", "--label", "incomplete",
                                   "--mutation-for", "fixture-host:/opt/tool", stdin="A rejected receipt.")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("mutation evidence requires", rejected.stderr)
        self.assertEqual(sorted((self.root / "captures").iterdir()), before)

    def test_one_mutation_receipt_covers_several_remote_rows(self):
        remotes = ["fixture-host:/opt/a", "fixture-host:/opt/b"]
        rows = "".join(f"- `{remote}` (remote) - simulated fixture\n" for remote in remotes)
        self.log.write_text(self.log.read_text().replace("### Pickup Context", rows + "\n### Pickup Context"))
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", "--inspection-target", "Session 1").returncode, 0)
        args = ["build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1", "--check-dependencies"]
        captured = self.run_review("capture", "--kind", "record", "--source", "simulated fixture",
            "--provenance", "unverified", "--label", "shared transfer fixture",
            *[arg for remote in remotes for arg in ("--mutation-for", remote)],
            "--command", "rsync local-fixture fixture-host:/opt/", "--cwd", str(self.base), "--exit-status", "0",
            stdin="One simulated transfer receipt for both rows; no remote action is executed.")
        self.assertEqual(captured.returncode, 0, captured.stderr)
        built = self.run_review(*args)
        self.assertEqual(built.returncode, 0, built.stderr)

    def test_build_prints_section_byte_counts_and_embeds_only_the_latest_propagation(self):
        payload = "bulk evidence line\n" * 400
        for kind, extra, text in (("evidence", ["--source", "fixture", "--provenance", "unverified", "--passage", "bulk evidence line"], payload),
                                  ("propagation", [], "LATER-ROUND propagation result.")):
            self.assertEqual(self.run_review("capture", "--kind", kind, "--label", "bulk", *extra,
                                             stdin=text).returncode, 0)
        built = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertEqual(built.returncode, 0, built.stderr)
        line = next((x for x in built.stdout.splitlines() if x.startswith("Brief bytes: ")), "")
        prefix = f"Brief bytes: {self.brief.stat().st_size} total; Out-of-band evidence "
        self.assertTrue(line.startswith(prefix), built.stdout)
        self.assertGreater(int(line[len(prefix):].split(";")[0]), len(payload))
        self.assertIn("; Session N block ", line)
        brief = self.brief.read_text()
        self.assertIn("LATER-ROUND propagation result.", brief)
        self.assertNotIn("Checked empty enumeration.", brief)

    def test_manual_support_cannot_omit_or_blank_its_passage(self):
        before = set((self.root / "captures").glob("*.json"))
        for kind in ("evidence", "prestate"):
            for provenance in ("primary", "secondary", "unverified"):
                for extra in ([], ["--passage", ""], ["--passage", " \n"]):
                    with self.subTest(kind=kind, provenance=provenance, extra=extra):
                        result = self.run_review("capture", "--kind", kind, "--source", "fixture",
                            "--label", "Deployment completed", "--provenance", provenance,
                            *extra, stdin="Startup only; no deployment result.\n")
                        self.assertNotEqual(result.returncode, 0, result.stdout)
                        self.assertIn("--passage", result.stderr)
        self.assertEqual(set((self.root / "captures").glob("*.json")), before)

    def test_manual_support_retains_matching_passage_for_both_kinds(self):
        for kind in ("evidence", "prestate"):
            rejected = self.run_review("capture", "--kind", kind, "--source", "fixture",
                "--label", "Observed result", "--provenance", "primary",
                "--passage", "DEPLOYED revision abc", stdin="Startup only; no deployment result.\n")
            self.assertEqual(rejected.returncode, 1, rejected.stdout)
            result = self.run_review("capture", "--kind", kind, "--source", "fixture",
                "--label", "Observed result", "--provenance", "primary",
                "--passage", "DEPLOYED revision abc", stdin="Invocation: deploy\nDEPLOYED revision abc\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(Path(result.stdout.strip().split("Receipt: ", 1)[1]).read_text())
            self.assertEqual(receipt["kind"], kind)
            self.assertEqual(receipt["passage"], "DEPLOYED revision abc")
        self.build()
        brief = self.brief.read_text()
        self.assertIn("DEPLOYED revision abc", brief.split("## Relevant pre-state receipts", 1)[1]
                      .split("## Out-of-band evidence", 1)[0])
        self.assertIn("DEPLOYED revision abc", brief.split("## Out-of-band evidence", 1)[1])

    def test_records_and_legacy_unchecked_captures_are_not_claim_support(self):
        result = self.run_review("capture", "--kind", "record", "--source", "caller contract",
            "--label", "Acceptance criteria", stdin="Preserve unfinished tasks.\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        # Earlier generations can be reopened, but unchecked text is not promoted to evidence.
        for kind in ("evidence", "prestate"):
            (self.root / "captures" / ("legacy-" + kind + ".json")).write_text(json.dumps({
                "schema": 1, "run_generation": self.root.name, "kind": kind,
                "captured_at": "2001-01-01", "label": "Earlier unchecked receipt",
                "source": "fixture", "provenance": "primary", "text": "UNCHECKED " + kind}))
        built = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertIn("sources drawn on 0 → excerpts embedded 0", built.stdout)
        brief = self.brief.read_text()
        records = brief.split("## Retained records (not claim support)", 1)[1].split("## Relevant pre-state", 1)[0]
        self.assertIn("Preserve unfinished tasks.", records)
        self.assertIn("UNCHECKED evidence", records)
        self.assertIn("UNCHECKED prestate", records)
        self.assertNotIn("UNCHECKED", brief.split("## Relevant pre-state", 1)[1])
        self.assertNotEqual(self.run_review("capture", "--kind", "record", "--label", "bad",
            "--passage", "text", stdin="text").returncode, 0)

    def test_raw_retention_is_separate_from_raw_passage_support(self):
        raw = self.base / "native-output.bin"
        raw.write_bytes(b"\xff\x00DEPLOYED revision abc\r\n")
        for kind in ("evidence", "prestate"):
            result = self.run_review("capture", "--kind", kind, "--source", "fixture",
                "--label", "Raw receipt", "--provenance", "primary", "--raw-file", str(raw))
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(Path(result.stdout.strip().split("Receipt: ", 1)[1]).read_text())
            self.assertEqual(receipt["kind"], "record")
            self.assertEqual(Path(receipt["raw"]["path"]).read_bytes(), raw.read_bytes())
        built = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertIn("sources drawn on 0 → excerpts embedded 0", built.stdout)
        for passage, expected in (("DEPLOYED revision xyz", 1), ("DEPLOYED revision abc", 0)):
            result = self.run_review("capture", "--kind", "evidence", "--source", "fixture",
                "--label", "Raw support", "--provenance", "primary", "--raw-file", str(raw), "--passage", passage)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.build()
        evidence = self.brief.read_text().split("## Out-of-band evidence", 1)[1].split("## Session write ledger", 1)[0]
        self.assertIn("DEPLOYED revision abc", evidence)

    def test_brief_preserves_captured_span_bytes_between_fence_newlines(self):
        spans = {"evidence": '  printf "%s" "build log"  ', "prestate": "\told = 1  \r\n\n"}
        for kind, text in spans.items():
            result = self.run_review("capture", "--kind", kind, "--label", "Recovered span",
                                     "--source", "fixture", "--provenance", "primary",
                                     "--passage", text, stdin=text)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.build()
        brief = self.brief.read_bytes()
        for text in spans.values():
            self.assertIn(b"```text\n" + text.encode() + b"\n```", brief)

    def test_empty_capture_is_refused(self):
        result = self.run_review("capture", "--kind", "evidence", "--label", "user authorisation",
                                 "--source", "fixture", "--provenance", "primary", stdin=" \n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing empty evidence receipt", result.stderr)

    def test_capture_passage_refuses_a_receipt_that_lacks_it(self):
        def capture(stdin):
            return self.run_review("capture", "--kind", "evidence", "--label", "user authorisation",
                                   "--source", "fixture", "--provenance", "primary",
                                   "--passage", "go ahead and publish", stdin=stdin)
        missing = capture("session started; instructions loaded\n")
        self.assertNotEqual(missing.returncode, 0, missing.stdout)
        self.assertIn("lacks the declared --passage", missing.stderr)
        held = capture("user: go ahead and publish\n")
        self.assertEqual(held.returncode, 0, held.stderr)
        raw = self.base / "raw.txt"
        for body, ok in (("startup banner only\n", False), ("user: go ahead and publish\n", True)):
            raw.write_text(body)
            result = self.run_review("capture", "--kind", "evidence", "--label", "raw output",
                                     "--source", "fixture", "--provenance", "primary",
                                     "--raw-file", str(raw), "--passage", "go ahead and publish")
            self.assertEqual(result.returncode == 0, ok, result.stderr)
        blank = self.run_review("capture", "--kind", "evidence", "--label", "user authorisation",
                                "--source", "fixture", "--provenance", "primary",
                                "--passage", " ", stdin="startup banner only\n")
        self.assertNotEqual(blank.returncode, 0, blank.stdout)

    def test_web_run_open_detection_ignores_key_order(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("park_review_web", HELPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        opens = [
            'await tools.web__run({"open":[{"ref_id":"u"}]})',
            'await tools.web__run({"response_length":"long","open":[{"ref_id":"u"}]})',
            "await tools.web__run({response_length: 'long', fetch: [{url: 'u'}]})",
        ]
        not_opens = [
            'await tools.web__run({"search_query":[{"q":"open: now"}]})',
            "await tools.web__run({search_query: [{q: 'x', meta: {open: 1}}]})",
        ]
        for source in opens:
            with self.subTest(source=source):
                self.assertTrue(module.web_run_opens(source))
        for source in not_opens:
            with self.subTest(source=source):
                self.assertFalse(module.web_run_opens(source))

    def test_native_tool_families_content_blocks_and_async_wait_keep_passage_support(self):
        url = "https://example.invalid/source"
        passage = "The retained source says the limit is 12 units."
        records = [
            {"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "exec-1",
                "name": "functions.exec", "input": f'await tools.web__run({{"response_length":"long","open":[{{"ref_id":"{url}"}}]}})'}},
            {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "exec-1",
                "output": [{"type": "text", "text": "Script running with cell ID cell-1"}]}},
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "wait-1",
                "name": "functions.wait", "arguments": json.dumps({"cell_id": "cell-1"})}},
            {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "wait-1",
                "output": json.dumps({"content": [{"type": "text", "text": passage},
                    {"type": "text", "text": "A later supporting paragraph."}]})}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "read-1",
                "name": "Read", "input": {"file_path": "/fixture/source.md"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "read-1",
                "content": [{"type": "text", "text": "Read result retained too."}]}]}},
        ]
        transcript = self.base / "rollout.jsonl"
        encoded_lines = [json.dumps(json.dumps(x)) if i == 3 else json.dumps(x) for i, x in enumerate(records)]
        transcript.write_bytes(("\r\n".join(encoded_lines) + "\r\n").encode("utf-8"))
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": url, "call_id": "exec-1", "passage": passage}]))
        result = self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
        self.assertEqual(result.returncode, 0, result.stderr)
        index = json.loads((self.root / "tool-source-index.json").read_text())
        self.assertEqual(len(index["records"]), 3)
        waited = next(item for item in index["records"] if item["call_id"] == "wait-1")
        self.assertEqual(waited["parent_call_id"], "exec-1")
        self.assertEqual(waited["requested_sources"], [url])
        self.assertEqual(waited["support"], [passage])
        receipt, = self.passage_receipts()
        self.assertEqual(receipt["tool_record"]["call_id"], "wait-1")
        self.assertEqual(receipt["tool_record"]["parent_call_id"], "exec-1")
        self.assertEqual(Path(waited["raw_path"]).read_bytes(), (encoded_lines[3] + "\r\n").encode("utf-8"))
        self.assertIn("A later supporting paragraph.", Path(waited["text_path"]).read_text())
        self.assertTrue(any(item["call_id"] == "read-1" for item in index["records"]))
        self.build()
        self.assertIn(passage, self.brief.read_text().split("## Out-of-band evidence", 1)[1])
        # A pre-upgrade claimed key must not suppress a freshly revalidated receipt.
        old_path, = (self.root / "captures").glob("evidence-*.json")
        old_receipt = json.loads(old_path.read_text())
        del old_receipt["passage"]
        old_path.write_text(json.dumps(old_receipt))
        repeated = self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        upgraded = [json.loads(p.read_text()) for p in (self.root / "captures").glob("evidence-*.json")]
        self.assertEqual(sum(p.get("passage") == passage for p in upgraded), 1)
        self.assertEqual(self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims)).returncode, 0)
        self.assertEqual(len(list((self.root / "captures").glob("evidence-*.json"))), 2)
        self.build()
        self.assertIn(passage, self.brief.read_text().split("## Out-of-band evidence", 1)[1])
        self.assertEqual(self.run_review("capture-tools", "--transcript", str(transcript)).returncode, 0)
        self.assertEqual(len(json.loads((self.root / "tool-source-index.json").read_text())["records"]), 3)

    def test_tool_source_claim_rejects_metadata_only_and_wrong_passage(self):
        url = "https://example.invalid/metadata"
        transcript = self.base / "metadata.jsonl"
        transcript.write_text("\n".join(json.dumps(x) for x in [
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "meta-1",
                "name": "web.run", "arguments": json.dumps({"open": [{"ref_id": url}]})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "meta-1",
                "output": {"url": url, "title": "A title without source text"}}},
        ]))
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": url, "passage": "A title without source text"}]))
        result = self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no captured passage supports", result.stderr)
        records = json.loads((self.root / "tool-source-index.json").read_text())["records"]
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]["metadata_only"])

    def test_capture_tools_embeds_only_claimed_passages(self):
        passage = "The claimed return says the limit is 12 units."
        transcript = self.base / "returns.jsonl"
        transcript.write_text("\n".join(json.dumps(x) for x in [
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "read-1",
                "name": "Read", "arguments": json.dumps({"file_path": "/fixture/claimed.md"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "read-1",
                "output": passage + " More of the same return."}},
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "read-2",
                "name": "Read", "arguments": json.dumps({"file_path": "/fixture/unclaimed.md"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "read-2",
                "output": "UNCLAIMED return from earlier work."}},
        ]))
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": "/fixture/claimed.md", "passage": passage}]))
        for _ in range(2):  # a rerun of the saved assembly script adds nothing
            result = self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
            self.assertEqual(result.returncode, 0, result.stderr)
        index = json.loads((self.root / "tool-source-index.json").read_text())
        self.assertEqual([item["call_id"] for item in index["records"]], ["read-1", "read-2"])
        self.assertIn("UNCLAIMED", Path(index["records"][1]["text_path"]).read_text())
        receipts = [json.loads(p.read_text()) for p in (self.root / "captures").glob("evidence-*.json")]
        self.assertEqual([item["label"] for item in receipts], ["passage from Read call read-1, transcript line 2"])
        self.build()
        self.assertIn(passage, self.brief.read_text())
        self.assertNotIn("UNCLAIMED", self.brief.read_text())

    def test_tool_receipts_reconcile_after_interrupted_capture(self):
        url = "https://example.invalid/status"
        passage = "Status confirmed"
        transcript = self.base / "returns.jsonl"
        calls = ["read-a", "read-b"]
        transcript.write_text("\n".join(json.dumps(event) for ident in calls for event in (
            {"type": "function_call", "call_id": ident, "name": "Read",
             "arguments": {"file_path": url}},
            {"type": "function_call_output", "call_id": ident, "output": passage},
        )))
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": url, "passage": passage, "call_id": ident}
                                      for ident in calls]))
        def capture():
            result = self.run_review("capture-tools", "--transcript", str(transcript),
                                     "--claims-file", str(claims))
            self.assertEqual(result.returncode, 0, result.stderr)

        # Retrying a batch must restore exactly one receipt per call whether
        # the receipt or the derived index was lost between writes.
        for loss in ("none", "receipt", "index", "both"):
            with self.subTest(loss=loss):
                root = Path(json.loads(self.run_review("begin-run").stdout)["root"])
                capture()
                if loss in ("receipt", "both"):
                    for path in (root / "captures").glob("evidence-*.json"):
                        if json.loads(path.read_text())["tool_record"]["call_id"] == calls[0]:
                            path.unlink()
                if loss in ("index", "both"):
                    (root / "tool-source-index.json").unlink()
                capture()
                receipts = [json.loads(p.read_text()) for p in (root / "captures").glob("evidence-*.json")]
                self.assertCountEqual([(r["tool_record"]["call_id"], r["source"], r["passage"])
                                       for r in receipts], [(ident, url, passage) for ident in calls])

    def test_capture_tools_keeps_each_source_claiming_one_passage(self):
        urls = ["https://example.invalid/a", "https://example.invalid/b"]
        transcript = self.base / "batched.jsonl"
        transcript.write_text("\n".join(json.dumps(x) for x in [
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "read-1",
                "name": "Read", "arguments": json.dumps({"file_path": "/fixture/list.md"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "read-1",
                "output": f"{urls[0]} and {urls[1]} both state limit=12."}},
        ]))
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": url, "call_id": "read-1", "passage": "limit=12",
                                       "provenance": "secondary"} for url in urls]))
        for _ in range(2):
            result = self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
            self.assertEqual(result.returncode, 0, result.stderr)
        receipts = [json.loads(p.read_text()) for p in (self.root / "captures").glob("evidence-*.json")]
        self.assertEqual(sorted(item["source"] for item in receipts), urls)

    def passage_receipts(self) -> list[dict]:
        return [item for item in (json.loads(p.read_text()) for p in (self.root / "captures").glob("*.json"))
                if item["kind"] == "evidence" and item["label"].startswith("passage from ")]

    def read_results(self, *results, shared_line=False):
        uses = [{"type": "tool_use", "id": ident, "name": "Read",
                 "input": {"file_path": "/fixture/source.md"}} for ident, _, _ in results]
        returns = [{"type": "tool_result", "tool_use_id": ident, "content": text, "is_error": failed}
                   for ident, text, failed in results]
        batches = [(uses, returns)] if shared_line else [([use], [result]) for use, result in zip(uses, returns)]
        rows = []
        for calls, outputs in batches:
            rows.append({"type": "assistant", "message": {"content": calls}})
            rows.append({"type": "user", "message": {"content": outputs}})
        transcript = self.base / "reads.jsonl"
        transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return transcript

    def claim_read(self, transcript, passage, **fields):
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": "/fixture/source.md", "passage": passage, **fields}]))
        return self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))

    def test_failed_read_retains_bytes_but_cannot_support_a_passage(self):
        passage = "The answer is twelve."
        transcript = self.read_results(("r1", passage, True))
        for provenance in ("primary", "secondary", "unverified"):
            rejected = self.claim_read(transcript, passage, call_id="r1", provenance=provenance)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("no captured passage supports", rejected.stderr)
        self.assertEqual(list((self.root / "captures").glob("evidence-*.json")), [])
        entry, = json.loads((self.root / "tool-source-index.json").read_text())["records"]
        self.assertTrue(entry["is_error"])
        self.assertEqual(entry["support"], [])
        self.assertFalse(entry.get("claimed"))
        self.assertEqual(Path(entry["raw_path"]).read_bytes(), transcript.read_bytes().splitlines(True)[1])
        self.assertEqual(Path(entry["text_path"]).read_text(), passage)

    def test_only_successful_retry_supports_the_same_passage(self):
        passage = "The error margin is twelve."
        transcript = self.read_results(("r1", passage, True), ("r2", passage, False))
        accepted = self.claim_read(transcript, passage)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        receipt, = self.passage_receipts()
        self.assertEqual(receipt["tool_record"]["call_id"], "r2")
        self.assertFalse(receipt["tool_record"]["is_error"])
        self.assertEqual(receipt["passage"], passage)
        rejected = self.claim_read(transcript, passage, call_id="r1")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.passage_receipts(), [receipt])

    def test_native_failed_returns_do_not_support_passages(self):
        passage = "The answer is twelve."
        transcript = self.base / "native.jsonl"
        rows = []
        for kind, flag in (("function_call", "is_error"), ("custom_tool_call", "isError")):
            rows.extend([{"type": kind, "call_id": kind, "name": "Read",
                          "input": {"file_path": "/fixture/source.md"}},
                         {"type": kind + "_output", "call_id": kind, flag: True, "output": passage}])
        transcript.write_text("".join(json.dumps({"type": "response_item", "payload": row}) + "\n"
                                      for row in rows))
        for call in ("function_call", "custom_tool_call"):
            rejected = self.claim_read(transcript, passage, call_id=call)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("no captured passage supports", rejected.stderr)
        self.assertEqual(list((self.root / "captures").glob("evidence-*.json")), [])

    def test_legacy_results_on_one_line_are_rechecked_by_call_without_rewriting_receipts(self):
        passage = "The answer is twelve."
        transcript = self.read_results(("r1", passage, True), ("r2", passage, False), shared_line=True)
        indexed = self.run_review("capture-tools", "--transcript", str(transcript))
        self.assertEqual(indexed.returncode, 0, indexed.stderr)
        path = self.root / "tool-source-index.json"
        index = json.loads(path.read_text())
        failed, retry = index["records"]
        self.assertEqual(failed["raw_path"], retry["raw_path"])
        for row in index["records"]:
            row.pop("is_error", None)
        # Simulate a pre-fix acceptance. Only the retained raw line knows which call failed.
        source = "/fixture/source.md"
        failed.update(support=[passage], claimed=[[source, "primary", passage]])
        path.write_text(json.dumps(index))
        old = self.root / "captures/evidence-old.json"
        old.write_text(json.dumps({"kind": "evidence", "run_generation": self.root.name,
            "label": "passage from Read call r1", "text": passage, "passage": passage,
            "source": source, "provenance": "primary", "tool_record": failed}))
        original = old.read_bytes()
        original_index = path.read_bytes()
        transcript.write_text("")
        rejected = self.claim_read(transcript, passage, call_id="r1")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("no captured passage supports", rejected.stderr)
        self.assertEqual(list(old.parent.glob("evidence-*.json")), [old])
        self.assertEqual(path.read_bytes(), original_index)
        classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(self.target),
                                     "--semantic", "--targeted", "--inspection-target", "session delta",
                                     "--dependency", source)
        self.assertEqual(classified.returncode, 0, classified.stderr)
        self.build()
        manifest = self.root / "review-brief-manifest.json"
        self.assertIn(source, json.loads(manifest.read_text())["dependency_coverage"]["missing"])
        accepted = self.claim_read(transcript, passage)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        new, = [p for p in old.parent.glob("evidence-*.json") if p != old]
        self.assertEqual(json.loads(new.read_text())["tool_record"]["call_id"], "r2")
        self.build()
        self.assertIn(source, json.loads(manifest.read_text())["dependency_coverage"]["covered"])
        records, evidence = self.brief.read_text().split("## Out-of-band evidence", 1)
        self.assertIn("call r1", records.split("## Retained records", 1)[1])
        self.assertNotIn("call r1", evidence)
        self.assertIn("call r2", evidence)
        self.assertEqual(old.read_bytes(), original)

    def test_tool_claim_binds_to_the_call_that_returned_the_passage(self):
        url = "https://example.invalid/listing"
        first, second = "tool 2.4 installed on the first host", "tool 2.4 installed on the second host"
        def opened(ident):
            return {"type": "response_item", "payload": {"type": "function_call", "call_id": ident,
                "name": "web.run", "arguments": json.dumps({"open": [{"ref_id": url}]})}}
        def returned(ident, text):
            return {"type": "response_item", "payload": {"type": "function_call_output", "call_id": ident,
                "output": text}}
        transcript = self.base / "batch.jsonl"
        # One batch whose outputs return out of call order, then a later command
        # that only mentions the source and the shared version string as text.
        transcript.write_text("\n".join(json.dumps(x) for x in [
            opened("open-a"), opened("open-b"), returned("open-b", second), returned("open-a", first),
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "echo-1",
                "name": "shell", "arguments": json.dumps({"command": f"echo {url} tool 2.4"})}},
            returned("echo-1", f"{url} tool 2.4"),
        ]))
        claims = self.base / "claims.json"
        def capture(**claim):
            claims.write_text(json.dumps([{"source": url, **claim}]))
            return self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
        for claim, message in (
                ({"passage": "tool 2.4", "provenance": "secondary"}, "add call_id (echo-1, open-a, open-b)"),
                ({"passage": "tool 2.4", "call_id": "echo-1"}, "ambiguous or discovery-only"),
                ({"passage": first, "call_id": "open-b"}, "no captured passage supports")):
            with self.subTest(claim=claim):
                rejected = capture(**claim)
                self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
                self.assertIn(message, rejected.stderr)
        # A refused claim leaves no receipt for the valid claim listed before it.
        claims.write_text(json.dumps([{"source": url, "passage": first, "call_id": "open-a"},
                                      {"source": url, "passage": "tool 2.4", "provenance": "secondary"}]))
        mixed = self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))
        self.assertIn("add call_id", mixed.stderr)
        self.assertEqual(self.passage_receipts(), [])
        accepted = capture(passage=first, call_id="open-a")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        receipt, = self.passage_receipts()
        self.assertIn("web.run call open-a", receipt["label"])
        self.assertIn('"ref_id"', receipt["text"])
        self.assertTrue(receipt["text"].endswith(first))
        self.assertEqual(receipt["tool_record"]["call_id"], "open-a")

    def identity_claim(self, events, source="/fixture/two", **fields):
        transcript = self.base / "identity.jsonl"
        transcript.write_text("".join(json.dumps(row) + "\n" for row in events))
        claims = self.base / "claims.json"
        claims.write_text(json.dumps([{"source": source, "passage": "Blue spruce.", **fields}]))
        return self.run_review("capture-tools", "--transcript", str(transcript), "--claims-file", str(claims))

    @staticmethod
    def read_call(ident, path="/fixture/two"):
        return {"type": "function_call", "call_id": ident, "name": "Read",
                "arguments": json.dumps({"file_path": path})}

    @staticmethod
    def returned(ident, output="Blue spruce."):
        return {"type": "function_call_output", "call_id": ident, "output": output}

    def test_result_cut_off_mid_character_does_not_block_later_results(self):
        events = [self.read_call("cut"), self.returned("cut", "Blue spruce.\ud83d"),
                  self.read_call("whole"), self.returned("whole", "Green cedar.")]
        transcript = self.base / "cut.jsonl"
        transcript.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        result = self.run_review("capture-tools", "--transcript", str(transcript))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("'cut' at line 2", result.stdout)
        records = json.loads((self.root / "tool-source-index.json").read_text())["records"]
        self.assertEqual([r.get("unusable") for r in records], ["incomplete character", None])
        self.assertIn(b"\\ud83d", Path(records[0]["raw_path"]).read_bytes())
        for passage, expected in (("Blue spruce.", 1), ("Green cedar.", 0)):
            claims = self.base / "claims.json"
            claims.write_text(json.dumps([{"source": "/fixture/two", "passage": passage}]))
            result = self.run_review("capture-tools", "--transcript", str(transcript),
                                     "--claims-file", str(claims))
            self.assertEqual(bool(result.returncode), bool(expected), result.stdout + result.stderr)

    def test_identity_conflict_retains_raw_and_allows_new_retry(self):
        rows = [self.read_call("r", "/fixture/one"), self.read_call("r"), self.returned("r")]
        for fields in ({}, {"call_id": "r"}, {"provenance": "secondary"}):
            rejected = self.identity_claim(rows, **fields)
            self.assertIn("no captured passage supports", rejected.stderr)
        self.assertEqual(self.passage_receipts(), [])
        index = json.loads((self.root / "tool-source-index.json").read_text())
        entry, = index["records"]
        self.assertEqual(entry["identity"], "conflict")
        self.assertEqual(entry["support"], [])
        self.assertFalse(entry.get("claimed"))
        self.assertEqual(Path(entry["raw_path"]).read_text(), json.dumps(rows[-1]) + "\n")
        self.assertEqual(Path(entry["text_path"]).read_text(), "Blue spruce.")
        self.build()
        self.assertNotIn("Blue spruce.", self.brief.read_text())
        retry = rows + [self.read_call("new"), self.returned("new")]
        accepted = self.identity_claim(retry)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertNotEqual(self.identity_claim(retry, call_id="r").returncode, 0)
        receipt, = self.passage_receipts()
        self.assertEqual(receipt["tool_record"]["call_id"], "new")

    def test_identity_missing_or_invalid_is_not_an_implicit_selector(self):
        for ident in (None, "", "  ", 0, True):
            rows = [self.read_call(ident), self.returned(ident)]
            self.assertNotEqual(self.identity_claim(rows).returncode, 0)
        omitted = [self.read_call("x"), self.returned("x")]
        for event in omitted:
            del event["call_id"]
        self.assertNotEqual(self.identity_claim(omitted).returncode, 0)
        self.assertNotEqual(self.identity_claim([self.returned("orphan", {"file_path": "/fixture/two",
            "text": "Blue spruce."})], provenance="secondary", call_id="orphan").returncode, 0)
        for ident in (None, "", "  ", 0, True):
            self.assertNotEqual(self.identity_claim(
                [self.read_call("good"), self.returned("good")], call_id=ident).returncode, 0)
        self.assertEqual(self.passage_receipts(), [])

    def test_identity_nested_conflict_and_distinct_calls(self):
        def use(ident, path):
            return {"type": "tool_use", "name": "Read", "id": ident, "input": {"file_path": path}}
        def batch(first, second):
            return [{"type": "assistant", "message": {"content": [
                        use(first, "/fixture/one"), use(second, "/fixture/two")]}},
                    {"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": first, "content": "Blue spruce."}]}}]
        self.assertNotEqual(self.identity_claim(batch("r", "r"), call_id="r").returncode, 0)
        self.assertNotEqual(self.identity_claim(batch("a", "b")).returncode, 0)
        accepted = self.identity_claim(batch("a", "b"), source="/fixture/one")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        receipt, = self.passage_receipts()
        self.assertEqual(receipt["tool_record"]["call_id"], "a")

    def test_identity_replay_then_late_conflict_retires_old_evidence(self):
        call = self.read_call("r")
        rows = [call, call, self.returned("r")]
        for _ in range(2):
            accepted = self.identity_claim(rows)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
        receipt, = self.passage_receipts()
        self.build()
        self.assertIn("Blue spruce.", self.brief.read_text().split("## Out-of-band evidence")[1])
        # A later import can invalidate an earlier binding even with no new output.
        rejected = self.identity_claim([self.read_call("r", "/fixture/one")], call_id="r")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertNotEqual(self.record().returncode, 0)
        self.assertNotEqual(self.identity_claim(rows).returncode, 0)
        self.assertEqual(self.passage_receipts(), [receipt])
        entry, = json.loads((self.root / "tool-source-index.json").read_text())["records"]
        self.assertFalse(entry["support"])
        self.assertFalse(entry.get("claimed"))
        self.build()
        retained, evidence = self.brief.read_text().split("## Out-of-band evidence")
        self.assertIn("Blue spruce.", retained.split("## Retained records")[1])
        self.assertNotIn("Blue spruce.", evidence)

    def test_identity_legacy_index_cannot_reestablish_uniqueness(self):
        rows = [self.read_call("old"), self.returned("old")]
        self.assertEqual(self.identity_claim(rows).returncode, 0)
        path = self.root / "tool-source-index.json"
        record, = json.loads(path.read_text())["records"]
        del record["identity"]
        path.write_text(json.dumps({"schema": 1, "records": [record]}))
        old, = (self.root / "captures").glob("evidence-*.json")
        receipt = json.loads(old.read_text())
        receipt["tool_record"] = record
        old.write_text(json.dumps(receipt))
        self.build()
        self.assertNotIn("Blue spruce.", self.brief.read_text().split("## Out-of-band evidence")[1])
        for events in ([], rows):
            self.assertNotEqual(self.identity_claim(events, call_id="old").returncode, 0)
        retry = self.identity_claim([self.read_call("new"), self.returned("new")])
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.build()
        evidence = self.brief.read_text().split("## Out-of-band evidence")[1]
        self.assertIn("call new", evidence)
        self.assertNotIn("call old", evidence)
        self.assertEqual(json.loads(old.read_text()), receipt)

    def test_identity_wait_requires_unique_cell_and_parent(self):
        running = "Script running with cell ID cell-1"
        wait = {"type": "function_call", "name": "functions.wait", "call_id": "wait",
                "arguments": json.dumps({"cell_id": "cell-1"})}
        parent = [self.read_call("parent"), self.returned("parent", running)]
        other = [self.read_call("other", "/fixture/one"), self.returned("other", running)]
        rows = parent + [wait, self.returned("wait")]
        for ident in ("parent", "wait"):
            accepted = self.identity_claim(rows, call_id=ident)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
        receipt, = self.passage_receipts()
        self.assertEqual(receipt["tool_record"]["parent_call_id"], "parent")
        self.assertEqual(receipt["tool_record"]["call_id"], "wait")
        for fields in ({}, {"call_id": "parent"}, {"call_id": "wait"}):
            self.assertNotEqual(self.identity_claim(other + rows, **fields).returncode, 0)
        self.build()
        self.assertNotIn("Blue spruce.", self.brief.read_text().split("## Out-of-band evidence")[1])

    def test_identity_wait_rejects_conflicting_initiator_or_wait_input(self):
        for number, bad_id in enumerate(("parent", "wait")):
            cell = f"cell-{number}"
            parent = f"parent-{number}"
            wait = f"wait-{number}"
            rows = [self.read_call(parent), self.returned(parent, f"Script running with cell ID {cell}"),
                    {"type": "function_call", "name": "functions.wait", "call_id": wait,
                     "arguments": json.dumps({"cell_id": cell})}, self.returned(wait),
                    self.read_call(f"{bad_id}-{number}", "/fixture/one")]
            self.assertNotEqual(self.identity_claim(rows, call_id=parent).returncode, 0)
        self.assertEqual(self.passage_receipts(), [])

    def test_aliases_share_physical_classification_and_conflicts_fail(self):
        alias = self.vault / "source-alias.txt"
        alias.symlink_to(self.target)
        conflict = self.run_review("classify", "--vault", str(self.vault), "--path", str(alias), "--reference")
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("alias conflicts", conflict.stderr)
        same = self.run_review("classify", "--vault", str(self.vault), "--path", str(alias),
                               "--semantic", "--targeted", "--inspection-target", "source passage")
        self.assertEqual(same.returncode, 0, same.stderr)
        self.log.write_text(self.log.read_text().replace("### Pickup Context", f"- `{alias}` - alias\n\n### Pickup Context"))
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", "--inspection-target", "Session 1").returncode, 0)
        self.build()
        manifest = json.loads((self.root / "review-brief-manifest.json").read_text())
        self.assertEqual(sum(item["path"] == str(self.target) for item in manifest["targeted_review"]), 1)
        self.assertIn(f"`{alias}` -> `{self.target}`", self.brief.read_text())
        same_bytes = self.vault / "different-source.txt"
        same_bytes.write_bytes(self.target.read_bytes())
        alias.unlink()
        alias.symlink_to(same_bytes)
        changed = self.record()
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("attributed alias changed", changed.stderr)

    def test_unclassified_updated_text_requires_explicit_mode(self):
        unknown = self.vault / "unclassified.md"
        unknown.write_text("Unclassified fixture.\n")
        self.log.write_text(self.log.read_text().replace("### Pickup Context", f"- `{unknown}` - changed\n\n### Pickup Context"))
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", "--inspection-target", "Session 1").returncode, 0)
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unclassified file", result.stderr)

    def test_generation_has_one_classification_writer(self):
        env = {**self.env, "OPENCAIRN_AGENT_ID": "different-writer"}
        result = subprocess.run([sys.executable, str(HELPER), "classify", "--vault", str(self.vault),
            "--path", str(self.target), "--semantic"], env=env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("another writer", result.stderr)

    def test_historical_continuation_full_read_requires_confirmation(self):
        old = self.vault / "06 Archive/old.md"
        old.parent.mkdir()
        old.write_text("Historical text.\n")
        self.log.write_text(self.log.read_text().replace("### Pickup Context", f"- `{old}` - continuation\n\n### Pickup Context"))
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
            "--semantic", "--targeted", "--inspection-target", "Session 1").returncode, 0)
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(old),
            "--semantic", "--reason", "continuation link").returncode, 0)
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("explicit coverage confirmation", result.stderr)
        self.assertEqual(self.run_review("classify", "--vault", str(self.vault), "--path", str(old),
            "--semantic", "--reason", "continuation link", "--confirm-full-read").returncode, 0)
        self.build()

    def test_final_enumeration_cannot_use_an_earlier_incomplete_search_set(self):
        generation = json.loads((self.root / "run.json").read_text())["generation"]
        (self.root / "captures/enum.json").write_text(json.dumps({
            "kind": "enumeration", "run_generation": generation, "captured_at": "9",
            "label": "final", "text": "final alpha and beta", "structured": {
                "needles": [{"needle": "alpha", "match_mode": "fixed"},
                            {"needle": "beta", "match_mode": "word"}]}}))
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log),
                                 "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Propagation coverage", result.stderr)

    def test_structured_searches_match_values_modes_and_raw_byte_receipts(self):
        stdout = self.base / "stdout.bin"
        stderr = self.base / "stderr.bin"
        payload = b"notes/a - b.md\0" + b"1:" + b"A" * (2 * 1024 * 1024) + b"\r\nnotes/last.md\0" + b"2:tail\r"
        stdout.write_bytes(payload)
        stderr.write_bytes(b"")
        # The hit lines exist in the vault, so the receipt is fresh at build.
        (self.vault / "notes").mkdir()
        (self.vault / "notes/a - b.md").write_bytes(b"A" * (2 * 1024 * 1024) + b"\r\n")
        (self.vault / "notes/last.md").write_bytes(b"head\ntail\r")
        enum = {"needles": [{"needle": "alpha", "match_mode": "word"}]}
        captured = self.run_review("capture", "--kind", "enumeration", "--label", "final",
                                   stdin=json.dumps(enum))
        self.assertEqual(captured.returncode, 0, captured.stderr)
        row = {"needle": "alpha", "match_mode": "word", "exit_code": 0,
               "command": "rg -n -F -w -- alpha .", "cwd": str(self.vault),
               "stdout_file": str(stdout), "stderr_file": str(stderr)}
        captured = self.run_review("capture", "--kind", "propagation", "--label", "search",
                                   stdin=json.dumps({"report": "Checked full hit set.", "searches": [row]}))
        self.assertEqual(captured.returncode, 0, captured.stderr)
        receipt = json.loads(Path(captured.stdout.strip().split("Receipt: ", 1)[1]).read_text())
        search = receipt["structured"]["searches"][0]
        self.assertEqual(search["exit_status"], 0)
        self.assertEqual(Path(search["stdout"]["path"]).read_bytes(), payload)
        self.assertEqual(search["stdout"]["lf_records"], 2)
        self.assertEqual({item["path"]: item["records"] for item in search["stdout"]["per_file_counts"]},
                         {"notes/a - b.md": 1, "notes/last.md": 1})
        self.assertNotIn("A" * 1000, receipt["text"])
        self.build()
        manifest = json.loads((self.root / "review-brief-manifest.json").read_text())
        self.assertEqual(manifest["propagation_coverage"]["missing"], [])
        Path(search["stdout"]["path"]).write_bytes(b"truncated")
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing or corrupt", result.stderr)

    def capture_task_search(self, stdout_bytes: bytes) -> None:
        stdout, stderr = self.base / "task.stdout", self.base / "task.stderr"
        stdout.write_bytes(stdout_bytes)
        stderr.write_bytes(b"")
        self.assertEqual(self.run_review("capture", "--kind", "enumeration", "--label", "final",
            stdin=json.dumps({"needles": [{"needle": "task X", "match_mode": "fixed"}]})).returncode, 0)
        row = {"needle": "task X", "match_mode": "fixed", "exit_status": 0,
               "command": "rg --hidden --no-ignore -n -F -- 'task X' .", "cwd": str(self.vault),
               "stdout_file": str(stdout), "stderr_file": str(stderr)}
        captured = self.run_review("capture", "--kind", "propagation", "--label", "final search",
                                   stdin=json.dumps({"searches": [row]}))
        self.assertEqual(captured.returncode, 0, captured.stderr)

    def test_stale_propagation_hit_line_blocks_build(self):
        doc = self.vault / "doc.md"
        doc.write_text("# Doc\n\n- [ ] task X\n", encoding="utf-8")
        self.capture_task_search(b"./doc.md:3:- [ ] task X\n")
        self.build()
        # An unrelated edit that only shifts the hit line keeps the receipt fresh.
        doc.write_text("# Doc\n\nIntro.\n\n- [ ] task X\n", encoding="utf-8")
        self.build()
        doc.write_text("# Doc\n\nIntro.\n\n- [x] task X → [[log]]\n", encoding="utf-8")
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log),
                                 "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stale propagation receipt: 'task X' ./doc.md:3", result.stderr)
        self.assertIn("rerun this needle", result.stderr)

    def test_masked_hit_stays_fresh_until_its_visible_text_changes(self):
        doc = self.vault / "doc.md"
        scripts = self.vault / ".claude/scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(__file__).parents[1] / ".claude/scripts/park-mask-hits.py", scripts)
        doc.write_text("- [ ] task X, password: made-up1\n", encoding="utf-8")
        self.capture_task_search(b"./doc.md:1:- [ ] task X, password: [possible secret masked]\n")
        self.build()
        # Two hits with different secrets mask alike; deleting one still counts as a change.
        doc.write_text("- [ ] task X, password: made-up1\n- [ ] task X, password: made-up2\n", encoding="utf-8")
        hit = b"- [ ] task X, password: [possible secret masked]\n"
        self.capture_task_search(b"./doc.md:1:" + hit + b"./doc.md:2:" + hit)
        self.build()
        doc.write_text("- [ ] task X, password: made-up2\n", encoding="utf-8")
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log),
                                 "--number", "1")
        self.assertIn("stale propagation receipt", result.stderr)
        # Another line that merely starts and ends the same way does not stand in for it.
        doc.write_text("- [ ] task X, password: \n- [x] task X, password: made-up1\n", encoding="utf-8")
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log),
                                 "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stale propagation receipt", result.stderr)
        self.assertNotIn("made-up1", result.stderr)

    def test_bom_encoded_search_lines_remain_fresh_and_detect_changed_text(self):
        if shutil.which("rg") is None:
            self.skipTest("ripgrep is required for the transcoding control")
        doc = self.vault / "encoded.txt"
        for encoding in ("utf-16", "utf-16-be", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                def write(text):
                    data = text.encode(encoding)
                    if encoding == "utf-16-be":
                        data = b"\xfe\xff" + data
                    doc.write_bytes(data)
                write("Header\r\n- [ ] task X\r\n")
                result = subprocess.run(
                    ["rg", "--no-config", "--hidden", "--no-ignore", "-n", "-F",
                     "--", "task X", "."], cwd=self.vault, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, b"./encoded.txt:2:- [ ] task X\r\n")
                self.capture_task_search(result.stdout)
                self.build()
                write("Header\r\nExtra context\r\n- [ ] task X\r\n")
                self.build()
                write("Header\r\nExtra context\r\n- [x] task X\r\n")
                built = self.run_review("build", "--vault", str(self.vault),
                                        "--session-log", str(self.log), "--number", "1")
                self.assertNotEqual(built.returncode, 0)
                self.assertIn("stale propagation receipt", built.stderr)

    def test_stale_propagation_hit_in_missing_file_blocks_build(self):
        self.capture_task_search(b"./gone.md\x003:- [ ] task X\n")
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log),
                                 "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stale propagation receipt: 'task X' ./gone.md:3", result.stderr)

    def test_build_names_a_readable_copy_of_nul_separated_search_output(self):
        long_line = "- [ ] task X " + "é" * 2000
        (self.vault / "doc.md").write_text(f"{long_line}\n- [ ] task X\n", encoding="utf-8")
        payload = f"./doc.md\0001:{long_line}\n./doc.md\0002:- [ ] task X\n".encode("utf-8")
        self.capture_task_search(payload)
        self.build()
        raw, = [p for p in (self.root / "raw").glob("*.snapshot") if p.stat().st_size]
        copy = Path(f"{raw}.txt")
        self.assertEqual(raw.read_bytes(), payload)
        section = self.brief.read_text().split("## Reference-graph propagation result", 1)[1]
        self.assertIn(f"- `{raw}` → `{copy}`", section.split("\n## ", 1)[0])
        # The empty stderr receipt needs no copy.
        self.assertEqual(list((self.root / "raw").glob("*.txt")), [copy])
        first, second = copy.read_text(encoding="utf-8").splitlines()
        self.assertTrue(first.startswith("./doc.md\t1:- [ ] task X é"), first[:40])
        self.assertTrue(first.endswith(f"[... cut: line is {len(payload.splitlines()[0])} bytes]"), first[-60:])
        self.assertLess(len(first.encode("utf-8")), 600)
        self.assertNotIn("\ufffd", first)
        self.assertEqual(second, "./doc.md\t2:- [ ] task X")
        self.build()
        self.assertEqual(copy.read_text(encoding="utf-8").splitlines(), [first, second])

    def test_readable_copy_is_bounded_and_counts_the_lines_it_omits(self):
        record = b"./doc.md\0" + b"1:- [ ] task X " + b"z" * 400 + b"\n"
        (self.vault / "doc.md").write_bytes(record.split(b":", 1)[1])
        self.capture_task_search(record * 2000 + record[:-1])
        self.build()
        copy, = (self.root / "raw").glob("*.txt")
        self.assertLess(copy.stat().st_size, 210_000)
        *shown, tail = copy.read_text(encoding="utf-8").splitlines()
        self.assertEqual(tail, f"[... {2001 - len(shown)} more lines; complete output in the raw file]")
        self.assertGreater(len(shown), 100)

    def test_readable_copy_covers_raw_records_and_skips_plain_text(self):
        for name, data, copied in (("null.out", b"a.md\x001:bad \xff byte\r\n", True),
                                   ("plain.out", b"a.md:1:plain\n", False)):
            source = self.base / name
            source.write_bytes(data)
            result = self.run_review("capture", "--kind", "record", "--label", name, "--raw-file", str(source))
            self.assertEqual(result.returncode, 0, result.stderr)
            raw = json.loads(Path(result.stdout.strip().split("Receipt: ", 1)[1]).read_text())["raw"]["path"]
            self.build()
            self.assertEqual(f"- `{raw}` → `{raw}.txt`" in self.brief.read_text(), copied)
            self.assertEqual(Path(f"{raw}.txt").exists(), copied)
            if copied:
                self.assertEqual(Path(f"{raw}.txt").read_bytes(), "a.md\t1:bad \ufffd byte\n".encode("utf-8"))

    def test_raw_capture_preserves_non_utf8_and_carriage_returns(self):
        source = self.base / "output.bin"
        source.write_bytes(b"a\0" + b"1:\xff\r\nlast\0" + b"2:tail\r")
        result = self.run_review("capture", "--kind", "evidence", "--label", "raw",
                                 "--source", "fixture", "--provenance", "primary", "--raw-file", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(Path(result.stdout.strip().split("Receipt: ", 1)[1]).read_text())
        self.assertEqual(Path(receipt["raw"]["path"]).read_bytes(), source.read_bytes())
        self.assertEqual(receipt["raw"]["lf_records"], 2)

    def test_structured_search_rejects_declared_word_mode_without_word_flag(self):
        out = self.base / "out"
        out.write_bytes(b"")
        row = {"needle": "alpha", "match_mode": "word", "exit_status": 1,
               "command": "rg -n -F -- alpha .", "cwd": str(self.vault),
               "stdout_file": str(out), "stderr_file": str(out)}
        result = self.run_review("capture", "--kind", "propagation", "--label", "bad mode",
                                 stdin=json.dumps({"searches": [row]}))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("match_mode", result.stderr)
        row["command"] = "rg -n -F -w -- beta alpha"
        result = self.run_review("capture", "--kind", "propagation", "--label", "wrong needle",
                                 stdin=json.dumps({"searches": [row]}))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("declared pattern", result.stderr)

    def test_structured_failed_search_is_retained_but_blocks_build(self):
        out = self.base / "out"
        out.write_bytes(b"")
        self.assertEqual(self.run_review("capture", "--kind", "enumeration", "--label", "final",
            stdin=json.dumps({"needles": [{"needle": "alpha", "match_mode": "fixed"}]})).returncode, 0)
        row = {"needle": "alpha", "match_mode": "fixed", "exit_status": 2,
               "command": "rg -n -F -- alpha .", "cwd": str(self.vault),
               "stdout_file": str(out), "stderr_file": str(out)}
        self.assertEqual(self.run_review("capture", "--kind", "propagation", "--label", "failed",
            stdin=json.dumps({"searches": [row]})).returncode, 0)
        result = self.run_review("build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('"failed": [["alpha", "fixed"]]', result.stderr)

    @unittest.skipUnless(sys.platform == "linux", "uses Linux address-space limits")
    def test_large_reference_classification_and_build_are_bounded_memory(self):
        source = self.vault / "large.gguf"
        with source.open("wb") as handle:
            handle.write(b"GGUF\x00\xff")
            handle.truncate(256 * 1024 * 1024)
        text = self.log.read_text().replace("### Pickup Context", f"- `{source}` - binary reference\n\n### Pickup Context")
        self.log.write_text(text)
        classified = self.run_review("classify", "--vault", str(self.vault), "--path", str(self.log),
                                    "--semantic", "--targeted", "--inspection-target", "Session 1")
        self.assertEqual(classified.returncode, 0, classified.stderr)
        runner = ("import resource,runpy,sys; resource.setrlimit(resource.RLIMIT_AS,"
                  "(128*1024*1024,128*1024*1024)); sys.argv=sys.argv[1:]; "
                  "runpy.run_path(sys.argv[0],run_name='__main__')")
        for args in (["classify", "--vault", str(self.vault), "--path", str(source), "--reference"],
                     ["build", "--vault", str(self.vault), "--session-log", str(self.log), "--number", "1"],
                     ["capture", "--kind", "evidence", "--label", "large raw output", "--source", "fixture",
                      "--provenance", "primary", "--raw-file", str(source)]):
            result = subprocess.run([sys.executable, "-c", runner, str(HELPER), *args],
                                    env=self.env, text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
