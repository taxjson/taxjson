"""The knowledge pack: AGENTS.md and docs/troubleshooting.md (with
docs/troubleshooting-history.md), docs/architecture-map.md,
docs/tax-rules.md, docs/settings.md.

AI assistants (Claude Code, Codex, Gemini CLI, Cursor) start from these
files when they help someone run taxjson or change its code. A pack that
names a file, function or message that has moved sends them the wrong way,
so this test fails when:

- a file the pack names does not exist, or a symbol written after it is not
  in that file (a reference is `` `path` — `sym1`, `sym2` ``; an identifier
  must occur as a whole word, any other text — a message fragment — as a
  plain substring); in a Python file, outside its comments: a comment does
  not hold a symbol (one recording a removal kept it alive), a string
  literal, a docstring too, does (a message fragment, a key);
- a `tjs COMMAND` / `tjs COMMAND` it quotes is not a command;
- a troubleshooting entry lacks Check / Cause / Fix / Fixed in / Code, or its
  "Fixed in" is not a released version heading in CHANGELOG.md, `—`, or
  `unreleased` (scripts/release.sh turns `unreleased` into the new tag); in
  docs/troubleshooting-history.md, not such a release, or a Fix that does
  not start with "upgrade" (such an entry stays whole in the main page);
- the two troubleshooting pages disagree (backlog TJ-5631): an entry of the
  main page whose Fix starts with "upgrade" ("upgrade, then <a step>"
  included) and whose newest Fixed in is the cut the history page records or older (`<!-- cut at: vX.Y.Z -->`, one line, a release: the stable release
  when the last release was prepared; channels.json is not read, so a
  promote never fails this test); a moved entry without its one line in the main page (`- <title> —
  fixed in vX.Y.Z: in troubleshooting-history.md`, at the end of its section
  under `#### Fixed in older releases (N)`) or a line without its entry; a
  title two entries carry, in one page or across both; an entry with a
  second Fixed in line, or whose value goes on past its line (the mover
  reads the one line); a link into either page whose anchor is no heading
  there; a link to a heading inside the two pages (a later cut can move
  its heading, and their text is never rewritten);
- the pack (or the bug-report template) holds personal data: an e-mail address, an account-number shape
  (an IB U-number or an 8+ digit run that is not a synthetic id or a date),
  a money amount of 1,000 or more with cents, or anything
  scripts/check-pii.sh refuses (its private denylist and figure list apply
  when the maintainer has them).

The docs another change may not have added yet (OPTIONAL: tax-rules,
settings and the user pages brokers, commands, glossary, limits, upgrading)
are checked when present.
"""
import ast
import datetime
import io
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
import unittest
from functools import lru_cache
from pathlib import Path
from unittest import mock
import _paths
from _support.suite_history_pages import RENAMED_IN, history_releases, renamed_ok
from _support import suite_troubleshooting_pages as tsp
from _support.release_changelog import cancelled_copy, releases
from _support.suite_unpublished import UNPUBLISHED

ROOT = _paths.REPO

REQUIRED = ("AGENTS.md", "docs/troubleshooting.md", "docs/troubleshooting-history.md",
            "docs/architecture-map.md")
OPTIONAL = ("docs/tax-rules.md", "docs/settings.md",
            # The user pages (v0.28.0 docs rework): checked like the pack.
            "docs/brokers.md", "docs/commands.md", "docs/glossary.md",
            "docs/limits.md", "docs/upgrading.md")
# Files outside the pack whose code references and commands are checked
# like its own (TJ-3561): the known problems a release ships with.
REFERENCED = ("KNOWN_ISSUES.md",)

# A repository path: relative, no spaces or placeholders, a file with an
# extension or a directory ending in '/'; or, under one of _REPO_DIRS, any
# file or folder (_BARE_PATH: `scripts/hooks/pre-push`, `scripts/private-values`;
# backlog TJ-5888: a path with no extension went unchecked, its symbols too).
_PATH = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*(/|\.[A-Za-z0-9]+)$")
_BARE_PATH = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+$")
# Top-level entries a backticked path may start with to count as a path in
# THIS repository (a bare `work/x.sum` or `taxjson.toml` is a user's
# project file, not ours). Root files are named in full.
_REPO_DIRS = ("src/", "tests/", "scripts/", "docs/", "packages/",
              "examples/", ".github/")
