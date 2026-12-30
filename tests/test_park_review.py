#!/usr/bin/env python3
"""Regression tests for the Codex park review helper."""

from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

try:
    from session_isolation import isolate_session
except ImportError:  # python -m unittest tests.<module>
    from tests.session_isolation import isolate_session


HELPER = Path(__file__).parents[1] / "codex/skills/park/scripts/park-review.py"
SPEC = importlib.util.spec_from_file_location("park_review", HELPER)
assert SPEC is not None and SPEC.loader is not None
park_review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(park_review)


class ParkReviewTests(unittest.TestCase):
    def test_verifier_reference_arguments_require_classification_and_current_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault = base / 'vault'
            vault.mkdir()
            source = base / 'audit.err'
            source.write_text('source example\n')
            root = base / 'state'
            root.mkdir()
            item = {'mode': 'reference'}
            park_review.atomic_json(root / 'files.json', {str(source): item})
            args = SimpleNamespace(session_id='test',
                command=['park-verify.sh', str(vault), str(vault / 'log.md'), '1', '--touched', str(source)],
                accept_inherited_lint=[], label='test')
            completed = subprocess.CompletedProcess(args.command, 0, 'RESULT: PASS\n', '')
            with mock.patch.object(park_review, 'state_paths', return_value=('test', root, root, root)), \
                 mock.patch.object(park_review, 'validated_artifact_receipt') as validate, \
                 mock.patch.object(park_review.subprocess, 'run', return_value=completed) as run, \
                 mock.patch.object(park_review, 'capture_record', return_value=root / 'receipt.json'), \
                 mock.patch('sys.stdout', new_callable=io.StringIO), \
                 mock.patch('sys.stderr', new_callable=io.StringIO):
                park_review.cmd_run_verifier(args)
                validate.assert_called_once_with(source, park_review.sha256(source), item)
                self.assertEqual(run.call_args.args[0][-3:], ['--reference', str(source), park_review.sha256(source)])
                validate.side_effect = ValueError('stale source')
                run.reset_mock()
                with self.assertRaisesRegex(ValueError, 'stale source'):
                    park_review.cmd_run_verifier(args)
                run.assert_not_called()
                park_review.atomic_json(root / 'files.json', {str(source): {'mode': 'semantic'}})
                validate.reset_mock()
                park_review.cmd_run_verifier(args)
                validate.assert_not_called()
                self.assertNotIn('--reference', run.call_args.args[0])

    def test_utf8_decodable_tar_is_still_binary(self) -> None:
        tar_header = b"payload.txt" + (b"\x00" * 500)
        self.assertTrue(park_review.is_utf8(tar_header))
        self.assertTrue(park_review.is_binary_artifact(tar_header))

    def test_build_refuses_to_default_an_unclassified_pdf_to_a_full_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            root = config / ".session-state/session.park-review"
            vault = base / "vault"
            log = vault / "log.md"
            manual = vault / "manual.pdf"
            vault.mkdir(parents=True)
            manual.write_bytes(b"%PDF-1.4\n%inherited manual\n")
            log.write_text(
                "# Sessions\n\n"
                "## Session 1 - Merge park\n\n"
                "### Summary\nDone.\n\n"
                "### Key Insights / Decisions\n- None\n\n"
                "### Next Steps / Open Loops\n- None\n\n"
                "### Files Created\nNone\n\n"
                f"### Files Updated\n- {manual} - inherited from the first park\n- {log} - recorded\n\n"
                "### Pickup Context\n**For next session:** None.\n**Project:** None\n",
                encoding="utf-8",
            )
            captures = root / "captures"
            captures.mkdir(parents=True)
            # Only the log was classified in this park; the manual's earlier classification
            # was not carried into the continuation.
            park_review.atomic_json(
                root / "files.json", {str(log): {"mode": "semantic", "reason": "fixture"}}
            )
            park_review.atomic_json(
                captures / "propagation.json",
                {"kind": "propagation", "captured_at": "1", "text": "checked"},
            )
            park_review.atomic_json(
                captures / "verifier.json",
                {"kind": "verifier", "captured_at": "2", "text": "RESULT: PASS", "returncode": 0},
            )
            args = SimpleNamespace(
                session_id="session", vault=str(vault), session_log=str(log), number=1, out=None
            )
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
                with self.assertRaises(SystemExit) as refused:
                    park_review.cmd_build(args)
            self.assertIn("unclassified non-text artefact", str(refused.exception))
            self.assertIn(str(manual), str(refused.exception))
            self.assertIn("classify --reference", str(refused.exception))

    def test_build_embeds_every_receipt_for_a_repeated_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            root = config / ".session-state/session.park-review"
            vault = base / "vault"
            log = vault / "log.md"
            vault.mkdir(parents=True)
            log.write_text(
                "# Sessions\n\n"
                "## Session 1 - Fixture\n\n"
                "### Summary\nDone.\n\n"
                "### Key Insights / Decisions\n- None\n\n"
                "### Next Steps / Open Loops\n- None\n\n"
                "### Files Created\nNone\n\n"
                f"### Files Updated\n- {log} - recorded\n\n"
                "### Pickup Context\n**For next session:** None.\n**Project:** None\n",
                encoding="utf-8",
            )
            captures = root / "captures"
            captures.mkdir(parents=True)
            park_review.atomic_json(
                root / "files.json", {str(log): {"mode": "semantic", "reason": "fixture"}}
            )
            park_review.atomic_json(
                captures / "propagation.json",
                {"kind": "propagation", "captured_at": "1", "text": "checked"},
            )
            park_review.atomic_json(
                captures / "verifier.json",
                {"kind": "verifier", "captured_at": "2", "text": "RESULT: PASS", "returncode": 0},
            )
            for stamp, text in (("3", "FIRST-FACT: dose 5 mg"), ("4", "SECOND-FACT: taken at night")):
                park_review.atomic_json(
                    captures / f"evidence-{stamp}.json",
                    {
                        "kind": "evidence",
                        "captured_at": stamp,
                        "label": "product information",
                        "passage": text,
                        "source": "https://example.invalid/pi",
                        "provenance": "primary",
                        "text": text,
                    },
                )
            args = SimpleNamespace(
                session_id="session", vault=str(vault), session_log=str(log), number=1, out=None
            )
            stdout = io.StringIO()
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
                with mock.patch("sys.stdout", stdout):
                    self.assertEqual(park_review.cmd_build(args), 0)

            brief = (root / "review-brief.md").read_text(encoding="utf-8")
            self.assertIn("FIRST-FACT: dose 5 mg", brief)
            self.assertIn("SECOND-FACT: taken at night", brief)
            self.assertLess(brief.index("FIRST-FACT"), brief.index("SECOND-FACT"))
            self.assertIn("(receipt 1 of 2, captured 3; all receipts for this source are cumulative)", brief)
            self.assertIn("(receipt 2 of 2, captured 4;", brief)
            self.assertIn(
                "Out-of-band evidence: sources drawn on 1 → excerpts embedded 2", stdout.getvalue()
            )

    def test_locked_edit_receipt_records_pre_and_post_lint(self) -> None:
        locked_edit = Path(__file__).parents[1] / ".claude/scripts/locked-edit.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target.md"
            target.write_text("clean\n", encoding="utf-8")
            env = isolate_session(os.environ.copy(), root / "config", "lint-fixture")
            env["VAULT_PATH"] = str(root)
            subprocess.run(
                [str(locked_edit), str(target), "--replace"],
                input=(
                    "clean\n"
                    "========OPENCAIRN-LOCKED-EDIT-SEP========\n"
                    "prose- [ ] item\n"
                ),
                text=True,
                check=True,
                capture_output=True,
                env=env,
            )
            receipts = list(
                (root / "config/.session-state/lint-fixture.locked-edit-receipts").glob(
                    "receipt.*"
                )
            )
            self.assertEqual(len(receipts), 1)
            receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
            self.assertEqual(
                receipt["pre_lint"],
                ["joined-list-count:0", "blank-run-count:0"],
            )
            self.assertEqual(
                receipt["post_lint"],
                ["joined-list-count:1", "blank-run-count:0"],
            )
            self.assertEqual(park_review.receipt_lint_proof(receipt), "introduced")

    def test_inherited_lint_requires_receipt_level_preimage_proof(self) -> None:
        self.assertEqual(
            park_review.receipt_lint_proof(
                {"pre_lint": ["blank-run:12"], "post_lint": ["blank-run:12"]}
            ),
            "preserved",
        )
        self.assertEqual(
            park_review.receipt_lint_proof(
                {"pre_lint": [], "post_lint": ["joined-list:8"]}
            ),
            "introduced",
        )
        self.assertEqual(park_review.receipt_lint_proof({}), "missing")

    def test_lint_proof_detects_second_issue_of_same_class(self) -> None:
        self.assertEqual(
            park_review.receipt_lint_proof(
                {
                    "pre_lint": ["joined-list-count:1", "blank-run-count:0"],
                    "post_lint": ["joined-list-count:2", "blank-run-count:0"],
                }
            ),
            "introduced",
        )

    def test_lint_proof_ignores_line_shifts_when_counts_are_unchanged(self) -> None:
        fingerprint = ["joined-list-count:1", "blank-run-count:1"]
        self.assertEqual(
            park_review.receipt_lint_proof(
                {"pre_lint": fingerprint, "post_lint": list(fingerprint)}
            ),
            "preserved",
        )

    def test_semantic_classification_cannot_preapprove_inherited_lint(self) -> None:
        manifest = {
            "/vault/approved.md": {
                "mode": "mechanical",
                "verification": {"accepted_inherited_lint": ["old lint"]},
            },
            "/vault/clean.md": {
                "mode": "mechanical",
                "verification": {"accepted_inherited_lint": []},
            },
            "/vault/semantic.md": {
                "mode": "semantic",
                "verification": {"accepted_inherited_lint": ["not enough"]},
            },
        }

        self.assertEqual(
            park_review.approved_inherited_lint_paths(manifest),
            {"/vault/approved.md"},
        )

    def test_reference_lint_requires_intact_source_and_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.md"
            snapshot = root / "snapshot.md"
            source.write_text("Verbatim source\n\n\n\nEnd\n")
            snapshot.write_bytes(source.read_bytes())
            item = {"mode": "reference", "artifact": {
                "source_sha256": park_review.sha256(source),
                "source_snapshot": str(snapshot)}}
            manifest = {str(source): item}
            self.assertEqual(park_review.approved_inherited_lint_paths(manifest),
                             {str(source)})
            source.write_text("Changed source\n\n\n\nEnd\n")
            with self.assertRaises(SystemExit):
                park_review.approved_inherited_lint_paths(manifest)
            source.write_bytes(snapshot.read_bytes())
            snapshot.write_text("Corrupt retained evidence\n")
            with self.assertRaises(SystemExit):
                park_review.approved_inherited_lint_paths(manifest)

    def test_accepts_only_exact_path_scoped_inherited_lint(self) -> None:
        first = "/vault/history one.md"
        second = "/vault/history two.md"
        output = (
            f"FAIL lint: {first} 12: 3+ blank lines; "
            "9: continued historical evidence\n"
            f"10: more evidence; {second} joined-list: 8: prose- [ ] item; \n"
            "RESULT: FAIL (1 fail, 0 review)\n"
        )

        accepted, paths = park_review.accepted_inherited_lint(
            output, [first, second]
        )

        self.assertTrue(accepted)
        self.assertEqual(paths, [first, second])

    def test_rejects_inherited_lint_acceptance_when_any_other_issue_exists(self) -> None:
        path = "/vault/history.md"
        cases = [
            (
                f"FAIL lint: {path} 12: 3+ blank lines; \n"
                "FAIL separator: leaked token\n"
                "RESULT: FAIL (2 fail, 0 review)\n"
            ),
            (
                f"FAIL lint: {path} 12: 3+ blank lines; \n"
                "REVIEW closure: still open\n"
                "RESULT: FAIL (1 fail, 1 review)\n"
            ),
            (
                f"FAIL lint: {path} 12: 3+ blank lines; \n"
                "RESULT: FAIL (1 fail, 0 review)\n"
            ),
        ]

        self.assertFalse(
            park_review.accepted_inherited_lint(cases[0], [path])[0]
        )
        self.assertFalse(
            park_review.accepted_inherited_lint(cases[1], [path])[0]
        )
        self.assertFalse(
            park_review.accepted_inherited_lint(cases[2], ["/vault/other.md"])[0]
        )

    def test_inherited_lint_acceptance_survives_na_and_info_lines(self) -> None:
        path = "/vault/history.md"
        # An absent ident adds an N/A line and the RESULT suffix; an
        # existence-only closure target adds an INFO line. Neither is a lint hit.
        output = (
            f"FAIL lint: {path} 12: 3+ blank lines; \n"
            "N/A closure: ident 'Budget plan' absent from every planning file (2 checked)\n"
            "INFO closure: existence-only target not grepped: 04 Areas/Photo/Export.md\n"
            "RESULT: FAIL (1 fail, 0 review, 1 N/A)\n"
        )
        accepted, paths = park_review.accepted_inherited_lint(output, [path])
        self.assertTrue(accepted)
        self.assertEqual(paths, [path])
        plain = (
            f"FAIL lint: {path} 12: 3+ blank lines; \n"
            "RESULT: FAIL (1 fail, 0 review)\n"
        )
        self.assertTrue(park_review.accepted_inherited_lint(plain, [path])[0])
        # The suffix does not loosen the count check.
        for result in ("RESULT: FAIL (2 fail, 0 review, 1 N/A)", "RESULT: FAIL (1 fail, 1 review, 1 N/A)",
                       "RESULT: FAIL (1 fail, 0 review, N/A)"):
            with self.subTest(result=result):
                bad = f"FAIL lint: {path} 12: 3+ blank lines; \n" + result + "\n"
                self.assertFalse(park_review.accepted_inherited_lint(bad, [path])[0])

    def test_byte_identical_full_reads_share_one_read_group(self) -> None:
        digest = "a" * 64
        files = [
            {
                "path": "/repo/source.md",
                "snapshot_path": "/snapshots/source",
                "sha256": digest,
                "reason": "source",
            },
            {
                "path": "/live/source.md",
                "snapshot_path": "/snapshots/source",
                "sha256": digest,
                "reason": "live copy",
            },
        ]

        groups = park_review.group_full_reads(files)

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["read_path"], "/snapshots/source")
        self.assertEqual(groups[0]["paths"], ["/repo/source.md", "/live/source.md"])
        self.assertEqual(groups[0]["reasons"], ["source", "live copy"])

    def test_session_examples_preserve_section_text_and_entry_bytes(self):
        for fence, newline in (("```", "\n"), ("~~~~", "\r\n")):
            with self.subTest(fence=fence):
                summary = (f"Quoted\n   {fence}markdown\n```text\n## Session 8 - example\n"
                           "### Files Updated\n- `decoy.md` - sample\n## Session 1 - example\n"
                           f" {fence}{fence[0]}\t\nStill here.")
                files = ("- `real.md` - edit\n````md\n```\n### Files Deleted\n"
                         "- `hidden.md` - sample\n````\n- `next.md` - edit")
                first = f"## Session 1 - Assigned\n### Summary\n{summary}\n### Files Updated\n{files}"
                later = "## Session 2 - Later\n### Files Updated\n- `other.md` - other"
                preamble = "~~~\n## Session 1 - sample\n~~~\n"
                text = (preamble + first + "\n" + later).replace("\n", newline)
                block, sections = park_review.extract_session_text(text, 1, Path("day.md"))
                self.assertEqual(block, first)
                self.assertEqual(sections, {"Summary": summary, "Files Updated": files})
                self.assertEqual(park_review.parse_file_lines(sections["Files Updated"], Path("."), {}),
                                 ["real.md", "next.md"])
                self.assertEqual(park_review.extract_session_text(text, 2, Path("day.md"))[0], later)
                self.assertEqual(park_review.session_entries(text.encode()), (
                    preamble.replace("\n", newline).encode(),
                    [(b"1", (first + "\n").replace("\n", newline).encode()),
                     (b"2", later.replace("\n", newline).encode())]))
                with self.assertRaisesRegex(SystemExit, "found 0"):
                    park_review.extract_session_text(text, 8, Path("day.md"))

    def test_ambiguous_session_structure_fails_closed(self):
        for suffix in ("## Session 1 - Duplicate", "## Session 01 - Duplicate",
                       "## Session invalid", "```md`\n```", "~~~~\n~~~", "```\n~~~",
                       "```\n``` trailing\n## Session 2 - Later"):
            with self.subTest(suffix=suffix):
                text = "## Session 1 - Assigned\n### Summary\nQuoted\n" + suffix
                with self.assertRaises(SystemExit):
                    park_review.extract_session_text(text, 1, Path("day.md"))
                self.assertIsNone(park_review.session_entries(text.encode()))

    def test_files_list_keeps_hyphenated_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            target = vault / "07 System/Context - Technical Infrastructure.md"
            target.parent.mkdir(parents=True)
            target.write_text("fixture\n", encoding="utf-8")
            classifications = {str(target.resolve()): {"mode": "semantic"}}

            parsed = park_review.parse_file_lines(
                "- 07 System/Context - Technical Infrastructure.md - refreshed",
                vault,
                classifications,
            )

            self.assertEqual(
                parsed, ["07 System/Context - Technical Infrastructure.md"]
            )

    def test_joint_audit_receipt_is_invalidated_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit_root = root / "audits"
            audit_root.mkdir()
            first = root / "first.md"
            second = root / "second.md"
            first.write_text("first\n", encoding="utf-8")
            second.write_text("second\n", encoding="utf-8")
            receipt = {
                "status": "clean",
                "captured_at": "2026-08-16T00:00:00+00:00",
                "files": [
                    {"path": str(first), "sha256": park_review.sha256(first)},
                    {"path": str(second), "sha256": park_review.sha256(second)},
                ],
            }
            (audit_root / "receipt.json").write_text(
                json.dumps(receipt), encoding="utf-8"
            )

            self.assertEqual(len(park_review.current_audit_receipts(audit_root)), 1)
            second.write_text("changed\n", encoding="utf-8")
            self.assertEqual(park_review.current_audit_receipts(audit_root), [])

    def test_attestation_binds_each_path_to_its_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first.md"
            second = root / "second.md"
            first.write_text("first\n", encoding="utf-8")
            second.write_text("second\n", encoding="utf-8")
            first_hash = park_review.sha256(first)
            second_hash = park_review.sha256(second)
            files = [
                {"path": str(first), "sha256": first_hash},
                {"path": str(second), "sha256": second_hash},
            ]

            park_review.validate_report_attestations(
                f"ATTEST {first_hash} {first}\nATTEST {second_hash} {second}\n",
                files,
            )
            with self.assertRaises(SystemExit):
                park_review.validate_report_attestations(
                    f"ATTEST {second_hash} {first}\nATTEST {first_hash} {second}\n",
                    files,
                )

    def test_snapshot_remains_stable_after_live_file_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / "live.md"
            live.write_text("reviewed\n", encoding="utf-8")

            digest, snapshot = park_review.write_snapshot(root, live.read_bytes())
            live.write_text("changed later\n", encoding="utf-8")

            self.assertEqual(digest, park_review.sha256(snapshot))
            self.assertEqual(snapshot.read_text(encoding="utf-8"), "reviewed\n")

    def test_artifact_preparation_uses_cross_session_cross_lane_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            vault = base / "vault"
            source = base / "source.txt"
            source.write_text("reference\n", encoding="utf-8")
            receipt = {
                "source_sha256": park_review.sha256(source),
                "source_snapshot": str(source),
                "media_type": "text/plain",
                "review_path": str(source),
                "review_sha256": park_review.sha256(source),
                "text_status": "available",
            }
            completed = SimpleNamespace(
                returncode=0, stdout=json.dumps(receipt), stderr=""
            )

            with mock.patch.dict(
                os.environ,
                {
                    "CLAUDE_CONFIG_DIR": str(config),
                    "OPENCAIRN_PARK_ARTIFACT_HELPER": str(
                        Path(__file__).parents[1] / ".claude/scripts/park-artifact.py"
                    ),
                },
            ), mock.patch.object(
                park_review.subprocess, "run", return_value=completed
            ) as run:
                park_review.prepare_artifact(
                    base / "first-session.park-review", vault, source, source
                )
                park_review.prepare_artifact(
                    base / "second-session.park-review", vault, source, source
                )

            state_dirs = [
                call.args[0][call.args[0].index("--state-dir") + 1]
                for call in run.call_args_list
            ]
            expected = str(config / ".session-state/.park-artifacts")
            self.assertEqual(state_dirs, [expected, expected])

    def test_append_receipt_without_new_text_survives_later_line_shift(self) -> None:
        appended = "existing\nsession append\n"
        snapshot = "intro\nexisting\nsession append\n"
        append_digest = park_review.sha256_bytes(appended.encode())
        digest = park_review.sha256_bytes(snapshot.encode())
        receipts = [
            {
                "mode": "--append",
                "pre_sha256": "a" * 64,
                "post_sha256": append_digest,
                "new_text": None,
                "changed_ranges": [
                    {
                        "tag": "insert",
                        "before_start": 2,
                        "before_end": 1,
                        "after_start": 2,
                        "after_end": 2,
                    }
                ],
                "ranges_truncated": False,
                "unified_diff": "--- before\n+++ after\n@@ -0,0 +1 @@\n+session append\n",
                "diff_truncated": False,
            },
            {
                "mode": "--replace",
                "pre_sha256": append_digest,
                "post_sha256": digest,
                "new_text": "intro",
            },
        ]

        self.assertEqual(
            park_review.owned_locators(receipts, digest, snapshot),
            ["session append", "intro"],
        )

    def test_replace_whole_receipt_without_new_text_owns_snapshot(self) -> None:
        snapshot = "session replacement\n"
        digest = park_review.sha256_bytes(snapshot.encode())
        receipts = [
            {
                "mode": "--replace-whole",
                "pre_sha256": "a" * 64,
                "post_sha256": digest,
                "new_text": None,
            }
        ]

        self.assertEqual(
            park_review.owned_locators(receipts, digest, snapshot), [snapshot]
        )

    def test_append_line_starting_plus_plus_plus_is_not_diff_header(self) -> None:
        snapshot = "existing\n+++ session append\n"
        digest = park_review.sha256_bytes(snapshot.encode())
        receipts = [
            {
                "mode": "--append",
                "pre_sha256": "a" * 64,
                "post_sha256": digest,
                "new_text": None,
                "unified_diff": (
                    "--- before\n+++ after\n@@ -0,0 +1 @@\n++++ session append\n"
                ),
                "diff_truncated": False,
            }
        ]

        locators, complete = park_review.owned_locator_evidence(
            receipts, digest, snapshot
        )

        self.assertTrue(complete)
        self.assertEqual(locators, ["+++ session append"])

    def test_truncated_append_marks_ownership_evidence_incomplete(self) -> None:
        snapshot = "existing\nsession append\n"
        digest = park_review.sha256_bytes(snapshot.encode())
        receipts = [
            {
                "mode": "--append",
                "pre_sha256": "a" * 64,
                "post_sha256": digest,
                "new_text": None,
                "unified_diff": "+session append\n[diff truncated]\n",
                "diff_truncated": True,
            }
        ]

        locators, complete = park_review.owned_locator_evidence(
            receipts, digest, snapshot
        )

        self.assertFalse(complete)
        self.assertEqual(locators, [])

    def test_exact_same_session_supersession_remains_complete(self) -> None:
        snapshot = "final\n"
        first_digest = "b" * 64
        digest = park_review.sha256_bytes(snapshot.encode())
        receipts = [
            {
                "mode": "--replace",
                "pre_sha256": "a" * 64,
                "post_sha256": first_digest,
                "old_text": "old",
                "new_text": "interim",
                "old_text_truncated": False,
                "new_text_truncated": False,
            },
            {
                "mode": "--replace",
                "pre_sha256": first_digest,
                "post_sha256": digest,
                "old_text": "interim",
                "new_text": "final",
                "old_text_truncated": False,
                "new_text_truncated": False,
            },
        ]

        locators, complete = park_review.owned_locator_evidence(
            receipts, digest, snapshot
        )

        self.assertTrue(complete)
        self.assertEqual(locators, ["final"])

    def test_partial_same_session_supersession_remains_incomplete(self) -> None:
        snapshot = "interim long-tail\n"
        first_digest = "b" * 64
        digest = park_review.sha256_bytes(snapshot.encode())
        receipts = [
            {
                "mode": "--replace",
                "pre_sha256": "a" * 64,
                "post_sha256": first_digest,
                "old_text": "old",
                "new_text": "interim longtail",
            },
            {
                "mode": "--replace",
                "pre_sha256": first_digest,
                "post_sha256": digest,
                "old_text": "longtail",
                "new_text": "long-tail",
            },
        ]

        _, complete = park_review.owned_locator_evidence(receipts, digest, snapshot)

        self.assertFalse(complete)

    def test_build_points_reviewer_at_immutable_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            vault = base / "vault"
            target = vault / "target.md"
            log = vault / "log.md"
            target.parent.mkdir(parents=True)
            target.write_text("reviewed target\n", encoding="utf-8")
            log.write_text(
                "# Sessions\n\n"
                "## Session 1 - Fixture\n\n"
                "### Summary\nDone.\n\n"
                "### Key Insights / Decisions\n- None\n\n"
                "### Next Steps / Open Loops\n- None\n\n"
                "### Files Created\nNone\n\n"
                f"### Files Updated\n- {target} - reviewed\n- {log} - recorded\n\n"
                "### Pickup Context\n**For next session:** None.\n**Project:** None\n",
                encoding="utf-8",
            )
            captures = root / "captures"
            captures.mkdir(parents=True)
            park_review.atomic_json(
                root / "files.json",
                {
                    str(target): {"mode": "semantic", "reason": "fixture target"},
                    str(log): {"mode": "semantic", "reason": "fixture session log"},
                },
            )
            park_review.atomic_json(
                captures / "propagation.json",
                {"kind": "propagation", "captured_at": "1", "text": "checked"},
            )
            park_review.atomic_json(
                captures / "verifier.json",
                {
                    "kind": "verifier",
                    "captured_at": "2",
                    "text": "RESULT: PASS",
                    "returncode": 0,
                },
            )
            args = SimpleNamespace(
                session_id="session",
                vault=str(vault),
                session_log=str(log),
                number=1,
                out=None,
            )

            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
                self.assertEqual(park_review.cmd_build(args), 0)

            manifest = json.loads(
                (root / "review-brief-manifest.json").read_text(encoding="utf-8")
            )
            target_item = next(
                item for item in manifest["full_read"] if item["path"] == str(target)
            )
            snapshot = Path(target_item["snapshot_path"])
            self.assertEqual(snapshot.read_text(encoding="utf-8"), "reviewed target\n")
            target.write_text("changed live\n", encoding="utf-8")
            self.assertEqual(snapshot.read_text(encoding="utf-8"), "reviewed target\n")
            brief = (root / "review-brief.md").read_text(encoding="utf-8")
            self.assertIn(f"Read immutable review copy once: `{snapshot}`", brief)
            self.assertNotIn(f"Read immutable review copy once: `{target}`", brief)
            for guard in ("reading its argument handling", "invocation is read-only", "--help is not evidence", "disposable scratch directory outside the vault", "never weaken host policy"):
                self.assertIn(guard, brief)
            # The Output section states the remediation form for a path already listed.
            output = brief.split("## Output", 1)[1]
            self.assertIn("a fix to a path already in the file list is stated as `<path>: description extension: <text>`", output)

    def test_build_keeps_large_reference_out_of_full_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            vault = base / "vault"
            textbook = vault / "textbook.pdf"
            log = vault / "log.md"
            textbook.parent.mkdir(parents=True)
            textbook.write_bytes(b"%PDF-1.4\nfixture\n%%EOF\n")
            digest = park_review.sha256(textbook)
            source_snapshot = root / "artifacts/sources" / f"{digest}.snapshot"
            review_copy = root / "artifacts/reviews" / f"{digest}.pdf.txt"
            source_snapshot.parent.mkdir(parents=True)
            review_copy.parent.mkdir(parents=True)
            source_snapshot.write_bytes(textbook.read_bytes())
            review_copy.write_text("chapter excerpt\n", encoding="utf-8")
            log.write_text(
                "# Sessions\n\n"
                "## Session 1 - Fixture\n\n"
                "### Summary\nSaved a reference.\n\n"
                "### Key Insights / Decisions\n- None\n\n"
                "### Next Steps / Open Loops\n- None\n\n"
                f"### Files Created\n- {textbook} - reference\n\n"
                f"### Files Updated\n- {log} - recorded\n\n"
                "### Pickup Context\n**For next session:** None.\n**Project:** None\n",
                encoding="utf-8",
            )
            captures = root / "captures"
            captures.mkdir(parents=True)
            park_review.atomic_json(
                root / "files.json",
                {
                    str(textbook): {
                        "mode": "reference",
                        "inspection_scope": "targeted",
                        "inspection_targets": ["chapter 12 claim used in the note"],
                        "reason": "imported textbook",
                        "artifact": {
                            "source_sha256": digest,
                            "source_snapshot": str(source_snapshot),
                            "media_type": "application/pdf",
                            "bytes": textbook.stat().st_size,
                            "pages": 1000,
                            "review_path": str(review_copy),
                            "review_sha256": park_review.sha256(review_copy),
                            "review_lines": 1,
                            "text_status": "available",
                        },
                    },
                    str(log): {"mode": "semantic", "reason": "fixture session log"},
                },
            )
            park_review.atomic_json(
                captures / "propagation.json",
                {"kind": "propagation", "captured_at": "1", "text": "checked"},
            )
            park_review.atomic_json(
                captures / "verifier.json",
                {
                    "kind": "verifier",
                    "captured_at": "2",
                    "text": "RESULT: PASS",
                    "returncode": 0,
                },
            )
            args = SimpleNamespace(
                session_id="session",
                vault=str(vault),
                session_log=str(log),
                number=1,
                out=None,
            )

            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
                self.assertEqual(park_review.cmd_build(args), 0)

            manifest = json.loads(
                (root / "review-brief-manifest.json").read_text(encoding="utf-8")
            )
            self.assertNotIn(str(textbook), {item["path"] for item in manifest["full_read"]})
            self.assertEqual(manifest["targeted_review"][0]["pages"], 1000)
            brief = (root / "review-brief.md").read_text(encoding="utf-8")
            self.assertIn("Do not read the whole artefact merely", brief)
            self.assertIn("chapter 12 claim used in the note", brief)

    def test_traceable_disjoint_live_edit_keeps_snapshot_audit_nonreusable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            target = base / "target.md"
            before = "owned session line\nunrelated old\n"
            after = "owned session line\nunrelated new\n"
            target.write_text(before, encoding="utf-8")
            digest, snapshot = park_review.write_snapshot(root, target.read_bytes())
            manifest = {
                "schema": 1,
                "built_at": "2026-08-16T00:00:00+00:00",
                "full_read": [
                    {
                        "path": str(target),
                        "sha256": digest,
                        "snapshot_path": str(snapshot),
                        "owned_locators": ["owned session line"],
                    }
                ],
            }
            park_review.atomic_json(root / "review-brief-manifest.json", manifest)
            target.write_text(after, encoding="utf-8")
            other_receipts = state / "other.locked-edit-receipts"
            other_receipts.mkdir(parents=True)
            park_review.atomic_json(
                other_receipts / "receipt.json",
                {
                    "captured_at": "2026-08-16T00:01:00+00:00",
                    "target": str(target),
                    "mode": "--replace",
                    "pre_sha256": digest,
                    "post_sha256": park_review.sha256(target),
                    "old_text": "unrelated old",
                    "new_text": "unrelated new",
                },
            )
            report = f"ATTEST {digest} {target}\nTerminal state: clean\n"
            args = SimpleNamespace(
                session_id="session",
                vault=None,
                from_brief=True,
                file=None,
                reviewer="fixture",
            )

            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}), mock.patch(
                "sys.stdin", io.StringIO(report)
            ):
                self.assertEqual(park_review.cmd_record_audit(args), 0)

            receipts = list((state / ".park-audit-receipts").glob("*.json"))
            self.assertEqual(len(receipts), 1)
            recorded = json.loads(receipts[0].read_text(encoding="utf-8"))
            self.assertEqual(recorded["files"], [])
            self.assertEqual(recorded["reviewed_files"][0]["path"], str(target))
            self.assertEqual(recorded["post_review_changes"][0]["path"], str(target))
            self.assertEqual(
                park_review.current_audit_receipts(state / ".park-audit-receipts"), []
            )

    def test_traceable_overlapping_live_edit_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            target = base / "target.md"
            target.write_text("owned session line\n", encoding="utf-8")
            digest, snapshot = park_review.write_snapshot(root, target.read_bytes())
            park_review.atomic_json(
                root / "review-brief-manifest.json",
                {
                    "built_at": "2026-08-16T00:00:00+00:00",
                    "full_read": [
                        {
                            "path": str(target),
                            "sha256": digest,
                            "snapshot_path": str(snapshot),
                            "owned_locators": ["owned session line"],
                        }
                    ],
                },
            )
            target.write_text("owned session line [clarified]\n", encoding="utf-8")
            other_receipts = state / "other.locked-edit-receipts"
            other_receipts.mkdir(parents=True)
            park_review.atomic_json(
                other_receipts / "receipt.json",
                {
                    "captured_at": "2026-08-16T00:01:00+00:00",
                    "target": str(target),
                    "mode": "--replace",
                    "pre_sha256": digest,
                    "post_sha256": park_review.sha256(target),
                    "old_text": "owned session line",
                    "new_text": "owned session line [clarified]",
                },
            )
            report = f"ATTEST {digest} {target}\nTerminal state: clean\n"
            args = SimpleNamespace(
                session_id="session",
                vault=None,
                from_brief=True,
                file=None,
                reviewer="fixture",
            )

            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}), mock.patch(
                "sys.stdin", io.StringIO(report)
            ), self.assertRaises(SystemExit) as caught:
                park_review.cmd_record_audit(args)

            self.assertIn("overlapped session-owned content", str(caught.exception))

    def test_current_session_post_snapshot_edits_require_new_review(self) -> None:
        for mode, before, after, payload in (
            (
                "--append",
                "owned session line\n",
                "owned session line\nlate session line\n",
                {"new_text": "late session line\n"},
            ),
            (
                "--replace",
                "owned session line\nunrelated old\n",
                "owned session line\nunrelated new\n",
                {"old_text": "unrelated old", "new_text": "unrelated new"},
            ),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                config = base / "config"
                state = config / ".session-state"
                root = state / "session.park-review"
                target = base / "target.md"
                target.write_text(before, encoding="utf-8")
                digest, snapshot = park_review.write_snapshot(root, target.read_bytes())
                park_review.atomic_json(
                    root / "review-brief-manifest.json",
                    {
                        "built_at": "2026-08-16T00:00:00+00:00",
                        "full_read": [
                            {
                                "path": str(target),
                                "sha256": digest,
                                "snapshot_path": str(snapshot),
                                "owned_locators": ["owned session line"],
                            }
                        ],
                    },
                )
                target.write_text(after, encoding="utf-8")
                own_receipts = state / "session.locked-edit-receipts"
                own_receipts.mkdir(parents=True)
                park_review.atomic_json(
                    own_receipts / "receipt.json",
                    {
                        "captured_at": "2026-08-16T00:01:00+00:00",
                        "target": str(target),
                        "mode": mode,
                        "pre_sha256": digest,
                        "post_sha256": park_review.sha256(target),
                        **payload,
                    },
                )
                report = f"ATTEST {digest} {target}\nTerminal state: clean\n"
                args = SimpleNamespace(
                    session_id="session",
                    vault=None,
                    from_brief=True,
                    file=None,
                    reviewer="fixture",
                )

                with mock.patch.dict(
                    os.environ, {"CLAUDE_CONFIG_DIR": str(config)}
                ), mock.patch("sys.stdin", io.StringIO(report)), self.assertRaises(
                    SystemExit
                ) as caught:
                    park_review.cmd_record_audit(args)

                self.assertIn("rebuild brief", str(caught.exception))

    def test_unreceipted_live_edit_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            target = base / "target.md"
            target.write_text("owned session line\n", encoding="utf-8")
            digest, snapshot = park_review.write_snapshot(root, target.read_bytes())
            park_review.atomic_json(
                root / "review-brief-manifest.json",
                {
                    "built_at": "2026-08-16T00:00:00+00:00",
                    "full_read": [
                        {
                            "path": str(target),
                            "sha256": digest,
                            "snapshot_path": str(snapshot),
                            "owned_locators": ["owned session line"],
                        }
                    ],
                },
            )
            target.write_text("unreceipted change\n", encoding="utf-8")
            report = f"ATTEST {digest} {target}\nTerminal state: clean\n"
            args = SimpleNamespace(
                session_id="session",
                vault=None,
                from_brief=True,
                file=None,
                reviewer="fixture",
            )

            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}), mock.patch(
                "sys.stdin", io.StringIO(report)
            ), self.assertRaises(SystemExit) as caught:
                park_review.cmd_record_audit(args)

            self.assertIn("untraceable live change", str(caught.exception))

    def test_live_change_during_receipt_finalisation_invalidates_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            vault = base / "vault"
            target = vault / "target.md"
            target.parent.mkdir(parents=True)
            target.write_text("reviewed\n", encoding="utf-8")
            digest, snapshot = park_review.write_snapshot(root, target.read_bytes())
            park_review.atomic_json(
                root / "review-brief-manifest.json",
                {
                    "schema": 2,
                    "built_at": "2026-08-16T00:00:00+00:00",
                    "vault": str(vault),
                    "full_read": [
                        {
                            "path": str(target),
                            "sha256": digest,
                            "snapshot_path": str(snapshot),
                            "owned_locators": ["reviewed"],
                        }
                    ],
                },
            )
            report = f"ATTEST {digest} {target}\nTerminal state: clean\n"
            args = SimpleNamespace(
                session_id="session",
                vault=None,
                from_brief=True,
                file=None,
                reviewer="fixture",
            )
            real_atomic_json = park_review.atomic_json
            changed = False

            def mutate_after_pending_receipt(path: Path, data: object) -> None:
                nonlocal changed
                real_atomic_json(path, data)
                if (
                    not changed
                    and isinstance(data, dict)
                    and data.get("status") == "pending"
                    and path.parent.name == ".park-audit-receipts"
                ):
                    changed = True
                    target.write_text("raced\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}), mock.patch(
                "sys.stdin", io.StringIO(report)
            ), mock.patch.object(
                park_review, "atomic_json", side_effect=mutate_after_pending_receipt
            ), self.assertRaises(SystemExit) as caught:
                park_review.cmd_record_audit(args)

            self.assertIn("changed during audit receipt finalisation", str(caught.exception))
            receipts = list((state / ".park-audit-receipts").glob("*.json"))
            self.assertEqual(len(receipts), 1)
            recorded = json.loads(receipts[0].read_text(encoding="utf-8"))
            self.assertEqual(recorded["status"], "invalidated")

    def test_interruption_after_pending_receipt_never_publishes_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "config"
            state = config / ".session-state"
            root = state / "session.park-review"
            target = base / "target.md"
            target.write_text("reviewed\n", encoding="utf-8")
            digest, snapshot = park_review.write_snapshot(root, target.read_bytes())
            park_review.atomic_json(
                root / "review-brief-manifest.json",
                {
                    "built_at": "2026-08-16T00:00:00+00:00",
                    "full_read": [
                        {
                            "path": str(target),
                            "sha256": digest,
                            "snapshot_path": str(snapshot),
                            "owned_locators": ["reviewed"],
                        }
                    ],
                },
            )
            report = f"ATTEST {digest} {target}\nTerminal state: clean\n"
            args = SimpleNamespace(
                session_id="session",
                vault=None,
                from_brief=True,
                file=None,
                reviewer="fixture",
            )
            real_atomic_json = park_review.atomic_json

            def interrupt_after_pending(path: Path, data: object) -> None:
                real_atomic_json(path, data)
                if (
                    isinstance(data, dict)
                    and data.get("status") == "pending"
                    and path.parent.name == ".park-audit-receipts"
                ):
                    raise RuntimeError("simulated interruption")

            with mock.patch.dict(
                os.environ, {"CLAUDE_CONFIG_DIR": str(config)}
            ), mock.patch("sys.stdin", io.StringIO(report)), mock.patch.object(
                park_review, "atomic_json", side_effect=interrupt_after_pending
            ), self.assertRaisesRegex(RuntimeError, "simulated interruption"):
                park_review.cmd_record_audit(args)

            receipts = list((state / ".park-audit-receipts").glob("*.json"))
            self.assertEqual(len(receipts), 1)
            recorded = json.loads(receipts[0].read_text(encoding="utf-8"))
            self.assertEqual(recorded["status"], "pending")
            self.assertEqual(
                park_review.current_audit_receipts(state / ".park-audit-receipts"), []
            )


