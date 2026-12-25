#!/usr/bin/env python3
"""PreToolUse guard on Bash for shell mistakes that written rules failed to stop.

Denies:
  - a --replace-whole (or --move / --delete-section) hash computed inline, as in
    --replace-whole "$(sha256sum f | cut -d' ' -f1)": the hash then describes the
    file at write time, not the version you read, so the stale-read check never fires;
  - whole-tree staging: git add -A / --all / -u / . without explicit paths, and
    git commit -a, which sweep other sessions' work into your commit;
  - pkill -f with a pattern that is neither bracketed ('[r]sync') nor anchored to a
    process name ('^rsync'): the Bash tool's own command line contains the pattern,
    so pkill kills the shell running it;
  - pgrep -f used as a yes/no test (an if/while/until condition, -q, stdout to
    /dev/null, followed by && or ||, inside [ ] or test) for the same reason: it
    is always true. Also pgrep -f inside a bash -c, sh -c or ssh string that keeps
    its shell alive (a list, pipeline or loop) unless it lists command lines (-a,
    -l). A lone command sent over ssh passes: the remote shell execs it, and the
    Bash tool's shell is on another host.
Warns (never blocks):
  - a CAS hash held in a variable assigned from a hash tool earlier in the same
    command: right for a scripted read-modify-write, wrong without the read;
  - other pgrep -f uses, for the same self-match reason;
  - rg patterns containing \\|, which ripgrep reads as a literal pipe;
  - a foreground wait (a sleep of 15 s or more, or a loop that sleeps) in a command that
    names a background task's output file: the harness reports when the task ends.

Commands typed by the user in their own terminal never reach this hook, so
instructions printed for the user are unaffected. Anything it cannot read
passes. Output follows the PreToolUse contract: deny -> permissionDecision
"deny" with a reason; warning -> additionalContext; otherwise nothing.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_shell as sh  # noqa: E402

HASH_TOOL = re.compile(r'(?:^|[\s|;&(])(sha\d+sum|shasum|b2sum|b3sum|md5sum|openssl\s+(dgst|sha\d+))\b|hashlib')
# grep's word\|word habit reads as attempted alternation. A pattern that already uses a
# bare | for alternation, or matches a wikilink ([[note\|alias]]) or a table row
# (^\| , \S*\|, a spaced \|), wants the literal pipe, so it gets no note.
ALTERNATION_INTENT = re.compile(r'[\w)]\\\|[\w(]')


def grep_style_alternation(pattern):
    if '[[' in pattern.replace('\\[', '[') or re.search(r'(?<!\\)\|', pattern.replace('\\\\', '')):
        return False
    return bool(ALTERNATION_INTENT.search(pattern))
CAS_ARG = {'--replace-whole': 1, '--move': 2, '--delete-section': 2}
SHELLS = {'bash', 'sh', 'zsh', 'dash'}
SSH_VALUE = {'-p', '-i', '-l', '-o', '-F', '-J', '-L', '-R', '-D', '-W', '-b', '-c', '-E', '-e',
             '-m', '-O', '-Q', '-S', '-w', '-B', '-I'}
PGREP_VALUE = {'-d', '--delimiter', '-g', '--pgroup', '-G', '--group', '-P', '--parent', '-s',
               '--session', '-t', '--terminal', '-u', '--euid', '-U', '--uid', '-F', '--pidfile',
               '--ns', '--nslist', '--signal', '-r', '--runstates', '--cgroup', '--queue'}
# pkill's -SIGNAL word: -9, -STOP, -SIGTERM. Single capitals (-P, -G) are options.
SIGNAL = re.compile(r'-(\d+|[A-Z][A-Z0-9+-]{2,})')
GIT_GLOBAL_VALUE = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path',
                    '--config-env', '--super-prefix'}
WHOLE_TREE = {'.', './', ':/', ':', ':(top)', ':/:'}

MSG_HASH = ('Pass a literal hash to %s. A hash computed inside the argument itself describes the '
            'file as it is at write time, not the version you read, so the stale-read check can '
            'never fire. Hash the file when you read it (sha256sum, or the "Section sha256" '
            'line --show-section prints), then pass that literal value; on exit 2 re-read and rebuild.')
MSG_STAGE = ('Stage only your own paths: git add -- <path> ... and git commit --only -- <path> ... '
             '(%s stages the whole tree and sweeps other sessions\' in-flight work into your commit). '
             'Rules: _shared-rules.md section 21.')
MSG_PGREP = ('%s -f %s matches its own shell: the command line of the shell running it contains '
             'the pattern, so a yes/no test is always true, a wait loop never ends and pkill '
             'kills the shell. Bracket one character (pgrep -f \'[r]sync ...\', and keep the '
             'unbracketed text out of the rest of the command), anchor the pattern to the process '
             'name (\'^rsync ...\'), or wait on a PID: while kill -0 "$pid" 2>/dev/null; do sleep 5; done.')
WARN_PGREP = ('Note: %s -f also matches the Bash tool\'s own shell, whose command line contains '
              'the pattern; bracket one character (\'[r]sync\') or use a PID.')
WARN_HASH_VAR = ('Note: the hash passed to %s was computed earlier in this same command. That '
                 'is sound only when it hashes the version this command read and transformed (a '
                 'scripted read-modify-write); a hash taken without reading describes the file at '
                 'write time, and the stale-read check cannot fire.')
WARN_RG = ('Note: in ripgrep, \\| matches a literal pipe character; use | (unescaped) for '
           'alternation.')

WARN_TASK_WAIT = ('Note: this waits in the foreground on a background task\'s output file. The task '
                  'reports by itself when it ends, so do other work or end the turn instead of '
                  'polling. Waiting is right only for output from a task that keeps running, '
                  'such as a server.')
TASK_OUTPUT = re.compile(r'/tasks/[\w*?-]+\.output\b')
LONG_WAIT = 15  # seconds; a shorter pause is a normal look at early output


def git_findings(argv):
    i = 1
    while i < len(argv) and argv[i].startswith('-'):
        i += 2 if argv[i] in GIT_GLOBAL_VALUE else 1
    if i >= len(argv):
        return None
    sub, rest = argv[i], argv[i + 1:]
    if sub == 'add':
        if any(a.startswith('--pathspec-from-file') for a in rest):
            return None
        opts, paths = sh.options_and_operands(rest, {'--chmod'})
        if {'-N', '--intent-to-add', '-n', '--dry-run'} & set(opts):
            return None
        broad = [o for o in opts if o in ('-A', '--all', '-u', '--update', '--no-ignore-removal')]
        # A whole-tree pathspec stages everything, whatever other paths sit beside it.
        if (broad and not paths) or any(p in WHOLE_TREE for p in paths):
            return MSG_STAGE % ('git add ' + ' '.join(broad + paths))
    elif sub == 'commit':
        valued = {'-m', '-F', '-C', '-c', '-t', '--message', '--file', '--reuse-message',
                  '--template'}
        opts, _ = sh.options_and_operands(rest, valued)
        # Drop option values (the message in -m "--all" is text, not a flag).
        opts = [o for k, o in enumerate(opts) if not (k and opts[k - 1] in valued)]
        for o in opts:
            if o in ('--all', '-a'):
                return MSG_STAGE % ('git commit ' + o)
    return None


def pgrep_pattern(args):
    """(uses -f, pattern) for a pgrep/pkill argument list."""
    full, pattern, i = False, None, 0
    while i < len(args):
        a = args[i]
        if a == '--':
            pattern = pattern or (args[i + 1] if i + 1 < len(args) else None)
            break
        if a.startswith('--'):
            full = full or a == '--full'
            i += 2 if a in PGREP_VALUE else 1
            continue
        if SIGNAL.fullmatch(a):
            i += 1
            continue
        if a.startswith('-') and len(a) > 1:
            flags, _, wants_next = sh.short_cluster(a, PGREP_VALUE)
            full = full or '-f' in flags
            i += 2 if wants_next else 1
            continue
        if pattern is None:
            pattern = a
        i += 1
    return full, pattern


def bracketed(pattern, whole, every=True):
    """True when the pattern cannot match the shell's own command line. every: a pattern
    that deliberately names every process ('.', '.*') counts as safe."""
    if (pattern and re.match(r'\^\(?[\w/]', pattern)
            and not re.match(r'\^\(?(/\S*/)?(ba|z|da)?sh\b', pattern)):
        return True  # anchored to a process name; the shell's line starts with the shell's
    if every and pattern in ('.', '.*', '^'):
        return True
    if not pattern or not re.search(r'\[[^\]]+\]', pattern):
        return False
    plain = re.sub(r'\[([^\]^])\]', r'\1', pattern)
    return plain == pattern or plain not in whole


def listing(argv):
    """pgrep prints command lines, not only PIDs (-a, -l and their long forms)."""
    return any(re.fullmatch(r'-[a-zA-Z]*[al][a-zA-Z]*', a) or a in ('--list-full', '--list-name')
               for a in argv[1:])


def quiet(argv):
    return any(re.fullmatch(r'-[a-zA-Z]*q[a-zA-Z]*', a) or a == '--quiet' for a in argv[1:])


def filtered(cmd, argv):
    """pgrep -a ... | grep -v pgrep drops the self-match: the shell's line names pgrep too.
    Without -a or -l pgrep prints bare PIDs, which grep -v pgrep cannot filter."""
    nxt = cmd.pipe
    if nxt is None or not listing(argv):
        return False
    argv = [w.text for w in sh.peel(nxt.words)[1]]
    return (len(argv) > 2 and os.path.basename(argv[0]) in ('grep', 'rg') and
            any(re.fullmatch(r'-[a-zA-Z]*v[a-zA-Z]*', a) for a in argv[1:-1]) and
            argv[-1] in ('pgrep', 'pkill', '[p]grep'))


def compound(items):
    """True when a nested command string keeps its shell alive around its commands. A shell
    started with -c (as sshd starts one) execs a lone simple command, so only a list, a
    pipeline, a subshell or a loop leaves a shell whose command line holds the pattern."""
    cmds = [c for c in items if not isinstance(c, str)]
    return (len(cmds) > 1 or len(cmds) < len(items) or any(c.cond for c in cmds)
            or any(c.sep in ('&', '|', '|&') for c in cmds))


LOOP = re.compile(r'(?:^|[\s;&|(])(for|select|while|until)\s')


def scan(command, whole, nested=False, depth=0, remote=False):
    """remote: the command runs on another host (ssh), where the Bash tool's shell is not."""
    denies, warns = [], []
    if depth > 4:
        return denies, warns
    items = sh.commands(command, nested=nested)
    lasting = nested and (compound(items) or bool(LOOP.search(command)))
    hashed = set()  # variables this command assigned from a hash tool

    def hashes(word):
        inner = ' '.join(word.subs)
        return bool(word.subs) and (bool(HASH_TOOL.search(inner)) or '--show-section' in inner)

    for cmd in items:
        if isinstance(cmd, str):
            continue
        words = cmd.words
        for k, w in enumerate(words):
            span = CAS_ARG.get(w.text)
            if span and k + span < len(words):
                arg = words[k + span]
                if hashes(arg):
                    denies.append(MSG_HASH % w.text)
                elif any(re.search(r'\$\{?%s\b' % re.escape(v), arg.text) for v in hashed):
                    warns.append(WARN_HASH_VAR % w.text)
        assigns, argv_words = sh.peel(words)
        if argv_words and argv_words[0].text in ('export', 'local', 'declare', 'readonly', 'typeset'):
            assigns = [a for a in argv_words[1:] if sh.ASSIGNMENT.match(a.text)]
        for a in assigns:
            name = sh.ASSIGNMENT.match(a.text).group(1)
            (hashed.add if hashes(a) else hashed.discard)(name)
        argv = [w.text for w in argv_words]
        if not argv:
            continue
        prog = os.path.basename(argv[0])
        if prog == 'git':
            reason = git_findings(argv)
            if reason:
                denies.append(reason)
        elif prog in ('pgrep', 'pkill'):
            full, pattern = pgrep_pattern(argv[1:])
            shown = repr(pattern) if pattern else ''
            if not full or bracketed(pattern, whole, every=prog == 'pgrep'):
                continue
            if any(re.fullmatch(r'-[a-zA-Z]*x[a-zA-Z]*', x) or x == '--exact' for x in argv[1:]):
                continue  # -x: the whole command line must equal the pattern, and the shell's does not
            if remote and not lasting:
                continue  # no shell on that host holds the pattern
            if prog == 'pkill':
                # The Bash tool's shell dies before any warning could arrive.
                denies.append(MSG_PGREP % (prog, shown))
                continue
            if filtered(cmd, argv):
                continue
            # A yes/no test is always true: the shell running it matches.
            tested = (cmd.cond or quiet(argv) or cmd.stdout_discarded()
                      or cmd.sep in ('&&', '||'))
            if tested or (lasting and not listing(argv)):
                denies.append(MSG_PGREP % (prog, shown))
            else:
                warns.append(WARN_PGREP % prog)
        elif prog == 'rg':
            fixed = any(a in ('-F', '--fixed-strings') or re.fullmatch(r'-[a-zA-Z]*F[a-zA-Z]*', a)
                        for a in argv[1:])
            if not fixed and any(grep_style_alternation(a) for a in argv[1:]):
                warns.append(WARN_RG)
        elif prog in SHELLS and sh.shell_c_body(argv[1:], prog) is not None:
            d, w = scan(sh.shell_c_body(argv[1:], prog), whole, True, depth + 1, remote)
            denies += d
            warns += w
        elif prog == 'ssh':
            _, operands = sh.options_and_operands(argv[1:], SSH_VALUE, stop_at_operand=True)
            if len(operands) > 1:
                d, w = scan(' '.join(operands[1:]), whole, True, depth + 1, True)
                denies += d
                warns += w
    return denies, warns