_ROOT_FILES = re.compile(r"^([A-Z][A-Z_]*\.md|install\.sh|setup\.sh|"
                         r"run_tests\.sh|pyproject\.toml|channels\.json)$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
# `path` — `a`, `b`  (also -- or a plain hyphen between them).
_REF = re.compile(r"`([^`\s]+)`\s+(?:—|--|-)\s+((?:`[^`]+`(?:,\s*|\s+and\s+)?)+)")
_TICKS = re.compile(r"`([^`]+)`")
# `path` `name`: a path and one name with no dash between them (the map's
# parenthetical lists: "the readers (`src/x.py` `fn`, ...)"; TJ-3608).
_BARE_REF = re.compile(r"`([^`\s]+)`\s+`([A-Za-z_][A-Za-z0-9_]*)(?:\(\))?`")


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _pack_files():
    return [p for p in REQUIRED + OPTIONAL if (ROOT / p).is_file()]


def _referencing_files():
    return _pack_files() + [p for p in REFERENCED if (ROOT / p).is_file()]


# Public files the pack points people to: scanned for personal data too.
TEMPLATES = (".github/ISSUE_TEMPLATE/bug_report.md",)


def _public_files():
    return _pack_files() + [p for p in TEMPLATES if (ROOT / p).is_file()]


def _is_repo_path(tok):
    if tok.startswith("/"):
        return False
    if _BARE_PATH.match(tok) and tok.startswith(_REPO_DIRS):
        return True
    if not _PATH.match(tok):
        return False
    return tok.startswith(_REPO_DIRS) or bool(_ROOT_FILES.match(tok))


def _split_path_symbol(tok):
    """`src/x.py:func` -> (src/x.py, func); else (tok, None)."""
    if ":" in tok:
        path, _, sym = tok.partition(":")
        if _PATH.match(path) and _IDENT.match(sym):
            return path, sym
    return tok, None


def _has_symbol(text, sym):
    sym = sym.strip()
    if sym.endswith("()"):
        sym = sym[:-2]
    if _IDENT.match(sym):
        return all(re.search(r"(?<![A-Za-z0-9_])" + re.escape(part)
                             + r"(?![A-Za-z0-9_])", text)
                   for part in sym.split("."))
    return sym in text


def check_refs(where, text, bad):
    """Every repository path named in TEXT exists; every symbol written
    after a path (the reference form) is in that file."""
    seen = set()
    for m in _REF.finditer(text):
        path, sym0 = _split_path_symbol(m.group(1))
        if not _is_repo_path(path):
            continue        # `ticker.map` — `QUOTE`: a user's file, not ours
        syms = _TICKS.findall(m.group(2))
        if sym0:
            syms.insert(0, sym0)
        # Every backticked identifier after the list too (the list used
        # to stop at a parenthetical, so a removed `cmd_scan` after one
        # went unchecked): `path` — `a` (what it does, `b`), `c` names b
        # and c in path as well. The span ends where the reference's own
        # parenthetical closes or at the next path outside a
        # parenthetical; a reference nested in a parenthetical is its
        # own (skipped here until that parenthetical closes).
        for tok in _span_idents(text, m.end()):
            if tok not in syms:
                syms.append(tok)
        seen.add(m.start(1))
        _check_one(where, path, syms, bad)
    for m in _BARE_REF.finditer(text):
        if m.start(1) in seen:
            continue
        path, sym0 = _split_path_symbol(m.group(1))
        if _is_repo_path(path) and not sym0:
            seen.add(m.start(1))
            _check_one(where, path, [m.group(2)], bad)
    for m in _TICKS.finditer(text):
        if m.start(1) in seen:
            continue
        path, sym = _split_path_symbol(m.group(1))
        if _is_repo_path(path):
            _check_one(where, path, [sym] if sym else [], bad)


_SPAN_EVENT = re.compile(r"`([^`]+)`|[()]")


def _span_idents(text, pos):
    """The backticked identifiers a reference ending at `pos` goes on to
    name (check_refs)."""
    out, depth, skip = [], 0, None
    for e in _SPAN_EVENT.finditer(text, pos):
        tok = e.group(1)
        if tok is None:
            depth += 1 if e.group(0) == "(" else -1
            if depth < 0:
                break
            if skip is not None and depth < skip:
                skip = None
            continue
        if _is_repo_path(_split_path_symbol(tok)[0]):
            if depth == 0:
                break
            skip = depth if skip is None else min(skip, depth)
        elif skip is None and _IDENT.match(tok) and "." not in tok:
            out.append(tok)
    return out


def _check_one(where, path, syms, bad):
    full = ROOT / path.rstrip("/")
    if not full.exists():
        if path in OPTIONAL and not syms:
            return          # a pack doc another change adds: named ahead
        if path in UNPUBLISHED:
            return          # left out of the public repo's tree (TJ-5881): the dev repo's run checks it
        bad.append(f"{where}: no {path}")
        return
    if full.is_dir():
        return
    src = full.read_text(encoding="utf-8", errors="replace")
    code = _without_comments(str(full)) if full.suffix == ".py" else src
    for s in syms:
        if not _has_symbol(code, s):
            bad.append(f"{where}: `{s}` is not in {path}"
                       + (" (only in a comment there)"
                          if code is not src and _has_symbol(src, s) else ""))
        elif full.suffix == ".py":
            home = _moved_to(path, s)
            if home:
                bad.append(f"{where}: `{s}` is only in {path}'s comments or "
                           f"imports; it is defined in {home}")
            elif _engine_prose_only(path, s):
                bad.append(f"{where}: `{s}` is only in {path}'s comments, "
                           f"docstrings or imports: name the engine module "
                           f"whose code holds it")


@lru_cache(maxsize=None)
def _top_defs():
    """Every top-level function, class and assigned name in src/, with
    the files that define it."""
    out = {}
    for p in sorted((ROOT / "src").rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        for n in ast.parse(p.read_text(encoding="utf-8")).body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [n.name]
            elif isinstance(n, ast.Assign):
                names = [t.id for t in n.targets if isinstance(t, ast.Name)]
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                names = [n.target.id]
            else:
                names = []
            for name in names:
                out.setdefault(name, set()).add(rel)
    return out


@lru_cache(maxsize=None)
def _code_text(path):
    """The file's source without its comments, docstrings, import
    statements (a name it only imports is defined elsewhere: TJ-3530) and
    module-level `__all__` (a shim lists the names it imports: PLAN.md
    step 10's lib/core.py), with the names it re-exports (`import X as X`,
    the explicit form)."""
    src = (ROOT / path).read_text(encoding="utf-8")
    docs, imports, reexports = set(), set(), []
    tree = ast.parse(src)
    for n in tree.body:
        targets = n.targets if isinstance(n, ast.Assign) else [getattr(n, "target", None)]
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            imports.update(range(n.lineno, n.end_lineno + 1))
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            imports.update(range(n.lineno, n.end_lineno + 1))
            reexports += [a.name for a in n.names if a.asname == a.name]
        body = getattr(n, "body", None)
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                          ast.ClassDef)) and body:
            b = body[0]
            if (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant)
                    and isinstance(b.value.value, str)):
                docs.add((b.lineno, b.col_offset))
    return " ".join([t.string for t in tokenize.generate_tokens(io.StringIO(src).readline)
                     if t.type != tokenize.COMMENT
                     and not (t.type == tokenize.STRING and t.start in docs)
                     and t.start[0] not in imports] + reexports)


@lru_cache(maxsize=None)
def _without_comments(full):
    """The Python file FULL (an absolute path: a test's own tree is not the
    repository's) with its comments blanked, every other character in
    place: what a symbol the pack gives that file must be in. String
    literals stay, docstrings among them: the pack names message fragments
    and keys. A comment does not hold a name (one saying a key was removed
    kept its reference alive). A file tokenize cannot read is read whole."""
    src = Path(full).read_text(encoding="utf-8", errors="replace")
    rows = [list(line) for line in io.StringIO(src).readlines()]   # as tokenize numbers them
    try:
        comments = [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
                    if t.type == tokenize.COMMENT]
    except (SyntaxError, ValueError, tokenize.TokenError):
        return src
    for t in comments:                         # one line each
        row = rows[t.start[0] - 1]
        row[t.start[1]:t.end[1]] = " " * (t.end[1] - t.start[1])
    return "".join("".join(row) for row in rows)


