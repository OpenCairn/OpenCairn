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
         With Gemini in --seats it also picks the Gemini seat's route (below) and records it.
run      Starts the Gemini, Codex and Grok seats named at prepare concurrently, waits for all of them, then prints
         status. A seat still running at --timeout (default 1440 s) is stopped and recorded with exit 124.
         If the caller's shell tool moves run to the background, wait for it. Seats run in their own sessions:
         if run itself is killed outright they carry on and are never given an exit status.
status   Per seat: returned, failed, running, missing or pending, with the file to read. Per target: unchanged, CHANGED or
         MISSING against the baseline. Also the route and model that served the Gemini seat.

Gemini seat routes:
  agy  The Antigravity CLI on its subscription quota: used when agy is on PATH, `agy usage` parses, and the Gemini
       weekly and five-hour quota remaining are at or above PANEL_AGY_MIN_WEEKLY (default 25) and PANEL_AGY_MIN_5H
       (default 10) per cent; a floor that is not a number from 0 to 100 is ignored with a warning. Model
       PANEL_AGY_MODEL (default gemini-4-neon-high). Read-only by deny rules passed with --settings
       (agy-ro-settings.json): file writes and edits, shell commands, MCP tools, browser actions, and reads of the run
       directory (agy otherwise reads temp directories as well as its workspace).
       A review counts only from a clean turn (exit 0, status SUCCESS, no error, no denied actions). Without one,
       run falls back once to the api route and records why, unless run was stopped, under 60 s remain, agy was
       forced or the gemini CLI is missing: then the seat fails and the route line names the reason.
  api  The Gemini CLI as configured (model.name in ~/.gemini/settings.json), read-only by gemini-ro-policy.toml.
  With agy on PATH but no gemini CLI, agy is used even below the floors or with its usage unreadable, and the
  route line says so. PANEL_GEMINI_ROUTE=api|agy forces a route; forcing agy skips the quota floors and the fallback
  to the paid api route. A forced route needs its binary on PATH.

The Claude seat is despatched by the calling harness, not here: prepare prints its one-line prompt, and its report
goes in claude.out.

Run directory files:
  brief.md            the bytes every seat receives
  packet.json         Grok packet receipt: path, sha256 and source manifest (only when Grok is seated)
  despatch.json       seats, roots and baselined targets for run and status
  baseline/           flat-named copies of the targets plus SHA256SUMS
  gemini-ro-policy.toml, agy-ro-settings.json   the read-only rules for each Gemini route
  gemini.route        the Gemini route decision (JSON); gemini.model is its model as one token, name(agy) on the
                      agy route and the bare name on the gemini CLI route
  <seat>.out .err .exit .time   written by run; gemini.sessions holds the tail of the gemini session list, or the
                      agy conversation id; on the agy route gemini.json is agy's raw output, and the brief copy it
                      reads is in a temp directory of its own (brief_dir in gemini.route), outside the run
                      directory; an unusable agy review's text, and after a fallback all the agy attempt's files,
                      are gemini.agy.*