def png_fixture() -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload)))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff"))
            + chunk(b"IEND", b""))


def tar_fixture() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        payload = b"plain member text\n"
        member = tarfile.TarInfo("payload.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


class AuthoredBinaryReviewTests(unittest.TestCase):
    """Drive the CLI end to end: classify, build, then record the audit."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="park-review-binary-")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.config = base / "config"
        self.root = self.config / ".session-state/binary-fixture.park-review"
        self.vault = base / "vault"
        self.vault.mkdir()
        self.log = self.vault / "log.md"
        self.env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(base),
                    "VAULT_PATH": str(self.vault), "CLAUDE_CONFIG_DIR": str(self.config),
                    "OPENCAIRN_SESSION_ID": "binary-fixture"}

    def run_review(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HELPER), *args], env=self.env, input=stdin,
                              text=True, capture_output=True, timeout=60)

    def write_log(self, created: list[Path], updated: list[Path]) -> None:
        rows = lambda paths: "".join(f"- {path} - fixture\n" for path in paths) or "None\n"
        self.log.write_text(
            "# Sessions\n\n## Session 1 - Fixture\n\n### Summary\nDone.\n\n"
            "### Key Insights / Decisions\n- None\n\n### Next Steps / Open Loops\n- None\n\n"
            f"### Files Created\n{rows(created)}\n"
            f"### Files Updated\n{rows([*updated, self.log])}\n"
            "### Pickup Context\n**For next session:** None.\n**Project:** None\n",
            encoding="utf-8",
        )
        captures = self.root / "captures"
        captures.mkdir(parents=True, exist_ok=True)
        park_review.atomic_json(captures / "propagation.json",
                                {"kind": "propagation", "captured_at": "1", "text": "checked"})
        park_review.atomic_json(captures / "verifier.json",
                                {"kind": "verifier", "captured_at": "2", "text": "RESULT: PASS",
                                 "returncode": 0})

    def classify(self, path: Path) -> subprocess.CompletedProcess:
        result = self.run_review("classify", "--vault", str(self.vault), "--path", str(path),
                                 "--semantic", "--reason", "fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def build(self) -> dict:
        result = self.run_review("build", "--vault", str(self.vault), "--session-log",
                                 str(self.log), "--number", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads((self.root / "review-brief-manifest.json").read_text(encoding="utf-8"))

    def full_read_item(self, manifest: dict, path: Path) -> dict:
        return next(item for item in manifest["full_read"] if item["path"] == str(path))

    def assert_binary_review(self, manifest: dict, path: Path, data: bytes, media_type: str) -> None:
        item = self.full_read_item(manifest, path)
        self.assertEqual(item["media_type"], media_type)
        self.assertEqual(item["sha256"], park_review.sha256_bytes(data))
        self.assertEqual(item["owned_locators"], [])
        snapshot = Path(item["snapshot_path"])
        self.assertEqual(item["review_path"], str(snapshot))
        self.assertEqual(snapshot.read_bytes(), data)
        self.assertNotEqual(snapshot, path)
        brief = (self.root / "review-brief.md").read_text(encoding="utf-8")
        self.assertIn(f"Inspect immutable binary snapshot once: `{snapshot}` — "
                      f"media type `{media_type}` — bytes `{len(data)}`", brief)
        self.assertNotIn(f"Read immutable review copy once: `{snapshot}`", brief)
        self.assertIn("Do not read it as text", brief)
        self.assertEqual(self.full_read_item(manifest, self.log)["media_type"], "text/plain")
        self.assertIn("Read immutable review copy once:", brief)

    def test_updated_original_and_complete_reply_required(self):
        note = self.vault / "guide.md"
        note.write_text("revised\n")
        self.write_log([], [note])
        self.classify(note)
        self.classify(self.log)
        build = ["build", "--vault", str(self.vault), "--session-log", str(self.log),
                 "--number", "1", "--check-originals"]
        for source in (self.log, note):
            missing = self.run_review(*build)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("missing original passage", missing.stderr)
            result = self.run_review("capture", "--kind", "prestate", "--source", str(source),
                                     "--label", "session read", "--passage", "old text", stdin="old text\n")
            self.assertEqual(result.returncode, 0, result.stderr)
        built = self.run_review(*build)
        self.assertEqual(built.returncode, 0, built.stderr)
        manifest = json.loads((self.root/"review-brief-manifest.json").read_text())
        report = "".join(f"ATTEST {entry['sha256']} {entry['path']}\n"
                         for entry in manifest["full_read"]) + f"COMPLETE {manifest['brief_sha256']}\nTerminal state: clean\n"
        accept = ["record-audit", "--reviewer", "fixture", "--from-brief"]
        reply = self.vault.parent/"reply"
        reply.write_text("Full findings\n" + report)
        self.assertNotEqual(self.run_review(*accept, stdin=report).returncode, 0)
        accept.extend(["--final-reply", str(reply)])
        fragment = self.run_review(*accept, stdin=report)
        self.assertIn("differs from the reviewer", fragment.stderr)
        result = self.run_review(*accept, stdin=reply.read_text())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bounded_authored_png_is_classified_reviewed_and_receipted(self) -> None:
        chart = self.vault / "chart.png"
        chart.write_bytes(png_fixture())
        self.write_log([chart], [])
        classified = self.classify(chart)
        self.assertIn(f"SEMANTIC {chart} (image/png;", classified.stdout)
        self.assertIn("text=unsupported", classified.stdout)
        self.classify(self.log)
        recorded = json.loads((self.root / "files.json").read_text(encoding="utf-8"))[str(chart)]
        self.assertEqual(recorded["inspection_scope"], "full")
        self.assertEqual(recorded["artifact"]["media_type"], "image/png")

        manifest = self.build()
        self.assertEqual(manifest["targeted_review"], [])
        self.assert_binary_review(manifest, chart, png_fixture(), "image/png")
        item = self.full_read_item(manifest, chart)

        wrong = self.run_review(
            "record-audit", "--reviewer", "fixture", "--from-brief",
            stdin=(f"ATTEST {'0' * 64} {chart}\n"
                   f"ATTEST {self.full_read_item(manifest, self.log)['sha256']} {self.log}\n"
                   f"COMPLETE {manifest['brief_sha256']}\n"
                   "Terminal state: clean\n"))
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("attests wrong SHA-256", wrong.stderr)

        report = "".join(f"ATTEST {entry['sha256']} {entry['path']}\n"
                         for entry in manifest["full_read"]) + f"COMPLETE {manifest['brief_sha256']}\nTerminal state: clean\n"
        audited = self.run_review("record-audit", "--reviewer", "fixture", "--from-brief",
                                  stdin=report)
        self.assertEqual(audited.returncode, 0, audited.stderr)
        receipts = [json.loads(path.read_text(encoding="utf-8"))
                    for path in (self.config / ".session-state/.park-audit-receipts").glob("audit-*.json")]
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["status"], "clean")
        self.assertIn({"path": str(chart), "sha256": item["sha256"]}, receipts[0]["files"])

        chart.write_bytes(png_fixture() + b"trailing")
        self.assertEqual(Path(item["snapshot_path"]).read_bytes(), png_fixture())
        stale = self.run_review("record-audit", "--reviewer", "fixture", "--from-brief",
                                stdin=report)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("untraceable live change after review snapshot", stale.stderr)

    def test_authored_tar_is_never_reviewed_as_text(self) -> None:
        bundle = self.vault / "bundle.tar"
        bundle.write_bytes(tar_fixture())
        self.assertTrue(park_review.is_utf8(tar_fixture()))
        for classify_first in (False, True):
            with self.subTest(classified=classify_first):
                self.write_log([bundle], [])
                if classify_first:
                    self.assertIn("(application/x-tar;", self.classify(bundle).stdout)
                self.classify(self.log)
                if not classify_first:
                    refused = self.run_review("build", "--vault", str(self.vault), "--session-log",
                                              str(self.log), "--number", "1")
                    self.assertNotEqual(refused.returncode, 0)
                    self.assertIn("unclassified non-text artefact", refused.stderr)
                    self.classify(bundle)
                self.assert_binary_review(self.build(), bundle, tar_fixture(), "application/x-tar")

    def test_classified_updated_binary_takes_the_binary_review(self) -> None:
        chart = self.vault / "chart.png"
        chart.write_bytes(png_fixture())
        blob = self.vault / "state.bin"
        blob.write_bytes(b"text with a\x00separator\n")
        self.write_log([], [chart, blob])
        for path in (chart, blob, self.log):
            self.classify(path)
        manifest = self.build()
        self.assert_binary_review(manifest, chart, png_fixture(), "image/png")
        self.assert_binary_review(manifest, blob, blob.read_bytes(), "application/octet-stream")

    def test_unclassified_updated_binary_still_fails_closed(self) -> None:
        chart = self.vault / "chart.png"
        chart.write_bytes(png_fixture())
        self.write_log([], [chart])
        self.classify(self.log)
        result = self.run_review("build", "--vault", str(self.vault), "--session-log",
                                 str(self.log), "--number", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unclassified non-text artefact", result.stderr)


class BriefAttestationTests(unittest.TestCase):
    setUp = AuthoredBinaryReviewTests.setUp
    run_review = AuthoredBinaryReviewTests.run_review
    write_log = AuthoredBinaryReviewTests.write_log
    classify = AuthoredBinaryReviewTests.classify

    def test_physical_paths_from_brief_match_recorder(self) -> None:
        note = self.vault / "note.md"
        copy = self.vault / "identical copy.md"
        other = self.vault / "other.md"
        note.write_text("Shared text.\n", encoding="utf-8")
        shutil.copyfile(note, copy)
        other.write_text("Different text.\n", encoding="utf-8")
        first, second = self.vault / "first link.md", self.vault / "second link.md"
        for link in (first, second):
            link.symlink_to(note)
        self.write_log([first, note, second, copy, other], [])
        for path in (note, copy, other, self.log):
            self.classify(path)
        built = self.run_review("build", "--vault", str(self.vault), "--session-log",
                                str(self.log), "--number", "1")
        self.assertEqual(built.returncode, 0, built.stderr)

        # Use only the reviewer-visible brief and snapshots to construct the report.
        packet = self.root / "review-brief.md"
        brief = packet.read_text(encoding="utf-8")
        aliases = brief.split("## Lexical aliases and physical identities")[1].split("## Review modes")[0]
        self.assertIn("Coverage only", aliases)
        self.assertNotIn("Byte-identical aliases are attested", brief)
        for link in (first, second):
            self.assertIn(f"`{link}` -> `{note}`", aliases)
        full = brief.split("### Bounded semantic files")[1].split("### Reference and large")[0]
        groups = full.split("- Read immutable review copy once: ")[1:]
        self.assertEqual(len(groups), 3)
        pairs = []
        for group in groups:
            [(snapshot, stated)] = re.findall(
                r"verify source bytes at `([^`]+)` → `([0-9a-f]{64})`", group)
            digest = park_review.sha256(Path(snapshot))
            self.assertEqual(digest, stated)
            paths = re.findall(r"^  - Required ATTEST path: `([^`]+)`$", group, re.MULTILINE)
            self.assertTrue(paths, group)
            pairs.extend((path, digest) for path in paths)
        expected = [(str(p), park_review.sha256(p)) for p in (note, copy, other, self.log)]
        self.assertCountEqual(pairs, expected)

        def record(rows):
            report = "".join(f"ATTEST {digest} {path}\n" for path, digest in rows)
            report += f"COMPLETE {park_review.sha256(packet)}\nTerminal state: clean\n"
            return self.run_review("record-audit", "--reviewer", "fixture", "--from-brief", stdin=report)

        accepted = record(pairs)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        [receipt] = (self.config / ".session-state/.park-audit-receipts").glob("audit-*.json")
        saved = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "clean")
        self.assertCountEqual([(item["path"], item["sha256"]) for item in saved["files"]], pairs)

        def reject(rows, reason):
            result = record(rows)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(reason, result.stderr)

        reject([*pairs, (str(first), park_review.sha256(note))],
               f"duplicate audit attestation for {note}")
        reject([(p, h) for p, h in pairs if p != str(copy)],
               f"review report lacks paired attestation(s): {copy}")
        reject([(p, "0" * 64 if p == str(note) else h) for p, h in pairs],
               f"review report attests wrong SHA-256 for {note}")
        second.unlink()
        second.symlink_to(copy)
        reject(pairs, f"attributed alias changed after review: {second}")


class PreservedMoveReceiptTests(unittest.TestCase):
    """An unchanged moved reference can retain its existing lint, narrowly."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="preserved-move-fixture-")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.config = base / "config"
        self.vault = base / "vault"
        self.vault.mkdir()
        self.source = self.vault / "Old reference.md"
        self.target = self.vault / "Moved reference.md"
        self.source.write_text("# Reference\n\n\n\nExisting instructions.\n")
        digest = park_review.sha256(self.source)
        self.source.rename(self.target)
        self.receipt_dir = self.config / ".session-state/preserved-fixture.project-move-receipts"
        self.receipt_dir.mkdir(parents=True)
        self.receipt = self.receipt_dir / "move-fixture.json"
        self.payload = {"schema": 2, "mode": "--move", "vault": str(self.vault),
                        "source": str(self.source), "destination": str(self.target),
                        "source_sha256": digest, "content_sha256": digest,
                        "complete": True, "affected_files": [], "unverified_files": []}
        self.write_receipt()
        self.env = isolate_session(os.environ.copy(), self.config, "preserved-fixture")

    def write_receipt(self) -> None:
        self.receipt.write_text(json.dumps(self.payload))

    def import_move(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(HELPER), "--session-id", "preserved-fixture",
             "import-move-preserved", "--vault", str(self.vault),
             "--path", str(self.target), "--receipt", str(self.receipt)],
            env=self.env, text=True, capture_output=True, check=False)

    def test_preserved_move_import_accepts_only_intact_reference_lint(self) -> None:
        before = self.target.read_bytes()
        result = self.import_move()
        self.assertEqual(result.returncode, 0, result.stderr)
        root = self.config / ".session-state/preserved-fixture.park-review"
        manifest = json.loads((root / "files.json").read_text())
        item = manifest[str(self.target)]
        self.assertEqual(item["mechanical_kind"], "native-move-preserved")
        self.assertEqual(item["verification"]["receipts"][0]["pre_lint"],
                         park_review.lint_errors(self.target.read_text()))
        self.assertEqual(park_review.approved_inherited_lint_paths(manifest),
                         {str(self.target)})
        args = SimpleNamespace(session_id="preserved-fixture", label="fixture",
                               command=["fixture-verifier"],
                               accept_inherited_lint=[str(self.target)])
        output = f"FAIL lint: {self.target} 2: 3+ blank lines; \nRESULT: FAIL (1 fail, 0 review)\n"
        completed = subprocess.CompletedProcess(args.command, 1, output, "")
        with mock.patch.dict(os.environ, self.env), \
             mock.patch.object(park_review.subprocess, "run", return_value=completed), \
             mock.patch("sys.stdout", new_callable=io.StringIO), \
             mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(park_review.cmd_run_verifier(args), 0)
        self.assertEqual(self.target.read_bytes(), before)

    def test_preserved_move_rejects_invalid_producer_or_current_bytes(self) -> None:
        for mutation in ["changed-bytes", "wrong-destination", "incomplete",
                         "unverified", "affected", "wrong-source-hash"]:
            with self.subTest(mutation=mutation):
                original = self.payload.copy()
                before = self.target.read_bytes()
                if mutation == "changed-bytes":
                    self.target.write_bytes(before + b"unexpected edit\n")
                elif mutation == "wrong-destination":
                    self.payload["destination"] = str(self.vault / "Other.md")
                elif mutation == "incomplete":
                    self.payload["complete"] = False
                elif mutation == "unverified":
                    self.payload["unverified_files"] = ["unverified.md"]
                elif mutation == "affected":
                    self.payload["affected_files"] = [{"path": "healed.md"}]
                else:
                    self.payload["source_sha256"] = "0" * 64
                self.write_receipt()
                self.assertNotEqual(self.import_move().returncode, 0)
                self.assertFalse((self.config / ".session-state/preserved-fixture.park-review/files.json").exists())
                self.payload = original
                self.target.write_bytes(before)
                self.write_receipt()

    def test_real_verify_build_revalidates_preserved_move_proof(self) -> None:
        original = self.target.read_bytes()
        self.assertEqual(self.import_move().returncode, 0)
        scripts = self.vault / ".claude/scripts"
        scripts.mkdir(parents=True)
        for name in ("park-verify.sh", "park-mask-hits.py"):
            shutil.copy2(HELPER.parents[4] / ".claude/scripts" / name, scripts / name)
        log = self.vault / "log.md"
        log.write_text(
            "# Sessions\n\n## Session 1 - Fixture\n\n"
            "### Summary\nMoved existing reference.\n\n"
            "### Key Insights / Decisions\nNone.\n\n"
            "### Next Steps / Open Loops\nNone.\n\n"
            "### Files Created\nNone\n\n"
            f"### Files Updated\n- `{self.target}` - unchanged native move\n"
            f"- `{log}` - fixture record\n\n"
            f"### Files Deleted\n- `{self.source}` - moved reference\n\n"
            "### Pickup Context\n**For next session:** None.\n**Project:** None\n")
        base = [sys.executable, str(HELPER), "--session-id", "preserved-fixture"]
        def run(*argv, stdin=None):
            done = subprocess.run(base + list(argv), env=self.env, input=stdin, text=True,
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done
        run("classify", "--vault", str(self.vault), "--path", str(log), "--semantic")
        run("capture", "--kind", "propagation", "--label", "fixture",
            stdin="Synthetic source moved to its exact destination; no other references.")
        verified = run("run-verifier", "--accept-inherited-lint", str(self.target), "--",
                       str(scripts / "park-verify.sh"), str(self.vault), str(log), "1",
                       "--touched", str(self.target), "--touched", str(log))
        self.assertIn("ACCEPTED inherited lint only", verified.stdout)
        run("build", "--vault", str(self.vault), "--session-log", str(log), "--number", "1")
        root = self.config / ".session-state/preserved-fixture.park-review"
        manifest = json.loads((root / "review-brief-manifest.json").read_text())
        self.assertEqual([x["path"] for x in manifest["mechanical"]], [str(self.target)])
        self.assertEqual(self.target.read_bytes(), original)
        for mutation in ("current-bytes", "producer-receipt"):
            with self.subTest(mutation=mutation):
                if mutation == "current-bytes":
                    self.target.write_bytes(original + b"unexpected edit\n")
                else:
                    self.payload["captured_at"] = "changed after import"
                    self.write_receipt()
                built = subprocess.run(
                    [sys.executable, str(HELPER), "--session-id", "preserved-fixture",
                     "build", "--vault", str(self.vault), "--session-log", str(log), "--number", "1"],
                    env=self.env, text=True, capture_output=True, timeout=60)
                self.assertNotEqual(built.returncode, 0)
                self.assertIn("mechanical verification is stale", built.stderr)
                self.target.write_bytes(original)


class IncompleteMoveReceiptTests(unittest.TestCase):
    """A move that failed its postcheck is named in the import output."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="move-heal-fixture-")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.config = base / "config"
        self.vault = base / "vault"
        (self.vault / "notes").mkdir(parents=True)
        self.receipts = self.config / ".session-state/move-fixture.project-move-receipts"
        self.receipts.mkdir(parents=True)

    def write_receipt(self, name: str, *, complete: bool | None, reason: str | None = None,
                      unverified: tuple[str, ...] = ()) -> Path:
        destination = self.vault / f"{name}-moved.md"
        destination.write_text(f"# {name}\n", encoding="utf-8")
        healed = self.vault / f"notes/{name}-healed.md"
        healed.write_text(f"[[{name}-moved]]\n", encoding="utf-8")
        payload = {
            "schema": 2,
            "vault": str(self.vault),
            "destination": str(destination),
            "source_locator": name,
            "destination_locator": f"{name}-moved",
            "affected_files": [{
                "path": f"notes/{name}-healed.md",
                "post_sha256": park_review.sha256(healed),
                "healed_links": 1,
                "pre_lint": "same",
                "post_lint": "same",
                "unified_diff": "",
                "diff_truncated": False,
            }],
            "unverified_files": list(unverified),
        }
        if complete is not None:
            payload["complete"] = complete
        if reason is not None:
            payload["postcheck"] = {"reason": reason, "remaining_links": list(unverified)}
        path = self.receipts / f"move-{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def run_import(self) -> tuple[int, list[str]]:
        args = SimpleNamespace(session_id="move-fixture", vault=str(self.vault))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.config)}), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            code = park_review.cmd_import_move_heals(args)
        return code, out.getvalue().splitlines()

    def manifest(self) -> dict:
        path = self.config / ".session-state/move-fixture.park-review/files.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_incomplete_receipt_is_reported_with_its_reason_and_counted(self) -> None:
        self.write_receipt("alpha", complete=True)
        partial = self.write_receipt("beta", complete=False, reason="old-links-remain",
                                     unverified=("notes/stale.md",))
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            f"MOVE_INCOMPLETE {partial}: the move failed its postcheck (old-links-remain); "
            "1 verified link-healed file(s) imported, 1 file(s) left for semantic review",
            "MOVE_HEALS imported 2 move(s), 2 link-healed file(s), "
            "1 file(s) left for semantic review, 1 incomplete move(s)",
        ])
        manifest = self.manifest()
        for name in ("alpha", "beta"):
            healed = str(self.vault / f"notes/{name}-healed.md")
            self.assertEqual(manifest[healed]["mechanical_kind"], "obsidian-link-heal")
        self.assertNotIn(str(self.vault / "notes/stale.md"), manifest)

    def test_incomplete_receipt_without_a_reason_is_still_reported(self) -> None:
        partial = self.write_receipt("beta", complete=False)
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            f"MOVE_INCOMPLETE {partial}: the move failed its postcheck (no reason recorded); "
            "1 verified link-healed file(s) imported, 0 file(s) left for semantic review",
            "MOVE_HEALS imported 1 move(s), 1 link-healed file(s), "
            "0 file(s) left for semantic review, 1 incomplete move(s)",
        ])

    def test_complete_receipts_keep_the_summary_line_unchanged(self) -> None:
        self.write_receipt("alpha", complete=True)
        self.write_receipt("gamma", complete=None)
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "MOVE_HEALS imported 2 move(s), 2 link-healed file(s), "
            "0 file(s) left for semantic review",
        ])

    def chained_fixture(self):
        first = self.write_receipt("alpha", complete=True)
        second = self.write_receipt("beta", complete=True)
        a = json.loads(first.read_text())
        b = json.loads(second.read_text())
        healed = self.vault / "notes/alpha-healed.md"
        a["captured_at"] = "2026-01-01T01:00:00Z"
        a["affected_files"][0]["pre_sha256"] = "0" * 64
        b["captured_at"] = "2026-01-01T02:00:00Z"
        b["affected_files"][0]["path"] = "notes/alpha-healed.md"
        b["affected_files"][0]["pre_sha256"] = a["affected_files"][0]["post_sha256"]
        healed.write_text("[[alpha-moved]] [[beta-moved]]\n")
        b["affected_files"][0]["post_sha256"] = park_review.sha256(healed)
        first.write_text(json.dumps(a))
        second.write_text(json.dumps(b))
        return healed, first, second

    def test_repeated_heals_verify_full_chain_and_reject_receipt_tampering(self):
        healed, first, second = self.chained_fixture()
        self.assertEqual(self.run_import()[0], 0)
        entry = self.manifest()[str(healed)]
        self.assertEqual(entry["mechanical_kind"], "obsidian-link-heal-chain")
        self.assertTrue(park_review.verify_move_heal_chain(healed, self.vault, entry["proof"])["ok"])
        first.write_text(first.read_text() + " ")
        self.assertFalse(park_review.verify_move_heal_chain(healed, self.vault, entry["proof"])["ok"])

    def test_later_edit_remains_for_semantic_review(self):
        healed, _, _ = self.chained_fixture()
        healed.write_text(healed.read_text() + "Later prose.\n")
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertNotIn(str(healed), self.manifest())
        self.assertTrue(any("MOVE_HEAL_REVIEW" in line for line in lines))

    def test_discontinuous_chain_fails_closed(self):
        healed, _, second = self.chained_fixture()
        data = json.loads(second.read_text())
        data["affected_files"][0]["pre_sha256"] = "f" * 64
        second.write_text(json.dumps(data))
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertNotIn(str(healed), self.manifest())
        self.assertTrue(any("discontinuous" in line for line in lines))

    def test_incompatible_chain_does_not_discard_independent_valid_heals(self):
        healed, _, second = self.chained_fixture()
        data = json.loads(second.read_text())
        data["affected_files"][0]["pre_sha256"] = "f" * 64
        second.write_text(json.dumps(data))
        self.write_receipt("gamma", complete=True)
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertEqual(self.manifest()[str(self.vault / "notes/gamma-healed.md")]["mode"], "mechanical")
        self.assertNotIn(str(healed), self.manifest())
        self.assertTrue(any("discontinuous" in line for line in lines))

    def test_deleted_destination_and_healed_file_do_not_abort_other_imports(self):
        self.write_receipt("alpha", complete=True)
        self.write_receipt("gamma", complete=True)
        (self.vault / "alpha-moved.md").unlink()
        code, lines = self.run_import()
        self.assertEqual(code, 0)
        self.assertIn(str(self.vault / "notes/gamma-healed.md"), self.manifest())
        self.assertNotIn(str(self.vault / "notes/alpha-healed.md"), self.manifest())
        self.assertTrue(any("destination missing" in line for line in lines))
        (self.vault / "notes/alpha-healed.md").unlink()
        self.assertEqual(self.run_import()[0], 0)

    def test_healed_file_moved_later_is_checked_at_its_destination(self):
        healed, _, second = self.chained_fixture()
        destination = self.vault / "archived.md"
        healed.rename(destination)
        data = json.loads(second.read_text())
        data["source"] = str(healed)
        data["destination"] = str(destination)
        second.write_text(json.dumps(data))
        self.assertEqual(self.run_import()[0], 0)
        self.assertIn(str(destination), self.manifest())
        self.assertNotIn(str(healed), self.manifest())

    def test_missing_chain_target_returns_verification_failure(self):
        healed, _, _ = self.chained_fixture()
        self.run_import()
        proof = self.manifest()[str(healed)]["proof"]
        healed.unlink()
        result = park_review.verify_move_heal_chain(healed, self.vault, proof)
        self.assertFalse(result["ok"])
        self.assertIn("file missing", result["failures"][0])

    def test_incomplete_move_does_not_claim_later_edited_file_was_imported(self):
        healed, _, second = self.chained_fixture()
        data = json.loads(second.read_text())
        data["complete"] = False
        second.write_text(json.dumps(data))
        healed.write_text(healed.read_text() + "Other writer.\n")
        _, lines = self.run_import()
        incomplete = next(line for line in lines if line.startswith("MOVE_INCOMPLETE"))
        self.assertIn("0 verified link-healed file(s) imported", incomplete)


class RemoteFilesRowTests(unittest.TestCase):
    def test_remote_row_requires_exact_nonlocal_classification(self) -> None:
        vault = Path("/vault")
        remote = "adb://device/Download/map.kml"

        with self.assertRaises(SystemExit) as caught:
            park_review.partition_attributed_paths([remote], vault, {})

        self.assertIn("classify that exact row with --nonlocal", str(caught.exception))

    def test_each_exactly_classified_remote_row_is_preserved(self) -> None:
        vault = Path("/vault")
        rows = [
            "adb://device/Download/map.kml",
            "adb://device/Download/day-sheet.md",
        ]
        classifications = {
            f"external::{row}": {"mode": "nonlocal", "reason": "remote: copied"}
            for row in rows
        }

        local, remote = park_review.partition_attributed_paths(
            rows, vault, classifications
        )

        self.assertEqual(local, [])
        self.assertEqual([item["path"] for item in remote], rows)


class MechanicalTokenClassificationTests(unittest.TestCase):
    """A mechanical substitution need not be a locator (park Step 2(b))."""

    def _classify(self, env: dict, vault: Path, target: Path, *extra: str):
        return subprocess.run(
            [
                "python3",
                str(HELPER),
                "--session-id",
                "token-fixture",
                "classify",
                "--vault",
                str(vault),
                "--path",
                str(target),
                "--mechanical",
                "--replace",
                "serialize",
                "serialise",
                *extra,
            ],
            text=True,
            capture_output=True,
            env=env,
        )

    def test_token_only_substitution_classifies_without_a_target(self) -> None:
        locked_edit = Path(__file__).parents[1] / ".claude/scripts/locked-edit.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            vault.mkdir()
            target = vault / "note.md"
            target.write_text("serialize the payload\n", encoding="utf-8")
            env = isolate_session(os.environ.copy(), root / "config", "token-fixture")
            env["VAULT_PATH"] = str(vault)
            subprocess.run(
                [str(locked_edit), str(target), "--replace"],
                input=(
                    "serialize the payload\n"
                    "========OPENCAIRN-LOCKED-EDIT-SEP========\n"
                    "serialise the payload\n"
                ),
                text=True,
                check=True,
                capture_output=True,
                env=env,
            )

            bare = self._classify(env, vault, target)
            self.assertNotEqual(bare.returncode, 0)
            self.assertIn("--no-locator-target", bare.stderr)

            both = self._classify(
                env, vault, target, "--target", str(target), "--no-locator-target"
            )
            self.assertNotEqual(both.returncode, 0)
            self.assertIn("never both", both.stderr)

            declared = self._classify(env, vault, target, "--no-locator-target")
            self.assertEqual(declared.returncode, 0, declared.stderr)
            self.assertIn("PASS mechanical", declared.stdout)
            self.assertIn("no-locator-target", declared.stdout)

            manifest = json.loads(
                (
                    root / "config/.session-state/token-fixture.park-review/files.json"
                ).read_text(encoding="utf-8")
            )
            entry = manifest[str(target.resolve())]
            self.assertEqual(entry["mode"], "mechanical")
            self.assertEqual(entry["targets"], [])
            self.assertTrue(entry["no_locator_target"])

    def test_intermediate_replacement_need_not_survive_final_bytes(self):
        locked_edit = Path(__file__).parents[1] / ".claude/scripts/locked-edit.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            vault.mkdir()
            target = vault / "note.md"
            target.write_text("old-token\n", encoding="utf-8")
            env = isolate_session(os.environ.copy(), root / "config", "chain-fixture")
            env["VAULT_PATH"] = str(vault)
            for old, new in (("old-token", "middle-token"), ("middle-token", "final-token")):
                applied = subprocess.run([str(locked_edit), str(target), "--replace"],
                    input=f"{old}\n========OPENCAIRN-LOCKED-EDIT-SEP========\n{new}\n",
                    text=True, capture_output=True, env=env)
                self.assertEqual(applied.returncode, 0, applied.stderr)
            args = [sys.executable, str(HELPER), "--session-id", "chain-fixture", "classify",
                    "--vault", str(vault), "--path", str(target), "--mechanical",
                    "--replace", "old-token", "middle-token", "--replace", "middle-token", "final-token",
                    "--no-locator-target"]
            result = subprocess.run(args, text=True, capture_output=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("PASS mechanical", result.stdout)


class AnnotatedFilesRowTests(unittest.TestCase):
    """Files rows may carry "(deleted)" or "(remote)" after the path."""

    setUp = AuthoredBinaryReviewTests.setUp
    run_review = AuthoredBinaryReviewTests.run_review
    write_log = AuthoredBinaryReviewTests.write_log
    classify = AuthoredBinaryReviewTests.classify
    build = AuthoredBinaryReviewTests.build

    def test_annotations_are_stripped_in_every_row_form(self) -> None:
        plan = self.vault / "docs/Plan.md"
        plan.parent.mkdir(parents=True)
        plan.write_text("fixture\n", encoding="utf-8")
        text = (
            "- `docs/Plan.md` - kept\n"
            "- `docs/Plan - draft.md` (deleted) - removed\n"
            "- docs/old.md (deleted) - removed\n"
            "- /srv/shared/photos/2026 - raw/export.tif (remote) - re-exported\n"
            "- `/srv/shared/export.tif` (remote)\n"
        )
        self.assertEqual(
            park_review.parse_file_lines(text, self.vault, {}),
            ["docs/Plan.md", "docs/Plan - draft.md", "docs/old.md",
             "/srv/shared/photos/2026 - raw/export.tif", "/srv/shared/export.tif"],
        )
        rows = park_review.parse_file_rows(text, self.vault, {})
        self.assertEqual([note for _, note in rows],
                         [None, "deleted", "deleted", "remote", "remote"])

    def test_annotation_word_inside_a_description_is_not_an_annotation(self) -> None:
        sync = self.vault / "04 Areas/IT/Sync.md"
        sync.parent.mkdir(parents=True, exist_ok=True)
        sync.write_text("local\n")
        text = (
            "- 04 Areas/IT/Sync.md - documented the (remote) fallback\n"
            "- `docs/a.md` - removed the (deleted) section\n"
            "- docs/b.md (remote) - rewritten\n"
            "- `docs/c.md` (deleted) - removed\n"
            "- 04 Areas/IT/Sync.md - documented the (remote) fallback - see Sync notes\n"
            "- `docs/a.md` - removed the old section (deleted)\n"
            "- docs/Old - v1.md (deleted) - superseded\n"
        )
        self.assertEqual(
            park_review.parse_file_lines(text, self.vault, {}),
            ["04 Areas/IT/Sync.md", "docs/a.md", "docs/b.md", "docs/c.md",
             "04 Areas/IT/Sync.md", "docs/a.md", "docs/Old - v1.md"],
        )
        rows = park_review.parse_file_rows(text, self.vault, {})
        self.assertEqual([note for _, note in rows], [None, None, "remote", "deleted", None, None, "deleted"])

    def test_build_routes_deleted_rows_and_never_reads_remote_rows(self) -> None:
        gone = self.vault / "docs/Plan - draft.md"
        share = self.vault / "share/disk.img"
        share.parent.mkdir(parents=True)
        share.write_bytes(b"image\x00" + b"\x00" * 64)
        self.write_log([], [])
        body = self.log.read_text(encoding="utf-8").replace(
            "### Files Updated\n",
            f"### Files Updated\n- `{gone}` (deleted) - removed\n- {share} (remote) - rewritten\n")
        self.log.write_text(body, encoding="utf-8")
        self.classify(self.log)
        manifest = self.build()
        self.assertEqual(manifest["deleted"], [str(gone)])
        self.assertEqual([item["path"] for item in manifest["external"]], [str(share)])
        attributed = [item["physical_path"] for item in manifest["attributed_paths"]]
        self.assertNotIn(str(share), attributed)
        self.assertNotIn(str(gone), attributed)
        for group in ("full_read", "targeted_review", "mechanical", "reused"):
            self.assertNotIn(str(share), [item["path"] for item in manifest[group]])


class CreatedFileReceiptReuseTests(unittest.TestCase):
    """A clean audit receipt for a created file's exact bytes is reused, not reread."""

    setUp = AuthoredBinaryReviewTests.setUp
    run_review = AuthoredBinaryReviewTests.run_review
    write_log = AuthoredBinaryReviewTests.write_log
    classify = AuthoredBinaryReviewTests.classify
    build = AuthoredBinaryReviewTests.build

    def receipt(self, path: Path) -> Path:
        audits = self.config / ".session-state/.park-audit-receipts"
        audits.mkdir(parents=True, exist_ok=True)
        receipt = audits / "audit-imported.json"
        park_review.atomic_json(receipt, {
            "status": "clean", "captured_at": "2026-11-01T00:00:00+00:00",
            "reviewer": "fixture", "files": [{"path": str(path), "sha256": park_review.sha256(path)}]})
        return receipt

    def test_created_file_reuse_of_matching_clean_receipt(self) -> None:
        note = self.vault / "note.md"
        note.write_text("audited earlier\n", encoding="utf-8")
        receipt = self.receipt(note)
        self.write_log([note], [])
        self.classify(note)
        self.classify(self.log)
        manifest = self.build()
        self.assertEqual([(item["path"], item["receipt"]) for item in manifest["reused"]],
                         [(str(note), str(receipt))])
        self.assertNotIn(str(note), [item["path"] for item in manifest["full_read"]])

    def test_created_file_reuse_refused_after_a_byte_changes(self) -> None:
        note = self.vault / "note.md"
        note.write_text("audited earlier\n", encoding="utf-8")
        self.receipt(note)
        note.write_text("audited earlier!\n", encoding="utf-8")
        self.write_log([note], [])
        self.classify(note)
        self.classify(self.log)
        manifest = self.build()
        self.assertEqual(manifest["reused"], [])
        item = next(item for item in manifest["full_read"] if item["path"] == str(note))
        self.assertEqual(item["reason"], "created this session")



class SubsetAuditImportTests(unittest.TestCase):
    """An earlier clean report can cover its unchanged subset without a fresh review."""

    setUp = AuthoredBinaryReviewTests.setUp
    run_review = AuthoredBinaryReviewTests.run_review
    write_log = AuthoredBinaryReviewTests.write_log
    classify = AuthoredBinaryReviewTests.classify
    build = AuthoredBinaryReviewTests.build

    def prior_receipt(self) -> tuple[list[Path], Path, str]:
        notes = [self.vault / f"{name}.md" for name in ("first", "second", "third")]
        for note in notes:
            note.write_text(f"{note.stem} audited earlier\n", encoding="utf-8")
        report = "".join(f"ATTEST {park_review.sha256(note)} {note}\n" for note in notes)
        report += "Terminal state: clean\n"
        recorded = self.run_review("record-audit", "--reviewer", "fixture", "--vault", str(self.vault),
                                   *[arg for note in notes for arg in ("--file", str(note))], stdin=report)
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        receipt = Path(recorded.stdout.split("Audit receipt: ", 1)[1].split(" (", 1)[0])
        notes[2].write_text("third changed later\n", encoding="utf-8")
        return notes, receipt, report

    def subset(self, receipt: Path, *paths: Path) -> subprocess.CompletedProcess:
        return self.run_review("record-audit", "--reviewer", "importer", "--vault", str(self.vault),
                               "--subset-of", str(receipt),
                               *[arg for path in paths for arg in ("--file", str(path))])

    def receipts(self) -> list[Path]:
        return sorted((self.config / ".session-state/.park-audit-receipts").glob("*.json"))

    def test_subset_import_retains_report_and_feeds_build_reuse(self) -> None:
        notes, prior, report = self.prior_receipt()
        prior_bytes = prior.read_bytes()
        imported = self.subset(prior, notes[0], notes[1])
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(prior.read_bytes(), prior_bytes)
        receipt_path = next(path for path in self.receipts() if path != prior)
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "clean")
        self.assertEqual(receipt["kind"], "source-attestation")
        self.assertFalse(receipt["completion"])
        self.assertEqual(receipt["report"], report)
        self.assertEqual(receipt["report_sha256"], json.loads(prior_bytes)["report_sha256"])
        self.assertEqual(receipt["subset_of"]["receipt"], str(prior))
        self.assertEqual([item["path"] for item in receipt["files"]], [str(notes[0]), str(notes[1])])

        self.write_log([], notes)
        for path in (*notes, self.log):
            self.classify(path)
        manifest = self.build()
        self.assertEqual({item["path"]: item["receipt"] for item in manifest["reused"]},
                         {str(notes[0]): str(receipt_path), str(notes[1]): str(receipt_path)})
        self.assertIn(str(notes[2]), [item["path"] for item in manifest["full_read"]])

    def test_subset_import_refuses_unattested_or_changed_paths(self) -> None:
        notes, prior, _ = self.prior_receipt()
        stranger = self.vault / "stranger.md"
        stranger.write_text("never reviewed\n", encoding="utf-8")
        for path, message in ((stranger, "not attested"), (notes[2], "changed since")):
            with self.subTest(path=path.name):
                refused = self.subset(prior, notes[0], path)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(message, refused.stderr)
        self.assertEqual(self.receipts(), [prior])

    def test_subset_import_keeps_the_original_reviewer_through_build_reuse(self) -> None:
        notes, prior, _ = self.prior_receipt()
        imported = self.subset(prior, notes[0], notes[1])
        self.assertEqual(imported.returncode, 0, imported.stderr)
        first = next(path for path in self.receipts() if path != prior)
        receipt = json.loads(first.read_text(encoding="utf-8"))
        self.assertEqual(receipt["reviewer"], "importer")
        self.assertEqual(receipt["original_reviewer"], "fixture")
        self.assertEqual(receipt["subset_of"]["reviewer"], "fixture")
        # A subset of a subset still names the reviewer who read the files.
        again = self.run_review("record-audit", "--reviewer", "second-importer", "--vault", str(self.vault),
                                "--subset-of", str(first), "--file", str(notes[0]))
        self.assertEqual(again.returncode, 0, again.stderr)
        second = next(path for path in self.receipts() if path not in (prior, first))
        chained = json.loads(second.read_text(encoding="utf-8"))
        self.assertEqual((chained["reviewer"], chained["original_reviewer"]), ("second-importer", "fixture"))

        self.write_log([], notes)
        for path in (*notes, self.log):
            self.classify(path)
        manifest = self.build()
        for item in manifest["reused"]:
            self.assertEqual(item["reviewer"], "fixture")
            self.assertIn(item["imported_by"], ("importer", "second-importer"))
        brief = (self.root / "review-brief.md").read_text(encoding="utf-8")
        reuse = brief.split("### Reused clean audit receipts", 1)[1].split("###", 1)[0]
        self.assertIn("(fixture, imported by ", reuse)

    def test_subset_import_refuses_an_unsafe_prior_or_mode(self) -> None:
        notes, prior, _ = self.prior_receipt()
        data = json.loads(prior.read_text(encoding="utf-8"))
        audits = prior.parent
        pending = audits / "audit-pending-prior.json"
        park_review.atomic_json(pending, {**data, "status": "pending"})
        tampered = audits / "audit-tampered-prior.json"
        park_review.atomic_json(tampered, {**data, "report": data["report"] + "Appended claim.\n"})
        outside = self.vault / "audit-outside.json"
        outside.write_bytes(prior.read_bytes())
        existing = self.receipts()
        for receipt, extra, message in (
                (pending, (), "not clean"),
                (outside, (), "must name an audit receipt in"),
                (tampered, (), "lacks a report matching its digest"),
                (prior, ("--from-brief",), "cannot complete a --from-brief review")):
            with self.subTest(message=message):
                refused = self.run_review("record-audit", "--reviewer", "importer", "--vault", str(self.vault),
                                          *extra, "--subset-of", str(receipt), "--file", str(notes[0]))
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(message, refused.stderr)
        self.assertEqual(self.receipts(), existing)


if __name__ == "__main__":
    unittest.main()
