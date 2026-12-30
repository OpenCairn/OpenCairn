#!/usr/bin/env python3
"""PreToolUse guard: the single owner of the vault write lock (_shared-rules.md section 5).

Denies a tool call that would change a note inside $VAULT_PATH without going
through OpenCairn's locked writers. A note is a NOTE_SUFFIXES file, or for a
shell command a folder holding one: code, HTML, JSON, scripts, notebooks,
build output and binaries kept in the vault are written by their own tools.
  - Edit, Write, MultiEdit and NotebookEdit aimed at a vault note;
  - the Obsidian MCP tools that write, delete, or change frontmatter or tags
    (their read-only operations pass);
  - Bash commands that change a note directly: output redirection, tee,
    sed -i, perl -i, cp/mv/install/rsync into the vault, mv or rm of a vault
    file (unquoted glob patterns are expanded first), rsync --delete or
    --remove-source-files on a vault folder, find -delete or -exec rm under
    the vault, truncate, and python code that writes a vault path.

Warns, without denying, when a shell command puts a recording, image, archive or
other IMPORT_SUFFIXES file straight into the vault: a copy, adb pull, redirection
or python image save. Another session may be writing the same path.

Passes: the locked writers themselves (WRITERS below), reads, git (its own
.git writes included), text that merely mentions a vault path, and anything
it cannot read. Without a usable VAULT_PATH only the Obsidian MCP writes are
denied, because that server writes nowhere but the vault.

Wire with wire-guard-hooks.sh (see /setup-hooks). Output follows the
PreToolUse contract: a deny prints hookSpecificOutput.permissionDecision
"deny" with a reason; a warning prints additionalContext; a pass prints nothing.
"""
import glob
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_shell as sh  # noqa: E402

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
# OpenCairn scripts that write vault files under the canonical lock.
WRITERS = {
    'locked-edit.sh', 'locked-ingress.sh', 'write-session.sh', 'update-session-section.sh',
    'add-forward-link.sh', 'write-tickler.sh', 'backfill-files-updated.sh',
    'panel-run-record.sh', 'provenance-write.py', 'provenance-finish.sh',
    'set-project-status.py', 'archive-namespace-migration.py',
}
EDITORS = {'Edit', 'Write', 'MultiEdit', 'NotebookEdit'}
OBSIDIAN_WRITE = re.compile(r'mcp__obsidian__obsidian_(write|append|patch|replace).*')
OBSIDIAN_READ_OPERATIONS = {
    'mcp__obsidian__obsidian_manage_frontmatter': {'get'},
    'mcp__obsidian__obsidian_manage_tags': {'list'},
}

LOCKED_EDIT = '"%s"' % os.path.join(SCRIPTS, 'locked-edit.sh')
LOCKED_INGRESS = '"%s"' % os.path.join(SCRIPTS, 'locked-ingress.sh')
FIX_TEXT = ('Use ' + LOCKED_EDIT + ' "<absolute-target>" --replace (stdin: OLD, a line '
            '========OPENCAIRN-LOCKED-EDIT-SEP========, then NEW) or --append for text, or '
            '--replace-whole <sha256 recorded when you read it|MISSING> < <staged-file> to '
            'write a whole file. Session logs use write-session.sh or update-session-section.sh '
            'in the same folder.')
FIX_COPY = ('Copy a new file in, binary included, with ' + LOCKED_INGRESS + ' "$VAULT_PATH" '
            '<source> <absolute-destination> (add --move to move a source from outside the '
            'vault). Replace an existing file with ' + LOCKED_EDIT + ' "<absolute-target>" '
            '--replace-whole <its sha256 recorded when you read it> < <source>.')
FIX_MOVE = ('Move a note inside the vault with ' + LOCKED_EDIT + ' "<absolute-source>" --move '
            '"<absolute-destination>" <source-sha256>; it heals links.')
FIX_DELETE = ('No locked writer deletes or moves files out of the vault: ask the user to '
              'do it, or change the content with ' + LOCKED_EDIT + '.')
TAIL = ' Full rules: _shared-rules.md section 5. On a conflict re-read; never fall back to an unlocked write.'
FIXES = {'text': FIX_TEXT, 'copy': FIX_COPY, 'move': FIX_MOVE, 'delete': FIX_DELETE}

