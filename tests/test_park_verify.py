import subprocess
import hashlib
import os
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / ".claude/scripts/park-verify.sh"


def make_vault(base: Path) -> Path:
    vault = base / "vault"
    (vault / "01 Now").mkdir(parents=True)
    (vault / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
    (vault / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
    return vault


def write_log(vault: Path, created=(), updated=(), deleted=None) -> Path:
    def rows(items):
        return ["- " + item for item in items] or ["None"]

    lines = ["## Session 1 - Fixture", "### Summary", "Done.",
             "### Files Created", *rows(created), "### Files Updated", *rows(updated)]
    if deleted is not None:
        lines += ["### Files Deleted", *rows(deleted)]
    lines += ["### Pickup Context", "**For next session:** None", "**Project:** None", ""]
    log = vault / "log.md"
    log.write_text("\n".join(lines), encoding="utf-8")
    return log


def verify(vault: Path, log: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(SCRIPT), str(vault), str(log), "1", *args],
                          check=False, capture_output=True, text=True)


class ParkVerifyTests(unittest.TestCase):
    def test_invalid_log_structure_cannot_pass_with_a_complete_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            log = write_log(vault)
            original = log.read_text()
            for suffix in ("````md\n```", "~~~\n```", "```m`d\n```",
                           "## Session invalid", "## Session 01 - Duplicate"):
                with self.subTest(suffix=suffix):
                    log.write_text(original + suffix)
                    result = verify(vault, log)
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("FAIL numbering", result.stdout)

    def test_broken_installed_symlink_does_not_count_as_checked_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            link = vault / 'installed.md'
            link.symlink_to(vault / 'missing-source.md')
            log = write_log(vault, updated=['`installed.md` - installed link'])
            result = verify(vault, log, '--touched', str(link))
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('FAIL touched:', result.stdout)

    def test_reverse_coverage_skips_deleted_rows_and_off_host_forms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "docs").mkdir()
            (vault / "docs/a.md").write_text("body\n", encoding="utf-8")
            log = write_log(
                vault,
                updated=["docs/a.md - edited",
                         "nas:/share/file - mirrored copy",
                         "`Other PC C:\\Users\\x\\file` - consumer copy",
                         "Other PC C:\\Users\\x\\other - consumer copy"],
                deleted=["docs/gone.md - superseded", "`docs/old - draft.md` - merged"],
            )
            result = verify(vault, log, "--touched", "docs/a.md")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("REVIEW backfill", result.stdout)
            self.assertIn("PASS backfill: --touched covers every path", result.stdout)
            self.assertIn("3 off-host path form(s) not compared", result.stdout)
            self.assertIn("RESULT: PASS", result.stdout)

    def test_reverse_coverage_still_reports_lintable_unpassed_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "docs").mkdir()
            for name in ("a.md", "b.md"):
                (vault / "docs" / name).write_text("body\n", encoding="utf-8")
            # An existing local file is comparable even when its name looks remote.
            (vault / "nas:").mkdir()
            (vault / "nas:/local.md").write_text("body\n", encoding="utf-8")
            log = write_log(
                vault,
                updated=["docs/a.md - edited", "docs/b.md - edited",
                         "nas:/local.md - edited", "/tmp/absent-fixture.md - edited"],
                deleted=["docs/gone.md - superseded"],
            )
            result = verify(vault, log, "--touched", "docs/a.md")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            review = [l for l in result.stdout.splitlines() if l.startswith("REVIEW backfill:")]
            self.assertEqual(len(review), 1, result.stdout)
            self.assertTrue(
                review[0].endswith(": docs/b.md; nas:/local.md; /tmp/absent-fixture.md; "), review[0])
            self.assertNotIn("gone.md", review[0])

    def closure_lines(self, week: str, ident: str) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "01 Now/This Week.md").write_text(week, encoding="utf-8")
            result = verify(vault, write_log(vault), "--ident", ident)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return [l for l in result.stdout.splitlines() if " closure: " in l]

    def test_ident_hidden_link_target_and_mid_word_matches_are_not_review(self) -> None:
        for ident, week in (
            ("Budget plan", "- [ ] Check [[03 Projects/Budget plan|the numbers]] with the bank\n"),
            ("Projects", "- [ ] Tidy [[03 Projects/Roadmap]]\n"),
            ("budget-plan", "- [ ] Read [the notes](https://example.org/budget-plan-2)\n"),
            ("log", "- [ ] Update the catalogue\n"),
            ("204", "- [ ] Chase order 91204\n"),
        ):
            with self.subTest(ident=ident):
                lines = self.closure_lines(week, ident)
                self.assertEqual(len(lines), 1, lines)
                self.assertTrue(lines[0].startswith("PASS closure: "), lines[0])
                self.assertIn("not counted", lines[0])
                self.assertIn("1:- [ ] ", lines[0])

    def test_ident_review_labels_text_and_link_matches(self) -> None:
        week = ("- [ ] Check [[03 Projects/Budget plan|the numbers]] with the bank\n"
                "- [ ] Draft [[03 Projects/Budget plan]] summary\n"
                "- [ ] Send budget plans to the client\n"
                "- [x] Budget plan agreed\n"
                "- [ ] Rename [[Old|Budget plan]] note\n")
        lines = self.closure_lines(week, "Budget plan")
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("REVIEW closure: ident 'Budget plan' has unchecked matches: "), lines[0])
        counted, _, uncounted = lines[0].partition("not counted")
        self.assertIn("[link] 2:- [ ] Draft", counted)
        self.assertIn("[text] 3:- [ ] Send", counted)
        self.assertIn("[text] 5:- [ ] Rename", counted)
        self.assertNotIn("1:- [ ]", counted)
        self.assertIn("[link-target] 1:- [ ] Check", uncounted)
        self.assertNotIn("4:", lines[0])

    def test_ident_absent_from_every_planning_file_is_not_a_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "01 Now/This Week.md").write_text("- [ ] Unrelated item\n- [x] Other\n", encoding="utf-8")
            result = verify(vault, write_log(vault), "--ident", "Budget plan", "--ident", "Unrelated")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("N/A closure: ident 'Budget plan' absent from every planning file (2 checked)", result.stdout)
            self.assertNotIn("PASS closure: ident 'Budget plan'", result.stdout)
            self.assertIn("REVIEW closure: ident 'Unrelated' has unchecked matches", result.stdout)
            self.assertIn("RESULT: REVIEW (1 item(s) need caller triage, 1 N/A)", result.stdout)
            # Present only on a checked line: a real pass, not N/A.
            (vault / "01 Now/This Week.md").write_text("- [x] Budget plan agreed\n", encoding="utf-8")
            result = verify(vault, write_log(vault), "--ident", "Budget plan")
            self.assertIn("PASS closure: ident 'Budget plan': no unchecked [ ] match in 2 planning file(s)", result.stdout)
            self.assertIn("RESULT: PASS\n", result.stdout)
            self.assertNotIn("N/A", result.stdout)
            # Every ident absent: the RESULT line says so.
            result = verify(vault, write_log(vault), "--ident", "Nowhere")
            self.assertIn("N/A closure: ident 'Nowhere' absent from every planning file (2 checked)", result.stdout)
            self.assertIn("RESULT: PASS (1 N/A)", result.stdout)

    def test_ident_after_a_different_character_class_is_text(self) -> None:
        # A digit ident after letters (or the reverse) is a whole token of its
        # own, not the tail of a longer word or number.
        for ident, week in (("20417", "- [ ] Pay INV20417\n"),
                            ("kg", "- [ ] Order 25kg of flour\n")):
            with self.subTest(ident=ident):
                lines = self.closure_lines(week, ident)
                self.assertEqual(len(lines), 1, lines)
                self.assertTrue(lines[0].startswith("REVIEW closure: "), lines[0])
                self.assertIn("[text] 1:- [ ] ", lines[0])
                self.assertNotIn("not counted", lines[0])

    def test_truncated_touched_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "docs").mkdir()
            (vault / "docs/Plan - draft.md").write_text("body\n", encoding="utf-8")
            log = write_log(vault, updated=["docs/Plan - draft.md - edited"])
            result = verify(vault, log, "--touched", "docs/Plan")
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("FAIL touched: ", result.stdout)
            self.assertIn("FAIL backfill: touched but absent", result.stdout)
            self.assertIn("not passed to --touched", result.stdout)

    def test_truncated_deleted_touched_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            full = "notes/Foo - Bar.md"
            for row in (full + " - removed", full):
                with self.subTest(row=row):
                    log = write_log(vault, deleted=[row])
                    result = verify(vault, log, "--touched", "notes/Foo")
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("FAIL touched: ", result.stdout)
                    self.assertIn("FAIL backfill: touched but absent", result.stdout)
                    # Positive control: the complete deleted path remains valid.
                    complete = verify(vault, log, "--touched", full)
                    self.assertEqual(complete.returncode, 0, complete.stdout + complete.stderr)
                    self.assertIn("RESULT: PASS", complete.stdout)

    def test_touched_path_needs_a_complete_files_row_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "docs").mkdir()
            for name in ("a.md", "a.md.bak", "Plan - draft.md", "Plan - draft.md - copy.md"):
                (vault / "docs" / name).write_text("body\n", encoding="utf-8")
            for touched, row in (("docs/a.md", "docs/a.md.bak - saved"),
                                 ("docs/a.md", "archive/docs/a.md - other tree"),
                                 ("docs/Plan - draft.md", "docs/Plan - draft.md - copy.md")):
                with self.subTest(touched=touched, row=row):
                    result = verify(vault, write_log(vault, updated=[row]), "--touched", touched)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("FAIL backfill: touched but absent", result.stdout)
                    self.assertNotIn("FAIL touched", result.stdout)

    def test_separator_bearing_filenames_match_in_every_row_form(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            (vault / "docs").mkdir()
            name = "docs/Plan - draft - final.md"
            (vault / name).write_text("body\n", encoding="utf-8")
            (vault / "docs/Plan").write_text("shorter sibling\n", encoding="utf-8")
            for row in (name, name + " - edited - twice", "`" + name + "` - edited",
                        "[[" + name + "]] - edited", "[[docs/Plan - draft - final|label]]",
                        "[[Plan - draft - final]]", str(vault / name) + " - edited"):
                for touched in (name, "./" + name, str(vault / name), "docs/../" + name):
                    with self.subTest(row=row, touched=touched):
                        result = verify(vault, write_log(vault, updated=[row]), "--touched", touched)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertIn("RESULT: PASS", result.stdout)

    def test_missing_touched_target_needs_deleted_row_or_nonlocal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(Path(tmp))
            gone = "docs/Old - v1.md"
            for row in (gone + " - removed", "`" + gone + "` - removed", gone):
                with self.subTest(row=row):
                    result = verify(vault, write_log(vault, deleted=[row]), "--touched", gone)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("RESULT: PASS", result.stdout)
            # Listed as updated, not deleted: nothing explains the missing target.
            result = verify(vault, write_log(vault, updated=["`" + gone + "`"]), "--touched", gone)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("FAIL touched: ", result.stdout)
            self.assertIn(gone, result.stdout)
            log = write_log(vault, updated=["nas:/share/file - mirrored copy"])
            result = verify(vault, log, "--touched", "nas:/share/file", "--nonlocal", "nas:/share/file")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("FAIL touched", result.stdout)

    def test_external_reference_quotes_are_hash_bound_and_still_need_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault = base / 'vault'
            (vault / '01 Now').mkdir(parents=True)
            reference = base / 'audit.err'
            reference.write_text('```bash\n========OPENCAIRN-LOCKED-EDIT-SEP========\n```\n')
            digest = hashlib.sha256(reference.read_bytes()).hexdigest()
            log = vault / 'log.md'
            def invoke(extra, listed=True):
                log.write_text('## Session 1 - Fixture\n### Summary\nDone\n'
                               '### Files Created\nNone\n### Files Updated\n'
                               + (f'- {reference} - evidence\n' if listed else 'None\n')
                               + '### Pickup Context\n**Project:** None\n')
                return subprocess.run([str(SCRIPT), str(vault), str(log), '1',
                                       '--touched', str(reference), *extra],
                                      text=True, capture_output=True,
                                      env=dict(os.environ, PYTHONOPTIMIZE="1"))
            self.assertIn('FAIL separator', invoke([]).stdout)
            accepted = invoke(['--reference', str(reference), digest])
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            self.assertIn('RESULT: PASS', accepted.stdout)
            self.assertIn('FAIL reference', invoke(['--reference', str(reference), '0' * 64]).stdout)
            self.assertIn('FAIL backfill', invoke(['--reference', str(reference), digest], listed=False).stdout)
            self.assertIn('FAIL reference', invoke(['--reference', str(log), digest]).stdout)
            reference = vault / 'inside.md'
            reference.write_text('```bash\n========OPENCAIRN-LOCKED-EDIT-SEP========\n```\n')
            self.assertIn('FAIL reference', invoke(['--reference', str(reference), digest]).stdout)

    def test_duplicate_touched_spellings_preserve_distinct_external_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vault = base / 'vault'
            (vault / '01 Now').mkdir(parents=True)
            (vault / 'docs').mkdir()
            inside = vault / 'docs/a.md'
            inside.write_text('inside\n')
            outside = base / 'external/docs/a.md'
            outside.parent.mkdir(parents=True)
            outside.write_text('outside\n')
            log = vault / 'log.md'
            for include_external in (True, False):
                with self.subTest(include_external=include_external):
                    log.write_text('## Session 1 - Fixture\n### Summary\nDone\n'
                                   '### Files Created\nNone\n### Files Updated\n'
                                   '- docs/a.md - inside\n'
                                   + (f'- {outside} - outside\n' if include_external else '')
                                   + '### Pickup Context\n**Project:** None\n')
                    result = subprocess.run(
                        [str(SCRIPT), str(vault), str(log), '1',
                         '--touched', 'docs/a.md', '--touched', str(inside),
                         '--touched', './docs/a.md', '--touched', str(outside)],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 0 if include_external else 1, result.stdout)
                    if include_external:
                        self.assertIn('PASS backfill: all 2 path(s)', result.stdout)
                        self.assertIn('RESULT: PASS', result.stdout)
                    else:
                        self.assertIn('FAIL backfill:', result.stdout)
                        self.assertIn(str(outside), result.stdout)

    def test_sparse_quick_entry_with_all_none_file_sections_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            (vault / "01 Now").mkdir(parents=True)
            (vault / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
            (vault / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
            log = vault / "06 Archive/OpenCairn/Session Logs/2026-08-19.md"
            log.parent.mkdir(parents=True)
            log.write_text(
                "\n".join(
                    [
                        "## Session 1 - Read-only discussion",
                        "### Summary",
                        "Discussion completed without durable changes.",
                        "### Key Insights / Decisions",
                        "None",
                        "### Next Steps / Open Loops",
                        "None — work completed",
                        "### Files Created",
                        "None",
                        "### Files Updated",
                        "None",
                        "### Files Deleted",
                        "None",
                        "### Pickup Context",
                        "**For next session:** None — work completed",
                        "**Project:** None",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [str(SCRIPT), str(vault), str(log), "1"],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS closure: no idents supplied", result.stdout)
            self.assertIn("RESULT: PASS", result.stdout)
            self.assertNotIn("REVIEW backfill", result.stdout)

    def test_large_session_block_does_not_false_fail_early_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            (vault / "01 Now").mkdir(parents=True)
            (vault / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
            (vault / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
            log = vault / "06 Archive/OpenCairn/Session Logs/2026-08-16.md"
            log.parent.mkdir(parents=True)
            log.write_text(
                "\n".join(
                    [
                        "## Session 1 - Large test",
                        "### Summary",
                        "Done.",
                        "### Files Created",
                        "- None",
                        "### Files Updated",
                        *(["- None"] * 20_000),
                        "### Pickup Context",
                        "**For next session:** None",
                        "**Project:** None",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [str(SCRIPT), str(vault), str(log), "1"],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("RESULT: PASS", result.stdout)

    def test_root_path_none_and_session_log_reverse_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault"
            (vault / "01 Now").mkdir(parents=True)
            (vault / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
            (vault / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
            log = vault / "06 Archive/OpenCairn/Session Logs/2026-08-16.md"
            log.parent.mkdir(parents=True)

            root_file = Path(tmp) / "root-level"
            root_file.touch()
            # A path directly under "/" once became "//name"; a deleted row needs no file there.
            gone = "/opencairn-park-verify-absent"

            relative_log = log.relative_to(vault)
            log.write_text(
                "\n".join(
                    [
                        "## Session 1 - Test",
                        "### Summary",
                        "Done.",
                        "### Files Created",
                        "- None",
                        "### Files Updated",
                        f"- {root_file} - root-level artefact",
                        f"- {relative_log} - session record",
                        "### Files Deleted",
                        f"- `{gone}` - removed",
                        "### Pickup Context",
                        "**For next session:** None",
                        "**Project:** None",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    str(SCRIPT),
                    str(vault),
                    str(log),
                    "1",
                    "--touched",
                    str(root_file),
                    "--touched",
                    gone,
                    "--touched",
                    str(log),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("RESULT: PASS", result.stdout)
            self.assertNotIn("/" + str(root_file), result.stdout)
            self.assertNotIn("/" + gone, result.stdout)
            self.assertNotIn("--touched None", result.stdout)

    def test_verbatim_transcript_export_skips_separator_and_lint_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            (vault / "01 Now").mkdir(parents=True)
            (vault / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
            (vault / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
            transcript = vault / "06 Archive/OpenCairn/.Session Transcripts/2026-08-22.md"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                "source shell snippet\n========OPENCAIRN-LOCKED-EDIT-SEP========\n\n\n\n",
                encoding="utf-8",
            )
            log = vault / "06 Archive/OpenCairn/Session Logs/2026-08-22.md"
            log.parent.mkdir(parents=True)
            log.write_text(
                "\n".join(
                    [
                        "## Session 1 - Transcript export",
                        "### Summary",
                        "Exported verbatim source turns.",
                        "### Files Created",
                        "None",
                        "### Files Updated",
                        "- 06 Archive/OpenCairn/.Session Transcripts/2026-08-22.md - rolling export",
                        "### Pickup Context",
                        "**For next session:** None",
                        "**Project:** None",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    str(SCRIPT),
                    str(vault),
                    str(log),
                    "1",
                    "--touched",
                    str(transcript),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("RESULT: PASS", result.stdout)
            self.assertIn(
                "PASS separator: no leftover separator tokens (3 scanned, 1 skipped)",
                result.stdout,
            )
            self.assertNotIn("FAIL separator", result.stdout)
            self.assertNotIn("FAIL lint", result.stdout)

    def test_provenance_snapshot_skips_separator_and_lint_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            (vault / "01 Now").mkdir(parents=True)
            (vault / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
            (vault / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
            snapshot = vault / "07 System/.Provenance/2026-08-22-transcript.snapshot.md"
            snapshot.parent.mkdir(parents=True)
            snapshot.write_text(
                "source shell snippet\nsource- [ ] literal source list\n"
                "========OPENCAIRN-LOCKED-EDIT-SEP========\n\n\n\n",
                encoding="utf-8",
            )
            log = vault / "06 Archive/OpenCairn/Session Logs/2026-08-23.md"
            log.parent.mkdir(parents=True)
            log.write_text(
                "\n".join(
                    [
                        "## Session 1 - Provenance snapshot",
                        "### Summary",
                        "Preserved exact source bytes.",
                        "### Files Created",
                        "- 07 System/.Provenance/2026-08-22-transcript.snapshot.md - frozen preimage",
                        "### Files Updated",
                        "None",
                        "### Pickup Context",
                        "**For next session:** None",
                        "**Project:** None",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    str(SCRIPT),
                    str(vault),
                    str(log),
                    "1",
                    "--touched",
                    str(snapshot),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("RESULT: PASS", result.stdout)
            self.assertIn(
                "PASS separator: no leftover separator tokens (3 scanned, 1 skipped)",
                result.stdout,
            )
            self.assertNotIn("FAIL separator", result.stdout)
            self.assertNotIn("FAIL lint", result.stdout)



def touch(vault: Path, *names: str) -> None:
    for name in names:
        target = vault / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("body\n", encoding="utf-8")


def lines_of(result: subprocess.CompletedProcess, prefix: str) -> list:
    return [l for l in result.stdout.splitlines() if l.startswith(prefix)]


class CoverageIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.vault = make_vault(self.base)

    def run_rows(self, *touched: str, env=None, **sections) -> subprocess.CompletedProcess:
        log = write_log(self.vault, **sections)
        args = [a for t in touched for a in ("--touched", t)]
        return subprocess.run([str(SCRIPT), str(self.vault), str(log), "1", *args],
                              check=False, capture_output=True, text=True, env=env)

    def assert_pass(self, result) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RESULT: PASS", result.stdout)

    # --- bare wikilink rows are an identity, not a basename ------------------
    def test_bare_wikilink_row_is_not_covered_by_a_same_named_file_outside_the_vault(self) -> None:
        touch(self.vault, "01 Now/Inbox.md")
        touch(self.base, "elsewhere/Inbox.md")
        result = self.run_rows(str(self.base / "elsewhere/Inbox.md"), updated=["[[Inbox]]"])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL backfill: touched but absent", result.stdout)
        review = lines_of(result, "REVIEW backfill: Files lists name path(s) not passed")
        self.assertEqual(len(review), 1, result.stdout)
        self.assertIn("01 Now/Inbox.md", review[0])
        # The one vault note of that name is what the row means.
        self.assert_pass(self.run_rows("01 Now/Inbox.md", updated=["[[Inbox]]"]))

    def test_bare_wikilink_row_shared_by_several_vault_files_is_ambiguous(self) -> None:
        touch(self.vault, "01 Now/Inbox.md", "06 Archive/Inbox.md")
        result = self.run_rows("01 Now/Inbox.md", updated=["[[Inbox]] - triaged"])
        self.assertEqual(result.returncode, 1, result.stdout)
        review = [l for l in lines_of(result, "REVIEW backfill: ") if "ambiguous" in l]
        self.assertEqual(len(review), 1, result.stdout)
        self.assertIn("[[Inbox]] - triaged", review[0])
        self.assertIn("full vault-relative path", review[0])
        self.assertIn("FAIL backfill: touched but absent", result.stdout)
        # A folder-qualified link still resolves by path.
        self.assert_pass(self.run_rows("01 Now/Inbox.md", updated=["[[01 Now/Inbox]] - triaged"]))

    def test_bare_wikilink_deleted_row_covers_one_absent_vault_path_only(self) -> None:
        # Defect: the deleted-row exemption used a vault-root key, so a note
        # deleted from a subfolder passed backfill and then failed `touched`.
        self.assert_pass(self.run_rows("03 Projects/Old Note.md", deleted=["[[Old Note]]"]))
        self.assert_pass(self.run_rows("03 Projects/Old Note.md", deleted=["[[Old Note]] - merged"]))
        outside = self.run_rows(str(self.base / "elsewhere/Old Note.md"), deleted=["[[Old Note]]"])
        self.assertEqual(outside.returncode, 1, outside.stdout)
        self.assertIn("FAIL backfill: touched but absent", outside.stdout)
        both = self.run_rows("03 Projects/Old Note.md", "04 Areas/Old Note.md", deleted=["[[Old Note]]"])
        self.assertEqual(both.returncode, 1, both.stdout)
        self.assertTrue(any("ambiguous" in l for l in lines_of(both, "REVIEW backfill: ")), both.stdout)

    def test_wikilink_string_passed_as_touched_follows_its_row(self) -> None:
        for spelling in ("[[Old Note]]", str(self.vault / "[[Old Note]]")):
            with self.subTest(spelling=spelling):
                self.assert_pass(self.run_rows(spelling, deleted=["[[Old Note]]"]))
        self.assert_pass(self.run_rows("[[03 Projects/Old Note]]", deleted=["[[03 Projects/Old Note]] - gone"]))
        # A live note named by wikilink is checked as the file it resolves to.
        touch(self.vault, "03 Projects/Live Note.md")
        self.assert_pass(self.run_rows("[[Live Note]]", updated=["[[Live Note]]"]))
        (self.vault / "03 Projects/Live Note.md").write_text("joined- [ ] item\n", encoding="utf-8")
        linted = self.run_rows("[[Live Note]]", updated=["[[Live Note]]"])
        self.assertIn("FAIL lint: ", linted.stdout)
        # Naming several vault files, it names none of them.
        touch(self.vault, "04 Areas/Live Note.md")
        shared = self.run_rows("[[Live Note]]", updated=["03 Projects/Live Note.md"])
        self.assertEqual(shared.returncode, 1, shared.stdout)
        self.assertIn("FAIL touched: wikilink passed to --touched names several vault files", shared.stdout)
        self.assertNotIn("PASS backfill: all", shared.stdout)
        # Not listed at all: still a failure.
        unlisted = self.run_rows("[[Other Note]]", deleted=["[[Old Note]]"])
        self.assertEqual(unlisted.returncode, 1, unlisted.stdout)
        self.assertIn("FAIL backfill: touched but absent", unlisted.stdout)

    # --- keys are case-sensitive --------------------------------------------
    def test_distinct_files_differing_only_in_case_do_not_cover_each_other(self) -> None:
        touch(self.vault, "notes/README.md", "notes/readme.md")
        if (self.vault / "notes/README.md").samefile(self.vault / "notes/readme.md"):
            self.skipTest("case-insensitive filesystem")
        result = self.run_rows("notes/readme.md", updated=["notes/README.md - edited"])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL backfill: touched but absent", result.stdout)
        self.assertIn("not passed to --touched", result.stdout)
        both = self.run_rows("notes/README.md", updated=["`notes/README.md`", "`notes/readme.md`"])
        review = lines_of(both, "REVIEW backfill: ")
        self.assertEqual(len(review), 1, both.stdout)
        self.assertTrue(review[0].endswith(": notes/readme.md; "), review[0])

    def test_row_spelled_in_a_different_case_still_matches_its_only_file(self) -> None:
        touch(self.vault, "notes/README.md")
        for row in ("notes/readme.md - edited", "`Notes/Readme.md`", "[[notes/readme]]", "[[readme]]"):
            with self.subTest(row=row):
                self.assert_pass(self.run_rows("notes/README.md", updated=[row]))

    # --- a directory is not the row's path -----------------------------------
    def test_directory_prefix_of_a_separator_bearing_filename_is_not_the_row_path(self) -> None:
        (self.vault / "docs/Plan").mkdir(parents=True)
        row = "docs/Plan - draft.md - rewrote intro"
        # File gone, directory present: the real path must still match its row.
        self.assert_pass(self.run_rows("docs/Plan - draft.md", deleted=[row]))
        # ... and the directory matching through the truncated prefix is flagged.
        result = self.run_rows("docs/Plan", updated=[row])
        self.assertNotIn("RESULT: PASS", result.stdout)
        review = [l for l in lines_of(result, "REVIEW backfill: ") if "backticks" in l]
        self.assertEqual(len(review), 1, result.stdout)
        self.assertIn(row, review[0])
        # File present: the directory does not match at all.
        touch(self.vault, "docs/Plan - draft.md")
        result = self.run_rows("docs/Plan", updated=[row])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL backfill: touched but absent", result.stdout)
        self.assertIn("not passed to --touched", result.stdout)
        self.assert_pass(self.run_rows("docs/Plan - draft.md", updated=[row]))

    def test_directory_row_with_a_description_still_matches_the_directory(self) -> None:
        (self.vault / "docs/Plan").mkdir(parents=True)
        for row in ("docs/Plan - new folder", "docs/Plan/ - exports, including summary.txt",
                    "docs/Plan (holds drafts) - see index.md"):
            with self.subTest(row=row):
                self.assert_pass(self.run_rows("docs/Plan", created=[row]))

    # --- Files Deleted rows that still exist ---------------------------------
    def test_deleted_row_whose_file_still_exists_stays_in_reverse_coverage(self) -> None:
        touch(self.vault, "docs/a.md", "docs/kept.md")
        result = self.run_rows("docs/a.md", updated=["docs/a.md"],
                               deleted=["docs/kept.md - removed", "docs/gone.md - removed"])
        review = lines_of(result, "REVIEW backfill: ")
        self.assertEqual(len(review), 1, result.stdout)
        self.assertTrue(review[0].endswith(": docs/kept.md; "), review[0])
        clean = self.run_rows("docs/a.md", updated=["docs/a.md"], deleted=["docs/gone.md - removed"])
        self.assert_pass(clean)
        self.assertIn("1 absent Files Deleted row(s) not compared", clean.stdout)

    # --- legacy row shapes ----------------------------------------------------
    def test_legacy_unquoted_row_shapes_resolve_to_their_path(self) -> None:
        path = "03 Projects/Alpha.md"
        touch(self.vault, path)
        for row in (path + " \u2014 updated status", path + ": updated status",
                    path + " (updated status)", "**" + path + "** - updated status",
                    "**" + path + "**", "[Alpha](" + path + ") - updated status",
                    "[Alpha](03%20Projects/Alpha.md)"):
            with self.subTest(row=row):
                self.assert_pass(self.run_rows(path, updated=[row]))
                short = self.run_rows("03 Projects/Alpha", updated=[row])
                self.assertEqual(short.returncode, 1, short.stdout)
        # Absent file: a split is taken only where the left side has an extension.
        for row in ("docs/Gone.md \u2014 superseded", "docs/Gone.md: superseded", "docs/Gone.md (superseded)"):
            with self.subTest(row=row):
                self.assert_pass(self.run_rows("docs/Gone.md", deleted=[row]))
                self.assertEqual(self.run_rows("docs/Gone", deleted=[row]).returncode, 1)

    def test_star_and_plus_bullets_are_rows(self) -> None:
        touch(self.vault, "docs/a.md", "docs/b.md")
        log = write_log(self.vault, updated=["docs/a.md - edited"])
        log.write_text(log.read_text().replace("- docs/a.md - edited", "* docs/a.md - edited\n+ docs/b.md"),
                       encoding="utf-8")
        result = verify(self.vault, log, "--touched", "docs/a.md", "--touched", "docs/b.md")
        self.assert_pass(result)
        result = verify(self.vault, log, "--touched", "docs/a.md")
        self.assertTrue(lines_of(result, "REVIEW backfill: ")[0].endswith(": docs/b.md; "), result.stdout)

    def test_existing_filenames_containing_the_new_separators_are_not_split(self) -> None:
        names = ("docs/Report (v2).md", "docs/Plan \u2014 draft.md", "docs/Note: one.md")
        touch(self.vault, *names)
        for name in names:
            for row in (name, name + " - edited", name + " \u2014 edited", "`" + name + "` - edited"):
                with self.subTest(row=row):
                    self.assert_pass(self.run_rows(name, updated=[row]))
        # Backticked rows stay exact: no separator handling inside or after them.
        touch(self.vault, "docs/a.md")
        result = self.run_rows("docs/a.md", updated=["`docs/a.md \u2014 edited`"])
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_row_text_passed_verbatim_as_touched_is_checked_as_the_row_file(self) -> None:
        # A caller that splits rows differently hands over "path <sep> description".
        touch(self.vault, "docs/a.md")
        row = "docs/a.md \u2014 collapsed one section"
        self.assert_pass(self.run_rows(row, updated=[row]))
        (self.vault / "docs/a.md").write_text("joined- [ ] item\n", encoding="utf-8")
        self.assertIn("FAIL lint: ", self.run_rows(row, updated=[row]).stdout)
        # So is the row cut at a later separator, as a last-" - " splitter does.
        cut = "docs/a.md (old copy)"
        self.assertIn("FAIL lint: ", self.run_rows(cut, deleted=[cut + " - merged; original binned"]).stdout)
        (self.vault / "docs/a.md").write_text("body\n", encoding="utf-8")
        self.assert_pass(self.run_rows(cut, deleted=[cut + " - merged; original binned"]))
        # A cut that is itself file-shaped may be a different, absent file.
        result = self.run_rows("docs/a.md - v2.md", updated=["docs/a.md - v2.md - compared"])
        self.assertEqual(result.returncode, 1, result.stdout)
        # Text that is not the row's own stays an absent, unlisted path.
        result = self.run_rows("docs/a.md \u2014 other words", updated=[row])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL touched: ", result.stdout)

    # --- off-host path passed as --touched ------------------------------------
    def test_off_host_touched_path_is_not_an_absent_target(self) -> None:
        for row, touched in (("nas:/share/file - mirrored copy", "nas:/share/file"),
                             ("`Other PC C:\\Users\\x\\file` - consumer copy", "Other PC C:\\Users\\x\\file"),
                             ("`https://example.org/doc` - published", "https://example.org/doc")):
            with self.subTest(touched=touched):
                result = self.run_rows(touched, updated=[row])
                self.assertNotIn("FAIL touched", result.stdout)
                self.assert_pass(result)
        # An absent local path is still a failure.
        result = self.run_rows("docs/typo.md", updated=["docs/typo.md"])
        self.assertIn("FAIL touched: ", result.stdout)

    # --- canonicalisation without GNU realpath --------------------------------
    def test_path_spellings_match_without_gnu_realpath(self) -> None:
        touch(self.vault, "docs/a.md", "docs/sub/x.md")
        (self.vault / "docs/link.md").symlink_to(self.vault / "docs/a.md")
        shim = self.base / "bin"
        shim.mkdir()
        (shim / "realpath").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (shim / "realpath").chmod(0o755)
        env = dict(os.environ, PATH=str(shim) + os.pathsep + os.environ.get("PATH", os.defpath))
        for row, touched in (("`docs/sub/../a.md`", "docs/a.md"), ("docs/a.md", "docs/sub/../a.md"),
                             ("docs/link.md - edited", "docs/a.md"), ("docs/a.md", "docs/link.md")):
            with self.subTest(row=row, touched=touched):
                self.assert_pass(self.run_rows(touched, env=env, updated=[row]))

    # --- CRLF session logs -----------------------------------------------------
    def test_crlf_session_log_rows_match(self) -> None:
        touch(self.vault, "docs/a.md")
        log = write_log(self.vault, updated=["docs/a.md", "`docs/b.md` - gone later", "[[docs/a]]"],
                        deleted=["docs/b.md - removed"])
        log.write_bytes(log.read_bytes().replace(b"\n", b"\r\n"))
        result = verify(self.vault, log, "--touched", "docs/a.md")
        review = lines_of(result, "REVIEW backfill: ")
        self.assertEqual(len(review), 1, result.stdout)
        self.assertTrue(review[0].endswith(": docs/b.md; "), review[0])
        self.assertNotIn("FAIL backfill", result.stdout)


class CoverageRoundTwoTests(unittest.TestCase):
    setUp = CoverageIdentityTests.setUp
    run_rows = CoverageIdentityTests.run_rows
    assert_pass = CoverageIdentityTests.assert_pass

    def test_deleted_row_for_an_extensionless_file_still_on_disk_is_compared(self) -> None:
        touch(self.vault, "scripts/deploy")
        result = self.run_rows(deleted=["scripts/deploy - replaced by deploy.sh"])
        review = lines_of(result, "REVIEW backfill: ")
        self.assertEqual(len(review), 1, result.stdout)
        self.assertTrue(review[0].endswith(": scripts/deploy; "), review[0])
        self.assertNotIn("absent Files Deleted", result.stdout)

    def test_absent_touched_message_names_nonlocal(self) -> None:
        result = self.run_rows("/mnt/other-host/fetch.sh", "docs/f*.md",
                               updated=["/mnt/other-host/fetch.sh - remote script", "docs/f*.md - many notes"])
        fails = lines_of(result, "FAIL touched: ")
        self.assertEqual(len(fails), 1, result.stdout)
        self.assertIn("path(s) do not exist and are not recorded under Files Deleted (truncated or mistyped?", fails[0])
        self.assertIn("a path on another host or a glob needs --nonlocal", fails[0])
        self.assertTrue(fails[0].endswith(": /mnt/other-host/fetch.sh; docs/f*.md; "), fails[0])

    def test_markdown_link_row_with_a_title_or_angle_destination(self) -> None:
        touch(self.vault, "hosts", "docs/My Note.md", "docs/Report (v2).md")
        for row, path in (('[Hosts](hosts "System hosts")', "hosts"),
                          ("[Hosts](hosts 'System hosts') - edited", "hosts"),
                          ("[Hosts](hosts (System hosts))", "hosts"),
                          ('[Note](<docs/My Note.md> "Mine") - edited', "docs/My Note.md"),
                          ("[Note](<docs/My Note.md>)", "docs/My Note.md"),
                          ('[Note](docs/My%20Note.md "Mine")', "docs/My Note.md"),
                          ("[Report](docs/Report (v2).md) - edited", "docs/Report (v2).md")):
            with self.subTest(row=row):
                self.assert_pass(self.run_rows(path, updated=[row]))
        # An absent destination is still reported by its path, not path-plus-title.
        result = self.run_rows(updated=['[Gone](docs/gone.md "Old")'])
        self.assertTrue(lines_of(result, "REVIEW backfill: ")[0].endswith(": docs/gone.md; "), result.stdout)

    def test_bare_wikilink_resolves_beneath_a_directory_symlink(self) -> None:
        touch(self.base, "shared/theme/Main.qml")
        (self.vault / "theme").symlink_to(self.base / "shared/theme")
        (self.base / "shared/theme/loop").symlink_to(self.base / "shared/theme")   # a cycle
        (self.vault / "again").symlink_to(self.base / "shared/theme")             # same directory twice
        self.assert_pass(self.run_rows("theme/Main.qml", updated=["[[Main.qml]]"]))
        self.assert_pass(self.run_rows("[[Main.qml]]", updated=["[[Main.qml]]"]))
        result = self.run_rows(updated=["[[Main.qml]]"])
        self.assertEqual(len(lines_of(result, "REVIEW backfill: Files lists name")), 1, result.stdout)
        self.assertNotIn("ambiguous", result.stdout)

    def test_one_ambiguous_row_does_not_cover_two_touched_paths(self) -> None:
        row = "missing - draft.md"
        result = self.run_rows("missing", "missing - draft.md", deleted=[row])
        self.assertEqual(result.returncode, 1, result.stdout)
        review = [l for l in lines_of(result, "REVIEW backfill: ") if "backticks" in l]
        self.assertEqual(len(review), 1, result.stdout)
        self.assertIn("- " + row, review[0])
        self.assertIn("FAIL backfill: touched but absent", result.stdout)
        self.assertNotIn("PASS backfill: all", result.stdout)
        # Two rows for one file, one carrying a parenthetical: each touched
        # value has a row of its own, so nothing is ambiguous.
        self.assert_pass(self.run_rows("docs/gone.md", "docs/gone.md (old copy)",
                                       deleted=["docs/gone.md (old copy) - merged", "docs/gone.md - removed"]))
        # Each on its own is unchanged, and backticks settle which one is meant.
        self.assert_pass(self.run_rows("missing - draft.md", deleted=[row]))
        quoted = self.run_rows("missing", "missing - draft.md", deleted=["`" + row + "`"])
        self.assertIn("FAIL backfill: touched but absent from Session 1 Files lists", quoted.stdout)
        self.assertNotIn("backticks;", quoted.stdout)
        self.assertTrue(lines_of(quoted, "FAIL backfill: ")[0].endswith(": missing; "), quoted.stdout)

    def test_bare_wikilink_deleted_row_ignores_surviving_notes_of_that_name(self) -> None:
        touch(self.vault, "sub/Note.md")
        (self.vault / "sub/Note.md").write_text("joined- [ ] item\n", encoding="utf-8")
        for touched in ("[[Note]]", "03 Projects/Note.md"):
            with self.subTest(survivors=1, touched=touched):
                result = self.run_rows(touched, deleted=["[[Note]]"])
                self.assertNotIn("FAIL lint", result.stdout)
                self.assert_pass(result)
        touch(self.vault, "other/Note.md")
        for touched in ("[[Note]]", "03 Projects/Note.md"):
            with self.subTest(survivors=2, touched=touched):
                self.assert_pass(self.run_rows(touched, deleted=["[[Note]]"]))
        # The survivor itself is not what the row deleted.
        result = self.run_rows("other/Note.md", deleted=["[[Note]]"])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL backfill: touched but absent", result.stdout)

    def test_home_tail_row_does_not_relink_an_already_covered_path(self) -> None:
        home = self.base / "home"
        touch(home, "repos/proj/tests/t.py")
        env = dict(os.environ, HOME=str(home))
        for rows in (["repos/proj/tests/t.py - added a case", "proj/tests/t.py - other checkout"],
                     ["proj/tests/t.py - other checkout", "repos/proj/tests/t.py - added a case"],
                     ["~/repos/proj/tests/t.py - added a case", "proj/tests/t.py - other checkout"]):
            with self.subTest(rows=rows):
                result = self.run_rows("~/repos/proj/tests/t.py", env=env, updated=rows)
                review = lines_of(result, "REVIEW backfill: ")
                self.assertEqual(len(review), 1, result.stdout)
                self.assertTrue(review[0].endswith(": proj/tests/t.py; "), review[0])
        self.assert_pass(self.run_rows("~/repos/proj/tests/t.py", env=env, updated=["proj/tests/t.py - edited"]))


SEP_LINE = "========OPENCAIRN-LOCKED-EDIT-SEP========\n"
MAX_CONTENT_BYTES = 2 * 1024 * 1024


class TouchedContentTests(unittest.TestCase):
    """--touched paths whose contents must not be read: existence check only."""

    setUp = CoverageIdentityTests.setUp
    run_rows = CoverageIdentityTests.run_rows
    assert_pass = CoverageIdentityTests.assert_pass

    def tainted(self, path: str, pad: int = 0) -> None:
        # A joined list (lint) and a stranded separator line (separator): both
        # checks fail on this content whenever the file is actually read.
        target = self.vault / path
        target.parent.mkdir(parents=True, exist_ok=True)
        body = "joined- [ ] item\n" + SEP_LINE
        target.write_text(body + "x" * max(pad - len(body), 0) + "\n", encoding="utf-8")

    def test_small_text_file_is_still_read_positive_control(self) -> None:
        self.tainted("docs/small.md")
        result = self.run_rows("docs/small.md", updated=["docs/small.md - edited"])
        self.assertIn("FAIL lint: ", result.stdout)
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("existence-only", result.stdout)

    def test_large_file_is_existence_only(self) -> None:
        self.tainted("docs/big.md", pad=MAX_CONTENT_BYTES + 1)
        size = (self.vault / "docs/big.md").stat().st_size
        self.assertGreater(size, MAX_CONTENT_BYTES)
        result = self.run_rows("docs/big.md", updated=["docs/big.md - regenerated"])
        self.assert_pass(result)
        self.assertIn("PASS touched: existence-only (size %d bytes exceeds %d): docs/big.md"
                      % (size, MAX_CONTENT_BYTES), result.stdout)
        self.assertNotIn("FAIL lint", result.stdout)
        self.assertNotIn("FAIL separator", result.stdout)
        self.assertIn("PASS separator: no leftover separator tokens (3 scanned, 1 skipped)", result.stdout)

    def test_content_size_limit_is_an_environment_tunable(self) -> None:
        self.tainted("docs/mid.md", pad=4096)
        size = (self.vault / "docs/mid.md").stat().st_size
        env = dict(os.environ, PARK_VERIFY_MAX_CONTENT_BYTES="1024")
        result = self.run_rows("docs/mid.md", env=env, updated=["docs/mid.md - regenerated"])
        self.assert_pass(result)
        self.assertIn("PASS touched: existence-only (size %d bytes exceeds 1024): docs/mid.md" % size,
                      result.stdout)
        # Unset, the default still reads a file of this size.
        control = self.run_rows("docs/mid.md", updated=["docs/mid.md - regenerated"])
        self.assertIn("FAIL lint: ", control.stdout)

    def test_binary_file_is_existence_only(self) -> None:
        for name in ("docs/image.bin", "docs/odd.md"):
            with self.subTest(name=name):
                target = self.vault / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"\x89PNG\x00\x00binary\n" + SEP_LINE.encode() + b"joined- [ ] item\n")
                result = self.run_rows(name, updated=[name + " - exported"])
                self.assert_pass(result)
                self.assertIn("PASS touched: existence-only (binary content): " + name, result.stdout)
                self.assertNotIn("FAIL separator", result.stdout)
                self.assertNotIn("FAIL lint", result.stdout)

    def test_remote_prefix_is_existence_only_and_absence_is_not_a_failure(self) -> None:
        share = self.base / "mnt/nas/share"
        share.mkdir(parents=True)
        (share / "disk.img").write_text("image\n" + SEP_LINE, encoding="utf-8")
        env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES=str(self.base / "mnt/nas"))
        present = str(share / "disk.img")
        result = self.run_rows(present, env=env, updated=[present + " - rewritten"])
        self.assert_pass(result)
        self.assertIn("PASS touched: existence-only (remote prefix: %s): %s"
                      % (self.base / "mnt/nas", present), result.stdout)
        self.assertNotIn("FAIL separator", result.stdout)
        # The same prefix, unmounted: the path is not on disk, and that is not
        # a missing-file failure; the row is counted, not compared.
        absent = str(self.base / "mnt/nas/other/big.iso")
        result = self.run_rows(absent, env=env, updated=[absent + " - copied"])
        self.assert_pass(result)
        self.assertNotIn("FAIL touched", result.stdout)
        self.assertIn("1 off-host path form(s) not compared", result.stdout)
        # Without the prefix, both checks behave as before.
        control = self.run_rows(present, updated=[present + " - rewritten"])
        self.assertIn("FAIL separator", control.stdout)
        control = self.run_rows(absent, updated=[absent + " - copied"])
        self.assertIn("FAIL touched: ", control.stdout)

    def test_vault_on_a_remote_prefix_still_reads_its_own_files(self) -> None:
        # The vault itself on a network share: its planning files are what the
        # checks exist for, so a prefix covering the vault root exempts nothing
        # under it from the separator scan and the lint.
        self.tainted("docs/small.md")
        for prefix in (self.vault, self.base):
            with self.subTest(prefix=str(prefix)):
                env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES=str(prefix))
                result = self.run_rows("docs/small.md", env=env, updated=["docs/small.md - edited"])
                self.assertIn("FAIL lint: ", result.stdout)
                self.assertIn("FAIL separator: ", result.stdout)
                self.assertNotIn("existence-only", result.stdout)
        # A prefix naming a subtree inside the vault still applies to that subtree.
        self.tainted("mirror/share/notes.md")
        env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES=str(self.vault / "mirror"))
        result = self.run_rows("mirror/share/notes.md", env=env, updated=["mirror/share/notes.md - synced"])
        self.assert_pass(result)
        self.assertIn("PASS touched: existence-only (remote prefix: %s): mirror/share/notes.md"
                      % (self.vault / "mirror"), result.stdout)
        self.assertIn("PASS lint: touched .md files clean (0 linted, 1 skipped)", result.stdout)
        # Size and NUL gates keep applying inside the vault.
        self.tainted("docs/big.md", pad=MAX_CONTENT_BYTES + 1)
        touch(self.vault, "docs/clean.md")
        env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES=str(self.vault))
        result = self.run_rows("docs/big.md", "docs/clean.md", env=env,
                               updated=["docs/big.md - regenerated", "docs/clean.md - edited"])
        self.assert_pass(result)
        self.assertIn("existence-only (size ", result.stdout)
        self.assertIn("PASS lint: touched .md files clean (1 linted, 1 skipped)", result.stdout)

    def test_vault_root_prefix_does_not_excuse_an_absent_vault_path(self) -> None:
        # The same rule for the missing-file check as for the content gate: a
        # prefix covering the vault root says the vault is remote, not that a
        # vault path it does not find is off-host. Absent means FAIL touched,
        # and the row is compared, not counted.
        gone = "docs/gone.md"
        for prefix in (self.vault, self.base):
            with self.subTest(prefix=str(prefix)):
                env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES=str(prefix))
                result = self.run_rows(gone, env=env, updated=[gone + " - edited"])
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("FAIL touched: ", result.stdout)
                self.assertIn(gone, result.stdout)
                self.assertNotIn("not compared", result.stdout)
                # Not listed at all: the backfill check fails too.
                result = self.run_rows(gone, env=env)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("FAIL touched: ", result.stdout)
                self.assertIn("FAIL backfill: touched but absent", result.stdout)
        # A prefix naming a subtree inside the vault keeps excusing absence there.
        gone = "mirror/share/gone.md"
        env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES=str(self.vault / "mirror"))
        result = self.run_rows(gone, env=env, updated=[gone + " - synced"])
        self.assert_pass(result)
        self.assertNotIn("FAIL touched", result.stdout)
        self.assertIn("1 off-host path form(s) not compared", result.stdout)

    def test_root_remote_prefix_does_not_mark_every_absolute_path_off_host(self) -> None:
        # A prefix of "/" strips to the empty string; the shell skips it, and so
        # must the backfill pass: an absent absolute path stays FAIL touched
        # (inside the vault the root guard already applies; outside it only the
        # empty-prefix skip does).
        env = dict(os.environ, PARK_VERIFY_REMOTE_PREFIXES="/")
        for gone in ("docs/gone.md", str(self.base / "elsewhere/gone.md")):
            with self.subTest(path=gone):
                result = self.run_rows(gone, env=env, updated=[gone + " - edited"])
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("FAIL touched: ", result.stdout)
                self.assertIn(gone, result.stdout)
                self.assertNotIn("not compared", result.stdout)

    def test_deleted_annotation_excuses_an_absent_path_in_any_files_list(self) -> None:
        gone = "docs/Old - v1.md"
        # An unsplittable row (absent, two " - " boundaries) is shown by its
        # shortest candidate, as every other backfill line shows it.
        info = "INFO backfill: row annotated (deleted) not compared: docs/Old"
        for row in (gone + " (deleted) - merged into v2", "`" + gone + "` (deleted)",
                    gone + " - merged into v2 (deleted)", "[[" + gone + "]] (deleted) - merged"):
            for section in ("created", "updated"):
                with self.subTest(row=row, section=section):
                    result = self.run_rows(gone, **{section: [row]})
                    self.assert_pass(result)
                    self.assertIn(info, result.stdout)
                    # Not passed to --touched: still no REVIEW, same INFO.
                    result = self.run_rows(**{section: [row]})
                    self.assert_pass(result)
                    self.assertNotIn("REVIEW backfill", result.stdout)
                    self.assertIn(info, result.stdout)
        # A deleted directory behaves the same way.
        result = self.run_rows("docs/old-folder", updated=["docs/old-folder (deleted) - removed tree"])
        self.assert_pass(result)
        self.assertIn("INFO backfill: row annotated (deleted) not compared: docs/old-folder", result.stdout)
        # Unannotated controls: an absent Updated row is a failure and a review.
        result = self.run_rows(gone, updated=[gone + " - merged into v2"])
        self.assertIn("FAIL touched: ", result.stdout)
        result = self.run_rows(updated=[gone + " - merged into v2"])
        self.assertIn("REVIEW backfill: Files lists name path(s) not passed", result.stdout)
        # The annotation does not excuse a file that is still on disk.
        touch(self.vault, gone)
        result = self.run_rows(updated=[gone + " (deleted) - merged"])
        self.assertIn("REVIEW backfill: Files lists name path(s) not passed", result.stdout)
        self.assertNotIn("INFO backfill", result.stdout)

    def test_remote_annotation_excuses_absence_and_skips_content(self) -> None:
        remote = "/srv/shared/photos/2026 - raw/export.tif"
        # Shown by its shortest candidate when the row is absent and unsplittable.
        info = "INFO backfill: row annotated (remote) not compared: /srv/shared/photos/2026"
        for row in (remote + " (remote) - re-exported", "`" + remote + "` (remote)",
                    remote + " - re-exported (remote)"):
            with self.subTest(row=row):
                result = self.run_rows(remote, updated=[row])
                self.assert_pass(result)
                self.assertNotIn("FAIL touched", result.stdout)
                self.assertIn(info, result.stdout)
                result = self.run_rows(updated=[row])
                self.assert_pass(result)
                self.assertNotIn("REVIEW backfill", result.stdout)
                self.assertIn(info, result.stdout)
        # Present on disk (a mounted share): compared, but never read.
        local = "mirror/share/disk.img"
        touch(self.vault, local)
        (self.vault / local).write_text("image\n" + SEP_LINE, encoding="utf-8")
        result = self.run_rows(local, updated=[local + " (remote) - rewritten"])
        self.assert_pass(result)
        self.assertIn("PASS touched: existence-only (row annotated (remote)): " + local, result.stdout)
        self.assertNotIn("INFO backfill", result.stdout)
        self.assertNotIn("FAIL separator", result.stdout)
        control = self.run_rows(local, updated=[local + " - rewritten"])
        self.assertIn("FAIL separator", control.stdout)
        control = self.run_rows(remote, updated=[remote + " - re-exported"])
        self.assertIn("FAIL touched: ", control.stdout)

    def test_annotation_word_inside_a_description_is_not_an_annotation(self) -> None:
        # "(remote)" or "(deleted)" as a word of the description leaves the row
        # an ordinary local row: compared, and read.
        local = "04 Areas/IT/Sync.md"
        self.tainted(local)
        result = self.run_rows(local, updated=[local + " - documented the (remote) fallback"])
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("row annotated (remote)", result.stdout)
        other = "docs/old.md"
        touch(self.vault, other)
        result = self.run_rows(other, updated=[other + " - removed the (deleted) section"])
        self.assert_pass(result)
        self.assertNotIn("row annotated (deleted)", result.stdout)
        # The token followed by " - " or ending the row, but inside the description.
        result = self.run_rows(local, updated=[local + " - documented the (remote) fallback - see Sync notes"])
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("row annotated (remote)", result.stdout)
        result = self.run_rows(local, updated=["`" + local + "` - removed the old section (remote)"])
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("row annotated (remote)", result.stdout)
        # The annotation forms themselves still annotate.
        for row in ("`" + local + "` (remote) - rewritten", local + " (remote) - rewritten"):
            with self.subTest(row=row):
                result = self.run_rows(local, updated=[row])
                self.assert_pass(result)
                self.assertIn("PASS touched: existence-only (row annotated (remote)): " + local, result.stdout)

    def test_closure_target_under_the_content_gate_is_not_grepped(self) -> None:
        area = "04 Areas/Photo/Export.md"
        info = "INFO closure: existence-only target not grepped: " + area
        for label, row, pad in (("remote", area + " (remote) - rewritten", 0),
                                ("large", area + " - regenerated", MAX_CONTENT_BYTES + 1)):
            with self.subTest(label=label):
                target = self.vault / area
                target.parent.mkdir(parents=True, exist_ok=True)
                body = "- [ ] Budget plan\n"
                target.write_text(body + "x" * pad + "\n", encoding="utf-8")
                log = write_log(self.vault, updated=[row])
                result = verify(self.vault, log, "--touched", area, "--ident", "Budget plan")
                self.assertIn(info, result.stdout)
                self.assertNotIn("REVIEW closure", result.stdout)
                self.assertIn("N/A closure: ident 'Budget plan' absent from every planning file (2 checked)",
                              result.stdout)
                self.assertIn("RESULT: PASS (1 N/A)", result.stdout)
        # Control: the same file, read normally, is a closure target and a REVIEW.
        target.write_text("- [ ] Budget plan\n", encoding="utf-8")
        log = write_log(self.vault, updated=[area + " - rewritten"])
        result = verify(self.vault, log, "--touched", area, "--ident", "Budget plan")
        self.assertNotIn("INFO closure", result.stdout)
        self.assertIn("REVIEW closure: ident 'Budget plan' has unchecked matches", result.stdout)

    def test_default_closure_target_under_the_content_gate_is_not_grepped(self) -> None:
        # The Tickler is a closure target by default, not by --touched; it is
        # under the same content gate as a touched hub.
        tickler = self.vault / "01 Now/Tickler.md"
        tickler.write_text("- [ ] Budget plan\n" + "x" * 4096 + "\n", encoding="utf-8")
        env = dict(os.environ, PARK_VERIFY_MAX_CONTENT_BYTES="1024")
        log = write_log(self.vault)
        result = subprocess.run([str(SCRIPT), str(self.vault), str(log), "1", "--ident", "Budget plan"],
                                check=False, capture_output=True, text=True, env=env)
        self.assertIn("INFO closure: existence-only target not grepped: 01 Now/Tickler.md", result.stdout)
        self.assertNotIn("REVIEW closure", result.stdout)
        self.assertNotIn("PASS closure", result.stdout)
        self.assertIn("N/A closure: ident 'Budget plan' absent from every planning file (1 checked)",
                      result.stdout)
        self.assertIn("RESULT: PASS (1 N/A)", result.stdout)
        # Control: under the default limit the same Tickler is grepped and is a REVIEW.
        result = verify(self.vault, log, "--ident", "Budget plan")
        self.assertNotIn("INFO closure", result.stdout)
        self.assertIn("REVIEW closure: ident 'Budget plan' has unchecked matches", result.stdout)

    def fake_tools(self, stat_output: str, findmnt_output: str) -> dict:
        # A stat whose filesystem probe prints `stat_output` (a BSD stat given
        # GNU flags prints the literal "-c"), passing every other call through.
        tools = self.base / "bin"
        tools.mkdir(exist_ok=True)
        real = subprocess.run(["sh", "-c", "command -v stat"], capture_output=True, text=True).stdout.strip()
        (tools / "stat").write_text(
            "#!/bin/sh\ncase \"$*\" in *%T*) printf '%s\\n' '" + stat_output + "'; exit 0 ;; esac\n"
            "exec " + real + " \"$@\"\n", encoding="utf-8")
        (tools / "findmnt").write_text("#!/bin/sh\nprintf '%s\\n' '" + findmnt_output + "'\n", encoding="utf-8")
        for tool in ("stat", "findmnt"):
            (tools / tool).chmod(0o755)
        return dict(os.environ, PATH=str(tools) + os.pathsep + os.environ.get("PATH", ""))

    def test_garbage_filesystem_probe_falls_through_to_findmnt(self) -> None:
        outside = self.base / "mnt/share/notes.md"
        outside.parent.mkdir(parents=True)
        outside.write_text("body\n" + SEP_LINE, encoding="utf-8")
        for garbage in ("-c", "?", "cifs nfs"):
            with self.subTest(garbage=garbage):
                env = self.fake_tools(garbage, "cifs")
                result = self.run_rows(str(outside), env=env, updated=[str(outside) + " - edited"])
                self.assert_pass(result)
                self.assertIn("PASS touched: existence-only (remote mount: cifs): " + str(outside), result.stdout)
        # Positive control: a plausible probe answer is used as it stands.
        env = self.fake_tools("nfs", "cifs")
        result = self.run_rows(str(outside), env=env, updated=[str(outside) + " - edited"])
        self.assertIn("PASS touched: existence-only (remote mount: nfs): " + str(outside), result.stdout)
        # And a local type from the probe means the file is read.
        env = self.fake_tools("ext2/ext3", "cifs")
        result = self.run_rows(str(outside), env=env, updated=[str(outside) + " - edited"])
        self.assertIn("FAIL separator: ", result.stdout)

    def fake_mount_tools(self, fs_type: str, subtree: str, subtree_dev: str, other_dev: str,
                         identity: bool = True) -> dict:
        # stat answers the filesystem-type probe with `fs_type` for every path
        # and the device-id probe with `subtree_dev` under `subtree`, `other_dev`
        # elsewhere; findmnt mirrors both. With identity=False neither tool
        # answers the device or mount-target probe at all.
        tools = self.base / "bin"
        tools.mkdir(exist_ok=True)
        real = subprocess.run(["sh", "-c", "command -v stat"], capture_output=True, text=True).stdout.strip()
        dev_case = ("case \"$*\" in *\"" + subtree + "\"*) printf '%s\\n' '" + subtree_dev + "' ;; "
                    "*) printf '%s\\n' '" + other_dev + "' ;; esac; exit 0")
        (tools / "stat").write_text(
            "#!/bin/sh\ncase \"$*\" in\n"
            "  *%T*) printf '%s\\n' '" + fs_type + "'; exit 0 ;;\n"
            "  *%d*) " + (dev_case if identity else "exit 1") + " ;;\n"
            "esac\nexec " + real + " \"$@\"\n", encoding="utf-8")
        (tools / "findmnt").write_text(
            "#!/bin/sh\ncase \"$*\" in\n"
            "  *FSTYPE*) printf '%s\\n' '" + fs_type + "'; exit 0 ;;\n"
            "  *TARGET*) " + (dev_case if identity else "exit 1") + " ;;\n"
            "esac\nexit 1\n", encoding="utf-8")
        for tool in ("stat", "findmnt"):
            (tools / tool).chmod(0o755)
        return dict(os.environ, PATH=str(tools) + os.pathsep + os.environ.get("PATH", ""))

    def test_mount_identity_probe_dereferences_a_symlinked_vault_root(self) -> None:
        # The vault root is a symlink on another device than its target. The
        # device probe must follow the link (stat -L) or the root and its own
        # files report different devices and every vault file is wrongly skipped.
        real = self.base / "real-vault"
        (real / "01 Now").mkdir(parents=True)
        (real / "01 Now/This Week.md").write_text("# This Week\n", encoding="utf-8")
        (real / "01 Now/Tickler.md").write_text("# Tickler\n", encoding="utf-8")
        link = self.base / "vault-link"
        link.symlink_to(real, target_is_directory=True)
        tools = self.base / "bin-symlink"
        tools.mkdir()
        system_stat = subprocess.run(["sh", "-c", "command -v stat"], capture_output=True, text=True).stdout.strip()
        (tools / "stat").write_text(
            "#!/bin/sh\ncase \"$*\" in\n"
            "  *%T*) printf 'cifs\\n'; exit 0 ;;\n"
            "  *-L*%d*) printf '700\\n'; exit 0 ;;\n"
            "  *%d*) case \"$*\" in *\"" + str(link) + "\") printf '7\\n' ;; *) printf '700\\n' ;; esac; exit 0 ;;\n"
            "esac\nexec " + system_stat + " \"$@\"\n", encoding="utf-8")
        (tools / "stat").chmod(0o755)
        (tools / "findmnt").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (tools / "findmnt").chmod(0o755)
        env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ.get("PATH", ""))
        note = "docs/note.md"
        (real / "docs").mkdir()
        (real / note).write_text("joined- [ ] item\n" + SEP_LINE + "\n", encoding="utf-8")
        log = write_log(link, updated=[note + " - edited"])
        result = subprocess.run([str(SCRIPT), str(link), str(log), "1", "--touched", str(link / note)],
                                capture_output=True, text=True, env=env)
        self.assertIn("FAIL separator: ", result.stdout + result.stderr)
        self.assertNotIn("existence-only (remote mount", result.stdout)

    def test_each_path_and_the_vault_root_are_probed_once(self) -> None:
        # Every later check (separator, lint, closure) reuses the first answer.
        local = "04 Areas/notes.md"
        touch(self.vault, local)
        env = self.fake_mount_tools("cifs", str(self.vault / "none"), "42", "42")
        calls = self.base / "stat-calls"
        fake = self.base / "bin/stat"
        fake.write_text(fake.read_text(encoding="utf-8").replace(
            "#!/bin/sh\n", "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '" + str(calls) + "'\n", 1), encoding="utf-8")
        self.assert_pass(self.run_rows(local, env=env, updated=[local + " - edited"]))
        lines = calls.read_text(encoding="utf-8").splitlines()
        for path in (self.vault / local, self.vault):
            for flag in ("%T", "%d"):
                probes = [l for l in lines if flag in l and l.endswith(" " + str(path))]
                self.assertEqual(len(probes), 1, (flag, str(path), lines))

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "requires a non-root user")
    def test_unreadable_touched_file_does_not_end_the_run(self) -> None:
        touch(self.vault, "docs/locked.txt")
        (self.vault / "docs/locked.txt").chmod(0)
        result = self.run_rows("docs/locked.txt", updated=["docs/locked.txt - edited"])
        self.assertIn("RESULT: ", result.stdout, result.stderr)

    def test_vault_root_exemption_compares_mount_identity_not_type(self) -> None:
        # A vault on a network share with a separately mounted share of the same
        # type beneath it: the subtree is not the vault's own filesystem.
        local = "mirror/share/notes.md"
        self.tainted(local)
        subtree = str(self.vault / "mirror")
        env = self.fake_mount_tools("cifs", subtree, "77", "42")
        result = self.run_rows(local, env=env, updated=[local + " - rewritten"])
        self.assert_pass(result)
        self.assertIn("PASS touched: existence-only (remote mount: cifs): " + local, result.stdout)
        self.assertNotIn("FAIL separator", result.stdout)
        # Same type and the same mount as the vault root: read as before.
        env = self.fake_mount_tools("cifs", subtree, "42", "42")
        result = self.run_rows(local, env=env, updated=[local + " - rewritten"])
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("existence-only", result.stdout)
        # An explicit prefix naming the subtree still applies on the same mount.
        env = dict(self.fake_mount_tools("cifs", subtree, "42", "42"), PARK_VERIFY_REMOTE_PREFIXES=subtree)
        result = self.run_rows(local, env=env, updated=[local + " - rewritten"])
        self.assertIn("PASS touched: existence-only (remote prefix: %s): %s" % (subtree, local), result.stdout)

    def test_missing_mount_identity_probe_falls_through_to_content_checks(self) -> None:
        local = "mirror/share/notes.md"
        self.tainted(local)
        subtree = str(self.vault / "mirror")
        env = self.fake_mount_tools("cifs", subtree, "77", "42", identity=False)
        result = self.run_rows(local, env=env, updated=[local + " - rewritten"])
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("existence-only", result.stdout)
        # Positive control: the type probe is answered through the same fake,
        # so a path outside the vault is still classified remote.
        outside = self.base / "mnt/share/notes.md"
        outside.parent.mkdir(parents=True)
        outside.write_text("body\n" + SEP_LINE, encoding="utf-8")
        result = self.run_rows(str(outside), env=env, updated=[str(outside) + " - edited"])
        self.assertIn("PASS touched: existence-only (remote mount: cifs): " + str(outside), result.stdout)

    def test_session_log_itself_is_always_read(self) -> None:
        log = write_log(self.vault, updated=["docs/a.md - edited"])
        touch(self.vault, "docs/a.md")
        body = log.read_text(encoding="utf-8")
        log.write_text(body + "x" * (MAX_CONTENT_BYTES + 1) + "\n" + SEP_LINE, encoding="utf-8")
        result = verify(self.vault, log, "--touched", "docs/a.md", "--touched", str(log))
        self.assertIn("FAIL separator: ", result.stdout)
        self.assertNotIn("existence-only", result.stdout)


def search_receipt(directory: Path, name: str, needle: str, phase: str, status: int,
                   mode: str = "fixed", raw: bool = True) -> Path:
    """Write what the LIVE SEARCH block leaves: a raw output and its receipt record."""
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / (name + ".out")
    if raw:
        out.write_text("", encoding="utf-8")
    record = directory / (name + ".out.receipt")
    record.write_text("phase: %s\nmatch_mode: %s\nexit_status: %d\nneedle: %s\n" % (phase, mode, status, needle),
                      encoding="utf-8")
    return record


class SearchReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.vault = make_vault(self.base)
        self.log = write_log(self.vault)
        self.receipts = self.base / "receipts"

    def run_receipts(self, *directories: Path) -> subprocess.CompletedProcess:
        args = [arg for directory in directories or (self.receipts,) for arg in ("--search-receipts", str(directory))]
        return verify(self.vault, self.log, *args)

    def searches(self, result: subprocess.CompletedProcess) -> list:
        return [line for line in result.stdout.splitlines() if " searches: " in line]

    def test_conflicting_headers_fail_in_either_order(self) -> None:
        record = search_receipt(self.receipts, "a", "alpha", "final", 1)
        original = record.read_text()
        for extra in ("phase: initial", "exit_status: 2", "match_mode: word"):
            for first in (True, False):
                with self.subTest(extra=extra, first=first):
                    line = extra + "\n"
                    record.write_text(line + original if first else original.replace("needle: ", line + "needle: "))
                    result = self.run_receipts()
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertEqual(self.searches(result), [f"FAIL searches: malformed search receipt: {record}"])

    def test_valid_final_cannot_hide_malformed_headers(self) -> None:
        valid = search_receipt(self.receipts, "ok", "alpha", "final", 1).read_text()
        malformed = [
            line + "\n" + valid for line in (
                "phase: initial", "exit_status: 2", "phase: final", "exit_status: 1", "match_mode: fixed",
                "phase:initial", " phase: initial", "exit_status : 2", "junk", "", ": value", "records: 0",
            )
        ]
        for field in ("phase: final", "match_mode: fixed", "exit_status: 1", "needle: alpha"):
            malformed.append(valid.replace(field, field.split(":")[0] + ": "))
        malformed.append(valid.replace("fixed", " \t"))
        expected = []
        for i, text in enumerate(malformed):
            record = search_receipt(self.receipts / "nested", f"bad-{i:02}", "alpha", "final", 1)
            record.write_text(text)
            expected.append(f"FAIL searches: malformed search receipt: {record}")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), expected)

    def test_final_receipt_must_cover_each_successful_initial_scope(self) -> None:
        def capture(name, phase, scope, status=1):
            record = search_receipt(self.receipts, name, "alpha", phase, status)
            empty = hashlib.sha256(b"").hexdigest()
            metadata = (f"scope_sha256: {hashlib.sha256(scope).hexdigest()}\n"
                        f"stdout_sha256: {empty}\nstderr_sha256: {empty}\nrecords: 0\n")
            record.write_text(record.read_text().replace("needle: ", metadata + "needle: "))

        capture("initial", "initial", b"whole")
        capture("retry", "initial", b"failed attempt", 2)
        capture("final", "final", b"subset")
        search_receipt(self.receipts, "legacy", "alpha", "final", 1)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("scope", self.searches(result)[0])
        capture("corrected", "final", b"whole")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.searches(result), ["PASS searches: 1 searched needle(s) each have a final receipt"])

    def capture(self, name: str, needle: str, phase: str, scope: str = "whole", hits=(), command: bool = True) -> Path:
        """An extended receipt; as in the search block, only the scope digest covers the needle."""
        raw = "".join("./%s\0%d:%s\n" % hit for hit in hits).encode()
        (self.receipts / name).parent.mkdir(parents=True, exist_ok=True)
        record = search_receipt(self.receipts, name, needle, phase, 0 if hits else 1)
        (self.receipts / (name + ".out")).write_bytes(raw)
        (self.receipts / (name + ".err")).write_bytes(b"")
        digest = hashlib.sha256((scope + "\0" + needle).encode()).hexdigest()
        if command:
            digest += "\ncommand_sha256: " + hashlib.sha256(scope.encode()).hexdigest()
        metadata = "scope_sha256: %s\nstdout_sha256: %s\nstderr_sha256: %s\nrecords: %d\n" % (
            digest, hashlib.sha256(raw).hexdigest(), hashlib.sha256(b"").hexdigest(), len(hits))
        record.write_text(record.read_text().replace("needle: ", metadata + "needle: "))
        return self.receipts / (name + ".out")

    def test_final_differing_only_in_capitals_covers_the_initial_scope(self) -> None:
        self.capture("initial", "Old Name", "initial")
        self.capture("final", "old name", "final")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["PASS searches: 1 searched needle(s) each have a final receipt"])
        self.assertNotIn("INFO search-scope", result.stdout)

    def assert_recapitalised_final_fails(self, **final) -> None:
        self.capture("final", "old name", "final", **final)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        (line,) = self.searches(result)
        self.assertIn('for needle "Old Name" [fixed]; repeat the first search', line)

    def test_recapitalised_final_with_another_scope_fails_without_hits(self) -> None:
        self.capture("initial", "Old Name", "initial")
        for scope in ("narrower", "wider"):
            with self.subTest(scope=scope):
                self.assert_recapitalised_final_fails(scope=scope)

    def test_recapitalised_final_with_another_scope_fails_whatever_it_found(self) -> None:
        touch(self.vault, "docs/a.md")
        (self.vault / "docs/a.md").write_bytes(b"one\rOld Name\rtwo\n")
        kept = ("docs/a.md", 1, "one\rOld Name\rtwo")
        for label, first, last in (
            ("every hit kept", (kept,), (kept,)),
            ("hit holding a lone CR lost", (kept,), ()),
            ("hit outside the vault lost", (("other/b.md", 1, "Old Name"),), ()),
        ):
            with self.subTest(case=label):
                self.capture("initial", "Old Name", "initial", hits=first)
                self.assert_recapitalised_final_fails(scope="narrower", hits=last)

    def test_recapitalised_final_needs_the_command_digest_on_both_sides(self) -> None:
        for first, last in ((False, False), (True, False), (False, True)):
            with self.subTest(initial=first, final=last):
                self.capture("initial", "Old Name", "initial", command=first)
                self.assert_recapitalised_final_fails(command=last)
        # With unchanged capitals the scope digest alone still decides.
        self.capture("same", "Old Name", "final", command=False)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_needles_that_differ_in_more_than_capitals_are_not_the_same_search(self) -> None:
        # Case folding equates these two; the search does not.
        self.capture("initial", "stra\u00dfe", "initial")
        self.capture("final", "STRASSE", "final")
        self.assertEqual(self.run_receipts().returncode, 1)

    def test_only_ascii_capitals_count_as_the_same_search(self) -> None:
        # str.lower() equates a dotted capital I with "i" plus a combining dot; the search does not.
        self.capture("initial", "\u0130stanbul", "initial")
        self.capture("final", "i\u0307stanbul", "final")
        self.assertEqual(self.run_receipts().returncode, 1)

    def test_malformed_command_digest_fails(self) -> None:
        record = Path(str(self.capture("final", "alpha", "final")) + ".receipt")
        text = record.read_text()
        record.write_text(text.replace("command_sha256: ", "command_sha256: x"))
        result = self.run_receipts()
        self.assertEqual(self.searches(result), ["FAIL searches: malformed search scope: %s" % record])

    def test_other_scope_with_the_same_needle_fails_until_the_first_search_is_repeated(self) -> None:
        # The receipt holds a digest, not the arguments: wider and narrower look alike.
        self.capture("initial", "alpha", "initial")
        for scope in ("narrower", "wider"):
            with self.subTest(scope=scope):
                self.capture("final-" + scope, "alpha", "final", scope=scope)
                result = self.run_receipts()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("repeat the first search", self.searches(result)[0])
        self.capture("final-same", "alpha", "final")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_later_final_receipts_join_earlier_ones(self) -> None:
        self.capture("initial", "alpha", "initial")
        self.capture("final-1", "alpha", "final")
        before = {p: p.read_bytes() for p in self.receipts.iterdir()}
        self.assertEqual(self.run_receipts().returncode, 0)
        self.capture("final-2", "alpha", "final", hits=(("docs/a.md", 1, "alpha"),))
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_every_raw_output_gets_a_named_readable_copy(self) -> None:
        raws = [self.capture("initial", "alpha", "initial", hits=(("docs/a.md", 1, "alpha"),)),
                self.capture("final", "alpha", "final", hits=(("docs/a.md", 1, "alpha"),)),
                self.capture("nested/only-final", "beta", "final")]
        search_receipt(self.receipts, "gone", "alpha", "initial", 1, raw=False)
        evidence = {p: p.read_bytes() for p in self.receipts.rglob("*") if p.is_file()}
        for _ in range(2):
            result = self.run_receipts()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(sorted(lines_of(result, "INFO readable copy: ")),
                             sorted("INFO readable copy: %s.readable.txt" % raw for raw in raws))
            self.assertEqual(evidence, {p: p.read_bytes() for p in evidence})
        self.assertIn("docs/a.md\t1:alpha\n", Path(str(raws[1]) + ".readable.txt").read_text(encoding="utf-8"))
        self.assertIn("RESULT: PASS", result.stdout)

    def test_unwritable_readable_copy_needs_triage_and_is_not_a_failure(self) -> None:
        raw = self.capture("final", "alpha", "final")
        Path(str(raw) + ".readable.txt").write_text("something else\n", encoding="utf-8")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(lines_of(result, "REVIEW readable copy: ")), 1, result.stdout)
        self.assertIn("RESULT: REVIEW", result.stdout)

    def test_extended_no_hit_and_duplicate_metadata(self) -> None:
        record = search_receipt(self.receipts / "nested", "final", "alpha", "final", 1)
        empty = hashlib.sha256(b"").hexdigest()
        metadata = (f"scope_sha256: {hashlib.sha256(b'scope').hexdigest()}\n"
                    f"stdout_sha256: {empty}\nstderr_sha256: {empty}\nrecords: 0\n")
        extended = record.read_text().replace("needle: ", metadata + "needle: ")
        record.write_text(extended)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["PASS searches: 1 searched needle(s) each have a final receipt"])
        record.write_text(extended.replace("records: 0\n", "records: 0\nrecords: 0\n"))
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), [f"FAIL searches: malformed search receipt: {record}"])

    def test_field_like_lines_remain_part_of_the_needle(self) -> None:
        needle = "alpha\nphase: initial\nexit_status: 2\nneedle: beta"
        search_receipt(self.receipts, "i", needle, "initial", 1)
        search_receipt(self.receipts, "short", "alpha", "final", 1)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), [
            r'FAIL searches: no final receipt with exit status 0 or 1 for needle "alpha\nphase: initial\nexit_status: 2\nneedle: beta" [fixed]'])
        search_receipt(self.receipts, "full", needle.upper(), "final", 1)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["PASS searches: 2 searched needle(s) each have a final receipt"])

    def test_no_hit_needs_its_own_output(self) -> None:
        search_receipt(self.receipts, "other", "beta", "final", 1)
        search_receipt(self.receipts / "nested", "f", "alpha", "final", 1, raw=False)
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), [
            'FAIL searches: no final receipt with exit status 0 or 1 for needle "alpha" [fixed]'])

    def test_check_is_absent_without_the_option(self) -> None:
        search_receipt(self.receipts, "a", "old value", "initial", 0)
        result = verify(self.vault, self.log)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), [])
        self.assertEqual(result.stdout.splitlines()[-1], "RESULT: PASS")

    def test_needle_searched_before_the_final_pass_and_not_rerun_fails(self) -> None:
        search_receipt(self.receipts, "a-initial", "old value", "initial", 0)
        search_receipt(self.receipts, "a-final", "old value", "final", 0)
        search_receipt(self.receipts, "b-initial", "Old Name", "initial", 1, mode="word")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result),
                         ['FAIL searches: no final receipt with exit status 0 or 1 for needle "Old Name" [word]'])
        self.assertTrue(result.stdout.splitlines()[-1].startswith("RESULT: FAIL (1 fail"), result.stdout)
        # The re-run closes it; a checked-no-match (status 1) final receipt counts.
        search_receipt(self.receipts, "b-final", "old name", "final", 1, mode="word")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["PASS searches: 2 searched needle(s) each have a final receipt"])

    def test_final_receipt_must_be_usable_and_match_the_mode(self) -> None:
        cases = {
            "failed status": lambda: search_receipt(self.receipts, "f", "old value", "final", 2),
            "other match mode": lambda: search_receipt(self.receipts, "f", "old value", "final", 0, mode="word"),
            "raw output gone": lambda: search_receipt(self.receipts, "f", "old value", "final", 0, raw=False),
            "unknown phase": lambda: search_receipt(self.receipts, "f", "old value", "finial", 0),
        }
        for label, write_final in cases.items():
            with self.subTest(case=label):
                for stale in self.receipts.glob("*"):
                    stale.unlink()
                search_receipt(self.receipts, "i", "old value", "initial", 0)
                write_final()
                result = self.run_receipts()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn('FAIL searches: no final receipt with exit status 0 or 1 for needle "old value" [fixed]',
                              self.searches(result))

    def test_missing_empty_or_malformed_receipts_fail_closed(self) -> None:
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["FAIL searches: receipt directory not found: %s" % self.receipts])
        self.receipts.mkdir()
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["FAIL searches: no search receipts under %s" % self.receipts])
        search_receipt(self.receipts, "ok", "old value", "final", 0)
        broken = self.receipts / "broken.out.receipt"
        broken.write_text("phase: final\nexit_status: 0\nneedle: lost mode\n", encoding="utf-8")
        result = self.run_receipts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["FAIL searches: malformed search receipt: %s" % broken])
        missing_value = verify(self.vault, self.log, "--search-receipts")
        self.assertEqual(missing_value.returncode, 1)
        self.assertIn("Usage:", missing_value.stderr)

    def test_receipts_are_collected_across_nested_and_repeated_directories(self) -> None:
        needle = "caf\u00e9: r\u00e9sum\u00e9 \u2192 x"  # non-ASCII, with the field separator inside the needle
        search_receipt(self.receipts / "initial", "a", needle, "initial", 0, mode="phrase")
        other = self.base / "elsewhere"
        search_receipt(other, "b", "second value", "initial", 1)
        result = self.run_receipts(self.receipts, other)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), [
            'FAIL searches: no final receipt with exit status 0 or 1 for needle "%s" [phrase]' % needle,
            'FAIL searches: no final receipt with exit status 0 or 1 for needle "second value" [fixed]'])
        search_receipt(self.receipts / "final", "a", needle.upper(), "final", 0, mode="phrase")
        search_receipt(other, "b-final", "second value", "final", 1)
        result = self.run_receipts(self.receipts, other)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.searches(result), ["PASS searches: 2 searched needle(s) each have a final receipt"])


if __name__ == "__main__":
    unittest.main()
