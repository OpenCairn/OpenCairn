"""Offline instruction and evidence checks. See archive_article_cases.md for judgement calls."""

import re
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLAUDE = ROOT / ".claude/commands/archive-article.md"
CODEX = ROOT / "codex/skills/archive-article/SKILL.md"

# Synthetic Markdown. Folder names deliberately don't tell the full story.
NOTES = {
    "04 Areas/Systems/Storage/Levels.md": "# Level budgets\nLimit compaction costs.\nByteworks | Circuit Log",
    "04 Areas/Systems/Storage/Runs.md": "# Merge runs\nBound compaction pauses.",
    "04 Areas/Systems/Streams/Credits.md": "# Credits\nBackpressure for slow readers.",
    "04 Areas/Systems/Streams/Queues.md": "# Queue limits\nBackpressure across stages.",
    "04 Areas/Systems/Articles/Style.md": "# Index\nHouse style for headings.",
    "03 Projects/Reading.md": "# Reading list\n- 10.0000/example.levels",
    "06 Archive/Old/Merge.md": (
        "# Reduce merge stalls\n\nUse a separate write budget.\n\n"
        "## Source\nMerge stalls, 10.0000/example.levels, https://circuit.invalid/stalls"
    ),
}


class CollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name)
        for name, body in NOTES.items():
            path = self.vault / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        self.areas = self.vault / "04 Areas"

    def hits(self, root, literal):
        return {
            path for path in root.rglob("*.md")
            if literal in path.read_text(encoding="utf-8")
        }

    def folders(self, term):
        return {p.parent.relative_to(self.areas).as_posix() for p in self.hits(self.areas, term)}

    def test_competing_siblings(self):
        self.assertEqual(self.folders("Byteworks | Circuit Log"), {"Systems/Storage"})
        self.assertEqual(self.folders("compaction"), {"Systems/Storage"})
        self.assertEqual(self.folders("Backpressure"), {"Systems/Streams"})
        self.assertFalse((self.areas / "Systems/Indexes").exists())

    def test_evidence_follows_note_contents(self):
        term = "Backpressure"
        self.assertEqual(self.folders(term), {"Systems/Streams"})
        note = self.areas / "Systems/Storage/Runs.md"
        original = note.read_text(encoding="utf-8")
        note.write_text(original + "\nBackpressure during merges.", encoding="utf-8")
        self.assertEqual(self.folders(term), {"Systems/Streams", "Systems/Storage"})

    def test_identifier_hits_outside_the_proposed_area(self):
        archive = self.vault / "06 Archive/Old/Merge.md"
        mention = self.vault / "03 Projects/Reading.md"
        self.assertEqual(self.hits(self.vault, "10.0000/example.levels"), {archive, mention})
        self.assertEqual(self.hits(self.vault, "https://circuit.invalid/stalls"), {archive})
        self.assertIn("## Source", archive.read_text(encoding="utf-8"))
        self.assertIn("# Reading list", mention.read_text(encoding="utf-8"))


def phase(text, number):
    headings = re.compile(r"^#{2,3} Phases? (\d+)\b.*$", re.MULTILINE)
    sections = list(headings.finditer(text))
    (start,) = [h for h in sections if int(h[1]) == number]
    end = sections[sections.index(start) + 1]
    return " ".join(text[start.end():end.start()].split())


class InstructionTests(unittest.TestCase):
    """Locate guard wording within each phase. This does not run an agent."""

    def test_scope_and_consent(self):
        for path in (CLAUDE, CODEX):
            body = phase(path.read_text(encoding="utf-8"), 3)
            for guard in (
                "Use the user's latest explicit destination that covers this article",
                "including a decision made this session for the whole story or series",
                "Approval for one article ends there.",
                "A matching author or venue can guide a proposal but never grants consent.",
                "Do not ask again about a settled destination.",
                "If the folder is missing, ask before creating it unless the user requested creation.",
                "Ask only about unresolved choices",
                "Do not write the note until the destination is specified or confirmed.",
                "Combine pending questions and wait for the answer before writing.",
            ):
                with self.subTest(path=path.name, guard=guard):
                    self.assertIn(guard, body)

    def test_location_does_not_settle_identity_or_series(self):
        for path in (CLAUDE, CODEX):
            with self.subTest(path=path.name):
                body = phase(path.read_text(encoding="utf-8"), 3)
                self.assertIn(
                    "Even with a settled destination, confirm a description-only article's identity",
                    body,
                )
                self.assertIn("one note vs one per part) when applicable and still undecided", body)
                self.assertIn("04 Areas/", body)
                self.assertIn("If the destination is open, offer your recommended path", body)
                self.assertIn("cluster alternative", body)
                self.assertIn("confirm or name a different location", body)
                inspection = "read 1–3 candidate notes" if path == CLAUDE else "read promising notes"
                self.assertIn(inspection, body)

    def test_source_order_and_full_series(self):
        for path, paste, fresh in (
            (CLAUDE, "text the user explicitly provided", "a fresh scrape"),
            (CODEX, "explicit paste or correction", "a fresh fetch"),
        ):
            with self.subTest(path=path.name):
                body = phase(path.read_text(encoding="utf-8"), 1)
                reuse = body.index("content already fetched this session")
                self.assertLess(body.index(paste), reuse)
                self.assertLess(reuse, body.index(fresh))
                self.assertIn("fetch every part and synthesise from the full text", body)
                self.assertIn("write nothing until both are confirmed", body)

    def test_duplicate_checks(self):
        for path, literal, timing, decision in (
            (CLAUDE, "fixed strings, vault-wide", "run the DOI check first", "update it or skip"),
            (CODEX, "literal strings across the vault", "before the location question", "update or skip"),
        ):
            with self.subTest(path=path.name):
                body = phase(path.read_text(encoding="utf-8"), 4)
                for guard in (
                    "DOI", "URL", literal, timing, "distinctive title",
                    "reading list", "mention", decision,
                ):
                    self.assertIn(guard, body)
