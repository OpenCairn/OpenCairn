import os
import select
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from contextlib import ExitStack
from itertools import product
from pathlib import Path


ROOT = Path(__file__).parents[1]
LIB_LOCK = ROOT / ".claude/scripts/lib-lock.sh"


# States: free, held by A, held by B. A failed acquire and any cleanup by
# a non-owner must preserve the owner, even after the timeout has elapsed.
def transition(owner, actor, action):
    if action == "take":
        return (actor, 0) if owner is None else (owner, 1)
    return (None if owner == actor else owner), 0


WORKER = """
source "$1" || exit 2
sleep() { :; }  # Advance the retry loop without sleeping in wall time.
while read -r action; do
    case $action in
        take) _lock "$2" "$3" ;;
        drop) _unlock ;;
    esac
    echo "$?"
done
"""


class LibLockModelTests(unittest.TestCase):
    def test_two_writer_model_mkdir(self):
        self.check_traces("mkdir")

    @unittest.skipUnless(shutil.which("flock"), "requires flock")
    def test_two_writer_model_flock(self):
        self.check_traces("flock")

    def check_traces(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("mkdir", "sed", "date", "rm", "rmdir", "stat"):
                (root / name).symlink_to(shutil.which(name))
            if mode == "flock":
                (root / "flock").symlink_to(shutil.which("flock"))
            # Symmetric writers, so start with A. Four steps include timeout
            # then cleanup, and a second cleanup after ownership changed.
            actions = list(product("AB", ("take", "drop")))
            for tail in product(actions, repeat=3):
                trace = (("A", "take"), *tail)
                with self.subTest(trace=trace):
                    self.replay(root, mode, trace)

    def replay(self, root, mode, trace):
        with tempfile.TemporaryDirectory(dir=root) as case, ExitStack() as stack:
            lock = Path(case) / "record.lock"
            directory = Path(case) / "record.lock.d"
            def held():
                if mode == "mkdir":
                    return directory.is_dir()
                with lock.open("a") as fd:
                    probe = subprocess.run(["flock", "-n", "0"], stdin=fd, timeout=5)
                    self.assertIn(probe.returncode, (0, 1))
                    return probe.returncode == 1

            timeout = "0" if mode == "flock" else "1"
            workers = {}
            for actor in "AB":
                process = stack.enter_context(subprocess.Popen(
                    ["/bin/bash", "-c", WORKER, "bash", str(LIB_LOCK), str(lock), timeout],
                    env={**os.environ, "PATH": str(root)}, text=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ))
                stack.callback(process.kill)
                workers[actor] = process
            owner = None
            for actor, action in trace:
                owner, expected = transition(owner, actor, action)
                worker = workers[actor]
                print(action, file=worker.stdin, flush=True)
                self.assertTrue(select.select([worker.stdout], [], [], 5)[0], "lock hung")
                self.assertEqual(worker.stdout.readline().strip(), str(expected))
                self.assertEqual(held(), owner is not None)
                if owner and mode == "mkdir":
                    os.utime(directory, (1, 1))
            for worker in workers.values():
                worker.stdin.close()
                self.assertEqual(worker.wait(timeout=5), 0, worker.stderr.read())
            self.assertFalse(held(), "EXIT failed to release the lock")


class LibLockFallbackTests(unittest.TestCase):
    def test_old_live_lock_is_never_reaped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            lock_file = tmp_path / "record.lock"
            lock_dir = tmp_path / "record.lock.d"
            lock_dir.mkdir()
            (lock_dir / "owner").write_text(
                f"pid={os.getpid()} host={socket.gethostname()} acquired=1\n",
                encoding="utf-8",
            )
            old = time.time() - 3600
            os.utime(lock_dir, (old, old))

            # Supply only the commands needed by the mkdir branch, deliberately
            # omitting flock so the portable fallback is exercised.
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            for command in ("mkdir", "sleep", "sed"):
                resolved = shutil.which(command)
                assert resolved is not None
                (bin_dir / command).symlink_to(resolved)

            result = subprocess.run(
                [
                    "/bin/bash",
                    "-c",
                    'source "$1"; _lock "$2" 1',
                    "bash",
                    str(LIB_LOCK),
                    str(lock_file),
                ],
                text=True,
                capture_output=True,
                env={**os.environ, "PATH": str(bin_dir)},
                timeout=4,
                check=False,
            )

            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("no automatic stale-lock removal", result.stderr)
            self.assertTrue(lock_dir.is_dir())
            self.assertTrue((lock_dir / "owner").is_file())


class LibLockUnlockTests(unittest.TestCase):
    def test_unlock_leaves_the_callers_stderr_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [
                    "/bin/bash",
                    "-c",
                    'source "$1"; _lock "$2" 5; _unlock; echo after-unlock >&2',
                    "bash",
                    str(LIB_LOCK),
                    str(Path(tmp) / "record.lock"),
                ],
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("after-unlock", result.stderr)


if __name__ == "__main__":
    unittest.main()
