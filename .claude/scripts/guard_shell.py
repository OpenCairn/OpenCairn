#!/usr/bin/env python3
"""Shell-command reader shared by the PreToolUse guards (vault-lock-guard.py, bash-guard.py).

This is not a shell. It reads enough of bash's grammar - quotes, escapes,
comments, operators, redirections, here-documents, $(...), backticks and
process substitution - to list each simple command with its words and
redirections. Nothing is expanded or executed. A command it cannot read
raises ParseError, and the guards then let the command through rather than
guess: a false block costs more than a missed warning.
"""
import os
import re

OPERATORS = sorted([';;', ';', '&&', '&>>', '&>', '&', '||', '|&', '|', '(', ')',
                    '<<<', '<<-', '<<', '<>', '<&', '<', '>>', '>&', '>|', '>'],
                   key=len, reverse=True)
SEPARATORS = {';;', ';', '&', '&&', '||', '|', '|&', '\n'}
REDIRECTS = {'<', '>', '>>', '>|', '<>', '<&', '>&', '&>', '&>>', '<<', '<<-', '<<<'}
WRITE_REDIRECTS = {'>', '>>', '>|', '<>', '&>', '&>>'}
# Words that only shape control flow; the command proper follows them.
KEYWORDS = {'if', 'then', 'else', 'elif', 'fi', 'do', 'done', 'while', 'until', '!',
            '{', '}', 'esac', 'time', 'coproc'}
HEADERS = {'for', 'select', 'case', 'function'}
ASSIGNMENT = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)\Z', re.S)


class ParseError(ValueError):
    pass


class Word:
    """One shell word: its unquoted text, plus any command substitutions inside it."""
    __slots__ = ('text', 'quoted', 'subs', 'body', 'globs')

    def __init__(self):
        self.text, self.quoted, self.subs, self.body = '', False, [], None
        self.globs = []  # offsets in text of the *, ? and [ that no quote or backslash covers

    def __repr__(self):
        return 'Word(%r)' % self.text


class Op:
    __slots__ = ('op', 'fd')

    def __init__(self, op, fd=None):
        self.op, self.fd = op, fd  # fd: the descriptor number written before a redirection

    def __repr__(self):
        return 'Op(%r)' % self.op


class Command:
    """A simple command. cond: its exit status is tested (an if/elif/while/until condition,
    or a substitution inside [ ], test or [[ ]]). nested: it runs in a shell started by another
    command (bash -c, sh -c, ssh), so that shell's command line holds it."""
    __slots__ = ('words', 'redirs', 'fds', 'cond', 'nested', 'header', 'pipe', 'sep')

    def __init__(self, cond=False, nested=False):
        self.words, self.redirs, self.cond, self.nested, self.header = [], [], cond, nested, False
        self.fds = []  # per redirection: its descriptor number as written, or None
        self.pipe = None  # the command this one's stdout is piped into, if any
        self.sep = None  # the operator that ended it: ';', '&&', '||', '|', newline, ...

    def stdout_discarded(self):
        """True when a redirection sends standard output to /dev/null."""
        return any(op in ('>', '>>', '>|', '&>', '&>>', '>&') and fd in (None, '1')
                   and w.text == '/dev/null' for (op, w), fd in zip(self.redirs, self.fds))

    def texts(self):
        return [w.text for w in self.words]


# Reserved words after which the next word is again a command name.
COMMAND_STARTERS = {'then', 'do', 'else', 'elif', 'if', 'while', 'until', '{', '!', 'time'}


def _arithmetic_end(s, i):
    """s[i:] starts with ((. Return the index of the last ) of an arithmetic command, or None
    when it is two subshells: as in bash, its inner ( must close with )). Inside one, << is
    a shift, not a here-document."""
    depth, j, n = 0, i, len(s)
    try:
        while j < n:
            c = s[j]
            if c == '\\':
                j += 1
            elif c == "'":
                j = s.find("'", j + 1)
                if j < 0:
                    return None
            elif c == '"':
                j = _closing_double(s, j)
            elif c == '`':
                j = _closing_backtick(s, j)
            elif s.startswith('${', j):
                j = _closing_brace(s, j)
            elif s.startswith('$(', j):
                j = _closing_paren(s, j + 1)
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 1:
                    return j + 1 if s.startswith(')', j + 1) else None
            j += 1
    except ParseError:
        pass
    return None


