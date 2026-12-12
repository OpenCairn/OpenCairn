"""Enforce shared rule 25 on local commands in fenced shell examples."""
from pathlib import Path
import re
import shlex

ROOT = Path(__file__).parents[1]
SHELL = re.compile(r"^ *(`{3,}|~{3,})(?:bash|sh|shell|zsh)[ \t]*\n(.*?)^ *\1[ \t]*$",
                   re.MULTILINE | re.DOTALL)


def bare_grep(line):
    # Tokenise quoted remote commands as one argument. Absolute paths,
    # 'command grep' and 'git grep' are distinct from a bare invocation.
    lexer = shlex.shlex(line.removesuffix("\\"), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    previous = None
    for token in lexer:
        if token == "grep" and previous in (None, "|", "|&", "||", "&&", ";", "(",
                                             "if", "then", "elif", "do", "while", "!"):
            return True
        previous = token
    return False


def test_local_shell_searches():
    violations = []
    for tree in (ROOT / ".claude/commands", ROOT / "codex/skills"):
        blocks = 0
        for path in sorted(tree.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            for match in SHELL.finditer(text):
                blocks += 1
                start = text.count("\n", 0, match.start(2)) + 1
                for number, line in enumerate(match[2].splitlines(), start):
                    if not re.search(r'\bgrep\b', line):
                        continue
                    if path.name == "_shared-rules.md" and line.strip().startswith("<(grep -rl "):
                        continue  # Section 25 compares the two engines.
                    location = f"{path.relative_to(ROOT)}:{number}"
                    try:
                        if bare_grep(line):
                            violations.append(location)
                    except ValueError as error:
                        raise AssertionError(f"{location} cannot parse search. Check shell quoting.") from error
        assert blocks, f"No shell recipes discovered in {tree}"
    assert not violations, (
        "Use rg for local searches (shared rule 25). Drop grep -E and verify match scope.\n"
        + "\n".join(violations)
    )
