import os
import subprocess
from pathlib import Path

import pytest

LIB = Path(__file__).parents[1] / ".claude/scripts/lib-session.sh"
OVERRIDE, CLAUDE, CODEX, ANTIGRAVITY = VARS = (
    "OPENCAIRN_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")


def session_id(**values):
    env = {k: v for k, v in os.environ.items() if k not in VARS}
    result = subprocess.run(["bash", "-c", 'source "$1"; _session_id', "_", str(LIB)],
                            env={**env, **values}, capture_output=True, text=True, check=True)
    return result.stdout


@pytest.mark.parametrize("name", VARS)
def test_each_harness_resolves_its_own_id(name):
    assert session_id(**{name: "only-id"}) == "only-id"


@pytest.mark.parametrize("winner", range(len(VARS)))
def test_first_set_variable_wins_when_several_harnesses_are_present(winner):
    assert session_id(**{name: name.lower() for name in VARS[winner:]}) == VARS[winner].lower()


def test_empty_variables_are_skipped():
    assert session_id(**{OVERRIDE: "", CLAUDE: "", CODEX: "", ANTIGRAVITY: "conversation"}) == "conversation"


def test_no_harness_resolves_nothing():
    assert session_id() == ""
    assert session_id(**{name: "" for name in VARS}) == ""