# Options that take a separate value, per command, so the value is not read as a path.
CP_VALUE = {'-t', '--target-directory', '-S', '--suffix'}
INSTALL_VALUE = CP_VALUE | {'-m', '--mode', '-o', '--owner', '-g', '--group'}
RSYNC_VALUE = {'-e', '--rsh', '-f', '--filter', '--exclude', '--include', '--exclude-from',
               '--include-from', '--files-from', '--chmod', '--chown', '--rsync-path', '--timeout',
               '--bwlimit', '-T', '--temp-dir', '--partial-dir', '--backup-dir', '--log-file',
               '--password-file', '--port', '-M', '--remote-option', '--max-size', '--min-size',
               '--compare-dest', '--copy-dest', '--link-dest', '-B', '--block-size', '--info',
               '--debug', '--out-format', '--suffix', '--modify-window', '--skip-compress'}
SED_VALUE = {'-e', '--expression', '-f', '--file', '-l', '--line-length'}
PERL_VALUE = {'-e', '-E', '-I', '-M', '-m'}
PYTHON_VALUE = {'-c', '-m', '-W', '-X', '--check-hash-based-pycs'}
TRUNCATE_VALUE = {'-s', '--size', '-r', '--reference'}
SHELLS = {'bash', 'sh', 'zsh', 'dash'}
PYTHONS = re.compile(r'python(3(\.\d+)?)?\Z')
UNKNOWN = '\x00'  # stands for the unknowable part of a path
# Files the shell check protects. Concurrent sessions edit notes; other files in
# the vault (site code, build output, binaries) are produced by their own tools.
NOTE_SUFFIXES = ('.md', '.canvas', '.base')
# Files people import into a vault rather than build there. Copying one in outside the
# lock is warned about, not denied.
IMPORT_SUFFIXES = (
    '.mp3', '.m4a', '.wav', '.flac', '.ogg', '.opus', '.aac', '.mp4', '.mov', '.mkv', '.webm',
    '.png', '.jpg', '.jpeg', '.heic', '.webp', '.gif', '.tif', '.tiff', '.dng', '.arw',
    '.pdf', '.epub', '.docx', '.xlsx', '.pptx', '.zip', '.tar', '.gz', '.tgz', '.xz', '.7z')
NOTE_SCAN_LIMIT = 5000  # entries examined when deciding whether a folder holds notes
GLOB_FOLDER_LIMIT = 200  # matched folders examined per glob pattern
GLOB_MARKS = {'*': '\x01', '?': '\x02', '[': '\x03'}  # unquoted glob characters, during expansion


def is_note(target):
    """True when changing target can change a note: a note file, or a folder holding one.
    A name hidden behind an unknowable part ($f, $(...)) does not count."""
    if not target:
        return False
    if target.lower().endswith(NOTE_SUFFIXES):
        return True
    if UNKNOWN in target or not os.path.isdir(target):
        return False
    seen = 0
    for _root, _dirs, files in os.walk(target):
        for name in files:
            if name.lower().endswith(NOTE_SUFFIXES):
                return True
        seen += len(files) + len(_dirs)
        if seen > NOTE_SCAN_LIMIT:
            return True  # too large to rule out; treat as holding notes
    return False


def is_import(source):
    """True when source is an imported kind of file, or a folder holding one."""
    if not source:
        return False
    if source.lower().endswith(IMPORT_SUFFIXES):
        return True
    if UNKNOWN in source or not os.path.isdir(source):
        return False
    seen = 0
    for _root, dirs, files in os.walk(source):
        if any(name.lower().endswith(IMPORT_SUFFIXES) for name in files):
            return True
        seen += len(files) + len(dirs)
        if seen > NOTE_SCAN_LIMIT:
            return False
    return False


def first_note(paths, folders):
    """The first of paths that is a note or, with folders, a folder holding one."""
    note = next((p for p in paths if p.lower().endswith(NOTE_SUFFIXES)), None)
    if note or not folders:
        return note
    # Every folder is walked before the glob is cleared, so bound how many.
    dirs = [p for p in paths if os.path.isdir(p)][:GLOB_FOLDER_LIMIT]
    return next((d for d in dirs if is_note(d)), None)