Exit status: 0 ok; 2 usage or preparation error; 3 a seat did not return, the Codex profile check failed or a
target changed (run ignores the Claude seat, which is usually still working; status counts it).
Platform: Linux, macOS. Windows untested. Needs python3 3.11+.
"""
import argparse
import hashlib
import json
import math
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
# agy maps edit_file to the write_file permission; run_command to command (or unsandboxed under --sandbox).
# agy_settings() adds a read_file deny for the run directory, which agy could otherwise read as a temp directory.
AGY_RO_DENY = ["write_file(*)", "command(*)", "mcp(*)", "execute_url(*)"]
AGY_MODEL, AGY_MIN_WEEKLY, AGY_MIN_5H = "gemini-4-neon-high", 25.0, 10.0
FALLBACK_MIN_SECONDS = 60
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
    for binary in ("gemini", "agy", "codex"):
        found[binary] = _version(binary)
        print(f"{binary}: " + (f"available ({found[binary]})" if found[binary] else "unavailable"))
    found["gemini"] = found["gemini"] or found.pop("agy")  # either CLI can serve the Gemini seat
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


# --- Gemini route ---------------------------------------------------------------------------------------------------

def _api_model():
    try:
        with open(os.path.expanduser("~/.gemini/settings.json"), encoding="utf-8") as fh:
            return json.load(fh).get("model", {}).get("name") or "gemini-default"
    except (OSError, ValueError, AttributeError):
        return "gemini-default"


def _env_percent(name, default):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw.rstrip("%"))
    except ValueError:
        value = math.nan
    if not 0 <= value <= 100:  # also false for NaN
        print(f"warning: {name}={raw!r} is not a percentage from 0 to 100; using {default:g}", file=sys.stderr)
        return default
    return value


def _agy_quota():
    """Gemini {'weekly': %, '5h': %} remaining from `agy usage`, or None when it cannot be read."""
    try:
        out = subprocess.run(["agy", "usage", "--json"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    quota, text = {}, out.stdout
    try:
        data = json.loads(out.stdout)
        text = data.get("response") or ""
        for group in data["command"]["data"]["groups"]:
            if str(group.get("name", "")).lower().startswith("gemini"):
                for bucket in group.get("buckets", []):
                    if bucket.get("window") in ("weekly", "5h"):
                        quota[bucket["window"]] = round(float(bucket["remaining_fraction"]) * 100, 6)
    except (ValueError, KeyError, TypeError, AttributeError):
        quota = {}
    if len(quota) < 2:  # the tab-separated text form: group, bucket, NN%, reset time
        for line in text.splitlines():
            cols = line.split("\t")
            m = re.fullmatch(r"(\d+(?:\.\d+)?)%", cols[2].strip()) if len(cols) > 2 else None
            if m and cols[0].lower().startswith("gemini"):
                window = "weekly" if "weekly" in cols[1].lower() else "5h" if "five hour" in cols[1].lower() else None
                if window:
                    quota[window] = float(m.group(1))
    return quota if len(quota) == 2 and all(math.isfinite(v) for v in quota.values()) else None


def choose_gemini_route():
    """Never a route whose binary is missing, except the api route when neither CLI is installed: run then reports
    the missing binary, as it did before agy was a route."""
    forced = os.environ.get("PANEL_GEMINI_ROUTE", "").strip().lower()
    if forced not in ("", "api", "agy"):
        die(f"PANEL_GEMINI_ROUTE takes api or agy, got {forced!r}")
    api = {"route": "api", "model": _api_model()}
    has_gemini = shutil.which("gemini") is not None
    if forced == "api":
        if not has_gemini:
            die("PANEL_GEMINI_ROUTE=api but gemini is not on PATH")
        return dict(api, skipped="PANEL_GEMINI_ROUTE=api") if shutil.which("agy") else api
    if not shutil.which("agy"):
        if forced == "agy":
            die("PANEL_GEMINI_ROUTE=agy but agy is not on PATH")
        return api  # no note: without agy installed, nothing was skipped
    quota = _agy_quota()
    agy = {"route": "agy", "model": os.environ.get("PANEL_AGY_MODEL", "").strip() or AGY_MODEL, "quota": quota}
    if forced == "agy":
        return dict(agy, forced=True)
    floors = {"weekly": _env_percent("PANEL_AGY_MIN_WEEKLY", AGY_MIN_WEEKLY),
              "5h": _env_percent("PANEL_AGY_MIN_5H", AGY_MIN_5H)}
    if quota is None:
        why = "agy usage unreadable"
    else:
        why = "; ".join(f"{w} {_pct(quota[w])} < {floors[w]:g}%" for w in ("weekly", "5h") if quota[w] < floors[w])
    if not why:
        return agy
    return dict(api, skipped=why) if has_gemini else dict(agy, only=f"gemini CLI not on PATH; {why}")


def _pct(value):  # rounded down, so a value under its floor never prints as equal to it
    return f"{math.floor(round(value * 10, 6)) / 10:g}%"


def describe_route(route):
    if route.get("route") == "agy":
        text = f"agy subscription, {route['model']}"
        q = route.get("quota")
        notes = (["forced"] if route.get("forced") else []) + ([route["only"]] if route.get("only") else []) + \
                ([f"quota at prepare: weekly {_pct(q['weekly'])}, 5h {_pct(q['5h'])}"] if q else []) + \
                ([f"failed, no fallback: {route['no_fallback']}"] if route.get("no_fallback") else [])
        return text + (f" ({'; '.join(notes)})" if notes else "")
    text = f"gemini CLI, {route.get('model', 'gemini-default')}"
    if route.get("fallback"):
        return text + f" (fell back after agy failed: {route['fallback']})"
    return text + (f" (agy skipped: {route['skipped']})" if route.get("skipped") else "")


def agy_settings(run_dir):
    """The agy seat's session-only settings: the read-only denies plus the run directory, which holds the other
    seats' reports and sits in a temp directory agy may otherwise read."""
    dirs = sorted({os.path.abspath(run_dir), os.path.realpath(run_dir)})
    return {"permissions": {"deny": AGY_RO_DENY + [f"read_file({d})" for d in dirs]}}