def _clear_caches():
    """Forget what the cached readers read: a test points ROOT at a tree of
    its own, and a temporary folder's path can come again."""
    for f in (_top_defs, _code_text, _without_comments):
        f.cache_clear()


# The engine package (PLAN step 10): one file moved into many, each module's
# comments still naming what the others hold.
ENGINE_PREFIX = "src/taxjson/engine/"


def _engine_prose_only(path, sym):
    """True when a name the reference gives to a module of the engine
    package is only in its comments, docstrings or imports. A local, a
    parameter or a key has no top-level home, so `_moved_to` passes it
    (TJ-4075: `_suppress_record` under ca/solve.py, a local of
    ca/walk.py)."""
    sym = sym.strip()
    if sym.endswith("()"):
        sym = sym[:-2]
    if not path.startswith(ENGINE_PREFIX) or not _IDENT.match(sym) or "." in sym:
        return False
    return not _has_symbol(_code_text(path), sym)


def _moved_to(path, sym):
    """Where a code name the reference gives to `path` is defined, when
    `path` has it only in comments and docstrings and another module
    defines it: moved code whose old home still mentions it (step 5's
    cash-events readers, TJ-2559; a plain lowercase name too, TJ-2570)."""
    sym = sym.strip()
    if sym.endswith("()"):
        sym = sym[:-2]
    if not _IDENT.match(sym) or "." in sym:
        return None
    homes = _top_defs().get(sym)
    if not homes or path in homes or _has_symbol(_code_text(path), sym):
        return None
    return ", ".join(sorted(homes))


def _commands():
    from taxjson.cli import parser as cli_parser
    return {name for _, names in cli_parser._COMMAND_GROUPS for name in names}


def _released(text=None):
    """The releases CHANGELOG.md (or `text`) has a section of, without the
    v: a cancelled version's "## vX.Y.Z (cancelled)" is none (backlog TJ-5830)."""
    return {v[1:] for v in releases(_read("CHANGELOG.md") if text is None else text)}


def _entries(doc):
    """Each entry's text without its `### `, up to the next heading."""
    return [e.text[4:] for e in tsp.entries(doc)]


class TestPackFilesExist(unittest.TestCase):
    def test_required_files(self):
        for p in REQUIRED:
            self.assertTrue((ROOT / p).is_file(), f"{p} is missing")

    def test_agents_md_is_short_and_points_at_the_pack(self):
        text = _read("AGENTS.md")
        n = text.count("\n")
        self.assertLessEqual(n, 110, f"AGENTS.md is loaded into every session: keep it short ({n} lines)")
        for p in REQUIRED[1:] + OPTIONAL:
            self.assertIn(p, text, f"AGENTS.md does not point at {p}")

    def test_bug_template_is_the_one_agents_md_names(self):
        self.assertTrue((ROOT / TEMPLATES[0]).is_file())
        # One bug template: a .yml form beside it shows two in the chooser.
        self.assertFalse((ROOT / ".github/ISSUE_TEMPLATE/bug_report.yml").exists())

    def test_no_claude_md_beside_it(self):
        # Claude Code reads AGENTS.md itself; a CLAUDE.md would shadow it.
        self.assertFalse((ROOT / "CLAUDE.md").exists())


