"""TJ-5650: the gate's shell stage. scripts/check-shell.sh runs shellcheck
(Ubuntu's package, 0.9.0) at its default severity, with no rc file, over
every tracked shell script and over the scripts written from quoted
heredocs (install.sh's shim and launcher, the pre-push wrapper
scripts/dev-setup.sh installs); scripts/ci.sh's `shell` stage and
tests.yml's lint job both run it. Every tracked shell script is linted or
named as left out, with why; every in-line exception carries its reason;
the held texts are what those scripts write; it fails closed.

The runs here work in folders of their own: a copy of the scripts with
planted defects, a PATH without shellcheck, stand-ins for shellcheck.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _paths

REPO = _paths.REPO
SCRIPT = REPO / "scripts" / "check-shell.sh"
CI_SH = REPO / "scripts" / "ci.sh"
TESTS_YML = REPO / ".github" / "workflows" / "tests.yml"
_BASH = shutil.which("bash")
_GIT = shutil.which("git")
_SHELLCHECK = shutil.which("shellcheck")

# The one reading of "a shell script" (scripts/check_architecture.py's).
_spec = importlib.util.spec_from_file_location("check_architecture", REPO / "scripts" / "check_architecture.py")
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)

# A shellcheck directive: a comment whose text starts with the word. The
# forms an exception may take: a disable with its reason, or a dialect.
_DIRECTIVE = re.compile(r"#\s*shellcheck\s+(.*)$")
_DIRECTIVE_OK = (re.compile(r"disable=SC\d{4}(?:,SC\d{4})*\s+#\s+\(\S.*\)\s*"),
                 re.compile(r"shell=(?:sh|bash|dash|ksh)\s*(?:#.*)?"))
_WORD_START = " \t;&|()"


def _comment_at(line):
    """Where the line's shell comment starts, or -1: the first `#` at the
    start of a word, outside quotes (`f() { # c`, not `$#`, `"a #b"`)."""
    single = double = escaped = False
    for i, ch in enumerate(line):
        if escaped:
            escaped = False
        elif single:
            single = ch != "'"
        elif ch == "\\":
            escaped = True
        elif double:
            double = ch != '"'
        elif ch == "'":
            single = True
        elif ch == '"':
            double = True
        elif ch == "#" and (i == 0 or line[i - 1] in _WORD_START):
            return i
    return -1


def _directives(text):
    """[(line number, directive text)] of the shellcheck directives in a
    script: on a line of its own, after code, with any keys."""
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        at = _comment_at(line)
        m = _DIRECTIVE.match(line, at) if at >= 0 else None
        if m:
            found.append((n, m.group(1).strip()))
    return found


def _directive_ok(text):
    return any(rx.fullmatch(text) for rx in _DIRECTIVE_OK)


def _run(args, cwd, env=None, timeout=300):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=timeout, check=False)


def _listing(script=SCRIPT):
    """({linted path}, {excluded path: why}, [(file, marker)] held) of the
    script's --list."""
    r = _run([_BASH, str(script), "--list"], REPO)
    if r.returncode != 0:
        raise AssertionError(r.stdout + r.stderr)
    linted, excluded, held = set(), {}, []
    for ln in r.stdout.splitlines():
        kind, _, rest = ln.partition(" ")
        if kind == "lint":
            linted.add(rest)
        elif kind == "excluded":
            path, _, why = rest.partition("  ")
            excluded[path] = why.strip()
        elif kind == "held":
            held.append(tuple(rest.split(" ")))
        else:
            raise AssertionError(f"--list: unread line {ln!r}")
    return linted, excluded, held


def _tracked():
    """The tracked files (git ls-files), or None outside a git checkout."""
    if not _GIT:
        return None
    r = _run(["git", "ls-files", "-z"], REPO, timeout=120)
    if r.returncode != 0:
        return None
    return [p for p in r.stdout.split("\0") if p and (REPO / p).is_file()]


def _stand_in(folder, body):
    """A shellcheck stand-in in `folder`, first on the PATH it returns:
    version 0.9.0, then `body` for a lint."""
    folder.mkdir(exist_ok=True)
    fake = folder / "shellcheck"
    fake.write_text("#!/bin/sh\n"
                    "case \"$1\" in --version) printf 'ShellCheck\\nversion: 0.9.0\\n'; exit 0 ;; esac\n"
                    + body)
    fake.chmod(0o755)
    return f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"