def _closing_paren(s, i):
    """s[i] is '('. Return the index of its matching ')', skipping quoted text, comments,
    here-document bodies (git commit -m "$(cat <<'EOF' ... don't ... EOF)") and the ) that
    ends a case pattern (case $x in a) ...;; esac)."""
    depth, n = 0, len(s)
    pending = []
    cases = []  # per open case: [paren depth, 'head' until in | 'pattern' | 'body', words read]
    word, quoted, start = '', False, True  # start: the next word is at command position

    def end_word():
        nonlocal word, quoted, start
        if not word and not quoted:
            return
        plain = None if quoted else word
        if cases and cases[-1][1] == 'head':
            cases[-1][2] += 1
            if plain == 'in' and cases[-1][2] > 1:
                cases[-1][1] = 'pattern'
        elif (plain == 'esac' and cases and cases[-1][0] == depth
              and (cases[-1][1] == 'pattern' or start)):
            cases.pop()
        elif plain == 'case' and start:
            cases.append([depth, 'head', 0])
        start = start and plain in COMMAND_STARTERS
        word, quoted = '', False

    while i < n:
        c = s[i]
        if c == '\\':
            quoted = True
            i += 2
            continue
        if c in ' \t':
            end_word()
            i += 1
            continue
        if c == '#' and not word and not quoted:
            j = s.find('\n', i)
            i = n if j < 0 else j
            continue
        if s.startswith('<<', i) and not s.startswith('<<<', i):
            end_word()
            m = HEREDOC_DELIM.match(s, i + (3 if s.startswith('<<-', i) else 2))
            if m:
                pending.append((next(g for g in m.groups() if g is not None),
                                s.startswith('<<-', i)))
                i = m.end()
                continue
        if c == '\n':
            end_word()
            start = True
            i += 1
            for delim, strip in pending:
                while i < n:
                    j = s.find('\n', i)
                    line = s[i:] if j < 0 else s[i:j]
                    i = n if j < 0 else j + 1
                    if (line.lstrip('\t') if strip else line) == delim:
                        break
            pending = []
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError('unterminated quote')
            quoted, i = True, j + 1
            continue
        if s.startswith("$'", i):
            quoted, i = True, _closing_ansi(s, i) + 1
            continue
        if c == '"':
            quoted, i = True, _closing_double(s, i) + 1
            continue
        if c == '`':
            quoted, i = True, _closing_backtick(s, i) + 1
            continue
        if s.startswith('$(', i):
            # A nested substitution has comments and case patterns of its own.
            quoted, i = True, _closing_paren(s, i + 1) + 1
            continue
        if s.startswith('((', i):
            end = _arithmetic_end(s, i)
            if end is not None:
                if depth == 0:
                    return end
                end_word()
                start = False
                i = end + 1
                continue
        if c in ';&|<>()':
            end_word()
            in_pattern = bool(cases) and cases[-1][1] == 'pattern' and cases[-1][0] == depth
            if c == '(':
                if not (in_pattern and s[i - 1] not in '@!?*+'):
                    depth += 1  # (the optional ( before a case pattern opens nothing)
            elif c == ')':
                if in_pattern:
                    cases[-1][1] = 'body'
                else:
                    depth -= 1
                    if depth == 0:
                        return i
            elif s.startswith((';;', ';&'), i):
                if cases and cases[-1][1] == 'body' and cases[-1][0] == depth:
                    cases[-1][1] = 'pattern'
                i += 3 if s.startswith(';;&', i) else 2
                start = True
                continue
            # A pattern's ) starts its commands; a closing ) is followed by an operator.
            start = c in ';&|(' or (c == ')' and in_pattern)
            i += 1
            continue
        word += c
        i += 1
    raise ParseError('unterminated parenthesis')


