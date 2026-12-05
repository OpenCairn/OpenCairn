#!/usr/bin/env python3
"""panel-despatch.py - prepare and run the CLI/API seats of a cross-model review panel.

Usage:
  panel-despatch.py probe
  panel-despatch.py prepare --brief <raw brief> [--target <file>]... [--source <file>]... [--root <dir>]...
                            [--seats claude,gemini,codex,grok]
  panel-despatch.py run <run dir> [--timeout <seconds>]
  panel-despatch.py status <run dir>

Covers a panel's first round. Later rounds reuse the run directory under -rN names and are despatched by hand.

probe    Reports which seats this machine can run and prints the panel line to announce.
prepare  Freezes the brief every seat receives, creates the run directory and baselines the targets.
         --target  a file under review: baselined, and inlined for the Grok seat. Files only.
         --source  a file the Grok seat needs but that is not under review.
         --root    the directory the CLI seats start in; later roots are added to Gemini's workspace. Default: the
                   current directory when every target is inside it, else the targets' common directory.
         With Grok in --seats the brief is the raw brief plus the inlined-source appendix (xai_client.py
         --prepare-panel); a preparation failure creates nothing and exits 2. Without Grok it is the raw brief.
run      Starts the Gemini, Codex and Grok seats named at prepare concurrently, waits for all of them, then prints
         status. A seat still running at --timeout (default 1440 s) is stopped and recorded with exit 124.
         If the caller's shell tool moves run to the background, wait for it. Seats run in their own sessions:
         if run itself is killed outright they carry on and are never given an exit status.
status   Per seat: returned, failed, running, missing or pending, with the file to read. Per target: unchanged, CHANGED or
         MISSING against the baseline.

The Claude seat is despatched by the calling harness, not here: prepare prints its one-line prompt, and its report
goes in claude.out.

Run directory files:
  brief.md            the bytes every seat receives
  packet.json         Grok packet receipt: path, sha256 and source manifest (only when Grok is seated)
  despatch.json       seats, roots and baselined targets for run and status
  baseline/           flat-named copies of the targets plus SHA256SUMS
  gemini-ro-policy.toml, gemini.model
  <seat>.out .err .exit .time   written by run; gemini.sessions holds the tail of the session list

Exit status: 0 ok; 2 usage or preparation error; 3 a seat did not return, the Codex profile check failed or a
target changed (run ignores the Claude seat, which is usually still working; status counts it).
Platform: Linux, macOS. Windows untested. Needs python3 3.11+.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
XAI = os.path.join(HERE, "xai_client.py")
SEATS = ("claude", "gemini", "codex", "grok")
CLI_SEATS = ("gemini", "codex", "grok")
POLICY = '[[rule]]\ntoolName = ["write_file", "replace", "run_shell_command"]\ndecision = "deny"\npriority = 100\n'
FRESH_PROMPT = "Follow the instructions in the piped input exactly."


def die(msg, code=2):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_state(run_dir):
    path = os.path.join(run_dir, "despatch.json")
    if not os.path.isfile(path):
        die(f"{path} not found: run prepare first")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# --- probe --------------------------------------------------------------------------------------------------------

def _version(binary):
    if not shutil.which(binary):
        return None
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    lines = (out.stdout or out.stderr).strip().splitlines()
    return lines[-1] if lines else "version unknown"


def cmd_probe(_args):
    found = {}
    for binary in ("gemini", "codex"):
        found[binary] = _version(binary)
        print(f"{binary}: " + (f"available ({found[binary]})" if found[binary] else "unavailable"))
    grok = subprocess.run([sys.executable, XAI, "--probe"], capture_output=True, text=True)
    found["grok"] = grok.returncode == 0
    print((grok.stdout or grok.stderr).strip() or f"grok seat: probe exit {grok.returncode}")
    present = ["claude"] + [s for s in CLI_SEATS if found[s]]
    missing = [s.capitalize() for s in CLI_SEATS if not found[s]]
    names = " + ".join(s.capitalize() for s in present)
    if len(present) == 1:
        print("No external model CLIs found: single-Claude review.")
    elif missing:
        print(f"{', '.join(missing)} unavailable. Panel: {names}")
    else:
        print(f"Panel: {names}")
    print(f"seats: {','.join(present)}")
    return 0


# --- prepare ------------------------------------------------------------------------------------------------------

def _flat_name(path, root, taken):
    try:
        rel = os.path.relpath(path, root)
    except ValueError:  # another drive
        rel = ".."
    if rel.startswith(".."):
        rel = os.path.splitdrive(path)[1].lstrip("/\\")
    else:  # lead with the root's own name, so no copy bears a bare note or file name
        rel = os.path.join(os.path.basename(root.rstrip("/\\")), rel)
    name = re.sub(r"[/\\]", "_", rel)
    base, n = name, 2
    while name in taken:
        name, n = f"{base}~{n}", n + 1
    taken.add(name)
    return name


def cmd_prepare(args):
    seats = [s.strip().lower() for s in args.seats.split(",") if s.strip()]
    unknown = [s for s in seats if s not in SEATS]
    if unknown or not seats:
        die(f"--seats takes a comma-separated subset of {','.join(SEATS)}; got {args.seats!r}")
    if not os.path.isfile(args.brief):
        die(f"brief not found: {args.brief}")
    targets, sources = [], []
    for p in args.target:
        if not os.path.isfile(p):
            die(f"--target must be an existing file (list a directory's files individually): {p}")
        targets.append(os.path.abspath(p))
    for p in targets + [os.path.abspath(p) for p in args.source]:
        if not os.path.isfile(p):
            die(f"--source must be an existing file: {p}")
        if p not in sources:
            sources.append(p)
    roots = [os.path.abspath(r) for r in args.root]
    for r in roots:
        if not os.path.isdir(r):
            die(f"--root is not a directory: {r}")
    if not roots:
        cwd = os.getcwd()
        try:
            inside = bool(targets) and all(os.path.commonpath([cwd, t]) == cwd for t in targets)
            roots = [cwd if inside or not targets else os.path.commonpath([os.path.dirname(t) for t in targets])]
        except ValueError:  # targets on different drives
            roots = [cwd]
    if "grok" in seats and not sources:
        die("the Grok seat reads only inlined files: pass --target/--source, or leave grok out of --seats "
            "and announce the reduced panel")

    run_dir = tempfile.mkdtemp(prefix="panel-run.")
    brief = os.path.join(run_dir, "brief.md")
    try:
        if "grok" in seats:
            cmd = [sys.executable, XAI, "--prepare-panel", args.brief, "--output", brief]
            for p in sources:
                cmd += ["--source", p]
            out = subprocess.run(cmd, capture_output=True, text=True)
            if out.returncode != 0:
                raise RuntimeError(
                    f"{(out.stderr or out.stdout).strip()}\n"
                    "Grok packet preparation failed and nothing was despatched. Fix the inputs, or re-run "
                    "with grok left out of --seats and announce the reduced panel; never trim the sources.")
            with open(os.path.join(run_dir, "packet.json"), "w", encoding="utf-8") as fh:
                fh.write(out.stdout)
        else:
            shutil.copyfile(args.brief, brief)

        with open(os.path.join(run_dir, "gemini-ro-policy.toml"), "w", encoding="utf-8") as fh:
            fh.write(POLICY)
        if "gemini" in seats:
            model = "gemini-default"
            try:
                with open(os.path.expanduser("~/.gemini/settings.json"), encoding="utf-8") as fh:
                    model = json.load(fh).get("model", {}).get("name", model)
            except (OSError, ValueError, AttributeError):
                pass
            with open(os.path.join(run_dir, "gemini.model"), "w", encoding="utf-8") as fh:
                fh.write(model + "\n")

        baseline = os.path.join(run_dir, "baseline")
        records, taken = [], {"SHA256SUMS"}  # the manifest's own name
        if targets:
            os.mkdir(baseline)
            for path in targets:
                name = _flat_name(path, roots[0], taken)
                shutil.copyfile(path, os.path.join(baseline, name))
                records.append({"path": path, "name": name, "sha256": sha256(os.path.join(baseline, name))})
            with open(os.path.join(baseline, "SHA256SUMS"), "w", encoding="utf-8") as fh:
                fh.writelines(f"{r['sha256']}  {r['name']}\n" for r in records)

        state = {"seats": seats, "roots": roots, "brief": brief,
                 "baseline": baseline if targets else None, "targets": records}
        with open(os.path.join(run_dir, "despatch.json"), "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=1)
    except (OSError, RuntimeError) as e:
        shutil.rmtree(run_dir, ignore_errors=True)
        die(str(e))

    print(f"run directory: {run_dir}")
    print(f"brief: {brief} ({os.path.getsize(brief)} bytes, sha256 {sha256(brief)[:16]})")
    print(f"seats: {' '.join(seats)}")
    print(f"start directory: {roots[0]}" + (f" (+ {', '.join(roots[1:])})" if roots[1:] else ""))
    print(f"baseline: {len(records)} file(s)" + (f" in {baseline}" if records else " (no --target given)"))
    cli = [s for s in seats if s in CLI_SEATS]
    if cli:
        print(f"next: {os.path.basename(__file__)} run {run_dir}   ({' '.join(cli)})")
    if "claude" in seats:
        print(f"claude seat prompt: Your brief is the file {brief}. Read it in full, paging to the end, and "
              "follow it exactly as your instructions. Your final message is your review.")
        print(f"claude seat report: write it to {os.path.join(run_dir, 'claude.out')}")
    return 0


# --- run ----------------------------------------------------------------------------------------------------------

def _codex_profile():
    home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    path = os.path.join(home, "panel.config.toml")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _stop(proc):
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        proc.wait()


def cmd_run(args):
    run_dir = os.path.abspath(args.run_dir)
    state = load_state(run_dir)
    seats = [s for s in state["seats"] if s in CLI_SEATS]
    if not seats:
        die("no Gemini, Codex or Grok seat was named at prepare: nothing to run")
    root, extra = state["roots"][0], state["roots"][1:]
    stem = lambda seat, ext: os.path.join(run_dir, f"{seat}.{ext}")
    started = [s for s in seats if any(os.path.exists(stem(s, e)) for e in ("out", "err", "exit"))]
    if started:
        die(f"already despatched for {', '.join(started)}: read status, do not redispatch")

    profile = _codex_profile() if "codex" in seats else None
    misconfigured = False
    commands = {}
    if "gemini" in seats:
        cmd = ["gemini", "-p", FRESH_PROMPT, "--policy", os.path.join(run_dir, "gemini-ro-policy.toml"),
               "-o", "text"]
        for d in extra:
            cmd += ["--include-directories", d]
        commands["gemini"] = (cmd, True)
    if "codex" in seats:
        cmd = ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check"]
        if profile is not None:
            cmd += ["--profile", "panel"]
        commands["codex"] = (cmd + ["-"], True)
    if "grok" in seats:
        commands["grok"] = ([sys.executable, XAI, "--panel-review", state["brief"], "--prepared"], False)

    env = dict(os.environ, GEMINI_CLI_TRUST_WORKSPACE="true")
    procs, t0 = {}, {}
    for seat, (cmd, piped) in commands.items():
        t0[seat] = time.monotonic()
        with open(stem(seat, "out"), "wb") as out, open(stem(seat, "err"), "wb") as err, \
                open(state["brief"] if piped else os.devnull, "rb") as stdin:
            try:
                procs[seat] = subprocess.Popen(cmd, stdin=stdin, stdout=out, stderr=err, cwd=root, env=env,
                                               start_new_session=(os.name == "posix"))
            except OSError as e:
                err.write(f"could not start {cmd[0]}: {e}\n".encode())
                _finish(stem, seat, 127, 0)
    print(f"despatched: {' '.join(procs)} (start directory {root})", flush=True)

    interrupted = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: interrupted.append(1))
    deadline = time.monotonic() + args.timeout
    while procs:
        for seat in list(procs):
            code = procs[seat].poll()
            if code is None and (interrupted or time.monotonic() > deadline):
                _stop(procs[seat])
                code = 124
            if code is not None:
                _finish(stem, seat, code, time.monotonic() - t0[seat])
                del procs[seat]
        if procs:
            time.sleep(0.5)

    if "gemini" in seats and not interrupted and _read(stem("gemini", "exit")) == "0":
        try:
            listing = subprocess.run(["gemini", "--list-sessions"], capture_output=True, text=True, cwd=root,
                                     env=env, timeout=120).stdout.strip().splitlines()[-3:]
        except (OSError, subprocess.TimeoutExpired):
            listing = []
        if listing:
            with open(stem("gemini", "sessions"), "w", encoding="utf-8") as fh:
                fh.write("\n".join(listing) + "\n")
            print(f"gemini sessions listed from {root} (newest last; resume by the leading index, from that "
                  "directory):")
            for line in listing:
                print(f"  {line}")
    if "codex" in seats:
        try:
            with open(stem("codex", "err"), encoding="utf-8", errors="replace") as fh:
                err = fh.read()
        except OSError:
            err = ""
        sid = re.search(r"session id: ([0-9a-fA-F-]{36})", err)
        print(f"codex session: {sid.group(1) if sid else 'not found in ' + stem('codex', 'err')}")
        ran = tuple((re.search(rf"^{k}: *(.+)$", err, re.M) or [None, "?"])[1].strip()
                    for k in ("model", "reasoning effort"))
        if profile is None:
            print(f"codex profile: panel.config.toml missing, seat ran the interactive defaults ({ran[0]}, {ran[1]})")
        else:
            want = (str(profile.get("model", "?")), str(profile.get("model_reasoning_effort", "?")))
            ok = ran == want and "?" not in ran
            misconfigured = not ok
            print(f"codex profile: {'ok' if ok else 'MISCONFIGURED'} (ran {ran[0]}, {ran[1]}"
                  + ("" if ok else f"; panel profile says {want[0]}, {want[1]}") + ")")
    if interrupted:
        print("interrupted: seats still running were stopped and recorded with exit 124")
    code = report(run_dir, state, count_claude=False)
    return 3 if misconfigured else code


def _finish(stem, seat, code, seconds):
    with open(stem(seat, "exit"), "w", encoding="utf-8") as fh:
        fh.write(f"{code}\n")
    with open(stem(seat, "time"), "w", encoding="utf-8") as fh:
        fh.write(f"{int(round(seconds))}\n")


# --- status -------------------------------------------------------------------------------------------------------

def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return None


def report(run_dir, state, count_claude):
    bad = False
    print(f"seats ({run_dir}):")
    for seat in state["seats"]:
        out = os.path.join(run_dir, f"{seat}.out")
        size = len(_read(out) or "")  # a whitespace-only report is an empty one
        if seat == "claude":
            if size:
                print(f"  claude  returned  {out}")
            else:
                print(f"  claude  pending   write the seat's report to {out}")
                bad = bad or count_claude
            continue
        code = _read(os.path.join(run_dir, f"{seat}.exit"))
        secs = _read(os.path.join(run_dir, f"{seat}.time")) or "?"
        if code is None:
            started = size or os.path.exists(os.path.join(run_dir, f"{seat}.err"))
            print(f"  {seat:<7} running   no exit status yet: wait for run to finish" if started else
                  f"  {seat:<7} missing   not despatched")
            bad = True
        elif code == "0" and size:
            print(f"  {seat:<7} returned  {out} ({secs} s)")
        else:
            why = "timed out" if code == "124" else f"exit {code}" + ("" if size else ", empty report")
            tail = (_read(os.path.join(run_dir, f"{seat}.err")) or "").splitlines()[-1:]
            print(f"  {seat:<7} failed    {why} ({secs} s)" + (f": {tail[0][:200]}" if tail else ""))
            bad = True
    if not state["targets"]:
        print("targets: none baselined")
    for rec in state["targets"]:
        copy = os.path.join(state["baseline"], rec["name"])
        if not os.path.isfile(rec["path"]):
            print(f"  MISSING    {rec['path']} (baseline copy: {copy})")
            bad = True
        elif sha256(rec["path"]) != rec["sha256"]:
            print(f"  CHANGED    {rec['path']}\n             diff {json.dumps(copy)} {json.dumps(rec['path'])}")
            bad = True
        else:
            print(f"  unchanged  {rec['path']}")
    return 3 if bad else 0


def cmd_status(args):
    run_dir = os.path.abspath(args.run_dir)
    return report(run_dir, load_state(run_dir), count_claude=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="Full reference: the comment block at the top of this file.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe").set_defaults(fn=cmd_probe)
    p = sub.add_parser("prepare")
    p.add_argument("--brief", required=True)
    p.add_argument("--target", action="append", default=[])
    p.add_argument("--source", action="append", default=[])
    p.add_argument("--root", action="append", default=[])
    p.add_argument("--seats", default=",".join(SEATS))
    p.set_defaults(fn=cmd_prepare)
    p = sub.add_parser("run")
    p.add_argument("run_dir")
    p.add_argument("--timeout", type=float, default=1440)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("status")
    p.add_argument("run_dir")
    p.set_defaults(fn=cmd_status)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