@unittest.skipUnless(_BASH, "bash required")
class TestWhatIsLinted(unittest.TestCase):

    def test_every_tracked_shell_script_is_linted_or_left_out_with_why(self):
        tracked = _tracked()
        if tracked is None:
            self.skipTest("not a git checkout")
        linted, excluded, _held = _listing()
        shell = {rel for rel in tracked if ca.is_shell_script(REPO / rel)}
        self.assertIn("setup.sh", shell)            # no #!: its suffix says
        self.assertEqual(sorted(shell - linted - set(excluded)), [],
                         "lint it (scripts/check-shell.sh LINTED) or name it in EXCLUDED, with why")
        self.assertEqual(sorted(linted & set(excluded)), [])
        for path, why in excluded.items():
            self.assertTrue((REPO / path).is_file(), f"{path} is left out but gone")
            self.assertGreater(len(why.split()), 3, f"{path}: say why it is left out")
        for path in linted:
            self.assertTrue((REPO / path).is_file(), path)

    def test_a_script_is_read_by_its_first_line_whatever_its_name(self):
        with tempfile.TemporaryDirectory() as d:
            cases = {"a.sh": "", "b.bash": "", "c": "#!/bin/sh\n", "d.py": "#!/usr/bin/env bash\n",
                     "e": "#!/usr/bin/env -S bash -e\n", "f": "#!/usr/bin/env python3\n",
                     "g.txt": "text\n", "h": "#!/usr/bin/env -S python3 -u\n"}
            for name, text in cases.items():
                (Path(d) / name).write_text(text)
            self.assertEqual(sorted(n for n in cases if ca.is_shell_script(Path(d) / n)),
                             ["a.sh", "b.bash", "c", "d.py", "e"])

    def test_the_frozen_installer_copy_is_the_one_left_out(self):
        _linted, excluded, _held = _listing()
        self.assertEqual(list(excluded), ["tests/_support/release_installer_before_copies.sh"])

    def test_the_held_scripts(self):
        _linted, _excluded, held = _listing()
        self.assertEqual(held, [("install.sh", "SHIM"), ("install.sh", "LAUNCH"),
                                ("scripts/dev-setup.sh", "HOOK")])

    def test_no_rc_file_is_read_or_tracked(self):
        # shellcheck takes the rc file nearest each script: one beside a
        # script would widen the exceptions with no word. None is read.
        runs = [ln for ln in SCRIPT.read_text(encoding="utf-8").splitlines()
                if re.search(r"\bshellcheck\b.*-f gcc", ln)]
        self.assertEqual(len(runs), 2, runs)
        for ln in runs:
            self.assertIn("shellcheck --norc ", ln)
        tracked = _tracked()
        if tracked is None:
            self.skipTest("not a git checkout")
        self.assertEqual([p for p in tracked if Path(p).name in (".shellcheckrc", "shellcheckrc")], [])