class TestReferences(unittest.TestCase):
    def test_every_path_and_symbol_exists(self):
        bad = []
        for p in _referencing_files():
            for n, line in enumerate(_read(p).splitlines(), 1):
                check_refs(f"{p}:{n}", line, bad)
        self.assertEqual(bad, [])

    def test_an_engine_module_names_only_what_its_code_holds(self):
        # TJ-4075: a local the walk sets, named under the solver, which
        # only mentions it in a comment.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            eng = root / "src" / "taxjson" / "engine"
            eng.mkdir(parents=True)
            (eng / "solve.py").write_text(
                '"""The loop; see walk_local."""\n# reads deferred_key\n'
                'def loop():\n    return {"real_key": 1}\n')
            (eng / "walk.py").write_text(
                'def walk():\n    walk_local = 1\n    return {"deferred_key": walk_local}\n')
            (root / "src" / "other.py").write_text('"""Mentions walk_local."""\n')
            _clear_caches()
            try:
                with mock.patch(f"{__name__}.ROOT", root):
                    bad = []
                    check_refs("x.md:1", "`src/taxjson/engine/solve.py` — `loop`, "
                                         "`real_key`, `walk_local`, `deferred_key`", bad)
                    self.assertEqual(bad, [
                        "x.md:1: `walk_local` is only in src/taxjson/engine/solve.py's "
                        "comments, docstrings or imports: name the engine module whose "
                        "code holds it",
                        "x.md:1: `deferred_key` is not in src/taxjson/engine/solve.py "
                        "(only in a comment there)"])
                    bad = []
                    check_refs("x.md:1", "`src/taxjson/engine/walk.py` — `walk_local`, "
                                         "`deferred_key`", bad)
                    self.assertEqual(bad, [])
                    # Outside the engine a docstring still holds a name.
                    bad = []
                    check_refs("x.md:1", "`src/other.py` — `walk_local`", bad)
                    self.assertEqual(bad, [])
            finally:
                _clear_caches()

    def test_a_symbol_only_a_comment_holds_fails(self):
        # Audit N4 (2026-12-04): a comment recording a removed key
        # (`# No missing_books: ...`) kept the reference to it alive. A
        # string literal still holds one (a message fragment, a key), a
        # docstring too; a file that is not Python is read whole.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "src").mkdir()
            (root / "src" / "mod.py").write_text(
                '"""The tool; doc_name is in its docstring."""\n'
                '# No gone_key: a phrase only a comment says\n'
                'def kept():\n'
                '    return {"kept_key": f"a message {1} fragment"}  # trailing_name\n')
            (root / "scripts").mkdir()
            (root / "scripts" / "x.sh").write_text("# sh_comment_name\n")
            _clear_caches()
            try:
                with mock.patch(f"{__name__}.ROOT", root):
                    bad = []
                    check_refs("x.md:1", "`src/mod.py` — `kept`, `kept_key`, `a message`, "
                                         "`fragment`, `doc_name`, `gone_key`, `trailing_name`, "
                                         "`a phrase only a comment says`, `absent_name`", bad)
                    self.assertEqual(bad, [
                        "x.md:1: `gone_key` is not in src/mod.py (only in a comment there)",
                        "x.md:1: `trailing_name` is not in src/mod.py (only in a comment there)",
                        "x.md:1: `a phrase only a comment says` is not in src/mod.py "
                        "(only in a comment there)",
                        "x.md:1: `absent_name` is not in src/mod.py"])
                    bad = []
                    check_refs("x.md:1", "`scripts/x.sh` — `sh_comment_name`", bad)
                    self.assertEqual(bad, [])
            finally:
                _clear_caches()

    def test_a_path_with_no_extension_is_checked(self):
        """Backlog TJ-5888: a path under a repository folder with no
        extension (a script, a hook, a folder) is a path, its symbols
        checked; outside those folders it is a user's file. A file the
        publisher leaves out of the public repo (UNPUBLISHED) is passed over
        where it is absent there, and checked where it is present."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "scripts" / "hooks").mkdir(parents=True)
            (root / "scripts" / "hooks" / "pre-push").write_text("guard_name=1\n")
            _clear_caches()
            try:
                with mock.patch(f"{__name__}.ROOT", root):
                    for text, want in (
                            ("`scripts/hooks/pre-push` — `guard_name`", []),
                            ("`scripts/hooks/pre-push` — `gone_name`",
                             ["x.md:1: `gone_name` is not in scripts/hooks/pre-push"]),
                            ("`scripts/no-such-tool` — `x`", ["x.md:1: no scripts/no-such-tool"]),
                            ("see `scripts/no-such-tool`", ["x.md:1: no scripts/no-such-tool"]),
                            ("`work/x-y` — `x`", []),
                            ("`tests/fixtures`", ["x.md:1: no tests/fixtures"])):
                        with self.subTest(text=text):
                            bad = []
                            check_refs("x.md:1", text, bad)
                            self.assertEqual(bad, want)
                    absent = [n for n in UNPUBLISHED if "/" in n and "." not in n.rsplit("/", 1)[1]]
                    self.assertTrue(absent)
                    for name in absent:
                        bad = []
                        check_refs("x.md:1", f"`{name}` — `anything`", bad)
                        self.assertEqual(bad, [], "passed over where the public tree lacks it")
                        (root / name).parent.mkdir(parents=True, exist_ok=True)
                        (root / name).write_text("other\n")
                        _clear_caches()
                        check_refs("x.md:1", f"`{name}` — `anything`", bad)
                        self.assertEqual(bad, [f"x.md:1: `anything` is not in {name}"])
            finally:
                _clear_caches()

    def test_the_readers_forget_what_they_read(self):
        # The comment-blanked text is cached by path: a test's tree read
        # again at a path that came back is read afresh.
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "m.py"
            f.write_text("x = 1  # first\n")
            _clear_caches()
            try:
                self.assertEqual(_without_comments(str(f)), "x = 1         \n")
                f.write_text("y = 2\n")
                _clear_caches()
                self.assertEqual(_without_comments(str(f)), "y = 2\n")
            finally:
                _clear_caches()

    def test_a_moved_name_its_old_home_only_mentions_fails(self):
        # TJ-2559: `ib_cash_events` moved to lib/cash_readers/ib.py while
        # the parser still named it in a comment, which the text match
        # passed.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "old.py").write_text(
                '"""Was home to moved_fn."""\n# moved_fn now lives in new.py\n'
                'from pkg.new import imported_fn\n'
                'from pkg.new import reexported_fn as reexported_fn\n'
                'from pkg.new import listed_fn\n'
                '__all__ = ["listed_fn"]\n__all__ += ["listed_fn"]\n'
                'def kept_fn():\n    return used_fn()\n')
            (root / "src" / "pkg" / "new.py").write_text(
                "def moved_fn():\n    pass\n\ndef used_fn():\n    pass\n\n"
                "def imported_fn():\n    pass\n\ndef reexported_fn():\n    pass\n\n"
                "def listed_fn():\n    pass\n")
            _clear_caches()
            try:
                with mock.patch(f"{__name__}.ROOT", root):
                    bad = []
                    check_refs("x.md:1", "`src/pkg/old.py` — `kept_fn`, `used_fn`, `moved_fn`, "
                                         "`imported_fn`, `reexported_fn`, `listed_fn`", bad)
                    # A name a shim only imports and lists in `__all__`
                    # (step 10's lib/core.py) is not defined there either.
                    self.assertEqual(bad, [
                        "x.md:1: `moved_fn` is only in src/pkg/old.py's comments or "
                        "imports; it is defined in src/pkg/new.py",
                        "x.md:1: `imported_fn` is only in src/pkg/old.py's comments or "
                        "imports; it is defined in src/pkg/new.py",
                        "x.md:1: `listed_fn` is only in src/pkg/old.py's comments or "
                        "imports; it is defined in src/pkg/new.py"])
                    bad = []
                    check_refs("x.md:1", "`src/pkg/new.py` — `moved_fn`", bad)
                    self.assertEqual(bad, [])
                    # TJ-3608: the form with no dash, `path` `name`.
                    bad = []
                    check_refs("x.md:1", "the readers (`src/pkg/old.py` `moved_fn`, "
                                         "`src/pkg/new.py` `used_fn`)", bad)
                    self.assertEqual(bad, [
                        "x.md:1: `moved_fn` is only in src/pkg/old.py's comments or "
                        "imports; it is defined in src/pkg/new.py"])
            finally:
                _clear_caches()

    def test_every_quoted_command_exists(self):
        from taxjson.cli.parser import RENAMED_COMMANDS
        self.assertEqual(set(RENAMED_IN), set(RENAMED_COMMANDS))
        cmds = _commands()
        bad = []
        for p in _referencing_files():
            lines = _read(p).splitlines()
            fixed = history_releases(p, lines)
            for n, line in enumerate(lines, 1):
                # A reference's symbols are code text, not commands.
                line = _REF.sub(lambda m: "`" + m.group(1) + "`", line)
                for tok in _TICKS.findall(line):
                    m = re.match(r"^(?:tjs|taxjson)\s+(?:-C\s+\S+\s+)?([a-z][a-z0-9-]*)", tok)
                    if not m or m.group(1) in cmds:
                        continue
                    if renamed_ok(m.group(1), fixed[n - 1]):
                        continue
                    bad.append(f"{p}:{n}: `{tok}` — no command {m.group(1)!r}"
                               + (f" (renamed {RENAMED_COMMANDS[m.group(1)]!r})"
                                  if m.group(1) in RENAMED_COMMANDS else ""))
        self.assertEqual(bad, [])


class TestTroubleshooting(unittest.TestCase):
    FIELDS = ("Check", "Cause", "Fix", "Fixed in", "Code")

    def setUp(self):
        self.doc = _read(tsp.MAIN)
        self.entries = _entries(self.doc)
        self.history = _entries(_read(tsp.HISTORY))

    def test_has_entries(self):
        self.assertGreaterEqual(len(self.entries), 40)

    def test_a_cancelled_version_is_no_release_a_fixed_in_can_name(self):
        # Backlog TJ-5830: the record `scripts/release.sh --cancel` leaves,
        # "## vX.Y.Z (cancelled)" (its Fixed-in lines back to unreleased).
        copy = cancelled_copy(_read("CHANGELOG.md"))
        gone = re.search(r"^## v(\S+) \(cancelled\)$", copy, re.M).group(1)
        self.assertNotIn(gone, _released(copy))
        self.assertEqual(_released(copy), _released())

    def test_every_entry_is_complete(self):
        released = _released()
        bad = [x for page, entries in ((tsp.MAIN, self.entries), (tsp.HISTORY, self.history))
               for e in entries for x in entry_problems(page, e, released)]
        self.assertEqual(bad, [])

    def test_titles_are_unique(self):
        # Across both pages: a moved entry's line names it by its title.
        titles = [e.split("\n", 1)[0].strip() for e in self.entries + self.history]
        dup = sorted({t for t in titles if titles.count(t) > 1})
        self.assertEqual(dup, [])


def _fixed_line_problems(e):
    """One Fixed in line, its value on that line: the mover reads the one
    line (backlog TJ-5631)."""
    lines = e.split("\n")
    at = [i for i, ln in enumerate(lines) if tsp.FIXED.match(ln)]
    bad = [f"{len(at)} Fixed in lines, not one"] if len(at) > 1 else []
    if at and not tsp.FIXED.match(lines[at[0]]).group(1).strip():
        bad.append("no Fixed in value on its line")
    if at and at[0] + 1 < len(lines) and re.match(r"[ \t]+\S", lines[at[0] + 1]):
        bad.append("its Fixed in value goes on past its line: write it on the one line")
    return bad


def entry_problems(page, e, released):
    """What an entry of PAGE (its text without `### `) lacks: its fields,
    a Fixed in of one line naming released versions (RELEASED: the
    CHANGELOG's release headings, X.Y.Z), a Code naming a file."""
    title = e.split("\n", 1)[0][:70]
    bad = [f"{title}: no {f}" for f in TestTroubleshooting.FIELDS
           if not re.search(r"^- \*\*" + re.escape(f) + r":\*\*", e, re.M)]
    bad += [f"{title}: {x}" for x in _fixed_line_problems(e)]
    fixed = tsp.FIXED.search(e)
    fixed = fixed.group(1) if fixed else ""
    for v in re.findall(r"`v(\d+\.\d+\.\d+)`", fixed):
        if v not in released:
            bad.append(f"{title}: v{v} is not a release heading in CHANGELOG.md")
    if fixed and not re.search(r"`v\d+\.\d+\.\d+`|—|^unreleased$", fixed):
        bad.append(f"{title}: Fixed in is a version in backticks, — or unreleased")
    if page == tsp.HISTORY and fixed and tsp.newest(e)[0] is None:
        # scripts/release.sh fills `unreleased` in the main page only.
        bad.append(f"{title}: in {page} Fixed in names a release; an entry fixed "
                   f"again after it moved goes back whole to {tsp.MAIN}")
    if page == tsp.HISTORY and not tsp.upgrade_fixes(e):
        bad.append(f"{title}: in {page} the Fix starts with \"upgrade\"; an entry whose Fix does "
                   f"not stays whole in {tsp.MAIN}")
    code = re.search(r"^- \*\*Code:\*\*\s*(.*)$", e, re.M)
    code = code.group(1) if code else ""
    if code and not any(_is_repo_path(_split_path_symbol(t)[0])
                        for t in _TICKS.findall(code)):
        bad.append(f"{title}: Code names no file")
    return bad


def _v(rel):
    return "v" + ".".join(map(str, rel))


def stale_whole(root):
    """The main page's entries due at the recorded cut (`tsp.due`, the
    mover's rule of what moves; backlog TJ-5631)."""
    cut = tsp.cut(root)
    if cut is None:
        return [f"{tsp.HISTORY}: no single line <!-- cut at: vX.Y.Z --> before its first section"]
    return [f"{tsp.MAIN}:{e.line}: {e.title[:60]!r} is fixed in {_v(tsp.newest(e.text)[0])}, "
            f"the cut is {_v(cut)}"
            for e in tsp.entries((Path(root) / tsp.MAIN).read_text(encoding="utf-8"))
            if tsp.due(e.text, cut)]


def cut_problems(hist, released):
    """One cut line before the first section, naming a release (RELEASED:
    the CHANGELOG's release headings, X.Y.Z)."""
    found = tsp.cuts(hist)
    if len(found) != 1:
        return [f"{tsp.HISTORY}: {len(found)} cut lines before its first section, not one "
                "(<!-- cut at: vX.Y.Z -->)"]
    n, rel = found[0]
    if rel is None:
        return [f"{tsp.HISTORY}:{n}: no cut line of the form <!-- cut at: vX.Y.Z -->"]
    return ([] if _v(rel)[1:] in released
            else [f"{tsp.HISTORY}:{n}: the cut {_v(rel)} is not a release heading in CHANGELOG.md"])


def _block_problems(b):
    where = f"{tsp.MAIN}:{b.line}"
    bad = [f"{tsp.MAIN}:{n}: no line of the form \"- <title> — fixed in vX.Y.Z: in "
           "troubleshooting-history.md\"" for n in b.strays]
    if b.said != len(b.pointers):
        bad.append(f"{where}: says ({b.said}) over {len(b.pointers)} line(s)")
    if b.entry_after:
        bad.append(f"{where}: an entry follows it in {b.section!r}: the block ends its section")
    return bad


def pointer_problems(main, hist):
    """One line per moved entry, at the end of its section, naming the
    entry's release; one entry per line."""
    moved = {e.title: e for e in tsp.entries(hist)}
    seen, sections, bad = set(), set(), []
    for b in tsp.blocks(main):
        if b.section in sections:
            bad.append(f"{tsp.MAIN}:{b.line}: a second \"Fixed in older releases\" in {b.section!r}")
        sections.add(b.section)
        bad += _block_problems(b)
        for title, rel, n in b.pointers:
            e, t = moved.get(title), repr(title[:60])
            if title in seen:
                bad.append(f"{tsp.MAIN}:{n}: a second line for {t}")
            elif e is None:
                bad.append(f"{tsp.MAIN}:{n}: {t} is no entry of {tsp.HISTORY}")
            elif e.section != b.section:
                bad.append(f"{tsp.MAIN}:{n}: {t} is under {e.section!r} in {tsp.HISTORY}")
            elif tsp.newest(e.text)[0] != rel:
                bad.append(f"{tsp.MAIN}:{n}: {t} says {_v(rel)}; its entry, {tsp.newest(e.text)[1]}")
            seen.add(title)
    return bad + [f"{tsp.HISTORY}:{e.line}: {e.title[:60]!r} has no line in {tsp.MAIN}"
                  for e in moved.values() if e.title not in seen]


def section_problems(main, hist):
    """The history page's sections are the main page's, in its order;
    every moved entry is under one; no pointer block there."""
    ms, hs = tsp.sections(main), tsp.sections(hist)
    bad = [f"{tsp.HISTORY}: the section {s!r} is no section of {tsp.MAIN}" for s in hs if s not in ms]
    if not bad and hs != [s for s in ms if s in hs]:
        bad.append(f"{tsp.HISTORY}: the sections are not in {tsp.MAIN}'s order")
    bad += [f"{tsp.HISTORY}:{e.line}: an entry before the first section" for e in tsp.entries(hist)
            if e.section is None]
    return bad + [f"{tsp.HISTORY}:{b.line}: the lines of moved entries are {tsp.MAIN}'s"
                  for b in tsp.blocks(hist)]


def link_problems(root):
    """A link into either page, from the files the mover rewrites, whose
    anchor is no heading there."""
    root = Path(root)
    anchors = {p: tsp.anchors((root / p).read_text(encoding="utf-8")) for p in tsp.PAGES}
    return [f"{rel}:{n}: {page}#{a} is no heading there" for rel, n, page, a in tsp.links(root)
            if a not in anchors[page]]


def page_link_problems(root):
    """A link inside the two pages to a heading of either: a later cut can
    move the heading, and the mover never rewrites the pages' own text."""
    root = Path(root)
    return [f"{page}:{n}: {link}: no link to a heading inside the troubleshooting pages (a later "
            "cut can move it): name the entry by its title"
            for page in tsp.PAGES for n, link in tsp.page_links((root / page).read_text(
                encoding="utf-8"))]


class TestTroubleshootingHistory(unittest.TestCase):
    """Backlog TJ-5631: an entry whose Fix starts with "upgrade" ("upgrade,
    then <a step>" included), fixed by the cut (the stable release when the last release
    was prepared) or earlier, lives whole in
    docs/troubleshooting-history.md, under its section's heading, and
    leaves one line at the end of its section in docs/troubleshooting.md;
    scripts/troubleshooting_history.py moves it (`scripts/release.sh
    --prepare` runs it) and records the cut in the history page."""

    FIX = "run python3 -I scripts/troubleshooting_history.py"
    # A line with no entry: the mover refuses it, since it writes the lines
    # from the history page's entries.
    LINES_FIX = ("a line whose entry is in neither page: put the entry back in "
                 "docs/troubleshooting-history.md from git (git log -S'<its title>' -- docs/), or "
                 "delete the line if it goes for good; any other: " + FIX)
    # The mover rewrites a link to a heading only as it moves the heading.
    LINKS_FIX = ("point each at the page that has the heading now (a moved entry's: "
                 "troubleshooting-history.md#…); the mover rewrites a link to a heading only as it "
                 "moves it")

    def test_nothing_the_cut_fixes_stays_whole(self):
        self.assertEqual(stale_whole(ROOT), [], self.FIX)

    def test_the_history_records_one_cut_a_release(self):
        self.assertEqual(cut_problems(_read(tsp.HISTORY), _released()), [])

    def test_one_line_per_moved_entry_and_one_entry_per_line(self):
        self.assertEqual(pointer_problems(_read(tsp.MAIN), _read(tsp.HISTORY)), [],
                         self.LINES_FIX)

    def test_the_history_has_the_main_pages_sections(self):
        self.assertEqual(section_problems(_read(tsp.MAIN), _read(tsp.HISTORY)), [])

    def test_every_link_into_either_page_resolves(self):
        self.assertEqual(link_problems(ROOT), [], self.LINKS_FIX)

    def test_no_link_to_a_heading_inside_the_pages(self):
        self.assertEqual(page_link_problems(ROOT), [])

    def test_links_are_read_in_the_files_git_tracks(self):
        # As the mover rewrites them: an ignored copy (a build folder's) or
        # an untracked file keeps the link it had, and is no part of a release.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tsp.write_fixture(root)
            (root / ".gitignore").write_text("build/\n", encoding="utf-8")
            for args in (("init", "-q"), ("add", "-A")):
                subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                               stdin=subprocess.DEVNULL)
            gone = "[x](docs/troubleshooting.md#gone)\n"
            (root / "docs" / "build").mkdir()
            (root / "docs" / "build" / "x.md").write_text(gone, encoding="utf-8")
            (root / "NOTES.md").write_text(gone, encoding="utf-8")
            self.assertEqual(tsp.link_files(root), ["docs/commands.md", "src/taxjson/msg.py"])
            self.assertEqual(link_problems(root), [])
            # A tree that is no checkout (a `git archive` copy): every file.
            shutil.rmtree(root / ".git")
            self.assertEqual(link_problems(root), [f"{rel}:1: {tsp.MAIN}#gone is no heading there"
                                                   for rel in ("NOTES.md", "docs/build/x.md")])

    def test_the_mover_has_nothing_to_do_at_the_cut(self):
        # At the recorded cut, not channels.json's stable: a promote since
        # the last prepare leaves the move to the next prepare.
        cut = tsp.cut(ROOT)
        self.assertIsNotNone(cut, cut_problems(_read(tsp.HISTORY), _released()))
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "troubleshooting_history.py"),
                            "--check", "--stable", _v(cut), "--root", str(ROOT)],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_checks_find_what_they_name(self):
        entry = ("### {t}\n- **Check:** c\n- **Cause:** c\n- **Fix:** upgrade\n"
                 "- **Fixed in:** {f}\n- **Code:** `src/x.py` — `f`\n")
        main = ("# T\n\n## One\n\n" + entry.format(t="kept", f="`v2.0.0`")
                + "\n" + entry.format(t="stale", f="`v1.0.0`")
                + "\n#### Fixed in older releases (3)\n\n"
                "- moved — fixed in v1.0.0: in troubleshooting-history.md\n"
                "- moved — fixed in v1.0.0: in troubleshooting-history.md\n"
                "- ghost — fixed in v0.9.0: in troubleshooting-history.md\n"
                "- wrong — fixed in v1.0.0: in troubleshooting-history.md\n"
                "a stray line\n\n" + entry.format(t="after", f="unreleased")
                + "\n## Two\n\nSee [it](troubleshooting.md#gone) and "
                  "[ok](troubleshooting-history.md#moved) [self](#kept).\n")
        hist = ("# H\n\n## Two\n\n" + entry.format(t="wrong", f="`v0.8.0`")
                + "\n## One\n\n" + entry.format(t="moved", f="`v0.9.5`")
                + "\n" + entry.format(t="unlined", f="`v1.0.0`"))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "docs").mkdir()
            (root / tsp.MAIN).write_text(main, encoding="utf-8")
            (root / tsp.HISTORY).write_text(hist, encoding="utf-8")
            self.assertEqual(stale_whole(root), [
                f"{tsp.HISTORY}: no single line <!-- cut at: vX.Y.Z --> before its first section"])
            # The recorded cut, never channels.json's stable (rolled back here).
            (root / tsp.HISTORY).write_text(hist.replace("# H\n", "# H\n\n<!-- cut at: v1.0.0 -->\n", 1),
                                            encoding="utf-8")
            (root / "channels.json").write_text('{"stable": "v0.5.0"}\n', encoding="utf-8")
            self.assertEqual(stale_whole(root), [
                f"{tsp.MAIN}:12: 'stale' is fixed in v1.0.0, the cut is v1.0.0"])
            (root / "docs" / "commands.md").write_text(
                "[a](troubleshooting.md#gone) [b](troubleshooting-history.md#moved) "
                "[c](troubleshooting.md#kept)\n", encoding="utf-8")
            self.assertEqual(link_problems(root), [
                f"docs/commands.md:1: {tsp.MAIN}#gone is no heading there"])
            # Inside the pages, no link to a heading at all, resolving or not.
            self.assertEqual(page_link_problems(root), [
                f"{tsp.MAIN}:36: {x}: no link to a heading inside the troubleshooting pages (a "
                "later cut can move it): name the entry by its title"
                for x in ("troubleshooting.md#gone", "troubleshooting-history.md#moved", "#kept")])
        # One Fixed in line, its value on it: the mover reads that line.
        one = ("### {t}\n- **Check:** c\n- **Cause:** c\n- **Fix:** upgrade\n- **Fixed in:** {f}\n"
               "- **Code:** `src/taxjson/lib/out.py` — `show`\n")
        for f, said in (("`v1.0.0`", []),
                        ("`v1.0.0`\n- **Fixed in:** unreleased", ["x: 2 Fixed in lines, not one"]),
                        ("`v1.0.0` for one part;\n  the rest in `v1.1.0`",
                         ["x: its Fixed in value goes on past its line: write it on the one line"]),
                        ("", ["x: no Fixed in value on its line"])):
            with self.subTest(fixed=f):
                self.assertEqual(entry_problems(tsp.MAIN, one.format(t="x", f=f)[4:],
                                                {"1.0.0", "1.1.0"}), said)
        # What moves: a Fix starting with "upgrade", fixed at the cut or
        # before. An entry whose Fix does not start with "upgrade" stays
        # whole, whatever its release, and the history page holds none.
        fixed, done = one.format(t="x", f="`v1.0.0`"), one.format(t="x", f="`v1.0.0`").replace(
            "- **Fix:** upgrade", "- **Fix:** add the line it names, then `tjs run`")
        self.assertEqual([tsp.due(fixed, (1, 0, 0)), tsp.due(fixed, (0, 9, 0)),
                          tsp.due(done, (1, 0, 0)), tsp.due(done, (9, 0, 0))],
                         [True, False, False, False])
        self.assertEqual(entry_problems(tsp.HISTORY, fixed[4:], {"1.0.0"}), [])
        self.assertEqual(entry_problems(tsp.HISTORY, done[4:], {"1.0.0"}), [
            f"x: in {tsp.HISTORY} the Fix starts with \"upgrade\"; an entry whose Fix does not "
            f"stays whole in {tsp.MAIN}"])
        self.assertEqual(entry_problems(tsp.MAIN, done[4:], {"1.0.0"}), [])
        self.assertEqual(pointer_problems(main, hist), [
            f"{tsp.MAIN}:25: no line of the form \"- <title> — fixed in vX.Y.Z: in "
            "troubleshooting-history.md\"",
            f"{tsp.MAIN}:19: says (3) over 4 line(s)",
            f"{tsp.MAIN}:19: an entry follows it in 'One': the block ends its section",
            f"{tsp.MAIN}:21: 'moved' says v1.0.0; its entry, `v0.9.5`",
            f"{tsp.MAIN}:22: a second line for 'moved'",
            f"{tsp.MAIN}:23: 'ghost' is no entry of {tsp.HISTORY}",
            f"{tsp.MAIN}:24: 'wrong' is under 'Two' in {tsp.HISTORY}",
            f"{tsp.HISTORY}:21: 'unlined' has no line in {tsp.MAIN}"])
        self.assertEqual(section_problems(main, hist), [
            f"{tsp.HISTORY}: the sections are not in {tsp.MAIN}'s order"])
        self.assertEqual(cut_problems(hist, {"1.0.0"}), [
            f"{tsp.HISTORY}: 0 cut lines before its first section, not one (<!-- cut at: vX.Y.Z -->)"])
        for line, said in (("<!-- cut at: v1.0.0 -->", []),
                           ("<!-- cut at: v1.0.1 -->", [f"{tsp.HISTORY}:3: the cut v1.0.1 is not a "
                                                       "release heading in CHANGELOG.md"]),
                           ("<!-- cut at 1.0 -->", [f"{tsp.HISTORY}:3: no cut line of the form "
                                                    "<!-- cut at: vX.Y.Z -->"])):
            self.assertEqual(cut_problems(hist.replace("# H\n", f"# H\n\n{line}\n", 1), {"1.0.0"}), said)
        self.assertEqual(section_problems(main, hist + "\n## Three\n\n" + main[main.index("####"):]), [
            f"{tsp.HISTORY}: the section 'Three' is no section of {tsp.MAIN}",
            f"{tsp.HISTORY}:30: the lines of moved entries are {tsp.MAIN}'s"])