def _closing_double(s, i):
    j, n = i + 1, len(s)
    while j < n:
        c = s[j]
        if c == '\\':
            j += 2
            continue
        if c == '"':
            return j
        if s.startswith('$(', j):
            j = _closing_paren(s, j + 1) + 1
            continue
        if s.startswith('${', j):
            j = _closing_brace(s, j) + 1
            continue
        if c == '`':
            j = _closing_backtick(s, j) + 1
            continue
        j += 1
    raise ParseError('unterminated double quote')


def _closing_backtick(s, i):
    j, n = i + 1, len(s)
    while j < n:
        if s[j] == '\\':
            j += 2
            continue
        if s[j] == '`':
            return j
        j += 1
    raise ParseError('unterminated backtick')


def _closing_ansi(s, i):
    """s[i:] starts with $'. Return the index of the closing quote; backslash escapes it."""
    j, n = i + 2, len(s)
    while j < n and s[j] != "'":
        j += 2 if s[j] == '\\' else 1
    if j >= n:
        raise ParseError('unterminated quote')
    return j


def _closing_brace(s, i):
    """s[i:] starts with ${. Return the index of its closing }. Quotes, substitutions and
    nested ${...} inside it hide their braces: ${x:-"}"} and ${x:-${y}} close at the last }."""
    j, n, dq = i + 2, len(s), False
    while j < n:
        c = s[j]
        if c == '\\':
            j += 2
            continue
        if c == "'" and not dq:
            k = s.find("'", j + 1)
            if k < 0:
                raise ParseError('unterminated quote')
            j = k + 1
            continue
        if s.startswith("$'", j) and not dq:
            j = _closing_ansi(s, j) + 1
            continue
        if s.startswith('${', j):
            j = _closing_brace(s, j) + 1
            continue
        if s.startswith('$(', j):
            j = _closing_paren(s, j + 1) + 1
            continue
        if c == '`':
            j = _closing_backtick(s, j) + 1
            continue
        if c == '"':
            dq = not dq
        elif c == '}' and not dq:
            return j
        j += 1
    raise ParseError('unterminated ${')


def _dollar_paren(s, i):
    """s[i:] starts with $(. Return (end, body): end indexes the closing ), body is the
    command text, or None for arithmetic. As in bash, $(( is arithmetic only when its inner
    ( closes with )): $((cd x); ls) is a command substitution that opens with a subshell."""
    if s.startswith('$((', i):
        k = _closing_paren(s, i + 2)
        if s.startswith(')', k + 1):
            return k + 1, None
    j = _closing_paren(s, i + 1)
    return j, s[i + 2:j]


def _inner_subs(s, i, end):
    """The command substitutions in s[i:end], the inside of ${...} or $((...))."""
    subs, dq = [], False
    while i < end:
        c = s[i]
        if c == '\\':
            i += 2
        elif c == "'" and not dq:
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError('unterminated quote')
            i = j + 1
        elif s.startswith("$'", i) and not dq:
            i = _closing_ansi(s, i) + 1
        elif s.startswith('${', i):
            j = _closing_brace(s, i)
            subs += _inner_subs(s, i + 2, j)
            i = j + 1
        elif s.startswith('$(', i):
            j, body = _dollar_paren(s, i)
            subs += [body] if body is not None else _inner_subs(s, i + 3, j - 1)
            i = j + 1
        elif c == '`':
            j = _closing_backtick(s, i)
            subs.append(s[i + 1:j])
            i = j + 1
        else:
            dq = dq != (c == '"')
            i += 1
    return subs


HEREDOC_DELIM = re.compile(r'[ \t]*(?:\'([^\']*)\'|"([^"]*)"|\\?([^\s;&|()<>]+))')