def find_spares_notes(expr):
    """True when a find expression cannot select a note: every -name/-iname pattern ends in a
    fixed suffix other than a note's, with no -o to add another branch, or it selects only
    empty directories."""
    if '-empty' in expr and any(a == '-type' and b == 'd' for a, b in zip(expr, expr[1:])):
        return True
    names = [b for a, b in zip(expr, expr[1:]) if a in ('-name', '-iname')]
    if not names or {'-o', '-or', ','} & set(expr):
        return False
    return all(not n.endswith(('*', '?', ']')) and not n.lower().endswith(NOTE_SUFFIXES)
               for n in names)


def into(dest, source, is_dir):
    """The path a copy or move of source into dest produces."""
    if dest and is_dir:
        return os.path.join(dest, os.path.basename(source.rstrip('/')))
    return dest


def deny(reason):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                   'permissionDecisionReason': reason}}


def warn(text):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': text}}


def vault_root():
    raw = os.environ.get('VAULT_PATH', '')
    if not raw:
        return None
    root = Path(os.path.expanduser(raw))
    return root if root.is_absolute() and root.is_dir() else None


class Scope:
    """Resolves shell paths against the tracked working directory and variables."""

    def __init__(self, vault, cwd):
        self.vault = vault
        self.vault_real = vault.resolve()
        self.cwd = cwd
        self.vars = {'VAULT_PATH': str(vault), 'HOME': str(Path.home())}

    def expand(self, text):
        """Expand known variables and a leading ~. Unknowable parts ($1, $(...), an unset
        variable) become UNKNOWN, so a known directory prefix still places the path."""
        text = re.sub(r'\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`', UNKNOWN, text)
        if '$(' in text:
            text = text.split('$(', 1)[0] + UNKNOWN

        def var(m):
            name = m.group(1) or m.group(2)
            return self.vars.get(name, UNKNOWN) if name else UNKNOWN

        def param(m):
            """${VAR:?msg}, ${VAR:-word}, ${VAR:=word}, ${VAR:+word} and their colon-less forms."""
            name, op, word = m.group(1), m.group(2), m.group(3)
            if name not in self.vars:
                return UNKNOWN
            value = self.vars[name]
            empty = value == '' if op.startswith(':') else False
            if op.endswith('+'):
                return '' if empty else self.expand(word)
            if op.endswith(('-', '=')) and empty:
                return self.expand(word)
            return value
        text = re.sub(r'\$\{([A-Za-z_]\w*)(:?[-=?+])([^}]*)\}', param, text)
        text = re.sub(r'\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)|\$\{[^}]*\}|\$[\d@*#?!$-]', var, text)
        if text == '~' or text.startswith('~/'):
            text = str(Path.home()) + text[1:]
        return text

    def path(self, text):
        """Absolute, normalised path for a shell word; None when its location is unknowable."""
        value = self.expand(text) if text is not None else None
        if not value or value.startswith(UNKNOWN):
            return None
        if not os.path.isabs(value):
            if self.cwd is None:
                return None
            value = os.path.join(self.cwd, value)
        return os.path.normpath(value)

    def inside(self, value):
        """True when an absolute path lies in the vault (itself included), git internals excepted."""
        if value is None:
            return False
        p = Path(value)
        for root, candidate in ((self.vault, p), (self.vault_real, self._real(p))):
            if candidate is None:
                continue
            try:
                rest = candidate.relative_to(root)
            except ValueError:
                continue
            return '.git' not in rest.parts
        return False

    @staticmethod
    def _real(p):
        try:
            return Path(os.path.realpath(p))
        except (OSError, ValueError):
            return None

    def glob(self, word, anywhere):
        """What the shell expands word's unquoted glob characters to, as absolute paths.
        Without anywhere, only the matches inside the vault, and None when the pattern
        cannot reach it. None too when the pattern cannot be placed or matches nothing."""
        chars = list(word.text)
        for k in word.globs:
            chars[k] = GLOB_MARKS[chars[k]]
        text = ''.join(chars)
        pattern = self.path(text)
        if pattern is None or UNKNOWN in pattern:
            return None
        base = os.path.dirname(re.split('[\x01-\x03]', pattern, maxsplit=1)[0] + 'x')
        roots = (self.vault, self.vault_real)
        if not anywhere and not self.inside(base) and not any(
                b == r or b in r.parents for b in (Path(base), self._real(base)) for r in roots):
            return None  # spares ordinary commands a walk of folders far from the vault
        pattern = glob.escape(pattern).replace('\x03^', '\x03!')
        for char, mark in GLOB_MARKS.items():
            pattern = pattern.replace(mark, char)
        matches = sorted(glob.glob(pattern + '/' * text.endswith('/')))
        if not matches or anywhere:
            return matches or None
        placed = {d: self.inside(d) for d in {os.path.dirname(m.rstrip('/')) for m in matches}}
        return [m for m in matches
                if placed[os.path.dirname(m.rstrip('/'))] or Path(m) in roots]

    def in_vault(self, text):
        return self.inside(self.path(text))