def write_route(run_dir, route):
    with open(os.path.join(run_dir, "gemini.route"), "w", encoding="utf-8") as fh:
        json.dump(route, fh, indent=1)
    with open(os.path.join(run_dir, "gemini.model"), "w", encoding="utf-8") as fh:
        fh.write(f"{route['model']}(agy)\n" if route["route"] == "agy" else f"{route['model']}\n")


def read_route(run_dir):
    try:
        with open(os.path.join(run_dir, "gemini.route"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"route": "api", "model": _read(os.path.join(run_dir, "gemini.model")) or _api_model()}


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

    route = choose_gemini_route() if "gemini" in seats else None  # may exit 2 before anything is created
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
        with open(os.path.join(run_dir, "agy-ro-settings.json"), "w", encoding="utf-8") as fh:
            json.dump(agy_settings(run_dir), fh)
        if "gemini" in seats:
            write_route(run_dir, route)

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
    if route:
        print(f"gemini: {describe_route(route)}")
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
    root = state["roots"][0]
    stem = lambda seat, ext: os.path.join(run_dir, f"{seat}.{ext}")
    started = [s for s in seats if any(os.path.exists(stem(s, e)) for e in ("out", "err", "exit"))]
    if started:
        die(f"already despatched for {', '.join(started)}: read status, do not redispatch")

    profile = _codex_profile() if "codex" in seats else None
    misconfigured = False
    route = read_route(run_dir) if "gemini" in seats else None
    commands = {}  # seat: (command, file piped to stdin or None, extension stdout is written to)
    if "gemini" in seats:
        commands["gemini"] = (_agy_command(run_dir, state, route, args.timeout) if route["route"] == "agy"
                              else _gemini_command(run_dir, state))
    if "codex" in seats:
        cmd = ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check"]
        if profile is not None:
            cmd += ["--profile", "panel"]
        commands["codex"] = (cmd + ["-"], state["brief"], "out")
    if "grok" in seats:
        commands["grok"] = ([sys.executable, XAI, "--panel-review", state["brief"], "--prepared"], None, "out")

    env = dict(os.environ, GEMINI_CLI_TRUST_WORKSPACE="true")
    procs, t0 = {}, {}

    def start(seat, command):
        cmd, stdin_path, ext = command
        t0[seat] = time.monotonic()
        with open(stem(seat, ext), "wb") as out, open(stem(seat, "err"), "wb") as err, \
                open(stdin_path or os.devnull, "rb") as stdin:
            try:
                procs[seat] = subprocess.Popen(cmd, stdin=stdin, stdout=out, stderr=err, cwd=root, env=env,
                                               start_new_session=(os.name == "posix"))
            except OSError as e:
                err.write(f"could not start {cmd[0]}: {e}\n".encode())
                _finish(stem, seat, 127, 0)

    for seat, command in commands.items():
        start(seat, command)
    print(f"despatched: {' '.join(procs)} (start directory {root})", flush=True)

    interrupted = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: interrupted.append(1))
    deadline = time.monotonic() + args.timeout

    def agy_failed(why):
        """Falls back once to the gemini CLI, unless run was stopped, too little time is left, agy was forced or the
        gemini CLI is missing: then the failure stands and says why."""
        tail = (_read(stem("gemini", "err")) or "").splitlines()[-1:]
        why += f": {tail[0][:200]}" if tail else ""
        blocker = ("run was stopped" if interrupted else
                   f"under {FALLBACK_MIN_SECONDS} s left" if deadline - time.monotonic() < FALLBACK_MIN_SECONDS else
                   "PANEL_GEMINI_ROUTE=agy" if route.get("forced") else
                   "gemini CLI not on PATH" if not shutil.which("gemini") else None)
        if blocker:
            _no_fallback(run_dir, stem, route, why, blocker)
            print(f"gemini: agy returned no usable review; no fallback ({blocker})", flush=True)
            return
        _fall_back(run_dir, stem, route, why)
        print("gemini: agy returned no usable review; falling back to the gemini CLI", flush=True)
        start("gemini", _gemini_command(run_dir, state))

    if route and route["route"] == "agy" and "gemini" not in procs:
        agy_failed("not started")
    while procs:
        for seat in list(procs):
            code = procs[seat].poll()
            if code is None and (interrupted or time.monotonic() > deadline):
                _stop(procs[seat])
                code = 124
            if code is None:
                continue
            del procs[seat]
            _finish(stem, seat, code, time.monotonic() - t0[seat])
            if seat == "gemini" and route["route"] == "agy":
                usable, why = _agy_result(stem, code)
                if not usable:
                    agy_failed(why)
        if procs:
            time.sleep(0.5)

    if route and route["route"] == "agy":
        conv = _read(stem("gemini", "sessions"))
        print(f"gemini conversation: {conv} (agy; resume with --conversation from {root}; brief directory "
              f"{route.get('brief_dir')})" if conv else
              f"gemini conversation: not found in {stem('gemini', 'json')}")
    if route and route["route"] == "api" and not interrupted and _read(stem("gemini", "exit")) == "0":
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