@unittest.skipUnless(_BASH, "bash required")
class TestTheHeldTextsAreWhatIsWritten(unittest.TestCase):
    """What check-shell lints of a heredoc is the script as written: only the
    head it cannot know (the launcher's versions folder, the comment lines
    the writer prints before the body) is a stand-in."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        held = self.d / "held"
        held.mkdir()
        r = _run([_BASH, str(SCRIPT), "--held", str(held)], REPO)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.held = {p.stem: p.read_text(encoding="utf-8") for p in held.iterdir()}
        self.assertEqual(sorted(self.held), ["HOOK", "LAUNCH", "SHIM"])
        self.env = {"HOME": str(self.d / "home"), "PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8",
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        (self.d / "home").mkdir()

    def tearDown(self):
        self._td.cleanup()

    def _installer(self, function):
        """install.sh's `function` run by bash after its start (sourced
        without its last line, `main "$@"`): what it prints."""
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertTrue(text.endswith('\nmain "$@"\n'), "install.sh's last line")
        lib = self.d / "install_functions.sh"
        lib.write_text(text[:-len('main "$@"\n')], encoding="utf-8")
        r = _run([_BASH, "-c", '. "$0"\n' + function, str(lib)], self.d,
                 env=dict(self.env, TAXJSON_VERSIONS_DIR=str(self.d / "versions")), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def _same_but_the_head(self, written, linted, head):
        """`written` is `linted` but its first lines: linted's are `head`;
        written's are the #! line, comment lines and (when `head` has one)
        a versions= line."""
        self.assertTrue(linted.startswith(head), linted[:200])
        body = linted[len(head):]
        self.assertTrue(body and written.endswith(body), "the body differs from what is written")
        lines = written[:-len(body)].splitlines()
        self.assertEqual(lines[0], "#!/bin/sh")
        tail = lines[-1:] if "versions=" in head else []
        if tail:
            self.assertRegex(tail[0], r"^versions='.+'$")
        for ln in lines[1:len(lines) - len(tail)]:
            self.assertTrue(ln.startswith("#"), f"a line before the heredoc that is not linted: {ln!r}")

    def test_the_shim_is_shim_text_whole(self):
        self.assertEqual(self._installer("shim_text"), self.held["SHIM"])

    def test_the_launcher_is_launcher_text_but_its_versions_folder(self):
        self._same_but_the_head(self._installer("launcher_text"), self.held["LAUNCH"],
                                "#!/bin/sh\nversions='/versions'\n")

    @unittest.skipUnless(_GIT, "bash and git required")
    def test_the_pre_push_wrapper_is_what_dev_setup_installs(self):
        repo = self.d / "repo"
        (repo / "scripts").mkdir(parents=True)
        shutil.copy2(REPO / "scripts" / "dev-setup.sh", repo / "scripts" / "dev-setup.sh")
        r = _run(["git", "init", "-q"], repo, env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = _run([_BASH, "scripts/dev-setup.sh", "--hook-only"], repo, env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        written = (repo / ".git" / "hooks" / "pre-push").read_text(encoding="utf-8")
        self._same_but_the_head(written, self.held["HOOK"],
                                "#!/bin/sh\n# taxjson pre-push wrapper: the tag guard and PII scan\n")


class TestOneScriptForTheGateAndCi(unittest.TestCase):

    def test_ci_sh_has_a_shell_stage_that_runs_the_script(self):
        ci = CI_SH.read_text(encoding="utf-8")
        default = ci[ci.index("# 1. Lint"):]
        self.assertEqual(re.findall(r"(?m)^stage shell (.*)$", default),
                         ["bash scripts/check-shell.sh"])
        code = [ln for ln in ci.splitlines() if not ln.lstrip().startswith("#")]
        self.assertEqual([ln for ln in code if "shellcheck" in ln], [],
                         "the gate runs shellcheck through scripts/check-shell.sh only")

    def test_the_lint_job_runs_the_same_script(self):
        wf = TESTS_YML.read_text(encoding="utf-8")
        job = wf[wf.index("\n  lint:\n"):]
        job = job[:job.index("\n  gates:\n")]
        self.assertIn("\n      - run: bash scripts/check-shell.sh\n", job)
        runs = [ln for ln in wf.splitlines()
                if not ln.lstrip().startswith("#") and "shellcheck" in ln]
        self.assertEqual(runs, [], "CI runs shellcheck through scripts/check-shell.sh only")


# A bracket range in a bash `=~` regex follows the locale: under a UTF-8
# locale bash's `[0-9]` also matches other scripts' digits, so "v\u0663.0.0"
# (an Arabic-Indic three) passed for a release name, where sed and awk keep
# to ASCII. The scripts list the characters: [0123456789], not [0-9]. The
# rule holds for what a `=~` reads, wherever it is written: on its line, in
# a variable's definitions (and the variables those read in turn, backlog
# TJ-5861: `VTAG`, `channels_ok`'s `m`), and in a workflow's `run:` script.
# What the reading cannot follow fails loudly, never passes: a regex or a
# definition that reads a positional or special parameter ($1, $@), an
# indirect one (${!n}), a command's output ($(...), `...`), a definition over
# more than one line, or a variable set by read, for, printf -v, mapfile or a
# nameref (the review of 2026-12-09). (The rule is the `=~` operator's only:
# expr and case patterns take a range too, backlog TJ-5867.)
# A variable a regex reads: $name or ${name}.
_NAME_READ = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
# What it cannot follow, in a regex or a definition it follows: a positional
# or special parameter, an indirect one, a command's output, a bracket built
# from a variable ([${chars}]: its range is the variable's).
_CANNOT_FOLLOW = re.compile(r"\$\{?[0-9@*#?$!-]|\$\(|`|\[[^\]]*\$\{?[A-Za-z_]")


def _range_in(text):
    """Whether a bracket expression in `text` holds a range (X-Y), read as
    POSIX reads one: after `[` an optional `^`, then a `]` first is a
    character; [:class:], [=c=] and [.c.] are one element, never a range's
    end; a `-` first or last is a character. A `\\[` is no bracket."""
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] != "[":
            i += 1
            continue
        j = i + 1
        if j < n and text[j] == "^":
            j += 1
        elems = []
        if j < n and text[j] == "]":
            elems.append("]")
            j += 1
        closed = False
        while j < n:
            if text[j] == "]":
                closed = True
                break
            if text[j] == "[" and j + 1 < n and text[j + 1] in ":=.":
                end = text.find(text[j + 1] + "]", j + 2)
                if end < 0:
                    break
                elems.append(None)
                j = end + 2
                continue
            elems.append(text[j])
            j += 1
        if not closed:
            i += 1
            continue
        if any(elems[k] == "-" and elems[k - 1] is not None and elems[k + 1] is not None
               for k in range(1, len(elems) - 1)):
            return True
        i = j + 1
    return False


def _regexes_read(line):
    """The regex each `=~` on a line reads: the shell word after it (it
    ends at whitespace outside quotes and escapes, as bash reads it, so a
    `||` or `]]` after it, and a class such as [[:space:]], are no part of
    another word)."""
    read = []
    for part in line.split("=~")[1:]:
        part = part.lstrip()
        quote, escaped, end = "", False, len(part)
        for i, ch in enumerate(part):
            if escaped:
                escaped = False
            elif ch == "\\" and quote != "'":
                escaped = True
            elif quote:
                quote = "" if ch == quote else quote
            elif ch in "'\"":
                quote = ch
            elif ch.isspace():
                end = i
                break
        read.append(part[:end])
    return read


def _one_line(value):
    """Whether an assignment's value ends on its line: no quote left open,
    no line continuation."""
    quote, escaped = "", False
    for ch in value:
        if escaped:
            escaped = False
        elif ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
    return not quote and not escaped


def _definitions(lines, name):
    """[(line number, the text after `name=`)] of each assignment to `name`
    in a script: at the start of a word (`name=`, `local name=`, `x=1
    name=`, `a)name=`, `{ name=`, `name+=`, `name[0]=`), never
    `othername=`."""
    rx = re.compile(rf"(?:^|[\s;&|(){{}}]){re.escape(name)}(?:\[[^\]]*\])?\+?=(.*)$")
    return [(n, m.group(1)) for n, line in enumerate(lines, 1) if (m := rx.search(line))]


def _other_setters(lines, name):
    """The lines that set `name` otherwise than by `name=`: read, mapfile,
    readarray, getopts (each after any VAR= assignments: `IFS= read -r re`),
    for and select, printf -v, a nameref (local, declare or typeset -n), an
    assignment inside an expansion (${name:=...}), and any eval naming it."""
    w = re.escape(name)
    # (a command's start: the line's, or after ; & | ( { ! and the keywords,
    # then any VAR=value words)
    cmd = r"(?:^|[;&|({!]|\bthen|\bdo|\belse|\bwhile|\buntil|\bif)\s*(?:\w+=\S*\s+)*"
    rx = re.compile(rf"{cmd}(?:read|mapfile|readarray)\b[^;|&#'\"]*\s{w}(?=\s|;|$)|{cmd}getopts\s+\S+\s+{w}(?=\s|;|$)|"
                    rf"{cmd}(?:for|select)\s+{w}\s+in\b|{cmd}printf\s+-v\s+{w}(?=\s)|"
                    rf"{cmd}(?:local|declare|typeset)\s+-\w*n\w*\s+{w}(?=\s|;|$|=)|"
                    rf"\$\{{{w}:?=|\beval\b.*\b{w}\b")
    return [n for n, line in enumerate(lines, 1) if rx.search(line)]


def _regex_ranges(text, where, offset=0):
    """(the `=~` sites of a script, [what holds a range or cannot be
    followed]): each `=~` and each definition of a variable it reads,
    followed through the variables the definition reads in turn; a variable
    with no definition in the script, or set otherwise, is said too, and so
    is what the reading cannot follow (_CANNOT_FOLLOW, a definition over
    lines). `where` names the script, `offset` is added to its line numbers
    (a workflow's `run:`)."""
    lines = text.splitlines()
    bad, sites = [], 0
    for n, line in enumerate(lines, 1):
        if "=~" not in line:
            continue
        sites += 1
        for regex in _regexes_read(line):
            if regex in ("", "\\"):
                bad.append(f"{where}:{n + offset}: the =~ reads a regex on the next line, which the reading "
                           "cannot follow")
            if _range_in(regex):
                bad.append(f"{where}:{n + offset}: {line.strip()}")
            if _CANNOT_FOLLOW.search(regex):
                bad.append(f"{where}:{n + offset}: the =~ reads {regex}, which the reading cannot "
                           "follow (a parameter, an indirect name or a command's output)")
            todo, done = _NAME_READ.findall(regex), set()
            while todo:
                name = todo.pop()
                if name in done:
                    continue
                done.add(name)
                found = _definitions(lines, name)
                if not found:
                    bad.append(f"{where}:{n + offset}: ${name}, which this =~ reads, "
                               "has no definition in the file to read")
                for at in _other_setters(lines, name):
                    bad.append(f"{where}:{at + offset}: ${name}, which the =~ at line {n + offset} reads, "
                               "is set here otherwise than by an assignment the reading can follow")
                for at, value in found:
                    if _range_in(value):
                        bad.append(f"{where}:{at + offset}: {name}={value.strip()} "
                                   f"(read by the =~ at line {n + offset})")
                    if _CANNOT_FOLLOW.search(value) or not _one_line(value):
                        bad.append(f"{where}:{at + offset}: {name}={value.strip()} (read by the =~ at "
                                   f"line {n + offset}) cannot be followed: a parameter, an indirect "
                                   "name, a command's output, or a value over more than one line")
                    todo += _NAME_READ.findall(value)
    return sites, bad


@unittest.skipUnless(_BASH, "bash required")
class TestBashRegexesListTheirCharacters(unittest.TestCase):

    WHY = ("a range in a bash =~ regex follows the locale: list the characters "
           "([0123456789], not [0-9]), in the variables it reads too")

    def test_no_range_in_a_bash_regex(self):
        linted, _excluded, _held = _listing()
        bad, seen = [], 0
        for rel in sorted(linted):
            sites, found = _regex_ranges((REPO / rel).read_text(encoding="utf-8"), rel)
            seen += sites
            bad += found
        self.assertGreater(seen, 20)
        self.assertEqual(bad, [], self.WHY)

    def test_no_range_in_a_workflows_bash_regex(self):
        # (the `run:` scripts as scripts/check_architecture.py reads them)
        bad, seen = [], 0
        for wf in sorted([*(REPO / ".github" / "workflows").glob("*.yml"),
                          *(REPO / ".github" / "workflows").glob("*.yaml")]):
            rel = wf.relative_to(REPO).as_posix()
            for line, offset, script, _pipefail in ca.workflow_runs(wf.read_text(encoding="utf-8")):
                sites, found = _regex_ranges(script, f"{rel} (run: at line {line})", offset)
                seen += sites
                bad += found
        self.assertGreaterEqual(seen, 4, "live-install.yml, release.yml and tests.yml test with =~")
        self.assertEqual(bad, [], self.WHY)

    def test_the_reading_finds_a_range(self):
        for line, hit in (('[[ "$v" =~ ^v[0-9]+$ ]]', True),
                          ('[[ "$v" =~ ^[A-Za-z_.-]+$ ]]', True),
                          ('[[ "$v" =~ ^[0123456789._-]+$ ]]', False),
                          ('[[ "$v" =~ ^[[:space:]]*$ ]]', False),
                          # a range after a class, a colon or a leading ] (the
                          # review of 2026-12-09: the reading took none of them)
                          ('[[ "$v" =~ ^[[:alpha:]0-9]+$ ]]', True),
                          ('[[ "$v" =~ ^[_:0-9]+$ ]]', True),
                          ('[[ "$v" =~ ^[]0-9]+$ ]]', True),
                          ('[[ "$v" =~ ^[^]0-9]+$ ]]', True),
                          ('[[ "$v" =~ ^[-a]+$ ]]', False),
                          ('[[ "$v" =~ ^[a-]+$ ]]', False),
                          ('[[ "$v" =~ ^\\[0-9\\]$ ]]', False)):
            with self.subTest(line=line):
                self.assertEqual(_range_in(_regexes_read(line)[0]), hit)

    def test_the_reading_follows_a_variable_to_its_definitions(self):
        listed = "VTAG='^v[0123456789]+$'\n"
        for text, said in (
                # on the line, and past the test's ` ]]`: no variable read there
                ('[[ "$v" =~ ^v[0-9]+$ ]] && [ "$v" != "$w" ]\n', ["s:1: "]),
                ('[[ "$v" =~ ^[[:space:]]*$ ]] && [ "$v" != "$w" ]\n', []),
                # a definition, with any keyword before it
                ("VTAG='^v[0-9]+$'\n[[ \"$t\" =~ $VTAG ]]\n", ["s:1: VTAG='^v[0-9]+$'"]),
                (listed + '[[ "$t" =~ $VTAG ]]\n', []),
                ("f() {\n  local ws=$'[ \\t]*' m re\n  m='[a-f]'\n  re=\"^${ws}(${m})\"\n"
                 '  [[ "$1" =~ $re ]]\n}\n', ["s:3: m='[a-f]' (read by the =~ at line 5)"]),
                # every definition of the name, and only of that name
                (listed + "VTAG=\"v[0-7]\"\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: VTAG=\"v[0-7]\""]),
                (listed + "MYVTAG='[0-9]'\n[[ \"$t\" =~ ${VTAG} ]]\n", []),
                # a variable defined nowhere in the file
                ('[[ "$t" =~ $ELSEWHERE ]]\n', ["s:1: $ELSEWHERE, which this =~ reads, has no definition"]),
                # a definition that reads itself does not loop
                ("re='[ab]'\nre=\"${re}x\"\n[[ \"$t\" =~ $re ]]\n", []),
                # what it cannot follow fails loudly (the review of 2026-12-09)
                ('[[ "$t" =~ $1 ]]\n', ["s:1: the =~ reads $1, which the reading cannot follow"]),
                ('re="$1"\n[[ "$t" =~ $re ]]\n', ['s:1: re="$1" (read by the =~ at line 2) cannot be followed']),
                ("re=\"$(make_re)\"\n[[ \"$t\" =~ $re ]]\n", ["s:1: re=\"$(make_re)\" (read by the =~"]),
                ('[[ "$t" =~ ${!n} ]]\n', ["s:1: the =~ reads ${!n}, which the reading cannot follow"]),
                ("re='[ab\n0-9]'\n[[ \"$t\" =~ $re ]]\n", ["s:1: re='[ab (read by the =~ at line 3) cannot be followed"]),
                (listed + "read -r VTAG\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: $VTAG, which the =~ at line 3 reads, is set here"]),
                (listed + "for VTAG in a b; do :; done\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: $VTAG"]),
                # a definition after `)`, and an array element's
                (listed + "case $x in a)VTAG='[0-9]';; esac\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: VTAG='[0-9]';; esac"]),
                ("RX[0]='[0-9]'\n[[ \"$t\" =~ ${RX[0]} ]]\n", ["s:1: RX='[0-9]'"]),
                # and the residue of the second review (2026-12-09)
                (listed + "IFS= read -r VTAG\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: $VTAG, which the =~ at line 3 reads, is set here"]),
                (listed + "while IFS= read -r VTAG; do :; done\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: $VTAG"]),
                (listed + 'getopts "ab" VTAG\n[[ "$t" =~ $VTAG ]]\n', ["s:2: $VTAG"]),
                (listed + "select VTAG in a b; do :; done\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: $VTAG"]),
                (listed + "eval \"VTAG='[0-9]'\"\n[[ \"$t\" =~ $VTAG ]]\n", ["s:2: $VTAG"]),
                (listed + ': "${VTAG:=[0-9]}"\n[[ "$t" =~ $VTAG ]]\n', ["s:2: $VTAG"]),
                ('[[ "$t" =~ \\\n ^v[0-9]$ ]]\n', ["s:1: the =~ reads a regex on the next line"]),
                ('chars=0123\nre="^[${chars}]$"\n[[ "$t" =~ $re ]]\n', ['s:2: re="^[${chars}]$" (read by the =~ at line 3) cannot be followed'])):
            with self.subTest(text=text):
                sites, bad = _regex_ranges(text, "s")
                self.assertEqual(sites, text.count("=~"))
                self.assertEqual(len(bad), len(said), bad)
                for b, s in zip(bad, said):
                    self.assertTrue(b.startswith(s), (b, s))


