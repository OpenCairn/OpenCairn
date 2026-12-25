#!/usr/bin/env python3
"""Send CLI commands to the Obsidian app over its command socket.

The established Unix command socket uses newline-delimited JSON with argv,
TTY=false and cwd. This sender supports AF_UNIX systems; it does not grant
socket permissions. The socket lives under XDG_RUNTIME_DIR (home-directory
fallback matches the existing client). Commands never run the Electron CLI.

No arguments or an obsidian:// URI delegates to OBSIDIAN_DESKTOP, an executable
launcher path, or obsidian-desktop on PATH. The launcher owns desktop flags.
When a command finds no app (socket missing or refusing), the sender starts
that launcher detached and waits until a `version` probe answers (the socket
opens before commands register), like the official CLI's first-command
launch. A refused permission never launches. Set
OBSIDIAN_CLI_NO_LAUNCH=1 to fail instead. OBSIDIAN_CLI_LAUNCH_TIMEOUT_SECONDS
bounds the wait (default 60, max 120); a launch marker in the runtime
directory stops repeated calls inside that window from launching again.
OBSIDIAN_CLI_SOCKET_TIMEOUT_SECONDS bounds a call once the app answers
(default/max 30s); a launch adds its own wait.
Raw response bytes are preserved. Empty/whitespace replies exit EX_TEMPFAIL (75)
so read-only probes can retry them; command/connection errors exit 1. Mutating
commands must still use the vault's locking wrapper and postchecks.
"""
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

EMPTY_RESPONSE = "Obsidian returned an empty response; command success is unverified."


def desktop_launcher():
    return os.environ.get("OBSIDIAN_DESKTOP") or shutil.which("obsidian-desktop")


def bounded_seconds(name, default, maximum):
    value = float(os.environ.get(name, str(default)))
    if not math.isfinite(value) or not 0 < value <= maximum:
        raise ValueError(f"{name} must be greater than 0 and at most {maximum:g}.")
    return value


def launch_and_wait(path, runtime):
    """Start the desktop launcher once per window, then wait for the socket."""
    if os.environ.get("OBSIDIAN_CLI_NO_LAUNCH") == "1":
        return None, f"Obsidian CLI connection failed ({path}): the app is not running and OBSIDIAN_CLI_NO_LAUNCH=1."
    desktop = desktop_launcher()
    if not desktop:
        return None, f"Obsidian CLI connection failed ({path}): the app is not running and no desktop launcher is configured (OBSIDIAN_DESKTOP or obsidian-desktop on PATH)."
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None, f"Obsidian CLI connection failed ({path}): the app is not running and no graphical display is available to start it."
    try:
        wait = bounded_seconds("OBSIDIAN_CLI_LAUNCH_TIMEOUT_SECONDS", 60, 120)
    except ValueError as error:
        return None, str(error)
    marker = Path(runtime) / ".obsidian-cli-launch"
    try:
        recent = time.time() - marker.stat().st_mtime < wait
    except OSError:
        recent = False
    if not recent:
        try:
            subprocess.Popen([desktop], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True, cwd=str(Path.home()))
        except OSError as error:
            return None, f"Obsidian desktop launcher failed: {error}"
        try:
            marker.touch()
        except OSError:
            pass  # without the marker a retry may launch again; the app is single-instance
        print(f"Obsidian was not running; started it with {desktop}.", file=sys.stderr)
    # The socket opens before the app has registered its commands, so wait
    # until a core command answers before handing over the real one.
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.5)
        try:
            reply = exchange(path, ["version"], 2)
        except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError, TimeoutError):
            continue  # still starting up
        except OSError as error:
            return None, f"Obsidian CLI connection failed after launch ({path}): {error}"
        if reply.strip() and not reply.lstrip().startswith(b"Error:"):
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connection.settimeout(2)
                connection.connect(path)
            except OSError as error:
                connection.close()
                return None, f"Obsidian CLI connection failed after launch ({path}): {error}"
            return connection, None
    return None, f"Obsidian CLI connection failed ({path}): the app did not answer commands within {wait:g}s of launch."


def exchange(path, argv, timeout):
    """One request on a fresh connection; returns the raw reply bytes."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(path)
        connection.sendall((json.dumps({"argv": argv, "tty": False, "cwd": os.getcwd()}) + "\n").encode())
        chunks = []
        while True:
            chunk = connection.recv(65536)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)


def main(args):
    if not args or args[0].startswith("obsidian://"):
        desktop = desktop_launcher()
        if not desktop:
            print("Obsidian desktop launcher is unavailable; configure OBSIDIAN_DESKTOP or obsidian-desktop on PATH.", file=sys.stderr)
            return 1
        try:
            os.execv(desktop, [desktop, *args])
        except OSError as error:
            print(f"Obsidian desktop launcher failed: {error}", file=sys.stderr)
            return 1

    if not hasattr(socket, "AF_UNIX"):
        print("Obsidian command-socket sender requires AF_UNIX; this platform is unsupported.", file=sys.stderr)
        return 1
    if args == ["--help"]:
        args = ["help"]
    try:
        timeout = float(os.environ.get("OBSIDIAN_CLI_SOCKET_TIMEOUT_SECONDS", "30"))
        if not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError
    except ValueError:
        print("OBSIDIAN_CLI_SOCKET_TIMEOUT_SECONDS must be greater than 0 and at most 30.", file=sys.stderr)
        return 1
    runtime = os.environ.get("XDG_RUNTIME_DIR") or str(Path.home())
    path = str(Path(runtime) / ".obsidian-cli.sock")
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.settimeout(timeout)
        connection.connect(path)
    except (FileNotFoundError, ConnectionRefusedError):
        connection.close()
        connection, problem = launch_and_wait(path, runtime)
        if connection is None:
            print(problem, file=sys.stderr)
            return 1
    except OSError as error:
        connection.close()
        print(f"Obsidian CLI connection failed ({path}): {error}. Open Obsidian on the desktop and retry.", file=sys.stderr)
        return 1
    try:
        deadline = time.monotonic() + timeout
        with connection:
            request = {"argv": args, "tty": False, "cwd": os.getcwd()}
            connection.settimeout(max(0.001, deadline - time.monotonic()))
            connection.sendall((json.dumps(request) + "\n").encode())
            chunks = []
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("command response timed out")
                connection.settimeout(remaining)
                chunk = connection.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
    except OSError as error:
        print(f"Obsidian CLI connection failed ({path}): {error}. Open Obsidian on the desktop and retry.", file=sys.stderr)
        return 1
    output = b"".join(chunks)
    sys.stdout.buffer.write(output)
    sys.stdout.buffer.flush()
    if not output.strip():
        print(EMPTY_RESPONSE, file=sys.stderr)
        return 75
    lines = output.strip().splitlines()
    # The protocol has no status, so an error line anywhere fails the command. Reads and
    # searches print note text, which may hold such a line: there only the first line counts.
    command = next((arg for arg in args if "=" not in arg), "").split(":")
    if command[-1] == "read" or command[0] == "search":
        lines = lines[:1]
    if any(line.lstrip().startswith((b"Error:", b"Command line interface is not enabled")) for line in lines):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