def _gemini_command(run_dir, state):
    cmd = ["gemini", "-p", FRESH_PROMPT, "--policy", os.path.join(run_dir, "gemini-ro-policy.toml"), "-o", "text"]
    for d in state["roots"][1:]:
        cmd += ["--include-directories", d]
    return cmd, state["brief"], "out"


def _agy_command(run_dir, state, route, timeout):
    """agy reads no stdin once given a prompt, so it reads a copy of the brief from a temp directory of its own,
    outside the run directory that its settings deny. Records that directory as brief_dir in gemini.route."""
    inbox = tempfile.mkdtemp(prefix="panel-agy.")
    brief = os.path.join(inbox, "brief.md")
    shutil.copyfile(state["brief"], brief)
    route["brief_dir"] = inbox
    write_route(run_dir, route)
    prompt = (f"Your brief is the file {brief}. Read it in full, paging to the end, and follow it exactly as your "
              "instructions. Your final message is your review.")
    cmd = ["agy", f"--print={prompt}", "--model", route["model"], "--sandbox", "--disable-slash-commands",
           "--settings", os.path.join(run_dir, "agy-ro-settings.json"), "--print-timeout", f"{max(1, int(timeout))}s",
           "--output-format", "json", "--add-dir", inbox]
    for d in state["roots"][1:]:
        cmd += ["--add-dir", d]
    return cmd, None, "json"


def _agy_result(stem, code):
    """(usable, why). A review is usable only from a clean turn: exit 0, status SUCCESS, no error and no denied
    actions. agy ends a turn early when it is refused an action it cannot ask about headless, and still exits 0 with
    SUCCESS and the partial text. A usable review goes to gemini.out; any other text is kept in gemini.agy.out."""
    raw = _read(stem("gemini", "json")) or ""
    data = None
    for chunk in [raw] + raw.splitlines()[::-1]:
        try:
            data = json.loads(chunk)
            break
        except ValueError:
            continue
    data = data if isinstance(data, dict) else {}
    review = data.get("response") if isinstance(data.get("response"), str) else ""
    problems = [f"exit {code}"] if code != 0 else []
    if not data:
        problems.append("no JSON result")
    else:
        if data.get("status") != "SUCCESS":
            problems.append(f"status {data.get('status')}")
        if data.get("error"):
            problems.append(f"error {str(data['error'])[:200]}")
        denied = data.get("denied_actions") if isinstance(data.get("denied_actions"), list) else []
        if denied:
            names = sorted({str(d.get("action", "?")) if isinstance(d, dict) else str(d) for d in denied})
            problems.append(f"denied {', '.join(names)}")
        if not review.strip():
            problems.append("empty response")
    usable = not problems
    if review.strip() or usable:
        with open(stem("gemini" if usable else "gemini.agy", "out"), "w", encoding="utf-8") as fh:
            fh.write(review)
    if data.get("conversation_id"):
        with open(stem("gemini", "sessions"), "w", encoding="utf-8") as fh:
            fh.write(f"{data['conversation_id']}\n")
    return usable, "; ".join(problems)


def _no_fallback(run_dir, stem, route, why, blocker):
    """Records an agy failure that cannot fall back, so status names it as the seat's failure."""
    with open(stem("gemini", "err"), "a", encoding="utf-8") as fh:
        fh.write(f"panel-despatch: agy gave no usable review ({why}); no fallback: {blocker}; any text it gave is in "
                 f"{os.path.basename(stem('gemini.agy', 'out'))}\n")
    route["no_fallback"] = blocker
    write_route(run_dir, route)


def _fall_back(run_dir, stem, route, why):
    for ext in ("json", "out", "err", "exit", "time", "sessions"):
        if os.path.exists(stem("gemini", ext)):
            os.replace(stem("gemini", ext), stem("gemini.agy", ext))
    route.clear()
    route.update(route="api", model=_api_model(), fallback=why)
    write_route(run_dir, route)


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
    if "gemini" in state["seats"]:
        print(f"gemini: {describe_route(read_route(run_dir))}")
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