@unittest.skipUnless(_BASH, "bash required")
class TestEveryExceptionSaysWhy(unittest.TestCase):

    def test_every_directive_carries_its_reason(self):
        linted, _excluded, _held = _listing()
        files = sorted(linted) + sorted(str(p.relative_to(REPO))
                                        for p in (REPO / ".github" / "workflows").glob("*.yml"))
        bad, seen = [], 0
        for rel in files:
            for n, text in _directives((REPO / rel).read_text(encoding="utf-8")):
                seen += 1
                if not _directive_ok(text):
                    bad.append(f"{rel}:{n}: # shellcheck {text}")
        self.assertGreater(seen, 10)
        self.assertEqual(bad, [], "write each on a line of its own: # shellcheck disable=SCnnnn # (why)")

    def test_the_reading_finds_every_form_shellcheck_honours(self):
        text = "\n".join([
            "f() { # shellcheck disable=SC2086",               # 1: after code, no reason
            "# shellcheck source=/dev/null disable=SC2086",    # 2: another key first
            "#   # shellcheck disable=SCnnnn # (why)",         # 3: text of a comment
            'echo "# shellcheck disable=SC2086"',              # 4: in a string
            "x=1 # shellcheck disable=SC2086 # (why)",         # 5
            "  # shellcheck shell=bash",                       # 6
            'echo "a #b" # shellcheck disable=SC2016',         # 7: after a quoted #
            "echo $# ${#x} # shellcheck disable=SC2086,SC2016 # (two)",  # 8
        ])
        found = _directives(text)
        self.assertEqual([n for n, _ in found], [1, 2, 5, 6, 7, 8])
        self.assertEqual([n for n, d in found if _directive_ok(d)], [5, 6, 8])