class TestUpgrading(unittest.TestCase):
    def test_note_headings_are_releases(self):
        # scripts/release.sh --prepare renames "### Unreleased" to the tag
        # (audit 2026-10-22 #9): any other heading is a CHANGELOG release.
        doc = _read("docs/upgrading.md")
        part = doc.split("## Changes that ask something of you", 1)[1]
        part = re.split(r"^## ", part, flags=re.M)[0]
        heads = re.findall(r"^### (.*)$", part, re.M)
        released = _released()
        bad = [h for i, h in enumerate(heads)
               if not (h == "Unreleased" and i == 0)
               and not (re.fullmatch(r"v(\d+\.\d+\.\d+)", h)
                        and h[1:] in released)]
        self.assertEqual(bad, [], "a heading is Unreleased (first) or a CHANGELOG release")


class TestArchitectureMap(unittest.TestCase):
    def test_sections_and_bullets(self):
        doc = _read("docs/architecture-map.md")
        self.assertGreaterEqual(len(re.findall(r"^## ", doc, re.M)), 10)
        bullets = [ln for ln in doc.splitlines() if re.match(r"^\s*- `", ln)]
        bad = [ln.strip()[:70] for ln in bullets if not _REF.search(ln)
               and not re.match(r"^\s*- `[^`]+`:", ln)]
        self.assertEqual(bad, [], "a map bullet is `path` — `symbols`: what they do")