def editor_target(event, vault):
    data = event.get('tool_input') or {}
    name = data.get('file_path') or data.get('notebook_path')
    if not isinstance(name, str) or not name:
        return None
    cwd = event.get('cwd') or os.getcwd()
    scope = Scope(vault, cwd)
    target = scope.path(name)
    return target if scope.inside(target) else None


def obsidian_reason(tool, data):
    target = (data or {}).get('target') or {}
    where = target.get('path') if isinstance(target, dict) else None
    label = ('"$VAULT_PATH/%s"' % where) if isinstance(where, str) and where else 'the note'
    if tool == 'mcp__obsidian__obsidian_delete_note':
        return 'Vault write lock: %s deletes %s outside the lock. %s' % (tool, label, FIX_DELETE)
    if tool in OBSIDIAN_READ_OPERATIONS:
        if (data or {}).get('operation') in OBSIDIAN_READ_OPERATIONS[tool]:
            return None
        return ('Vault write lock: %s with operation %r changes %s outside the lock. Edit the '
                'frontmatter or tag text with %s.' % (tool, (data or {}).get('operation'), label, FIX_TEXT))
    if OBSIDIAN_WRITE.fullmatch(tool):
        return 'Vault write lock: %s writes %s outside the lock. %s' % (tool, label, FIX_TEXT)
    return None


def python_writes(code, scope):
    """Vault paths a python snippet writes, and those it saves images to, by literal path or a
    variable bound to one."""
    found = []
    literals = {}
    for m in re.finditer(r'''\b([A-Za-z_]\w*)\s*=\s*(?:Path\(\s*)?[rbf]?(['"])(.+?)\2(?=\s*\)?\s*(?:$|[;#]))''', code, re.M):
        literals[m.group(1)] = m.group(3)

    def judge(expr):
        expr = expr.strip()
        m = re.match(r'''(?:Path\(\s*|os\.path\.join\(\s*)?[rbf]?(['"])(.+?)\1''', expr)
        if m:
            value = m.group(2)
        else:
            name = re.match(r'([A-Za-z_]\w*)', expr)
            value = literals.get(name.group(1)) if name else None
            if value is None:
                return None  # a computed path: cannot tell, so let it through
        if '{' in value:  # an f-string: only an absolute prefix is known
            value = value.split('{', 1)[0]
            if not (value.startswith(('/', '~', '$')) and len(value) > 1):
                return None
        target = scope.path(value)
        return target if scope.inside(target) else None

    for m in re.finditer(r'''\bopen\(\s*([^,()]+(?:\([^()]*\))?[^,()]*)\s*,\s*(?:mode\s*=\s*)?['"]([^'"]*)['"]''', code):
        if re.search('[wax+]', m.group(2)):
            found.append(judge(m.group(1)))
    for m in re.finditer(r'''((?:Path\(\s*[rbf]?['"][^'"]+['"]\s*\))|[A-Za-z_]\w*)(?:\s*/\s*[^.\n]+?)?\.(write_text|write_bytes|unlink|touch)\(''', code):
        found.append(judge(m.group(1)))
    for m in re.finditer(r'''\bshutil\.(?:copy\w*|move)\(\s*[^,]+,\s*([^),]+)''', code):
        found.append(judge(m.group(1)))
    for m in re.finditer(r'''\bos\.(?:remove|unlink|rename|replace)\(\s*([^),]+)''', code):
        found.append(judge(m.group(1)))
    arg = r'''((?:'[^'\n]*'|"[^"\n]*"|\([^()]*\)|[^,()'"])+)'''
    for m in re.finditer(r'''\bos\.(?:rename|replace)\(''' + arg + ',' + arg, code):
        # judge() sees only the leading folder of a joined path, so a file name that ends
        # the argument settles whether the destination can be a note.
        name = re.search(r'''\.\w+(?=['"][\s)]*\Z)''', m.group(2))
        if not name or name.group().lower() in NOTE_SUFFIXES:
            found.append(judge(m.group(2)))
    # judge() keeps only the leading folder of a joined path, so an image save is recognised
    # by the suffix that ends its argument. It is an import: warned about, never denied.
    imports = []
    for m in re.finditer(r'''(?:\.(?:save|savefig|imsave)|\bimwrite)\(''' + arg, code):
        name = re.search(r'''\.\w+(?=['"][\s)]*\Z)''', m.group(1))
        if name and name.group().lower() in IMPORT_SUFFIXES:
            imports.append(judge(m.group(1)))
    return [f for f in found if f], [f for f in imports if f]