@unittest.skipUnless(_BASH, "bash required")
class TestTheScriptRuns(unittest.TestCase):

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _copy_tree(self):
        """A copy of what the script lints, and the script, in a folder of
        its own."""
        root = self.d / "repo"
        linted, _excluded, _held = _listing()
        for rel in sorted(linted):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, root / rel)
        return root

    def test_without_shellcheck_it_fails_naming_the_fix(self):
        bin_ = self.d / "bin"
        bin_.mkdir()
        os.symlink(shutil.which("dirname"), bin_ / "dirname")
        r = _run([_BASH, str(SCRIPT)], self.d, env=dict(os.environ, PATH=str(bin_)))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("shellcheck is not on PATH", r.stderr)
        self.assertIn("sudo apt install shellcheck", r.stderr)

    def test_another_version_gets_a_note_and_still_lints(self):
        bin_ = self.d / "bin"
        bin_.mkdir()
        fake = bin_ / "shellcheck"
        fake.write_text("#!/bin/sh\n"
                        "case \"$1\" in --version) printf 'ShellCheck\\nversion: 0.10.0\\n' ;; esac\n"
                        "exit 0\n")
        fake.chmod(0o755)
        env = dict(os.environ, PATH=f"{bin_}{os.pathsep}{os.environ.get('PATH', '')}")
        r = _run([_BASH, str(SCRIPT)], self.d, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("note: shellcheck 0.10.0 here, 0.9.0 is what the gate and CI lint with",
                      r.stdout)
        self.assertIn("check-shell: clean:", r.stdout)

    def test_a_shellcheck_that_fails_or_is_killed_fails_the_stage(self):
        for name, body in (("exits 3", "exit 3\n"), ("is killed", "kill -9 $$\n")):
            with self.subTest(name):
                env = dict(os.environ, PATH=_stand_in(self.d / name.replace(" ", "_"), body))
                r = _run([_BASH, str(SCRIPT)], self.d, env=env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("shellcheck could not lint every script", r.stderr)
                self.assertNotIn("check-shell: clean", r.stdout)

    def test_a_heredoc_that_is_not_there_fails_the_stage(self):
        root = self._copy_tree()
        inst = root / "install.sh"
        text = inst.read_text(encoding="utf-8")
        self.assertEqual(text.count("  cat <<'SHIM'\n"), 1)
        inst.write_text(text.replace("  cat <<'SHIM'\n", "  cat <<'SHIM2'\n").replace("\nSHIM\n", "\nSHIM2\n"),
                        encoding="utf-8")
        env = dict(os.environ, PATH=_stand_in(self.d / "bin", "exit 0\n"))
        r = _run([_BASH, str(root / "scripts" / "check-shell.sh")], self.d, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("install.sh holds no one complete `cat <<'SHIM'` heredoc (the shim)", r.stderr)
        self.assertNotIn("check-shell: clean", r.stdout)

    @unittest.skipUnless(_SHELLCHECK, "shellcheck is not installed here (sudo apt install shellcheck)")
    def test_the_tree_passes(self):
        r = _run([_BASH, str(SCRIPT)], self.d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("check-shell: clean:", r.stdout)

    @unittest.skipUnless(_SHELLCHECK, "shellcheck is not installed here (sudo apt install shellcheck)")
    def test_a_planted_defect_fails_it_whatever_would_hide_it(self):
        root = self._copy_tree()
        plant = "planted=$1; echo $planted\n"           # SC2086

        def after(rel, mark):
            p = root / rel
            text = p.read_text(encoding="utf-8")
            self.assertEqual(text.count(mark), 1, (rel, mark))
            text = text.replace(mark, mark + plant)
            p.write_text(text, encoding="utf-8")
            return text[:text.index(plant)].count("\n") + 1

        rt = root / "run_tests.sh"
        rt.write_text(rt.read_text(encoding="utf-8") + plant, encoding="utf-8")
        want = {f"run_tests.sh:{rt.read_text(encoding='utf-8').count(chr(10))}:": "",
                f"scripts/gate-record.sh:{after('scripts/gate-record.sh', 'set -u' + chr(10))}:": "",
                f"install.sh:{after('install.sh', '  cat <<' + chr(39) + 'SHIM' + chr(39) + chr(10) + '#!/bin/sh' + chr(10))}:":
                    "(the shim, install.sh's <<'SHIM')",
                f"scripts/dev-setup.sh:{after('scripts/dev-setup.sh', '    cat <<' + chr(39) + 'HOOK' + chr(39) + chr(10))}:":
                    "(the pre-push wrapper, scripts/dev-setup.sh's <<'HOOK')"}
        # Everything that could hide it: rc files beside the scripts, above
        # the held texts' temporary folder and in the home; SHELLCHECK_OPTS.
        for rc in (root / ".shellcheckrc", root / "scripts" / ".shellcheckrc", root / "scripts" / "shellcheckrc",
                   root / "scripts" / "hooks" / ".shellcheckrc", self.d / "tmp" / ".shellcheckrc",
                   self.d / "home" / ".shellcheckrc", self.d / "config" / "shellcheckrc"):
            rc.parent.mkdir(parents=True, exist_ok=True)
            rc.write_text("disable=SC2086\n")
        env = dict(os.environ, HOME=str(self.d / "home"), XDG_CONFIG_HOME=str(self.d / "config"),
                   TMPDIR=str(self.d / "tmp"), SHELLCHECK_OPTS="-e SC2086")
        r = _run([_BASH, str(root / "scripts" / "check-shell.sh")], self.d, env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        hits = [ln for ln in r.stdout.splitlines() if "[SC" in ln]
        self.assertEqual(len(hits), 4, r.stdout)
        for where, who in want.items():
            line = [h for h in hits if h.startswith(where)]
            self.assertEqual(len(line), 1, (where, r.stdout))
            self.assertIn("[SC2086]", line[0])
            self.assertTrue(line[0].endswith(who), line[0])
        self.assertIn("check-shell: 4 hit(s) above", r.stdout)


if __name__ == "__main__":
    unittest.main()
