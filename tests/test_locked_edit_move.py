import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
import unittest


SCRIPT = Path(__file__).parents[1] / ".claude/scripts/locked-edit.sh"
PARK_REVIEW = Path(__file__).parents[1] / "codex/skills/park/scripts/park-review.py"

try:
    from session_isolation import isolate_session
except ImportError:  # `python -m unittest tests.<module>` from the repo root
    from tests.session_isolation import isolate_session

try:
    from test_obsidian_cli_socket import CLIENT, SocketEndpoint
except ImportError:
    from tests.test_obsidian_cli_socket import CLIENT, SocketEndpoint



MOCK_OBSIDIAN = r"""#!/usr/bin/env python3
import os
import posixpath
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote, unquote, urlsplit

args = sys.argv[1:]
vault = Path(os.environ["VAULT_PATH"])

if args == ["help", "move"]:
    calls = os.environ.get("MOCK_HELP_CALLS")
    if calls:
        with Path(calls).open("a") as handle:
            handle.write("help move\n")
    mode = os.environ.get("MOCK_HELP_MODE")
    if mode == "empty":
        raise SystemExit(0)
    if mode in ("error-nonzero", "error-zero"):
        print("Error: move needs path=<path> to=<path>")
        raise SystemExit(1 if mode == "error-nonzero" else 0)
    if mode == "nonzero-supported":
        print("move path=<path> to=<path>")
        raise SystemExit(1)
    if mode == "stderr-error-zero":
        print("move path=<path> to=<path>")
        print("Error: refused", file=sys.stderr)
        raise SystemExit(0)
    if mode in ("permission", "connection"):
        print(mode + " failed", file=sys.stderr)
        raise SystemExit(1)
    whitespace = os.environ.get("MOCK_WHITESPACE_HELP_ONCE")
    if whitespace and not Path(whitespace).exists():
        Path(whitespace).touch()
        print("  \t  ")
        raise SystemExit(0)
    marker = os.environ.get("MOCK_EMPTY_HELP_ONCE")
    if marker and not Path(marker).exists():
        Path(marker).touch()
        raise SystemExit(0)
    hang_marker = os.environ.get("MOCK_HANG_HELP_ONCE")
    if hang_marker and not Path(hang_marker).exists():
        Path(hang_marker).touch()
        time.sleep(3)
    print("move file=<name> path=<path> to=<path>")
    raise SystemExit(0)
if args == ["version"]:
    print("1.13.7")
    raise SystemExit(0)
if args == ["vault", "info=path"]:
    print(os.environ.get("MOCK_ACTIVE_VAULT", str(vault)))
    raise SystemExit(0)
if args == ["unresolved", "total"]:
    print("0")
    raise SystemExit(0)
if args and args[0] == "move":
    values = dict(item.split("=", 1) for item in args[1:])
    source_rel = values["path"]
    destination_rel = values["to"]
    source = vault / source_rel
    destination = vault / destination_rel
    time.sleep(float(os.environ.get("MOCK_DELAY", "0")))
    behaviour = os.environ.get("MOCK_MOVE_BEHAVIOUR", "complete")
    if behaviour == "none":
        raise SystemExit(0)
    if behaviour == "copy-only":
        destination.write_bytes(source.read_bytes())
        raise SystemExit(0)
    os.replace(source, destination)
    if behaviour == "complete-no-heal":
        raise SystemExit(0)
    old_no_ext = source_rel[:-3] if source_rel.lower().endswith(".md") else source_rel
    new_no_ext = destination_rel[:-3] if destination_rel.lower().endswith(".md") else destination_rel
    if behaviour == "complete-altered":
        with destination.open("a", encoding="utf-8") as handle:
            handle.write("unexpected trailing edit\n")
    # Like Obsidian, never rewrite a path inside a fenced block or code span.
    code = re.compile(r"^```[^\n]*\n[\s\S]*?^```[ \t]*$|`[^`\n]+`", re.M)
    def outside_code(text, rewrite):
        pieces, cursor = [], 0
        for span in code.finditer(text):
            pieces += [rewrite(text[cursor:span.start()]), span.group(0)]
            cursor = span.end()
        return "".join(pieces + [rewrite(text[cursor:])])
    for note in vault.rglob("*.md"):
        note_rel = note.relative_to(vault).as_posix()
        if note_rel == os.environ.get("MOCK_SKIP_HEAL"):
            continue
        text = note.read_text(encoding="utf-8")
        def wiki(match):
            inner = match.group(1)
            locator, marker, alias = inner.partition("|")
            path, anchor_mark, anchor = locator.partition("#")
            normalised = unquote(path).removeprefix("/")
            if normalised.lower().endswith(".md"):
                normalised = normalised[:-3]
            if normalised != old_no_ext:
                return match.group(0)
            suffix = (anchor_mark + anchor if anchor_mark else "") + (marker + alias if marker else "")
            return "[[" + new_no_ext + suffix + "]]"
        updated = outside_code(text, lambda part: re.sub(r"\[\[([^\]]+)\]\]", wiki, part))
        def markdown(match):
            raw = match.group(1)
            token = re.match(r"(\S+)(.*)", raw, re.DOTALL)
            target, suffix = token.group(1), token.group(2)
            parsed = urlsplit(target)
            resolved = posixpath.normpath(
                posixpath.join(posixpath.dirname(note_rel), unquote(parsed.path))
            )
            if resolved != source_rel:
                return match.group(0)
            replacement = quote(
                posixpath.relpath(destination_rel, posixpath.dirname(note_rel) or "."),
                safe="/.",
            )
            if parsed.query:
                replacement += "?" + parsed.query
            if parsed.fragment:
                replacement += "#" + parsed.fragment
            return "](" + replacement + suffix + ")"
        updated = outside_code(updated, lambda part: re.sub(r"\]\(([^)]+)\)", markdown, part))
        if updated != text:
            note.write_text(updated, encoding="utf-8")
    raise SystemExit(0)
raise SystemExit(2)
"""


class LockedEditMoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        (self.vault / "Old").mkdir()
        (self.vault / "New").mkdir()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.obsidian = self.bin_dir / "obsidian"
        self.obsidian.write_text(textwrap.dedent(MOCK_OBSIDIAN), encoding="utf-8")
        self.obsidian.chmod(0o755)
        self.config = self.root / "config"
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def environment(self, **extra: str) -> dict[str, str]:
        environment = isolate_session(
            os.environ.copy(), self.root / "config", "locked-edit-move-test"
        )
        environment.update(
            {
                "VAULT_PATH": str(self.vault),
                "XDG_RUNTIME_DIR": str(self.runtime),
                "OBSIDIAN_CLI": str(self.obsidian),
                "CLAUDE_CONFIG_DIR": str(self.config),
                "OPENCAIRN_SESSION_ID": "locked-move-test",
                "LOCKED_EDIT_MOVE_TIMEOUT_SECONDS": "1",
                "LOCKED_EDIT_OBSIDIAN_CALL_TIMEOUT_SECONDS": "1",
            }
        )
        environment.update(extra)
        return environment

    @staticmethod
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def run_move(
        self,
        source: Path,
        destination: Path,
        expected: str | None = None,
        mode: str = "--move",
        **env: str,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                str(SCRIPT),
                str(source),
                mode,
                str(destination),
                expected or self.digest(source),
            ],
            check=False,
            capture_output=True,
            text=True,
            env=self.environment(**env),
        )

    def test_version_success_cannot_authorise_a_different_vault(self):
        source = self.vault / "Old" / "Capture.md"
        destination = self.vault / "New" / "Capture.md"
        source.write_text("keep me\n", encoding="utf-8")
        other = self.root / "other"
        other.mkdir()
        result = self.run_move(source, destination, MOCK_ACTIVE_VAULT=str(other))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("active vault does not match", result.stderr)
        self.assertEqual(source.read_text(encoding="utf-8"), "keep me\n")
        self.assertFalse(destination.exists())
        result = self.run_move(source, destination, MOCK_ACTIVE_VAULT=str(self.vault))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(destination.read_text(encoding="utf-8"), "keep me\n")
        self.assertFalse(source.exists())

    def test_relative_source_and_destination_resolve_from_vault(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        reference = self.vault / "Reference.md"
        reference.write_text("[[Old/Incident]]\n", encoding="utf-8")
        result = self.run_move(Path("Old/Incident.md"), Path("New/Incident.md"), self.digest(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(source.exists())
        self.assertEqual((self.vault / "New/Incident.md").read_text(), "source\n")
        self.assertEqual(reference.read_text(), "[[New/Incident]]\n")

    def test_relative_move_source_and_destination_cannot_escape(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        outside = self.root / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        for start, end, digest in (
            (Path("../outside.md"), Path("New/Incident.md"), self.digest(outside)),
            (Path("Old/Incident.md"), Path("../escaped.md"), self.digest(source)),
        ):
            with self.subTest(start=start, end=end):
                result = self.run_move(start, end, digest)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(source.read_text(), "source\n")
                self.assertEqual(outside.read_text(), "outside\n")
                self.assertFalse((self.root / "escaped.md").exists())
                self.assertFalse((self.vault / "New/Incident.md").exists())

    def test_relative_symlink_source_is_still_refused(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        alias = self.vault / "Alias.md"
        try:
            alias.symlink_to(source)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        result = self.run_move(Path("Alias.md"), Path("New/Incident.md"), self.digest(source))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("must not be a symbolic link", result.stderr)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(source.read_text(), "source\n")

    def test_moves_with_hash_and_heals_path_qualified_links(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("incident body\n", encoding="utf-8")
        original_hash = self.digest(source)
        reference = self.vault / "Reference.md"
        reference.write_text(
            "[[Old/Incident]]\n[incident](Old/Incident.md)\n", encoding="utf-8"
        )

        result = self.run_move(source, destination)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(source.exists())
        self.assertTrue(destination.exists())
        self.assertEqual(self.digest(destination), original_hash)
        self.assertEqual(
            reference.read_text(encoding="utf-8"),
            "[[New/Incident]]\n[incident](New/Incident.md)\n",
        )

    def test_heals_encoded_wikilinks_and_relative_markdown_links(self) -> None:
        source = self.vault / "Old" / "My Incident.md"
        destination = self.vault / "New" / "My Incident.md"
        source.write_text("incident body\n", encoding="utf-8")
        notes = self.vault / "Notes"
        notes.mkdir()
        reference = notes / "Reference.md"
        reference.write_text(
            "[[Old/My%20Incident#Heading|case]]\n"
            "[case](../Old/My%20Incident.md#Heading)\n",
            encoding="utf-8",
        )

        result = self.run_move(source, destination)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            reference.read_text(encoding="utf-8"),
            "[[New/My Incident#Heading|case]]\n"
            "[case](../New/My%20Incident.md#Heading)\n",
        )

    def test_refuses_destination_collision(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        destination.write_text("destination\n", encoding="utf-8")

        result = self.run_move(source, destination)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(source.read_text(encoding="utf-8"), "source\n")
        self.assertEqual(destination.read_text(encoding="utf-8"), "destination\n")

    def test_retries_an_intermittently_empty_cli_probe(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        marker = self.root / "empty-help-observed"

        result = self.run_move(source, destination, MOCK_EMPTY_HELP_ONCE=str(marker))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists())
        self.assertFalse(source.exists())
        self.assertTrue(destination.exists())

    def test_socket_blank_retry_allows_verified_fixture_move(self) -> None:
        # AF_UNIX limits include the full path; macOS's default TMPDIR is long.
        socket_runtime = tempfile.TemporaryDirectory(dir=os.path.realpath("/tmp"))
        self.addCleanup(socket_runtime.cleanup)
        self.runtime = Path(socket_runtime.name)
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n")
        reference = self.vault / "Reference.md"
        reference.write_text("[[Old/Incident]]\n")
        environment = self.environment()

        def response(request, index):
            if index == 0:
                return b""
            # The endpoint simulates the app using the established fixture;
            # this is a real socket transport test, not live Obsidian healing.
            result = subprocess.run([str(self.obsidian), *request["argv"]],
                                    env=environment, capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout or b"Moved\n"

        with SocketEndpoint(self.runtime, response) as endpoint:
            result = self.run_move(source, destination, OBSIDIAN_CLI=str(CLIENT))
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = [json.loads(raw)["argv"] for raw in endpoint.requests]
        self.assertEqual(commands[:2], [["help", "move"], ["help", "move"]])
        self.assertEqual(commands[2:4], [["version"], ["vault", "info=path"]])
        self.assertEqual(commands[4], ["move", "path=Old/Incident.md", "to=New/Incident.md"])
        self.assertEqual(len(commands), 5)
        self.assertFalse(source.exists())
        self.assertEqual(destination.read_text(), "source\n")
        self.assertEqual(reference.read_text(), "[[New/Incident]]\n")
        self.assertTrue(self.move_receipts()[0]["complete"])

    def test_times_out_and_retries_a_hung_cli_probe(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        marker = self.root / "hung-help-observed"

        result = self.run_move(source, destination, MOCK_HANG_HELP_ONCE=str(marker))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists())
        self.assertFalse(source.exists())
        self.assertTrue(destination.exists())

    def test_retries_whitespace_only_supported_help_response(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n")
        calls = self.root / "help-calls"
        result = self.run_move(source, destination,
            MOCK_WHITESPACE_HELP_ONCE=str(self.root / "blank-once"), MOCK_HELP_CALLS=str(calls))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 2)
        self.assertFalse(source.exists())
        self.assertEqual(destination.read_text(), "source\n")

    def test_blank_help_exhausts_bounded_retries_without_moving(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n")
        calls = self.root / "help-calls"
        result = self.run_move(source, destination, MOCK_HELP_MODE="empty", MOCK_HELP_CALLS=str(calls))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls.read_text().splitlines()), 3)
        self.assertEqual(source.read_text(), "source\n")
        self.assertFalse(destination.exists())

    def test_error_with_help_parameters_never_authorises_move(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n")
        for mode in ("error-nonzero", "error-zero", "stderr-error-zero",
                     "nonzero-supported", "permission", "connection"):
            with self.subTest(mode=mode):
                source.write_text("source\n")
                destination.unlink(missing_ok=True)
                calls = self.root / "help-calls"
                calls.write_text("")
                result = self.run_move(source, destination, MOCK_HELP_MODE=mode,
                                       MOCK_HELP_CALLS=str(calls))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls.read_text().splitlines(), ["help move"])
                self.assertEqual(source.read_text(), "source\n")
                self.assertFalse(destination.exists())

    def test_refuses_stale_source_hash(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("current\n", encoding="utf-8")

        result = self.run_move(source, destination, "0" * 64)

        self.assertEqual(result.returncode, 2)
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())

    def test_refuses_source_and_destination_path_escapes(self) -> None:
        outside = self.root / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        inside = self.vault / "Old" / "Incident.md"
        inside.write_text("inside\n", encoding="utf-8")

        source_escape = self.run_move(outside, self.vault / "New" / "Outside.md")
        destination_escape = self.run_move(inside, self.root / "escaped.md")

        self.assertNotEqual(source_escape.returncode, 0)
        self.assertNotEqual(destination_escape.returncode, 0)
        self.assertTrue(outside.exists())
        self.assertTrue(inside.exists())
        self.assertFalse((self.root / "escaped.md").exists())

    def test_refuses_missing_obsidian_cli(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")

        result = self.run_move(
            source, destination, OBSIDIAN_CLI=str(self.root / "missing-obsidian")
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())

    def test_refuses_incomplete_move(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")

        result = self.run_move(source, destination, MOCK_MOVE_BEHAVIOUR="copy-only")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(source.exists())
        self.assertTrue(destination.exists())

    def test_invalid_settle_timeout_is_refused_before_the_move(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")

        for value in ("90", "abc"):
            result = self.run_move(source, destination, LOCKED_EDIT_MOVE_TIMEOUT_SECONDS=value)

            self.assertEqual(result.returncode, 1)
            self.assertIn("LOCKED_EDIT_MOVE_TIMEOUT_SECONDS", result.stderr)
            self.assertTrue(source.exists())
            self.assertFalse(destination.exists())

    def test_self_link_beside_a_link_to_a_sibling_sharing_the_prefix(self) -> None:
        source = self.vault / "Old" / "Plan.md"
        destination = self.vault / "New" / "Plan.md"
        source.write_text(
            "[[Old/Plan]] [[Old/Plan#Top]] [[Old/Plan|this]] [[Old/Plan\\|cell]]\n"
            "[[Old/Plan B]] [[Old/Plan.md notes]] [[Old/Plan/Part]]\n",
            encoding="utf-8",
        )
        # The mock heals no escaped pipe, so write the bytes Obsidian leaves.
        healed = (
            "[[New/Plan]] [[New/Plan#Top]] [[New/Plan|this]] [[New/Plan\\|cell]]\n"
            "[[Old/Plan B]] [[Old/Plan.md notes]] [[Old/Plan/Part]]\n"
        )
        self.obsidian.write_text(
            self.obsidian.read_text(encoding="utf-8").replace(
                "    os.replace(source, destination)\n",
                "    source.unlink()\n"
                f"    destination.write_text({healed!r}, encoding='utf-8')\n",
            ),
            encoding="utf-8",
        )

        result = self.run_move(source, destination)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(destination.read_text(encoding="utf-8"), healed)

    def test_refuses_complete_move_with_an_unhealed_old_path_link(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        reference = self.vault / "Reference.md"
        reference.write_text("[[Old/Incident]]\n", encoding="utf-8")

        result = self.run_move(source, destination, MOCK_MOVE_BEHAVIOUR="complete-no-heal")

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(source.exists())
        self.assertTrue(destination.exists())
        self.assertIn("Old path-qualified links remain", result.stderr)

    def move_receipts(self) -> list[dict]:
        root = self.config / ".session-state" / "locked-move-test.project-move-receipts"
        if not root.is_dir():
            return []
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(root.iterdir())]

    def assert_heal_verifiable(self, receipt: dict, note: Path) -> None:
        """Run the park verifier's own move-heal check against a receipt row."""
        spec = importlib.util.spec_from_file_location("park_review", PARK_REVIEW)
        assert spec is not None and spec.loader is not None
        park_review = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(park_review)
        vault = self.vault.resolve()
        rows = [
            item for item in receipt["affected_files"]
            if item["path"] == note.relative_to(self.vault).as_posix()
        ]
        self.assertEqual(len(rows), 1, receipt)
        proof = {
            **rows[0],
            "destination": receipt["destination"],
            "source_locator": receipt["source_locator"],
            "destination_locator": receipt["destination_locator"],
        }
        verdict = park_review.verify_move_heal(note.resolve(), vault, proof)
        self.assertTrue(verdict["ok"], verdict["failures"])

    def test_complete_move_receipt_is_marked_complete(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        reference = self.vault / "Reference.md"
        reference.write_text("[[Old/Incident]]\n", encoding="utf-8")

        result = self.run_move(source, destination)

        self.assertEqual(result.returncode, 0, result.stderr)
        receipts = self.move_receipts()
        self.assertEqual(len(receipts), 1)
        self.assertIs(receipts[0]["complete"], True)
        self.assertNotIn("postcheck", receipts[0])
        self.assert_heal_verifiable(receipts[0], reference)

    def test_unhealed_link_keeps_a_partial_receipt_for_the_links_that_healed(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        healed = self.vault / "Healed.md"
        healed.write_text("see [[Old/Incident]]\n", encoding="utf-8")
        stale = self.vault / "Stale.md"
        stale.write_text("intro\nsee [[Old/Incident|case]]\n", encoding="utf-8")

        result = self.run_move(source, destination, MOCK_SKIP_HEAL="Stale.md")

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Old path-qualified links remain", result.stderr)
        self.assertIn("Partial move receipt:", result.stderr)
        self.assertNotIn("Locked move applied", result.stdout)
        self.assertEqual(healed.read_text(encoding="utf-8"), "see [[New/Incident]]\n")
        receipts = self.move_receipts()
        self.assertEqual(len(receipts), 1)
        receipt = receipts[0]
        self.assertEqual(receipt["schema"], 2)
        self.assertIs(receipt["complete"], False)
        self.assertEqual(receipt["postcheck"]["reason"], "old-links-remain")
        self.assertEqual(receipt["postcheck"]["remaining_links"], ["Stale.md:2"])
        self.assertEqual([item["path"] for item in receipt["affected_files"]], ["Healed.md"])
        self.assertEqual(receipt["unverified_files"], ["Stale.md"])
        self.assert_heal_verifiable(receipt, healed)
        ledger = (self.config / ".session-state" / "locked-move-test.tsv").read_text(
            encoding="utf-8"
        )
        self.assertIn("\tlocked-move-source\t", ledger)
        self.assertIn("\tlocked-move-destination\t", ledger)
        self.assertIn("\tobsidian-link-heal\t%s\t" % healed.resolve(), ledger)

    def test_code_mention_of_old_path_is_reported_not_counted_as_a_link(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        log = self.vault / "Log.md"
        log.write_text(
            "moved from `[[Old/Incident]]` last year\n"
            "```\n[[Old/Incident]]\n[case](Old/Incident.md)\n```\n",
            encoding="utf-8",
        )
        before = log.read_bytes()

        result = self.run_move(source, destination, MOCK_SKIP_HEAL="Log.md")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Old path-qualified links remain", result.stderr)
        self.assertIn("Old path in code (not links):\nLog.md:1\n", result.stderr)
        self.assertEqual(log.read_bytes(), before)
        receipts = self.move_receipts()
        self.assertEqual(len(receipts), 1)
        self.assertIs(receipts[0]["complete"], True)
        self.assertNotIn("postcheck", receipts[0])
        self.assertEqual(receipts[0]["code_mentions"], ["Log.md:1", "Log.md:3", "Log.md:4"])
        self.assertEqual(receipts[0]["affected_files"], [])
        self.assertEqual(receipts[0]["unverified_files"], [])

    def test_live_link_beside_a_code_mention_heals_verifiably(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        log = self.vault / "Log.md"
        log.write_text("see [[Old/Incident]]\nformerly `[[Old/Incident]]`\n", encoding="utf-8")

        result = self.run_move(source, destination)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            log.read_text(encoding="utf-8"),
            "see [[New/Incident]]\nformerly `[[Old/Incident]]`\n",
        )
        receipt = self.move_receipts()[0]
        self.assertIs(receipt["complete"], True)
        self.assertEqual(receipt["code_mentions"], ["Log.md:2"])
        self.assertEqual(receipt["unverified_files"], [])
        self.assertEqual([item["healed_links"] for item in receipt["affected_files"]], [1])
        self.assert_heal_verifiable(receipt, log)

    def test_code_mask_runs_only_on_notes_that_can_carry_the_source_stem(self) -> None:
        # Trace every mask_code call in the script's Python helpers, without
        # touching the script, via a sitecustomize profile hook.
        hook = self.root / "hook"
        hook.mkdir()
        trace = self.root / "mask-trace.jsonl"
        (hook / "sitecustomize.py").write_text(
            textwrap.dedent(
                """
                import json, os, sys
                _trace = os.environ.get("MASK_TRACE")
                def _profile(frame, event, arg):
                    if event == "call" and frame.f_code.co_name == "mask_code":
                        with open(_trace, "a", encoding="utf-8") as handle:
                            handle.write(json.dumps(frame.f_locals.get("text")) + "\\n")
                if _trace:
                    sys.setprofile(_profile)
                """
            ),
            encoding="utf-8",
        )
        source = self.vault / "Old" / "My Incident.md"
        destination = self.vault / "New" / "My Incident.md"
        source.write_text("source\n", encoding="utf-8")
        encoded = self.vault / "Encoded.md"
        encoded.write_text("[[Old/My%20Incident]]\n", encoding="utf-8")
        unrelated = self.vault / "Unrelated.md"
        unrelated.write_text("[[Old/Other]]\n[other](Old/Other.md)\n", encoding="utf-8")

        result = self.run_move(
            source,
            destination,
            MASK_TRACE=str(trace),
            PYTHONPATH=str(hook),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(encoded.read_text(encoding="utf-8"), "[[New/My Incident]]\n")
        masked = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        self.assertIn("[[Old/My%20Incident]]\n", masked)
        self.assertNotIn(unrelated.read_text(encoding="utf-8"), masked)
        receipt = self.move_receipts()[0]
        self.assertIs(receipt["complete"], True)
        self.assertEqual([item["path"] for item in receipt["affected_files"]], ["Encoded.md"])

    def test_altered_destination_keeps_a_partial_receipt_for_healed_links(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")
        reference = self.vault / "Reference.md"
        reference.write_text("[[Old/Incident]]\n", encoding="utf-8")

        result = self.run_move(source, destination, MOCK_MOVE_BEHAVIOUR="complete-altered")

        self.assertEqual(result.returncode, 1, result.stderr)
        receipts = self.move_receipts()
        self.assertEqual(len(receipts), 1)
        self.assertIs(receipts[0]["complete"], False)
        self.assertEqual(receipts[0]["postcheck"]["reason"], "destination-content-mismatch")
        self.assertEqual(receipts[0]["content_sha256"], self.digest(destination))
        self.assertNotEqual(receipts[0]["content_sha256"], receipts[0]["source_sha256"])
        self.assert_heal_verifiable(receipts[0], reference)

    def test_move_that_never_landed_writes_no_receipt(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination = self.vault / "New" / "Incident.md"
        source.write_text("source\n", encoding="utf-8")

        result = self.run_move(source, destination, MOCK_MOVE_BEHAVIOUR="copy-only")

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.move_receipts(), [])

    def test_mkdir_move_preserves_exactly_the_preexisting_locks(self):
        # No flock. Advance the deadline after one retry without a ten-second wait.
        for name in ("bash", "python3", "dirname", "basename", "mktemp", "cat",
                     "mkdir", "rmdir", "rm", "tr", "sed"):
            (self.bin_dir / name).symlink_to(shutil.which(name))
        for name, body in {
            "date": 'if [ -f "$TMPDIR/tick" ]; then echo 20; else echo 0; fi',
            "sleep": ': > "$TMPDIR/tick"',
        }.items():
            command = self.bin_dir / name
            command.write_text("#!/bin/bash\n" + body + "\n")
            command.chmod(0o755)

        for mask in range(4):
            with self.subTest(mask=mask), tempfile.TemporaryDirectory(dir=self.root) as tmp:
                source = self.vault / "Old" / f"Case{mask}.md"
                destination = self.vault / "New" / source.name
                source.write_text("original\n")
                locks = [p.with_name(f".{p.name}.lock.d") for p in (source, destination)]
                held = {path for i, path in enumerate(locks) if mask & (1 << i)}
                for path in held:
                    path.mkdir()
                result = self.run_move(source, destination, PATH=str(self.bin_dir), TMPDIR=tmp)
                self.assertEqual(result.returncode, int(bool(held)), result.stderr)
                if held:
                    self.assertIn("Failed to acquire lock", result.stderr)
                self.assertEqual({p for p in locks if p.exists()}, held)
                self.assertEqual(source.exists(), bool(held))
                self.assertEqual(destination.exists(), not held)
                self.assertEqual((source if held else destination).read_text(), "original\n")
                self.assertEqual(list(Path(tmp).glob("locked-edit-*")), [])

    def test_concurrent_moves_serialize_on_the_source_lock(self) -> None:
        source = self.vault / "Old" / "Incident.md"
        destination_a = self.vault / "New" / "Incident A.md"
        destination_b = self.vault / "New" / "Incident B.md"
        source.write_text("source\n", encoding="utf-8")
        expected = self.digest(source)
        environment = self.environment(MOCK_DELAY="0.5")

        command_a = [str(SCRIPT), str(source), "--move", str(destination_a), expected]
        command_b = [str(SCRIPT), str(source), "--move", str(destination_b), expected]
        first = subprocess.Popen(
            command_a, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment
        )
        time.sleep(0.1)
        second = subprocess.Popen(
            command_b, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment
        )
        first_stdout, first_stderr = first.communicate(timeout=10)
        second_stdout, second_stderr = second.communicate(timeout=10)

        outcomes = sorted([first.returncode, second.returncode])
        self.assertEqual(outcomes, [0, 2], (first_stderr, second_stderr))
        self.assertFalse(source.exists())
        self.assertEqual(sum(path.exists() for path in (destination_a, destination_b)), 1)
        self.assertTrue(first_stdout or second_stdout)


if __name__ == "__main__":
    unittest.main()