# ---- personal data --------------------------------------------------------

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Synthetic ids the tests and docs use: U1234567(x), U555xxxx, U9990xxxx.
_IB_ID = re.compile(r"(?<![A-Za-z0-9])[Uu](\d{7,8})(?!\d)")
_IB_SYNTH = re.compile(r"^(1234567\d?|555\d{4,5}|9990\d{3,4})$")
_LONG_DIGITS = re.compile(r"(?<![\d.,A-Za-z])\d{8,}(?![\d])")
_AMOUNT = re.compile(r"(?<![\d,.])\d{1,3}(?:,\d{3})+\.\d{2}(?!\d)")
_PII_OK = re.compile(r"(#|//|<!--)\s*pii-ok|pii-ok:")


def _real_date8(tok):
    try:
        datetime.datetime.strptime(tok, "%Y%m%d")
        return True
    except ValueError:
        return False


def personal_data(text):
    """(line, what) for every line of TEXT that looks like personal data."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if _PII_OK.search(line):
            continue
        if _EMAIL.search(line):
            out.append((n, "an e-mail address"))
        for m in _IB_ID.finditer(line):
            if not _IB_SYNTH.match(m.group(1)):
                out.append((n, "an IB account id (U + 7-8 digits)"))
        for m in _LONG_DIGITS.finditer(line):
            tok = m.group(0)
            if not (tok.startswith(("9990", "555")) or (len(tok) == 8 and _real_date8(tok))):
                out.append((n, "an account-number shape (8+ digits)"))
        if _AMOUNT.search(line):
            out.append((n, "a money amount of 1,000 or more with cents"))
    return out


class TestPersonalData(unittest.TestCase):
    def test_detector(self):
        hits = lambda s: [w for _, w in personal_data(s)]  # noqa: E731
        self.assertTrue(hits("mail " + "someone" + "@" + "example.org"))
        self.assertTrue(hits("account U" + "7654321"))
        self.assertFalse(hits("account U" + "5550001 and U" + "1234567"))
        self.assertTrue(hits("acct " + "1234" + "5678"))
        self.assertFalse(hits("on 2025" + "0131 and 9990" + "0001"))
        self.assertTrue(hits("a total of 12" + ",345.67"))
        self.assertFalse(hits("a total of 345.67, or 1,000 shares"))
        self.assertFalse(hits("a synthetic 12" + ",345.67 <!-- pii-ok -->"))

    def test_pack_has_no_personal_data(self):
        bad = [f"{p}:{n}: {what}" for p in _public_files()
               for n, what in personal_data(_read(p))]
        self.assertEqual(bad, [])

    @unittest.skipUnless(shutil.which("bash"), "bash required")
    def test_check_pii_passes_on_the_pack(self):
        r = subprocess.run(["bash", str(ROOT / "scripts" / "check-pii.sh"), *_public_files()],
                           cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