def tokenize(s):
    """Split s into Word and Op tokens. Here-document bodies land on the delimiter Word."""
    tokens, pending = [], []
    cur = None
    i, n = 0, len(s)

    def word():
        nonlocal cur
        if cur is None:
            cur = Word()
        return cur

    def flush():
        nonlocal cur
        if cur is not None:
            tokens.append(cur)
            cur = None

    while i < n:
        c = s[i]
        if c in ' \t\r':
            flush()
            i += 1
        elif c == '\\':
            if s.startswith('\\\n', i):
                i += 2
                continue
            w = word()
            w.text += s[i + 1:i + 2]
            w.quoted = True
            i += 2
        elif c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError('unterminated quote')
            w = word()
            w.text += s[i + 1:j]
            w.quoted = True
            i = j + 1
        elif s.startswith("$'", i):
            j = _closing_ansi(s, i)
            w = word()
            w.text += s[i + 2:j].encode('latin-1', 'backslashreplace').decode('unicode_escape', 'replace')
            w.quoted = True
            i = j + 1
        elif c == '"':
            j = _closing_double(s, i)
            w = word()
            w.quoted = True
            k = i + 1
            while k < j:
                ch = s[k]
                if ch == '\\' and k + 1 < j and s[k + 1] in '$`"\\\n':
                    if s[k + 1] != '\n':
                        w.text += s[k + 1]
                    k += 2
                elif s.startswith('$(', k):
                    e, body = _dollar_paren(s, k)
                    w.text += s[k:e + 1]
                    w.subs += [body] if body is not None else _inner_subs(s, k + 3, e - 1)
                    k = e + 1
                elif s.startswith('${', k):
                    e = _closing_brace(s, k)
                    # Its text as the double quotes around it leave it: "${x:-"a b"}" is ${x:-a b}.
                    w.text += re.sub(r'\\([$`"\\])|\\\n|"', lambda m: m.group(1) or '', s[k:e + 1])
                    w.subs += _inner_subs(s, k + 2, e)
                    k = e + 1
                elif ch == '`':
                    e = _closing_backtick(s, k)
                    w.text += s[k:e + 1]
                    w.subs.append(s[k + 1:e])
                    k = e + 1
                else:
                    w.text += ch
                    k += 1
            i = j + 1
        elif s.startswith('$(', i):
            j, body = _dollar_paren(s, i)
            w = word()
            w.text += s[i:j + 1]
            w.subs += [body] if body is not None else _inner_subs(s, i + 3, j - 1)
            i = j + 1
        elif s.startswith('${', i):
            j = _closing_brace(s, i)
            w = word()
            w.text += s[i:j + 1]
            w.subs += _inner_subs(s, i + 2, j)
            i = j + 1
        elif c == '`':
            j = _closing_backtick(s, i)
            w = word()
            w.text += s[i:j + 1]
            w.subs.append(s[i + 1:j])
            i = j + 1
        elif c == '#' and cur is None:
            j = s.find('\n', i)
            i = n if j < 0 else j
        elif c == '\n':
            flush()
            tokens.append(Op('\n'))
            i += 1
            for target, delim, strip in pending:
                lines = []
                while i < n:
                    j = s.find('\n', i)
                    line = s[i:] if j < 0 else s[i:j]
                    i = n if j < 0 else j + 1
                    if (line.lstrip('\t') if strip else line) == delim:
                        break
                    lines.append(line)
                target.body = '\n'.join(lines) + ('\n' if lines else '')
            pending = []
        elif c in '<>' and s.startswith('(', i + 1):
            j = _closing_paren(s, i + 1)
            w = word()
            w.text += s[i:j + 1]
            w.subs.append(s[i + 2:j])
            i = j + 1
        elif s.startswith('((', i) and _arithmetic_end(s, i) is not None:
            flush()
            j = _arithmetic_end(s, i)
            w = word()
            w.text, w.quoted = s[i:j + 1], True
            w.subs += _inner_subs(s, i + 2, j - 1)
            flush()
            tokens.append(Op(';'))  # a keyword may follow directly: for ((...)) do
            i = j + 1
        elif c in ';&|()<>':
            fd = None
            if c in '<>' and cur is not None and not cur.quoted and cur.text.isdigit():
                fd, cur = cur.text, None  # a file-descriptor number such as the 2 in 2>&1
            else:
                flush()
            op = next(o for o in OPERATORS if s.startswith(o, i))
            tokens.append(Op(op, fd))
            i += len(op)
            if op in ('<<', '<<-'):
                m = HEREDOC_DELIM.match(s, i)
                if not m:
                    raise ParseError('missing here-document delimiter')
                delim = next(g for g in m.groups() if g is not None)
                target = Word()
                target.text, target.quoted, target.body = delim, True, ''
                tokens.append(target)
                pending.append((target, delim, op == '<<-'))
                i = m.end()
        else:
            w = word()
            if c in '*?[' and s[i - 1:i] != '$':  # $* and $? are variables
                w.globs.append(len(w.text))
            w.text += c
            i += 1
    flush()
    return tokens