def command_findings(cmd, scope):
    """(kind, what, target) for each vault write this simple command makes."""
    findings = []
    for op, w in cmd.redirs:
        if op in sh.WRITE_REDIRECTS or (op == '>&' and not re.fullmatch(r'\d+|-', w.text)):
            if scope.in_vault(w.text):
                findings.append(('text', 'redirection %s' % op, scope.path(w.text)))
    assigns, words = sh.peel(cmd.words)
    for a in assigns:
        name, value = sh.ASSIGNMENT.match(a.text).groups()
        scope.vars[name] = scope.expand(value)
    if not words:
        return findings
    argv = [w.text for w in words]
    prog = os.path.basename(argv[0])
    args = argv[1:]
    if prog in ('export', 'local', 'declare', 'readonly', 'typeset'):
        for a in args:
            m = sh.ASSIGNMENT.match(a)
            if m:
                scope.vars[m.group(1)] = scope.expand(m.group(2))
        return findings
    if prog in ('cd', 'pushd'):
        operands = [a for a in args if not a.startswith('-')]
        scope.cwd = scope.path(operands[0]) if operands else str(Path.home())
        return findings
    if prog in WRITERS:
        return findings
    if prog in SHELLS or PYTHONS.match(prog):
        script = next((a for a in args if not a.startswith('-')), None)
        if script and os.path.basename(script) in WRITERS:
            return findings

    def hit(kind, what, operand):
        target = scope.path(operand)
        if scope.inside(target):
            findings.append((kind, what, target))

    globbed = {w.text: w for w in words[1:] if w.globs}

    def expanded(operands, anywhere=False, folders=True):
        """operands with each glob pattern replaced by the first note it matches, or dropped
        when it matches only other files. One that matches nothing stays as typed, as in bash."""
        out = []
        for operand in operands:
            matches = scope.glob(globbed[operand], anywhere) if operand in globbed else None
            if matches is None:
                out.append(operand)
            else:
                note = first_note(matches, folders)
                out.extend([note] if note else [])
        return out

    if prog in ('cp', 'install', 'rsync', 'scp', 'mv'):
        value = {'cp': CP_VALUE, 'mv': CP_VALUE, 'install': INSTALL_VALUE,
                 'rsync': RSYNC_VALUE, 'scp': {'-P', '-i', '-o', '-F', '-J', '-l', '-c', '-S'}}[prog]
        opts, operands = sh.options_and_operands(args, value)
        if prog == 'install' and ('-d' in opts or '--directory' in opts):
            return findings
        if prog == 'rsync' and any(o == '--dry-run' or re.fullmatch(r'-[a-zA-Z]*n[a-zA-Z]*', o)
                                   for o in opts):
            return findings
        target_dir = None
        for i, o in enumerate(opts):
            if prog in ('rsync', 'scp'):
                break  # rsync -t is --times; neither takes a target-directory option
            if o in ('-t', '--target-directory') and i + 1 < len(opts):
                target_dir = opts[i + 1]
            elif o.startswith('--target-directory='):
                target_dir = o.split('=', 1)[1]
        if target_dir is None and len(operands) < 2:
            return findings
        dest = target_dir if target_dir is not None else operands[-1]
        sources = operands if target_dir is not None else operands[:-1]
        remote = re.compile(r'^[^/]*:')
        if prog == 'rsync':
            # These remove files rather than copy them: judge the folder itself, since a
            # wipe adds nothing for a copy check to see (an empty source, for one).
            if '--remove-source-files' in opts:
                findings.extend(('delete', 'rsync --remove-source-files', scope.path(s))
                                for s in expanded(sources) if scope.in_vault(s))
            if (any(o == '--del' or o.startswith('--delete') for o in opts)
                    and not remote.match(dest) and scope.in_vault(dest)):
                findings.append(('delete', 'rsync --delete', scope.path(dest)))
        if prog in ('rsync', 'scp') and remote.match(dest):
            return findings
        dest_in = scope.in_vault(dest)
        dest_path = scope.path(dest)
        dest_dir = (target_dir is not None or len(sources) > 1 or dest.endswith('/')
                    or (dest_path is not None and os.path.isdir(dest_path)))
        if dest_in:
            for s in sources:
                if prog == 'mv' and scope.in_vault(s):
                    continue  # a move inside the vault imports nothing
                matches = scope.glob(globbed[s], True) if s in globbed else None
                source = next((m for m in matches or [scope.path(s) or s] if is_import(m)), None)
                if source:
                    findings.append(('import', prog, into(dest_path, source, dest_dir)))
        if prog == 'mv' or dest_in:
            recursive = prog == 'mv' or {'-r', '-R', '-a', '--recursive', '--archive'} & set(opts)
            sources = expanded(sources, anywhere=dest_in, folders=bool(recursive))
        if prog == 'mv':
            moved = sorted((s for s in sources if scope.in_vault(s)),
                           key=lambda s: not is_note(scope.path(s)))  # name a note first
            if moved and dest_in:
                findings.append(('move', 'mv', scope.path(moved[0])))
            elif moved:
                findings.append(('delete', 'mv out of the vault', scope.path(moved[0])))
            elif dest_in:
                findings.extend(('copy', 'mv', into(dest_path, s, dest_dir), scope.path(s))
                                for s in sources)
        elif dest_in:
            findings.extend(('copy', prog, into(dest_path, s, dest_dir), scope.path(s))
                            for s in sources)
    elif prog == 'adb' and 'pull' in args:
        paths = [a for a in args[args.index('pull') + 1:] if a not in ('-a', '-p', '-q', '-Z')]
        if '-z' in paths:
            del paths[paths.index('-z'):paths.index('-z') + 2]
        dest = paths[-1] if len(paths) > 1 else '.'
        if paths and scope.in_vault(dest):
            findings.append(('import', 'adb pull', scope.path(dest)))
    elif prog == 'tee':
        for operand in sh.options_and_operands(args)[1]:
            hit('text', 'tee', operand)
    elif prog == 'sed':
        opts, operands = sh.options_and_operands(args, SED_VALUE)
        if any(re.match(r'-[a-zA-Z]*i', o) or o.startswith('--in-place') for o in opts):
            scripted = any(o in ('-e', '--expression', '-f', '--file') or
                           o.startswith(('--expression=', '--file=')) for o in opts)
            for operand in (operands if scripted else operands[1:]):
                hit('text', 'sed -i', operand)
    elif prog == 'perl':
        opts, operands = sh.options_and_operands(args, PERL_VALUE, stop_at_operand=True)
        if any(re.match(r'-[a-zA-Z0-9]*i', o) for o in opts):
            scripted = any(o in ('-e', '-E') for o in opts)
            for operand in (operands if scripted else operands[1:]):
                hit('text', 'perl -i', operand)
    elif prog == 'truncate':
        for operand in sh.options_and_operands(args, TRUNCATE_VALUE)[1]:
            hit('text', 'truncate', operand)
    elif prog in ('rm', 'unlink', 'shred'):
        for operand in expanded(sh.options_and_operands(args)[1]):
            if re.fullmatch(r'\..+\.lock', os.path.basename(operand)):  # lock files, not notes
                continue
            hit('delete', prog, operand)
    elif prog == 'find':
        roots, i = [], 0
        while i < len(args) and (args[i] in ('-H', '-L', '-P', '-D') or re.fullmatch(r'-O\d', args[i])):
            i += 2 if args[i] == '-D' else 1
        while i < len(args) and not args[i].startswith(('-', '(', '!', ',')):
            roots.append(args[i])
            i += 1
        expr = args[i:]
        removers = [expr[k + 1] for k, a in enumerate(expr[:-1])
                    if a in ('-exec', '-execdir', '-ok', '-okdir')]
        what = ('find -delete' if '-delete' in expr else
                'find -exec rm' if any(os.path.basename(r) in ('rm', 'unlink', 'shred')
                                       for r in removers) else None)
        if what and not find_spares_notes(expr):
            for root in roots or ['.']:
                hit('delete', what, root)
    elif PYTHONS.match(prog):
        code = None
        opts, operands = sh.options_and_operands(args, PYTHON_VALUE, stop_at_operand=True)
        ends = next((o for o in opts if o in ('-c', '-m')), None)  # either ends the options
        if ends == '-c':
            k = opts.index('-c') + 1
            code = opts[k] if k < len(opts) else None
        elif ends is None and operands[:1] in ([], ['-']):
            code = next((w.body for op, w in cmd.redirs if op in ('<<', '<<-') and w.body), None)
            if code is None:
                code = next((w.text for op, w in cmd.redirs if op == '<<<'), None)
        if code:
            writes, imports = python_writes(code, scope)
            findings.extend(('text', 'python code', target) for target in writes)
            findings.extend(('import', 'python image save', target) for target in imports)
    elif prog in SHELLS and sh.shell_c_body(args, prog) is not None:
        # The inner shell is a child process: its cd and assignments do not come back.
        saved = scope.cwd, dict(scope.vars)
        findings.extend(bash_findings(sh.shell_c_body(args, prog), scope))
        scope.cwd, scope.vars = saved
    return findings


