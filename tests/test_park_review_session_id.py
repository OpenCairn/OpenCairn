"""park-review.py resolves the session ID in the same order as lib-session.sh."""
import importlib.util
import os
from pathlib import Path
from unittest import mock

HELPER = Path(__file__).parents[1] / "codex/skills/park/scripts/park-review.py"
SPEC = importlib.util.spec_from_file_location("park_review_session_id", HELPER)
assert SPEC is not None and SPEC.loader is not None
park_review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(park_review)

NAMES = ("OPENCAIRN_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")


def resolve(**env):
    clean = {k: v for k, v in os.environ.items() if k not in NAMES}
    with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
        return park_review.session_id(None)


def test_antigravity_conversation_is_the_last_fallback():
    assert resolve(ANTIGRAVITY_CONVERSATION_ID="ag-fixture") == "ag-fixture"


def test_earlier_harness_ids_outrank_antigravity():
    for name in NAMES[:3]:
        assert resolve(**{name: "first-fixture", "ANTIGRAVITY_CONVERSATION_ID": "ag-fixture"}) == "first-fixture"