def commands(s, nested=False, cond=False):
    """Yield Command objects in execution order, plus 'push'/'pop' markers around each
    subshell: ( ... ), $(...), backticks and <(...). A consumer saves its working directory
    and variables at 'push' and restores them at 'pop'. Commands inside a substitution
    come before their host."""
    out = []
    in_cond = cond
    cur = Command(cond, nested)
    redirect = redirect_fd = None
    piped = None

    def finish(sep=None):
        nonlocal cur, piped
        if cur.words or cur.redirs:
            cur.sep = sep
            names = [w.text for w in cur.words if not ASSIGNMENT.match(w.text)]
            # A substitution's status is tested inside [ ] or test, and is the status of an
            # assignment-only command, as in x=$(...) && ...
            inner_cond = (cur.cond or (names[:1] and names[0] in ('[', '[[', 'test'))
                          or (not names and sep in ('&&', '||')))
            for w in cur.words + [r[1] for r in cur.redirs]:
                for inner in w.subs:
                    # A substitution runs in a subshell: its cd and assignments stay there.
                    out.append('push')
                    out.extend(commands(inner, nested, bool(inner_cond)))
                    out.append('pop')
            if piped is not None:
                piped.pipe = cur
            piped = None
            if not cur.header:
                out.append(cur)
            if sep in ('|', '|&'):
                piped = cur
        cur = Command(in_cond, nested)

    for t in tokenize(s):
        if isinstance(t, Op):
            if t.op in REDIRECTS:
                redirect, redirect_fd = t.op, t.fd
                continue
            finish(t.op)
            if t.op == '(':
                out.append('push')
            elif t.op == ')':
                out.append('pop')
            continue
        if redirect:
            cur.redirs.append((redirect, t))
            cur.fds.append(redirect_fd)
            redirect = None
            continue
        if not cur.words and not t.quoted and not cur.header:
            if t.text in ('while', 'until', 'if', 'elif'):
                in_cond = cur.cond = True
                continue
            if t.text in ('then', 'do'):
                in_cond = cur.cond = cond
                continue
            if t.text in KEYWORDS:
                continue
            if t.text in HEADERS:
                cur.header = True
        cur.words.append(t)
    finish()
    return out