def bash_findings(command, scope):
    findings = []
    stack = []
    for item in sh.commands(command):
        if item == 'push':
            stack.append((scope.cwd, dict(scope.vars)))
        elif item == 'pop':
            if stack:
                scope.cwd, scope.vars = stack.pop()
        else:
            findings.extend(command_findings(item, scope))
    return findings


def check(event):
    if event.get('hook_event_name', 'PreToolUse') != 'PreToolUse':
        return None
    tool = event.get('tool_name', '')
    data = event.get('tool_input') or {}
    if tool.startswith('mcp__obsidian__'):
        reason = obsidian_reason(tool, data)
        return reason and reason + TAIL
    vault = vault_root()
    if vault is None:
        return None
    if tool in EDITORS:
        target = editor_target(event, vault)
        if target and is_note(target):
            return 'Vault write lock: %s would write "%s" outside the lock. %s%s' % (
                tool, target, FIX_TEXT, TAIL)
        return None
    if tool == 'Bash':
        command = data.get('command')
        if not isinstance(command, str):
            return None
        cwd = event.get('cwd') or os.getcwd()
        try:
            findings = bash_findings(command, Scope(vault, cwd))
        except (sh.ParseError, RecursionError):
            return None
        imports = [f for f in findings if f[0] == 'import' or (
            f[0] == 'text' and f[2] and f[2].lower().endswith(IMPORT_SUFFIXES))]
        findings = [f for f in findings if f[0] != 'import']
        # A copied folder counts when the source folder holds notes.
        findings = [f[:3] for f in findings
                    if is_note(f[2]) or (len(f) > 3 and f[3] and is_note(f[3]))]
        if not findings:
            if not imports:
                return None
            _kind, what, target = imports[0]
            return warn('Vault write lock: %s puts "%s" into the vault outside the lock, so it can '
                        'overwrite another session\'s work. Write to a folder outside the vault '
                        'first. %s' % (what, target.replace(UNKNOWN, '...'), FIX_COPY))
        lines, kinds = [], []
        for kind, what, target in findings:
            line = '%s on "%s"' % (what, target.replace(UNKNOWN, '...'))
            if line not in lines:
                lines.append(line)
            if kind not in kinds:
                kinds.append(kind)
        return ('Vault write lock: this command changes a note without the lock (%s). %s%s'
                % ('; '.join(lines[:5]), ' '.join(FIXES[k] for k in kinds), TAIL))
    return None


def main():
    try:
        event = json.load(sys.stdin)
        reason = check(event) if isinstance(event, dict) else None
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError):
        return 0  # an unreadable event is not evidence of a vault write
    if reason:
        print(json.dumps(reason if isinstance(reason, dict) else deny(reason)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
