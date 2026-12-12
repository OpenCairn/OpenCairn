"""Check what a fresh checkout will run, even when core.fileMode is false."""

import shlex
import subprocess
import sys
from pathlib import Path


def main():
    scripts = Path(__file__).resolve().parents[2] / ".claude/scripts"
    entries = subprocess.check_output(
        ["git", "ls-files", "--stage", "-z", "--", "*.sh", "*.py"], cwd=scripts
    )
    failed = False
    for entry in entries.decode().rstrip("\0").split("\0"):
        if not entry:
            sys.exit("No tracked scripts found. Run this in an OpenCairn checkout.")
        metadata, path = entry.split("\t", 1)
        if "/" in path or path in {"lib-lock.sh", "lib-session.sh"}:
            continue
        if metadata.split()[0] != "100755":
            print("Set the tracked executable bit with git update-index --chmod=+x -- "
                  + shlex.quote(".claude/scripts/" + path), file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