# Wrappers that run another command: name -> options that take a separate argument.
WRAPPERS = {
    'sudo': {'-u', '-g', '-C', '-D', '-h', '-p', '-r', '-R', '-t', '-U', '-T', '--user', '--group',
             '--close-from', '--chdir', '--host', '--prompt', '--role', '--chroot', '--type',
             '--other-user', '--command-timeout'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'nice': {'-n', '--adjustment'},
    'ionice': {'-c', '-n', '-p', '-P', '-u', '--class', '--classdata'},
    'chrt': set(),
    'env': {'-u', '--unset', '-C', '--chdir', '-S', '--split-string'},
    'nohup': set(), 'setsid': set(), 'command': set(), 'exec': {'-a'}, 'time': set(),
    'stdbuf': {'-i', '-o', '-e'}, 'caffeinate': set(), 'unbuffer': set(),
    'xargs': {'-I', '-n', '-P', '-d', '-L', '-s', '-E', '-a', '--max-args',
              '--max-procs', '--delimiter', '--arg-file', '--replace'},
    'flock': {'-w', '--timeout', '-E', '--conflict-exit-code'},
}
WRAPPER_POSITIONALS = {'timeout': 1, 'chrt': 1, 'flock': 1}


def short_cluster(word, takes):
    """Read a single-dash option cluster as getopt does: -vt DIR, -nuroot, -0I{}.
    Return (flags, value, wants_next): one '-x' per letter, up to the first letter in takes,
    whose value is the rest of the cluster, or the next word when wants_next. A character
    that cannot be an option letter (the . of sed -i.bak) ends the cluster and stays on the
    flag before it."""
    flags = []
    for k in range(1, len(word)):
        if flags and not word[k].isalnum():
            flags[-1] += word[k:]
            break
        flags.append('-' + word[k])
        if flags[-1] in takes:
            rest = word[k + 1:]
            return flags, rest or None, not rest
    return flags, None, False


def peel(words):
    """Strip leading assignments and wrapper commands; return (assignments, argv words)."""
    assigns = []
    i = 0
    while i < len(words) and ASSIGNMENT.match(words[i].text) and not words[i].text.startswith('='):
        assigns.append(words[i])
        i += 1
    while i < len(words):
        name = os.path.basename(words[i].text)
        if name not in WRAPPERS:
            break
        if name == 'command' and i + 1 < len(words) and words[i + 1].text in ('-v', '-V'):
            break
        takes = WRAPPERS[name]
        i += 1
        positionals = WRAPPER_POSITIONALS.get(name, 0)
        while i < len(words):
            t = words[i].text
            if t == '--':
                i += 1
                break
            if name in ('env', 'sudo') and ASSIGNMENT.match(t):
                i += 1
                continue
            if t.startswith('-') and len(t) > 1:
                wants_next = t in takes if t.startswith('--') else short_cluster(t, takes)[2]
                i += 2 if wants_next else 1
                continue
            if positionals:
                positionals -= 1
                i += 1
                continue
            break
    return assigns, words[i:]


def shell_c_body(args, shell='bash'):
    """The command string of bash/sh -c (also -lc, -ec and other clusters holding c), or None.
    -o and -O take a value: bash and dash give each one in a cluster the next word and read
    on (-euo pipefail, -oc pipefail 'cmd'); zsh reads -o as getopt does (-opipefail)."""
    getopt = os.path.basename(shell) == 'zsh'
    seen_c = False
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a in ('--rcfile', '--init-file'):
            i += 1
        elif a in ('--', '-'):
            return args[i] if seen_c and i < len(args) else None
        elif re.fullmatch(r'[-+][a-zA-Z]+', a):
            for k in range(1, len(a)):
                seen_c = seen_c or a[0] + a[k] == '-c'
                if a[k] == 'o' or (a[k] == 'O' and not getopt):
                    if getopt:
                        i += 0 if a[k + 1:] else 1
                        break
                    i += 1
        elif not a.startswith('--'):
            return a if seen_c else None
    return None


def options_and_operands(args, takes_value=(), stop_at_operand=False):
    """Split argv tail into (options, operands). A cluster such as -vt becomes -v, -t; an
    option in takes_value is followed in options by its value, attached or the next word."""
    opts, operands = [], []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--':
            operands.extend(args[i + 1:])
            break
        if a.startswith('-') and len(a) > 1 and not (stop_at_operand and operands):
            if a.startswith('--'):
                flags, value, wants_next = [a], None, a in takes_value
            else:
                flags, value, wants_next = short_cluster(a, takes_value)
            opts.extend(flags)
            if value is not None:
                opts.append(value)
            elif wants_next and i + 1 < len(args):
                opts.append(args[i + 1])
                i += 1
        else:
            operands.append(a)
        i += 1
    return opts, operands