def seconds(args):
    units = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}
    found = [re.fullmatch(r'(\d+(?:\.\d+)?)([smhd]?)', a) for a in args]
    return sum(float(m.group(1)) * units[m.group(2)] for m in found if m)


def waits_on_task(command, depth=0):
    """(names a task output file, waits) over the commands this shell runs itself."""
    named = waits = False
    if depth > 4:
        return named, waits
    loop = bool(LOOP.search(command))
    for cmd in sh.commands(command, nested=depth > 0):
        if isinstance(cmd, str):
            continue
        named = named or any(TASK_OUTPUT.search(w.text) for w in cmd.words)
        argv = [w.text for w in sh.peel(cmd.words)[1]]
        if not argv:
            continue
        prog = os.path.basename(argv[0])
        if prog == 'sleep':
            waits = waits or loop or seconds(argv[1:]) >= LONG_WAIT
        elif prog in SHELLS and sh.shell_c_body(argv[1:], prog) is not None:
            n, w = waits_on_task(sh.shell_c_body(argv[1:], prog), depth + 1)
            named, waits = named or n, waits or w
    return named, waits


def check(event):
    if event.get('hook_event_name', 'PreToolUse') != 'PreToolUse' or event.get('tool_name') != 'Bash':
        return None
    command = (event.get('tool_input') or {}).get('command')
    if not isinstance(command, str):
        return None
    try:
        denies, warns = scan(command, command)
        if (not event['tool_input'].get('run_in_background') and TASK_OUTPUT.search(command)
                and all(waits_on_task(command))):
            warns.append(WARN_TASK_WAIT)
    except (sh.ParseError, RecursionError):
        return None
    unique = lambda items: list(dict.fromkeys(items))  # noqa: E731
    if denies:
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                       'permissionDecisionReason': ' '.join(unique(denies))}}
    if warns:
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse',
                                       'additionalContext': ' '.join(unique(warns))}}
    return None


def main():
    try:
        event = json.load(sys.stdin)
        out = check(event) if isinstance(event, dict) else None
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError):
        return 0
    if out:
        print(json.dumps(out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
