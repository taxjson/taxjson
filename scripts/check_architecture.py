#!/usr/bin/env python3
"""check_architecture: the refactor's guard rails, a ratchet on the counts below.

Nothing here asks for today's code to be different. It records what is
there (scripts/architecture-baseline.json) and fails the gate when it gets
worse, so the code can only move one way:

  layers    the new packages import downward only, in the order of LAYERS
            below; a package below `pipeline` never imports taxjson.bin, and
            taxjson.lib never imports `pipeline`, `cli` or taxjson.bin (step 8:
            so a package importing lib reaches bin through it no more than
            directly; the in-process run of a tool, which imports one by
            name, is pipeline/dispatch's). A string naming a
            module counts as importing it, and a top-level name that is neither
            a layer nor OLD_PACKAGES fails. A leaf (LEAVES) may be imported by
            every layer and by lib, and imports nothing from taxjson itself.
            No baseline: these start clean.
            A plugin (packages/*/src) never imports or names taxjson.bin: it
            reads the core through taxjson.pipeline.plugin_api (step 8).
            The parsers (TJ-5623): `lib.brokerages`, where the broker
            parsers live, is held to the `parsers` layer's rule as
            taxjson.parsers is: nothing above `parsers`, and the country
            through its leaf (rules.country), never lib/country.py, which
            loads the project layer. Its edges out of the layer from
            before the rule are the baseline's parser_edges exceptions,
            each with its reason: they only fall (--shrink), and only a
            hand-written exception adds one (--accept-growth takes no
            rule).
  imports   every import edge inside an import cycle and every string
            naming a taxjson.bin module outside lib (how a child process
            or importlib reaches it) is on the allow-list; lib reaching
            bin is a layer violation, never on it. Function-local imports
            count: they are how the cycles run today. An import under a
            module-level `if TYPE_CHECKING:` (typing's) is no edge, for
            these rules or the layers: it never runs (its else branch does).
  ruff      the [tool.ruff.lint] rules in pyproject.toml (ruff's defaults
            plus BLE001): the count per rule and file with suppressions ignored
            (--ignore-noqa), so hiding a hit cannot read as removing it; and the
            rule set itself, so narrowing it cannot either.
  noqa      the suppression comments, per code and file, a whole file's
            (`# ruff: noqa`) apart as `file:CODE` and a range's
            (`# ruff: disable[CODE]`) as `range:CODE`: a new one is a decision.
  length    a function over MAX_LINES is on the list, per file and qualified
            name, at no more than its recorded length.
  print     the raw `print(` calls in src, per file: report text can be printed
            raw for now (messages can't: tests/features/cli/test_cli_out_of_the_entry_point_and_run_state.py), and the
            count only falls, to under 100 once reports have one renderer.
  money     step 6's float money, per file in src: `round` the bare round( calls
            (not a method's), and `float` the float( calls on a money name
            (MONEY_WORDS: a word of a name, string key or attribute in the
            argument, such as row["Proceeds"] or t.cost_cad). Both only fall:
            Decimal arithmetic rounds where it is presented, not as it goes.
  engine    the counts the architecture audit of 2026-12-04 names for the
            engine's open findings, by the parse. Per file: `country_literals`
            the `== 'usa'` / `!= 'canada'`
            comparisons outside the two country modules (TJ-5642). One total
            each, because their fixes gather them into one place:
            `tolerances` the engine's numbers with a negative exponent (1e-9,
            or a string that is only one; TJ-5641), `us_lot_writes` the stores
            to a US lot's qty, cost_basis, wash_deferred or proceeds key
            (TJ-4340), `gains_requests` the GainsRequest( calls in src
            (TJ-5616).
            A private (`_x`) name imported from taxjson.engine outside it is
            no count but a rule, with no baseline (TJ-5622): a reader outside
            the engine takes the name from the engine's reader surface
            (engine/readers.py, engine/ca/readers.py, engine/us/readers.py).
  live_docs a Doc(live=True) per file (`live`), and an exact one that is not
            live (`exact`): text printed as print() prints it (TJ-5626).
  tests     `top_level` the test_*.py files at the top of tests/ (TJ-5647),
            and per file `cli_runners`: a function, method, nested function
            or lambda outside tests/_support/, at any depth, that runs a
            command line in this process (calls the command line's main()
            or _main(), or another main() and reads its SystemExit itself),
            or is named as RUNNER_NAMES, and each call of the command line's
            _main() (the audit's N2; the rule is above RUNNER_NAMES, and
            tests/test_test_layout.py fails on the in-process ones); and
            `project_builders`: a function, method, nested function or
            lambda outside tests/_support/, at any depth, that builds a
            synthetic project (TJ-5630; the rule is above SHARED_BUILDERS):
            a private copy, which a change to what a project needs edits one
            by one. The shared ones live in tests/_support/, or are named in
            SHARED_BUILDERS with their reason.
  shell_length  a shell function over MAX_SHELL_LINES, held as `length`
            holds Python's, in every shell script outside tests/. A heredoc
            holding a script (the shim, the launcher in install.sh) is that
            script's text: its lines are not the holder's, and its functions
            are held as `holder<<MARKER.name`.
  pipefail  a rule, not a count: no `| grep -q` in a shell script or function
            that sets pipefail, nor in a `run:` script of a workflow
            (.github/workflows/*.yml) that sets it or that a `shell:` of the
            file runs with it (bash: GitHub's `bash -eo pipefail`). grep
            stops at its first match, the command
            writing into it can die of SIGPIPE, and pipefail then fails the
            pipeline: an `if` reads a match as none (TJ-5609). The same for
            a `| head` and a `| sed` whose script quits (q, Q), which stop
            reading as early (TJ-5727): under `set -e` the script ends
            there, before its verdict; such a pipeline is safe once its
            status is discarded (`|| true`, `|| :` after it), and `sed -n
            1,Np` reads the input whole. The sites are the baseline's
            pipefail_grep_q and pipefail_head exceptions, per file, each
            with its reason: they only fall (--shrink), and only a
            hand-written exception adds one (--accept-growth takes no
            rule).

The baseline must match exactly. When a count falls the gate fails too, so
that the lower number is recorded and cannot be spent again:

  scripts/check_architecture.py                  check (ci.sh's `architecture` stage)
  scripts/check_architecture.py --shrink         record improvements, and a long
                                                 function's move at the same length;
                                                 nothing at all while anything got
                                                 worse: the one may have bought the other
  scripts/check_architecture.py --accept-growth=imports,ruff
                                                 record those kinds as they are now:
                                                 imports, ruff, noqa, length, print,
                                                 money, engine, live_docs, tests,
                                                 shell_length or all

Use --accept-growth only when the growth is the point of the change (a tax
fix inside a long function: `length`; code moved to a new module: `imports`,
and `ruff` or `noqa` if hits moved with it). It forgives only the kinds named;
the baseline's diff shows what it forgave in review. A new ruff version can
move the counts without a code change: after a lock regeneration,
--accept-growth=ruff records them (docs/releasing.md).

Standard library only; ruff comes from the dev lock (requirements/dev.txt).
"""
import argparse
import ast
import functools
import io
import json
import re
import shlex
import subprocess
import sys
import tokenize
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BASELINE = Path(__file__).resolve().with_name("architecture-baseline.json")
PACKAGE = "taxjson"
BIN = f"{PACKAGE}.bin"
LIB = f"{PACKAGE}.lib"
# What sits under taxjson/ besides the layers. Anything else needs a place first.
OLD_PACKAGES = ("bin", "data", "lib")

# Top layer first: a package may import the ones after it, never before it.
LAYERS = ("cli", "pipeline", "project", "reports", "engine", "rules",
          "characterize", "parsers", "model")
# The layers still allowed to reach the old command code while it moves.
# taxjson.lib sits below them: they call it, it never calls them. The one
# exception: `lib.brokerages`, the parsers, may reach `parsers` (its
# toolbox); the rest of lib may not.
MAY_IMPORT_BIN = ("cli", "pipeline")
# The broker parsers: they stayed in lib (step 5 moved none of them) and
# are held to the `parsers` layer's rule all the same (BROKERAGES, backlog
# TJ-5623), with the baseline's parser_edges as their only exceptions.
BROKERAGES = f"{LIB}.brokerages"
# The country module the parse may not read: it loads the project layer;
# its leaf, rules.country, is the parse's (step 10 B1).
LIB_COUNTRY = f"{LIB}.country"
# Leaves: modules every layer, and lib, may import whatever their package's
# place in LAYERS, because they import nothing from taxjson. The rule ids
# (step 7): the architecture review's layer table has characterize import
# "model, rules.ids", below the rest of `rules`. The country resolver (step
# 10 B1): the parse and characterize read a project's country through it.
LEAVES = (f"{PACKAGE}.rules.ids", f"{PACKAGE}.rules.country")
# The packages above a leaf, below taxjson itself: importing the leaf runs
# their __init__, so they are held to the leaf rule too.
LEAF_PARENTS = tuple(sorted({".".join(leaf.split(".")[:i]) for leaf in LEAVES
                             for i in range(2, leaf.count(".") + 1)}))
MAX_LINES = 150
LINT_DIRS = ("src", "tests", "scripts", "packages")
LENGTH_DIRS = ("src", "scripts", "packages")
KINDS = ("imports", "ruff", "noqa", "length", "print", "money", "engine", "live_docs", "tests",
         "shell_length")
# What each kind owns in the baseline. pipefail_grep_q and pipefail_head are no kind's: a rule's
# exceptions are written by hand.
_KIND_KEYS = {"imports": ("import_edges",),
              "ruff": ("ruff", "ruff_version", "ruff_config"),
              "noqa": ("noqa",),
              "length": ("function_length", "max_function_lines"),
              "print": ("print_calls",),
              "money": ("money",),
              "engine": ("engine",),
              "live_docs": ("live_docs",),
              "tests": ("tests",),
              "shell_length": ("shell_function_length", "max_shell_function_lines")}
# The kinds held as {code: {path: count}}, by their baseline key.
_COUNT_KEYS = {"ruff": "ruff", "noqa": "noqa", "print": "print_calls", "money": "money",
               "engine": "engine", "live_docs": "live_docs", "tests": "tests"}
MAX_SHELL_LINES = 60
# A tree with no git (an export): the folders ruff would not look in.
_SKIP_PARTS = {"__pycache__", "venv", ".venv", ".ruff_cache", "build", "dist"}
_RUFF_CONFIGS = ("ruff.toml", ".ruff.toml")
_CODE = r"[A-Za-z]{1,4}[0-9]{2,4}\b"
_CODES = rf"(?:\s*:\s*({_CODE}(?:[,\s]+{_CODE})*))?"
_NOQA = re.compile(rf"(?i:#\s*noqa\b){_CODES}")
_FILE_NOQA = re.compile(rf"(?i:#\s*(?:ruff|flake8)\s*:\s*noqa\b){_CODES}")
_RANGE_NOQA = re.compile(rf"(?i:#\s*ruff\s*:\s*disable\b)(?:\s*\[\s*({_CODE}(?:[,\s]+{_CODE})*)\s*\])?")
_NAMES_MODULE = re.compile(rf"{re.escape(PACKAGE)}\.(?:bin|{'|'.join(LAYERS)})(?:\.\w+)*\Z")
_RUFF_TABLE = re.compile(r"\[tool\.ruff[.\]]")
# A name's words that make its float( money (the `money` kind). A word is a
# run of letters in a snake_case or CamelCase name; a plural counts. Not a
# quantity, a rate or a date: those are not what Decimal money replaces.
MONEY_WORDS = frozenset((
    "acb", "adjustment", "amount", "amt", "bal", "balance", "basis", "cad", "cash", "charge", "comm", "commission", "cost", "credit", "debit", "deduction",
    "distribution", "div", "dividend", "fee", "fmv", "gain", "gross", "income", "interest",
    "loss", "losse", "money", "net", "notional", "owed", "owing", "paid", "payment", "pnl",
    "premium", "price", "proceed", "proceeds", "px", "refund", "roc", "tax", "total", "usd",
    "value", "withheld", "withholding"))
_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
_EDGE = " -> "
_BY_NAME = " (by name)"
_KEY = "::"


def _in_package(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def _git_files(root: Path):
    """Every file git would commit here (tracked, or untracked and not
    ignored): what ruff looks at, so any checkout counts alike. None when
    `root` is not the top of a git tree."""
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, check=False)
    try:
        top = git("rev-parse", "--show-toplevel")
        if top.returncode or Path(top.stdout.strip()).resolve() != root.resolve():
            return None
        listed = git("ls-files", "-co", "--exclude-standard", "-z")
    except OSError:
        return None
    if listed.returncode:
        return None
    return [root / rel for rel in sorted(set(listed.stdout.split("\0"))) if rel]


def _all_files(root: Path) -> list:
    listed = _git_files(root)
    if listed is None:
        listed = [p for p in sorted(root.rglob("*"))
                  if not _SKIP_PARTS & set(p.relative_to(root).parts)]
    return [p for p in listed if p.is_file()]


def _py_files(root: Path, dirs) -> list:
    return [p for p in _all_files(root)
            if p.suffix == ".py" and p.relative_to(root).parts[0] in dirs]


# ---------------------------------------------------------------- imports
def _modules(src: Path) -> dict:
    """{dotted module name: path} for the package under src/."""
    mods = {}
    root = src.parent
    for p in _py_files(root, (src.name,)):
        parts = list(p.relative_to(src).with_suffix("").parts)
        if parts[0] != PACKAGE:
            continue
        if parts[-1] == "__init__":
            parts.pop()
        mods[".".join(parts)] = p
    return mods


def _from_prefix(node, module: str, is_pkg: bool) -> str:
    """The module a `from ... import` reads from, its dots resolved."""
    if not node.level:
        return node.module or ""
    base = module.split(".")
    drop = node.level - (1 if is_pkg else 0)
    base = base[:len(base) - drop] if drop else base
    return ".".join(base + ([node.module] if node.module else []))


def _targets(node, module: str, is_pkg: bool, mods: dict) -> set:
    """The package's modules one import statement names."""
    found = set()
    if isinstance(node, ast.Import):
        for alias in node.names:
            name = alias.name
            while name and name not in mods:
                name = name.rpartition(".")[0]
            if name:
                found.add(name)
        return found
    prefix = _from_prefix(node, module, is_pkg)
    for alias in node.names:
        full = f"{prefix}.{alias.name}"
        if full in mods:
            found.add(full)
        else:
            name = prefix
            while name and name not in mods:
                name = name.rpartition(".")[0]
            if name:
                found.add(name)
    return found


def _bound_names(node) -> list:
    """The names NODE binds (a star import: `*`)."""
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        return [node.id]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.Import):
        return [a.asname or a.name.split(".")[0] for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [a.asname or a.name for a in node.names]
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
        return [node.name]
    return []


def type_checking_only(tree) -> set:
    """The ids of the nodes under a module-level `if TYPE_CHECKING:` or `if
    typing.TYPE_CHECKING:`, its else branch aside: code that never runs, so
    its imports are no edge. Typing's flag only: TYPE_CHECKING (or typing)
    bound by a module-level import from typing and by nothing else in the
    module, no star import, no `x.TYPE_CHECKING = ...`."""
    imports = [st for st in tree.body if isinstance(st, (ast.Import, ast.ImportFrom))]
    flags = [a.asname or a.name for st in imports if isinstance(st, ast.ImportFrom)
             and st.module == "typing" and not st.level for a in st.names if a.name == "TYPE_CHECKING"]
    mods = [a.asname or a.name for st in imports if isinstance(st, ast.Import)
            for a in st.names if a.name == "typing"]
    binds = defaultdict(int)
    for node in ast.walk(tree):
        for name in _bound_names(node):
            binds[name] += 1
        if isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING" \
                and not isinstance(node.ctx, ast.Load):
            binds["*"] += 1         # typing's flag set by hand: trust no spelling of it
    if binds["*"]:
        return set()
    flags = {f for f in flags if binds[f] == flags.count(f)}
    mods = {m for m in mods if binds[m] == mods.count(m)}

    def is_flag(test) -> bool:
        return (isinstance(test, ast.Name) and test.id in flags) or (
            isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
            and isinstance(test.value, ast.Name) and test.value.id in mods)

    found = set()

    def walk(body) -> None:
        for st in body:
            if isinstance(st, ast.If) and is_flag(st.test):
                found.update(id(n) for x in st.body for n in ast.walk(x))
                walk(st.orelse)
    walk(tree.body)
    return found


def import_graph(src: Path) -> dict:
    """{module: {modules it imports, anywhere in its body}}, those under a
    module-level `if TYPE_CHECKING:` aside."""
    mods = _modules(src)
    graph = {m: set() for m in mods}
    for mod, path in mods.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        unrun = type_checking_only(tree)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)) and id(node) not in unrun:
                graph[mod] |= _targets(node, mod, path.name == "__init__.py", mods)
        graph[mod].discard(mod)
    return graph


def _named_in(tree) -> set:
    return {node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and _NAMES_MODULE.match(node.value)}


def named_modules(src: Path) -> dict:
    """{module outside bin: {the bin and layer modules a string in it names}}:
    what python_module_argv and importlib reach, no import statement in sight.
    A name built at run time stays out of reach of this."""
    found = {}
    for mod, path in _modules(src).items():
        if not _in_package(mod, BIN):
            names = _named_in(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
            if names:
                found[mod] = names
    return found


def plugin_bin_edges(root: Path) -> set:
    """The edges from packages/*/src into taxjson.bin: a move of what they
    import breaks a plugin CI's main suite does not install, so each is
    refused (plugin_violations). They do not join the cycle graph: nothing in
    taxjson imports a plugin."""
    mods = _modules(root / "src")
    edges = set()
    for p in _py_files(root, ("packages",)):
        parts = p.relative_to(root).with_suffix("").parts
        if len(parts) < 4 or parts[2] != "src":
            continue
        mod = ".".join(parts[3:-1] if parts[-1] == "__init__" else parts[3:])
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        unrun = type_checking_only(tree)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, "level", 0) \
                    and id(node) not in unrun:
                edges |= {mod + _EDGE + t for t in _targets(node, mod, False, mods)
                          if _in_package(t, BIN)}
        edges |= {mod + _EDGE + n + _BY_NAME for n in _named_in(tree) if _in_package(n, BIN)}
    return edges


def plugin_violations(root: Path) -> list:
    out = []
    for e in sorted(plugin_bin_edges(root)):
        verb = "names" if e.endswith(_BY_NAME) else "imports"
        a, b = e.removesuffix(_BY_NAME).split(_EDGE)
        out.append(f"layers: {a} {verb} {b}: a plugin reads the core through "
                   f"{PACKAGE}.pipeline.plugin_api, never {BIN} (step 8)")
    return out


def cycles(graph: dict) -> list:
    """The strongly connected components of more than one module
    (Tarjan's, iterative: the graph is deeper than the recursion limit
    would like)."""
    index, low, on_stack, stack, sccs = {}, {}, set(), [], []
    counter = 0
    for start in sorted(graph):
        if start in index:
            continue
        work = [(start, iter(sorted(graph[start])))]
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)
        while work:
            node, it = work[-1]
            advanced = False
            for nxt in it:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(sorted(graph[nxt]))))
                    advanced = True
                    break
                if nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    m = stack.pop()
                    on_stack.discard(m)
                    comp.append(m)
                    if m == node:
                        break
                if len(comp) > 1:
                    sccs.append(sorted(comp))
    return sorted(sccs, key=len, reverse=True)


def allow_listed_edges(graph: dict, comps=None, named=None) -> set:
    """The edges the allow-list covers: inside a cycle, or a string naming
    a bin module outside lib (lib reaching bin is a layer violation: step
    8, TJ-3546)."""
    comp_of = {m: i for i, comp in enumerate(cycles(graph) if comps is None else comps)
               for m in comp}
    edges = set()
    for a, targets in graph.items():
        for b in targets:
            if (a in comp_of and comp_of[a] == comp_of.get(b)
                    and not (_in_package(a, LIB) and _in_package(b, BIN))):
                edges.add(a + _EDGE + b)
    for a, names in (named or {}).items():
        if not _in_package(a, LIB):
            edges |= {a + _EDGE + n + _BY_NAME for n in names if _in_package(n, BIN)}
    return edges


def _layer(module: str):
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[1] in LAYERS else None


# The modules of lib.brokerages every parser may import (and detect,
# which routes a file to the generic importer): a parser imports no
# other parser's module, private or not (step 5f).
PARSER_SHARED = frozenset(f"{BROKERAGES}.{m}"
                          for m in ("base", "schema", "_crypto_common", "detect"))


def _edge_key(a: str, verb: str, b: str) -> str:
    """An edge as the baseline writes it: `a -> b`, a name `a -> b (by name)`."""
    return a + _EDGE + b + (_BY_NAME if verb == "names" else "")


def _parser_layer_problem(a: str, verb: str, b: str):
    """Why parser module `a` (of taxjson.parsers or BROKERAGES) may not
    import or name `b` by the `parsers` layer's rule, or None: a layer above
    `parsers`, or the country but through its leaf."""
    lb = _layer(b)
    held = " (lib.brokerages holds the parsers: TJ-5623)" if _in_package(a, BROKERAGES) else ""
    if _in_package(b, LIB_COUNTRY):
        return (f"layers: {a} {verb} {b}: the parse reads the country through its leaf, "
                f"{PACKAGE}.rules.country; lib/country.py loads the project layer{held}")
    if lb is not None and LAYERS.index(lb) < LAYERS.index("parsers"):
        return f"layers: {a} {verb} {b}: `parsers` sits below `{lb}`{held}"
    return None


def _edge_problem(a: str, verb: str, b: str, excepted=frozenset()):
    """Why `a` may not import or name `b`, or None. `excepted`: the
    baseline's parser_edges (`_edge_key`s), which pass a lib.brokerages
    parser's edge out of the `parsers` layer and nothing else."""
    if a in LEAVES or a in LEAF_PARENTS:
        what = "a leaf (LEAVES)" if a in LEAVES else "a leaf's package (LEAF_PARENTS)"
        return f"layers: {a} {verb} {b}: {what} imports nothing from {PACKAGE}"
    if b in LEAVES:
        return None
    la, lb = _layer(a), _layer(b)
    if _in_package(a, LIB):
        if lb in MAY_IMPORT_BIN:
            return f"layers: {a} {verb} {b}: `lib` sits below `{lb}`"
        if _in_package(b, BIN):
            return (f"layers: {a} {verb} {b}: `lib` never reaches {BIN}: the caller passes "
                    f"what lib needs of it (step 8)")
        if lb == "parsers" and not _in_package(a, BROKERAGES):
            return (f"layers: {a} {verb} {b}: only `lib.brokerages`, the parsers, "
                    f"may reach `parsers`")
        if (_in_package(a, BROKERAGES) and a != BROKERAGES and a not in PARSER_SHARED
                and _in_package(b, BROKERAGES) and b not in PARSER_SHARED):
            # The package root too: `from taxjson.lib.brokerages import x`
            # reaches a sibling through it.
            return (f"layers: {a} {verb} {b}: a parser reaches base, schema, _crypto_common "
                    f"and the toolbox, never another parser (step 5f)")
        if not _in_package(a, BROKERAGES):
            return None
        why = _parser_layer_problem(a, verb, b)
        return None if _edge_key(a, verb, b) in excepted else why
    if la is None:
        return None
    if la == "parsers":
        why = _parser_layer_problem(a, verb, b)
        if why:
            return why
    if lb is not None and LAYERS.index(lb) < LAYERS.index(la):
        return f"layers: {a} {verb} {b}: `{la}` sits below `{lb}`"
    if _in_package(b, BIN) and la not in MAY_IMPORT_BIN:
        return f"layers: {a} {verb} {b}: only {' and '.join(MAY_IMPORT_BIN)} may reach {BIN}"
    return None


def _module_edges(graph: dict, named, a: str):
    """(verb, b) of what module `a` imports (`imports`) and the modules a
    string in it names (`names`), in order."""
    for verb, targets in (("imports", graph[a]), ("names", (named or {}).get(a, ()))):
        for b in sorted(targets):
            yield verb, b


def layer_violations(graph: dict, named=None, excepted=frozenset()) -> list:
    """The layer rules' problems; `excepted` as for `_edge_problem`."""
    problems = []
    for a in sorted(graph):
        parts = a.split(".")
        if len(parts) > 1 and parts[1] not in LAYERS + OLD_PACKAGES:
            problems.append(f"layers: {a}: `{parts[1]}` has no place: give it a layer in "
                            "LAYERS, or a package outside them can reach anything")
        for verb, b in _module_edges(graph, named, a):
            why = _edge_problem(a, verb, b, excepted)
            if why:
                problems.append(why)
    return problems


def parser_edges(graph: dict, named=None) -> set:
    """The lib.brokerages parsers' edges out of the `parsers` layer: those
    the layer rule refuses and an exception (parser_edges) would pass, as
    `_edge_key`s. What the baseline's parser_edges may hold."""
    out = set()
    for a in sorted(m for m in graph if _in_package(m, BROKERAGES)):
        for verb, b in _module_edges(graph, named, a):
            key = _edge_key(a, verb, b)
            if (_edge_problem(a, verb, b)
                    and _edge_problem(a, verb, b, frozenset((key,))) is None):
                out.add(key)
    return out


def excepted_parser_edges(allowed: dict) -> frozenset:
    """The baseline's parser_edges that except: each with its reason."""
    return frozenset(k for k, v in (allowed or {}).items()
                     if isinstance(v, dict) and str(v.get("why") or "").strip())


def parser_edges_compare(edges: set, allowed: dict) -> tuple:
    """(problems, shrank): an exception with no reason (it excepts nothing),
    and one whose edge is gone or no longer out of the layer."""
    problems = [f"layers: parser_edges: {k}: no reason (`why`): an exception says why the "
                "edge is right, or the edge goes" for k in sorted(set(allowed or {})
                                                                  - excepted_parser_edges(allowed))]
    shrank = [f"layers: parser_edges: {k}: no longer a parser's edge out of its layer"
              for k in sorted(set(allowed or {}) - set(edges))]
    return problems, shrank


# ------------------------------------------------------------- ruff, noqa
def _ruff_argv(*args) -> list:
    # -I: not `python_module_argv` (this script imports nothing of taxjson's),
    # but what it is for: no module from the current directory.
    return [sys.executable, "-I", "-m", "ruff", *args]


def _ruff_failed(why: str):
    return SystemExit(f"check_architecture: {why}\n"
                      "Nothing was recorded. scripts/dev-setup.sh installs the dev lock's "
                      "ruff; run this script with that venv's Python.")


def ruff_version(root: Path, runner=None) -> str:
    """The version, or refuse: no ruff is not zero hits."""
    runner = runner or subprocess.run
    r = runner(_ruff_argv("--version"), cwd=root, capture_output=True, text=True, check=False)
    words = (r.stdout or "").split()
    if r.returncode or len(words) < 2 or words[0] != "ruff":
        raise _ruff_failed(f"no ruff in {sys.executable}: {(r.stderr or r.stdout)[-200:].strip()}")
    return words[1]


def ruff_counts(root: Path, runner=None) -> dict:
    """{rule: {path: count}} from `ruff check` with pyproject's rule set,
    suppressions ignored: hiding a hit, however it is spelled, leaves it counted.
    rc 1 means hits only when there are hits: `python -m` of a missing or broken
    module exits 1 too."""
    runner = runner or subprocess.run
    r = runner(_ruff_argv("check", "--no-cache", "--ignore-noqa", "--output-format=json", *LINT_DIRS),
               cwd=root, capture_output=True, text=True, check=False)
    try:
        hits = json.loads(r.stdout)
    except (TypeError, ValueError):
        hits = None
    if (r.returncode not in (0, 1) or not isinstance(hits, list)
            or (r.returncode == 1 and not hits)):
        raise _ruff_failed(f"ruff failed (exit {r.returncode}): "
                           f"{(r.stderr or r.stdout or '')[-400:].strip()}")
    counts = defaultdict(lambda: defaultdict(int))
    for hit in hits:
        path = Path(hit["filename"]).resolve().relative_to(root.resolve()).as_posix()
        counts[hit["code"] or "syntax"][path] += 1
    return {k: dict(v) for k, v in counts.items()}


def _header(line: str) -> str:
    """A table header with its quotes and spacing gone."""
    return re.sub(r"[\"'\s]", "", line.split("#")[0])


def misplaced_ruff_settings(root: Path) -> list:
    """Ruff settings written as dotted keys or an inline table reach ruff, but
    ruff_config reads only [tool.ruff...] tables (it reads lines, not TOML), so
    they must be written in one. No baseline: there is nothing to record."""
    problems = []
    for p in _all_files(root):
        if p.name != "pyproject.toml":
            continue
        rel, table = p.relative_to(root).as_posix(), ""
        for n, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if ln.lstrip().startswith("["):
                table = _header(ln)
            elif table in ("", "[tool]") and "ruff" in ln.split("#")[0].lower():
                problems.append(f"ruff: {rel}:{n}: a ruff setting outside a [tool.ruff...] "
                                "table goes unseen here: move it into one")
    return problems


def ruff_config(root: Path) -> dict:
    """{file: the lines that shape ruff's answer}: a narrower rule set or a
    per-file ignore would otherwise read as an improvement."""
    found = {}
    for p in _all_files(root):
        if p.name in _RUFF_CONFIGS:
            lines = p.read_text(encoding="utf-8").splitlines()
        elif p.name == "pyproject.toml":
            lines, inside = [], False
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.lstrip().startswith("["):
                    inside = bool(_RUFF_TABLE.match(_header(ln)))
                if inside:
                    lines.append(ln)
        else:
            continue
        lines = [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
        if lines:
            found[p.relative_to(root).as_posix()] = lines
    return found


def _comments(text: str) -> list:
    """The real comments: a marker inside a string suppresses nothing. A file
    that does not tokenize keeps what came before the error (ruff reports
    the file itself)."""
    found = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                found.append(tok.string)
    except (tokenize.TokenError, SyntaxError):
        pass
    return found


def print_counts(root: Path) -> dict:
    """{"print": {path: raw print( calls}}, by the parse: not a comment, not
    `out.print_x(`."""
    counts = {}
    for p in _py_files(root, ("src",)):
        tree = _parsed(p)
        n = sum(1 for c in ast.walk(tree) if isinstance(c, ast.Call)
                and isinstance(c.func, ast.Name) and c.func.id == "print")
        if n:
            counts[p.relative_to(root).as_posix()] = n
    return {"print": counts}


# model/result's row views (Row and its subclasses there; a test holds
# the list to that file): a read through one names its field, not the class.
ROW_VIEWS = frozenset({"Row", "GainRow", "Holding", "Lot", "WashRecord"})


def _money_name(node) -> bool:
    """Whether a float( argument names money: any name, attribute or string
    in it has a MONEY_WORDS word. A method's name is not one (d.values()),
    nor a ROW_VIEWS class a row is read through (GainRow(e).quantity is
    units); any other called name is (Money(x), net_gain(e))."""
    methods = {id(n.func) for n in ast.walk(node) if isinstance(n, ast.Call)}
    for n in ast.walk(node):
        text = (n.id if isinstance(n, ast.Name)
                and not (id(n) in methods and n.id in ROW_VIEWS)
                else n.attr if isinstance(n, ast.Attribute) and id(n) not in methods
                else n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else "")
        for word in _WORD.findall(text):
            w = word.lower()
            if w in MONEY_WORDS or (w.endswith("s") and w[:-1] in MONEY_WORDS):
                return True
    return False


def money_counts(root: Path) -> dict:
    """{"round": {path: bare round( calls}, "float": {path: float( calls on
    a money name}}, in src, by the parse."""
    rounds, floats = {}, {}
    for p in _py_files(root, ("src",)):
        r = f = 0
        for c in ast.walk(_parsed(p)):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Name):
                if c.func.id == "round":
                    r += 1
                elif c.func.id == "float" and c.args and _money_name(c.args[0]):
                    f += 1
        rel = p.relative_to(root).as_posix()
        if r:
            rounds[rel] = r
        if f:
            floats[rel] = f
    return {"float": floats, "round": rounds}


# ---------------------------------------------------- engine, docs, tests
ENGINE = f"{PACKAGE}.engine"
COUNTRY_MODULES = frozenset((f"src/{PACKAGE}/lib/country.py", f"src/{PACKAGE}/rules/country.py"))
COUNTRY_WORDS = frozenset(("usa", "canada"))
US_LOT_KEYS = frozenset(("qty", "cost_basis", "wash_deferred", "proceeds"))
_TOLERANCE = re.compile(r"[0-9_.]+[eE]-[0-9_]+")
_TOLERANCE_TEXT = re.compile(r"[rRuU]?(['\"])[0-9_.]+[eE]-[0-9_]+\1")


def _called(node) -> str:
    """The name a call calls: f( or x.f( give f."""
    f = node.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _country_compares(node) -> int:
    """A Compare's `==` / `!=` with 'usa' or 'canada' on either side."""
    sides = [node.left] + node.comparators
    return sum(1 for i, op in enumerate(node.ops) if isinstance(op, (ast.Eq, ast.NotEq))
               and any(isinstance(s, ast.Constant) and s.value in COUNTRY_WORDS
                       for s in sides[i:i + 2]))


def _tolerances(text: str) -> int:
    """The numbers with a negative exponent, and the strings that are only
    one (Decimal("1e-9")): not a comment's, not a message's."""
    n = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if (tok.type == tokenize.NUMBER and _TOLERANCE.fullmatch(tok.string)) or (
                    tok.type == tokenize.STRING and _TOLERANCE_TEXT.fullmatch(tok.string)):
                n += 1
    except (tokenize.TokenError, SyntaxError):
        pass
    return n


def _private(name: str) -> bool:
    return name.startswith("_") and not name.endswith("__")


def _module_names(tree, module: str, is_pkg: bool, mods: dict) -> dict:
    """{a name the file binds by an import: the package's module or package
    it is}, any scope: `import taxjson.engine.assign as m` gives m, a plain
    `import taxjson.engine.assign` the top package's name, `from
    taxjson.engine import assign` (dots resolved) assign."""
    top = {m.split(".")[0] for m in mods}
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname and a.name in mods:
                    names[a.asname] = a.name
                elif not a.asname and a.name.split(".")[0] in top:
                    names[a.name.split(".")[0]] = a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            prefix = _from_prefix(node, module, is_pkg)
            for a in node.names:
                if f"{prefix}.{a.name}" in mods:
                    names[a.asname or a.name] = f"{prefix}.{a.name}"
    return names


def _module_of(node, names: dict, mods: dict):
    """The package's module an expression names (a bound name, or a dotted
    path from one: taxjson.engine.assign), else None."""
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _module_of(node.value, names, mods)
        full = f"{base}.{node.attr}" if base else None
        return full if full in mods else None
    return None


def engine_private_imports(root: Path) -> list:
    """The rule of the engine's reader surface (backlog TJ-5622), one line
    per private (`_x`) name a module outside taxjson.engine takes from it:
    by `from taxjson.engine... import _x` (dots resolved, any scope), or as
    an attribute of an engine module the file names (`assign._x` after `from
    taxjson.engine import assign`, `m._x` after `import
    taxjson.engine.assign as m`, the dotted `taxjson.engine.assign._x`).
    No baseline: the names such a reader may take are the public ones of
    engine/readers.py and each country's readers.py.

    By the parse, with no scopes: a name an import binds to an engine module
    counts as that module everywhere in the file. Not seen: a name built at
    run time (`getattr(assign, "_x")`, `importlib.import_module(...)._x`),
    and a private attribute of an object the engine returns (the rules
    object's methods), which is no module's name."""
    out = []
    mods = _modules(root / "src")
    where = (f"take it from the engine's reader surface ({ENGINE}.readers, or its country's "
             "readers.py), under a public name added there")
    for mod, p in sorted(mods.items()):
        if _in_package(mod, ENGINE):
            continue
        tree, is_pkg = _parsed(p), p.name == "__init__.py"
        names = _module_names(tree, mod, is_pkg, mods)
        hits = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                source = _from_prefix(node, mod, is_pkg)
                if _in_package(source, ENGINE):
                    hits += [(node.lineno, f"imports the private name `{a.name}` from {source}")
                             for a in node.names if _private(a.name)]
            elif isinstance(node, ast.Attribute) and _private(node.attr):
                source = _module_of(node.value, names, mods)
                if source and _in_package(source, ENGINE):
                    hits.append((node.lineno, f"reads the private name `{node.attr}` of {source}"))
        rel = p.relative_to(root).as_posix()
        out += [f"engine: {rel}:{line}: {what}: {where}" for line, what in sorted(hits)]
    return out


def engine_counts(root: Path) -> dict:
    """{code: {path: count}}; the three totals under the folder they count."""
    src = f"src/{PACKAGE}"
    country = defaultdict(int)
    tolerances = lots = requests = 0
    for mod, p in sorted(_modules(root / "src").items()):
        rel, inside = p.relative_to(root).as_posix(), _in_package(mod, ENGINE)
        for node in ast.walk(_parsed(p)):
            if isinstance(node, ast.Compare) and rel not in COUNTRY_MODULES:
                country[rel] += _country_compares(node)
            elif isinstance(node, ast.Call) and _called(node) == "GainsRequest":
                requests += 1
            elif (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
                  and _in_package(mod, f"{ENGINE}.us") and isinstance(node.slice, ast.Constant)
                  and node.slice.value in US_LOT_KEYS):
                lots += 1
        if inside:
            tolerances += _tolerances(p.read_text(encoding="utf-8"))
    return {"country_literals": {k: v for k, v in country.items() if v},
            "gains_requests": {src: requests} if requests else {},
            "tolerances": {f"{src}/engine": tolerances} if tolerances else {},
            "us_lot_writes": {f"{src}/engine/us": lots} if lots else {}}


def live_doc_counts(root: Path) -> dict:
    """{"live": {path: Doc(live=...) builds}, "exact": {path: Doc(exact=...)
    builds that are not live}} in src. A keyword whose value is not a
    constant counts as set: what it will be is not known here."""
    live, exact = defaultdict(int), defaultdict(int)
    for p in _py_files(root, ("src",)):
        for node in ast.walk(_parsed(p)):
            if isinstance(node, ast.Call) and _called(node) == "Doc":
                kw = {k.arg: k.value for k in node.keywords}
                on = [k in kw and not (isinstance(kw[k], ast.Constant) and not kw[k].value)
                      for k in ("live", "exact")]
                if on[0] or None in kw:
                    live[p.relative_to(root).as_posix()] += 1
                elif on[1]:
                    exact[p.relative_to(root).as_posix()] += 1
    return {"exact": dict(exact), "live": dict(live)}


# The private CLI runners (audit N2; TJ-5630's runner half; the re-read of
# 2026-12-05, finding 3), one definition for this count and for
# tests/test_test_layout.py's rule. A runner is a function, method, nested
# function or lambda of a test module, at any depth (a `test...` method is a
# case, not a runner), that runs a command line in this process
# ("in-process"): it is named `_inproc`; or it calls taxjson.cli.main's
# main() or _main() (or runs that module, or taxjson.bin.taxjson_run, with
# runpy); or it runs a main() and reads the SystemExit it raises itself.
# It runs a main() when it calls another module's main() or _main() (a
# console tool's; runpy of a taxjson module too), passes one to
# assertRaises(SystemExit, X.main, ...), calls a function of its module
# that runs one (a nested def, a lambda bound to a name, a method through
# `self`), or calls a parameter a caller passes a main() to (X.main,
# functools.partial of one, a lambda calling one; the callers are its
# module's, and for a helper of tests/_support/ the test modules'
# (`mains_given`)). It reads the SystemExit with an `except` naming
# SystemExit or BaseException, a bare `except:`, assertRaises(SystemExit)
# or contextlib.suppress(SystemExit). A main() reached in a way no name
# shows (`getattr(X, "main")()`, a main passed through a container) is not
# seen. One named in RUNNER_NAMES that runs nothing in this process is a
# runner by its name ("by name": `_tjs` mostly runs tjs as a child). And a
# call of taxjson.cli.main's _main() anywhere, a test's too, is one
# ("_main() called"): it skips main's top-level handling.
# tests/_support/cli_inproc.py (`inproc`, `tool_inproc`) is where a test
# reads a main()'s exit, as a process does; tests/test_test_layout.py fails
# on every in-process one but those it holds by name, and the `tests`
# baseline counts them all per file.
RUNNER_NAMES = frozenset(("_inproc", "_tjs"))
_CLI_MAIN = f"{PACKAGE}.cli.main"
_CLI_RUNPY = (_CLI_MAIN, f"{PACKAGE}.bin.taxjson_run")
_RUNNER_HINTS = ("def _inproc", "def _tjs", "cli.main", "cli import", "SystemExit", "BaseException",
                 "except:", "run_module")
_MAINS = ("main", "_main")
_CATCHES = ("SystemExit", "BaseException")


def _cli_names(tree):
    """(the names of taxjson.cli.main as a module, {"main": .., "_main": ..}
    the names its two functions are imported as, the names another
    module's main() or _main() is imported as) in a module, at any depth."""
    modules, direct, tools = {_CLI_MAIN}, {m: set() for m in _MAINS}, set(_MAINS)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level:
            for a in node.names:
                if node.module == _CLI_MAIN and a.name in _MAINS:
                    direct[a.name].add(a.asname or a.name)
                elif node.module == f"{PACKAGE}.cli" and a.name == "main":
                    modules.add(a.asname or a.name)
                elif a.name in _MAINS:
                    tools.add(a.asname or a.name)
        elif isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == _CLI_MAIN and a.asname}
    return modules, direct, tools


def _calls_cli(node, name: str, modules: set, direct: dict) -> bool:
    """`node` calls taxjson.cli.main's `name` (main or _main)."""
    f = node.func if isinstance(node, ast.Call) else None
    return (isinstance(f, ast.Attribute) and f.attr == name and ast.unparse(f.value) in modules) \
        or (isinstance(f, ast.Name) and f.id in direct[name])


def _calls_a_main(node, tools: set) -> bool:
    """`node` calls a main() or _main(): `x.main()`, or a name a main is
    imported as (or a parameter named main)."""
    f = node.func if isinstance(node, ast.Call) else None
    return (isinstance(f, ast.Attribute) and f.attr in _MAINS) or (isinstance(f, ast.Name) and f.id in tools)


def _runpy_module(node):
    """The module a runpy.run_module / run_path call runs, by its constant
    first argument; None for any other call."""
    if isinstance(node, ast.Call) and _called(node) in ("run_module", "run_path") and node.args \
            and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        return node.args[0].value
    return None


def _catches_exit(node) -> bool:
    """`node` names an exception class that catches a SystemExit."""
    return any(w in ast.unparse(node) for w in _CATCHES)


def _reads_system_exit(nodes) -> bool:
    for n in nodes:
        if isinstance(n, ast.ExceptHandler) and (n.type is None or _catches_exit(n.type)):
            return True
        if isinstance(n, ast.Call) and (_called(n).startswith("assertRaises") or _called(n) == "suppress") \
                and n.args and _catches_exit(n.args[0]):
            return True
    return False


class _Mains:
    """How one module names and runs a main(): its imports (_cli_names), its
    functions by name, and the parameters its calls pass a main() to."""

    def __init__(self, tree, given=None):
        self.modules, self.direct, self.tools = _cli_names(tree)
        self.units = defaultdict(list)          # name -> units (defs, lambdas bound to a name)
        for _qual, unit, _scopes in _qualified_units(tree):
            if not isinstance(unit, ast.Lambda):
                self.units[unit.name].append(unit)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        self.units[t.id].append(node.value)
        # (callee name, through self or cls, argument index or keyword) a main is passed to
        self.given = {(name, False, k) for name, keys in (given or {}).items() for k in keys}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                callee, through = self._callee(node)
                if callee:
                    self.given |= {(callee, through, i) for i, a in enumerate(node.args) if self.ref(a)}
                    self.given |= {(callee, through, k.arg) for k in node.keywords if k.arg and self.ref(k.value)}
        self._runs = {}

    @staticmethod
    def _callee(node):
        f = node.func
        if isinstance(f, ast.Name):
            return f.id, False
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("self", "cls"):
            return f.attr, True
        return None, False

    def cli_call(self, node) -> bool:
        return isinstance(node, ast.Call) and (
            any(_calls_cli(node, m, self.modules, self.direct) for m in _MAINS)
            or _runpy_module(node) in _CLI_RUNPY)

    def tool_call(self, node) -> bool:
        return isinstance(node, ast.Call) and (
            _calls_a_main(node, self.tools) or (_runpy_module(node) or "").startswith(f"{PACKAGE}."))

    def ref(self, expr) -> bool:
        """`expr` is a main() to call: X.main, a name a main is imported as,
        functools.partial of one, a lambda that calls one."""
        if isinstance(expr, ast.Attribute):
            return expr.attr in _MAINS
        if isinstance(expr, ast.Name):
            return expr.id in self.tools or any(expr.id in names for names in self.direct.values())
        if isinstance(expr, ast.Call) and _called(expr) == "partial" and expr.args:
            return self.ref(expr.args[0])
        if isinstance(expr, ast.Lambda):
            return any(self.cli_call(n) or self.tool_call(n) for n in ast.walk(expr.body))
        return False

    def _main_params(self, unit) -> set:
        """The parameters of `unit` a caller passes a main() to."""
        params = [a.arg for a in unit.args.posonlyargs + unit.args.args]
        name = getattr(unit, "name", None)
        method = bool(params) and params[0] in ("self", "cls")
        out = set()
        for callee, through, key in self.given:
            if callee != name:
                continue
            if isinstance(key, str):
                out.add(key)
            else:
                at = key + (1 if through and method else 0)
                if at < len(params):
                    out.add(params[at])
        return out

    def runs_main(self, unit, seen=None) -> bool:
        """`unit` runs a main() (the ways the rule above names, but a
        SystemExit read: that is the caller's)."""
        if id(unit) in self._runs:
            return self._runs[id(unit)]
        seen = (seen or set()) | {id(unit)}
        nodes = list(_own_nodes(unit))
        mains = self._main_params(unit)
        hit = False
        for c in (n for n in nodes if isinstance(n, ast.Call)):
            callee, through = self._callee(c)
            if self.cli_call(c) or self.tool_call(c) or (callee in mains and not through) \
                    or (_called(c).startswith("assertRaises") and len(c.args) > 1 and self.ref(c.args[1])) \
                    or any(self.runs_main(u, seen) for u in self.units.get(callee, ()) if id(u) not in seen):
                hit = True
                break
        self._runs[id(unit)] = hit
        return hit


def cli_runners(tree, given=None) -> list:
    """[(line, qualified name, kind)] of a test module's private CLI
    runners (the rule above): kind "in-process" or "by name", and a call of
    taxjson.cli.main's _main() as (line, "", "_main() called"). `given`:
    {function: {argument index or keyword}} the callers in other modules
    pass a main() to (`mains_given`, for a helper of tests/_support/)."""
    mains = _Mains(tree, given)
    out = []
    for qual, unit, _scopes in _qualified_units(tree):
        name = getattr(unit, "name", "<lambda>")
        if name.startswith("test"):
            continue
        nodes = list(_own_nodes(unit))
        if name == "_inproc" or any(mains.cli_call(c) for c in nodes) \
                or (_reads_system_exit(nodes) and mains.runs_main(unit)):
            out.append((unit.lineno, qual, "in-process"))
        elif name in RUNNER_NAMES:
            out.append((unit.lineno, qual, "by name"))
    out += [(n.lineno, "", "_main() called") for n in ast.walk(tree)
            if isinstance(n, ast.Call) and _calls_cli(n, "_main", mains.modules, mains.direct)]
    return sorted(out)


def mains_given(trees: dict) -> dict:
    """{support module ("x" for tests/_support/x.py): {function: {argument
    index or keyword}}}: the helpers of tests/_support/ the modules of
    `trees` ({name: tree}) pass a main() to, through `from _support.x
    import f` (any alias)."""
    out = defaultdict(lambda: defaultdict(set))
    for tree in trees.values():
        mains = _Mains(tree)
        imported = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("_support."):
                for a in node.names:
                    imported[a.asname or a.name] = (node.module.split(".", 1)[1], a.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in imported:
                module, name = imported[node.func.id]
                out[module][name] |= {i for i, a in enumerate(node.args) if mains.ref(a)}
                out[module][name] |= {k.arg for k in node.keywords if k.arg and mains.ref(k.value)}
    return {m: {f: keys for f, keys in fs.items() if keys} for m, fs in out.items() if any(fs.values())}


# The project builders (TJ-5630): a function, method, nested function or
# lambda outside tests/_support/, at any depth, that builds a synthetic
# project. It builds one when it makes a folder under inputs/, copies a
# project folder of the repository (one that holds a taxjson.toml: a style
# fixture, a golden book's project), runs `tjs init`, or writes a
# taxjson.toml it does not also read: a function that reads a project's
# taxjson.toml and writes it back edits an existing project, and is no
# builder. A test method (`test...`) is a case, not a builder: a project a
# test writes inline is not counted. The path is followed through local
# and enclosing names, a parameter's default, a module or class constant
# (`root / TOML`, `self.TOML`), tuple, annotated and walrus assignments,
# loop and `with` targets; a read's result (read_text(), json.loads()) is
# no path. SHARED_BUILDERS names the shared helpers that live outside
# tests/_support/, each with its reason: they are no private copy.
_BUILDER_HINTS = ("taxjson.toml", "inputs", "copytree", '"init"', "'init'")
SHARED_BUILDERS = {
    "tests/_qa_project.py::project":
        "the qa helpers' project, from before tests/_support/; 50 modules use it",
    "tests/_style.py::_build":
        "the output-style tests' fixture projects (tests/fixtures/style/), "
        "built once per process for every style test",
    "tests/_golden.py::project_run":
        "the golden books: each book's project/ copied and run",
    "tests/tax_rules/dual.py::projects_both":
        "one project under each country, the tax-rules tests' shared builder",
    "tests/_mh.py::mh_dir":
        "the missing-history tests' shared project",
}
# What a module-level name, or a `module.NAME`, names in the repository:
# tests/_paths.py's folders and the helpers' fixture roots.
_PLACES = {"_paths.REPO": "", "_paths.SRC": "src", "_paths.TESTS": "tests",
           "_paths.EXAMPLES": "examples", "_paths.FIXTURES": "tests/fixtures",
           "_golden.GOLDEN": "tests/golden", "_style.FIXTURES": "tests/fixtures/style",
           "_style.SRC": "src"}
# Calls whose result is a path made of their arguments (and receiver).
_PATH_CALLS = frozenset(("Path", "PurePath", "PosixPath", "join", "joinpath", "with_name",
                         "with_suffix", "resolve", "absolute", "expanduser", "fspath", "str"))
_COPIES = ("copy", "copy2", "copyfile")
_UNITS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _string_marks(value: str) -> set:
    marks = set()
    if value == "taxjson.toml" or value.endswith("/taxjson.toml"):
        marks.add("toml")
    if value == "inputs" or value.startswith("inputs/"):
        marks.add("inputs")
    return marks


def _project_marks(node, names: dict, attrs: dict = None) -> set:
    """"toml" when the path `node` builds names a taxjson.toml, "inputs"
    when it names inputs/ or a folder below it: through strings, the names
    bound to such paths (`names`), a class constant (`attrs`, by
    attribute), `/`, Path(...), os.path.join(...) and `.parent`. A read's
    result, or any other call's, is no path."""
    attrs = attrs or {}
    if isinstance(node, ast.Constant):
        return _string_marks(node.value) if isinstance(node.value, str) else set()
    if isinstance(node, ast.JoinedStr):
        return set().union(*(_project_marks(v, names, attrs) for v in node.values)) if node.values else set()
    if isinstance(node, ast.Name):
        return set(names.get(node.id, ()))
    if isinstance(node, ast.Attribute):
        if node.attr == "parent":
            return _project_marks(node.value, names, attrs)
        return set(attrs.get(node.attr, ()))
    if isinstance(node, ast.BinOp):
        return _project_marks(node.left, names, attrs) | _project_marks(node.right, names, attrs)
    if isinstance(node, ast.Call):
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        if name not in _PATH_CALLS:
            return set()
        marks = set()
        if isinstance(f, ast.Attribute) and name not in ("join", "fspath"):
            marks |= _project_marks(f.value, names, attrs)
        for a in node.args:
            marks |= _project_marks(a, names, attrs)
        return marks
    if isinstance(node, ast.IfExp):
        return _project_marks(node.body, names, attrs) | _project_marks(node.orelse, names, attrs)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return set().union(*(_project_marks(e, names, attrs) for e in node.elts)) if node.elts else set()
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        return _project_marks(node.elt, names, attrs)
    if isinstance(node, ast.NamedExpr):
        return _project_marks(node.value, names, attrs)
    return set()


def _own_nodes(unit):
    """The nodes of a function or lambda, not those of a function, lambda
    or class inside it (each is a unit of its own)."""
    stack = list(ast.iter_child_nodes(unit))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (*_UNITS, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))


def _binds(nodes, args=None):
    """(name, value node) pairs a scope binds: assignments of every kind,
    loop, comprehension and `with` targets, and parameters' defaults."""
    out = []

    def pair(target, value):
        if isinstance(target, ast.Name):
            out.append((target.id, value))
        elif isinstance(target, (ast.Tuple, ast.List)):
            if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts):
                for t, v in zip(target.elts, value.elts):
                    pair(t, v)
            else:
                for t in target.elts:
                    pair(t, value)
    if args is not None:
        pos = args.posonlyargs + args.args
        for a, d in zip(pos[len(pos) - len(args.defaults):], args.defaults):
            pair(ast.Name(id=a.arg), d)
        for a, d in zip(args.kwonlyargs, args.kw_defaults):
            if d is not None:
                pair(ast.Name(id=a.arg), d)
    for n in nodes:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                pair(t, n.value)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
            pair(n.target, n.value)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            pair(n.target, n.iter)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            pair(n.optional_vars, n.context_expr)
    return out


def _bound(binds, names: dict, attrs: dict) -> dict:
    """`names` with what `binds` adds, to a fixed point: a name bound to a
    name bound to a project path is one too."""
    names = defaultdict(set, {k: set(v) for k, v in names.items()})
    changed = True
    while changed:
        changed = False
        for name, value in binds:
            new = _project_marks(value, names, attrs) - names[name]
            if new:
                names[name] |= new
                changed = True
    return names


def _place(node, places: dict):
    """The repository folder `node` names, as a glob (a part it cannot read
    is `*`), or None."""
    if isinstance(node, ast.Name):
        return places.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return places.get(f"{node.value.id}.{node.attr}")
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _place(node.left, places)
        if left is None:
            return None
        right = node.right
        part = right.value if isinstance(right, ast.Constant) and isinstance(right.value, str) else "*"
        return f"{left}/{part}".lstrip("/")
    return None


def _module_places(tree) -> dict:
    """{module-level name: repository glob} of a module: _PLACES, what it
    imports from tests/_paths.py, and what it assigns from them."""
    places = dict(_PLACES)
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in ("_paths", "_golden", "_style"):
            for a in node.names:
                key = f"{node.module}.{a.name}"
                if key in _PLACES:
                    places[a.asname or a.name] = _PLACES[key]
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            where = _place(node.value, places)
            if where is not None:
                places[node.targets[0].id] = where
    return places


def _holds_a_project(root: Path, where: str) -> bool:
    if root is None or not where:
        return False
    return any(root.glob(f"{where}/taxjson.toml")) or any(root.glob(f"{where}/*/taxjson.toml"))


def _writing(modes) -> bool:
    return any(isinstance(m, ast.Constant) and isinstance(m.value, str)
               and set(m.value) & set("wax") for m in modes)


def _last_part(node):
    while isinstance(node, ast.BinOp):
        node = node.right
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _is_init(call) -> bool:
    """`tjs init` run by a helper: an "init" argument (or list item) of a
    call that is not git's."""
    words = []
    for a in call.args:
        words += [e for e in (a.elts if isinstance(a, (ast.List, ast.Tuple)) else [a])]
    words = [w.value for w in words if isinstance(w, ast.Constant) and isinstance(w.value, str)]
    f = call.func
    name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
    return "init" in words and "git" not in words and "git" not in name.lower()


def builds_project(unit, names=None, attrs=None, places=None, root=None) -> bool:
    """`unit` (a function or lambda) builds a synthetic project (the rule
    above SHARED_BUILDERS). `names` are the enclosing scopes' project paths
    and the module's constants, `attrs` the class constants."""
    attrs = attrs or {}
    nodes = list(_own_nodes(unit))
    binds = _binds(nodes, unit.args)
    names = _bound(binds, names or {}, attrs)
    places = dict(places or {})
    for name, value in binds:
        where = _place(value, places)
        if where is not None:
            places[name] = where
    writes = reads = False
    for c in nodes:
        if not isinstance(c, ast.Call):
            continue
        f, args = c.func, c.args
        kw = {k.arg: k.value for k in c.keywords}
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        on = _project_marks(f.value, names, attrs) if isinstance(f, ast.Attribute) else set()
        first = _project_marks(args[0], names, attrs) if args else set()
        module = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
        if name in ("mkdir", "makedirs") and ("inputs" in on or (
                (module == "os" or isinstance(f, ast.Name)) and "inputs" in first)):
            return True
        if name == "copytree" and args and _holds_a_project(root, _place(args[0], places)):
            return True
        if _is_init(c):
            return True
        if name == "open" and "toml" in on:                       # Path.open
            mode = args[:1] + [kw[k] for k in ("mode",) if k in kw]
            writes, reads = (True, reads) if _writing(mode) else (writes, True)
        elif name == "open" and "toml" in first:                  # open(), io.open()
            mode = args[1:2] + [kw[k] for k in ("mode",) if k in kw]
            writes, reads = (True, reads) if _writing(mode) else (writes, True)
        elif name in ("read_text", "read_bytes") and "toml" in on:
            reads = True
        elif "write" in name.lower() and ("toml" in on or "toml" in first):
            writes = True
        elif name in _COPIES and len(args) + len(kw) > 1:
            dst = args[1] if len(args) > 1 else kw.get("dst")
            last = _last_part(dst) if dst is not None else None
            if "toml" in _project_marks(dst, names, attrs) or (
                    "toml" in first and not (last and "." in last)):
                writes = True
    return writes and not reads


def _qualified_units(tree):
    """(qualified name, unit, the functions enclosing it) for every function
    and lambda of a module, at any depth."""
    out = []

    def visit(node, prefix, scopes):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.", scopes)
            elif isinstance(child, _UNITS):
                name = child.name if not isinstance(child, ast.Lambda) else "<lambda>"
                out.append((f"{prefix}{name}", child, scopes))
                visit(child, f"{prefix}{name}.", scopes + [child])
            else:
                visit(child, prefix, scopes)
    visit(tree, "", [])
    return out


def project_builders(tree, root: Path = None, path: str = "") -> int:
    """A test module's project builders, at any depth, less the shared
    ones SHARED_BUILDERS names."""
    places = _module_places(tree)
    module = _bound(_binds(tree.body), {}, {})
    attrs = defaultdict(set)
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        for k, v in _bound(_binds(cls.body), {}, {}).items():
            attrs[k] |= v
    count = 0
    for qual, unit, scopes in _qualified_units(tree):
        if getattr(unit, "name", "").startswith("test") or f"{path}::{qual}" in SHARED_BUILDERS:
            continue
        names = dict(module)
        for scope in scopes:
            names = _bound(_binds(list(_own_nodes(scope)), scope.args), names, attrs)
        if builds_project(unit, names, attrs, places, root):
            count += 1
    return count


def suite_counts(root: Path) -> dict:
    """{"top_level": {"tests": test_*.py files at the top of tests/},
    "cli_runners": {path: its CLI runners (`cli_runners`)},
    "project_builders": {path: its project builders (`project_builders`)}},
    each counted at any depth (functions, methods, nested functions,
    lambdas) in the modules outside tests/_support/."""
    top, runners, builders = 0, {}, {}
    for p in _py_files(root, ("tests",)):
        parts = p.relative_to(root).parts
        top += len(parts) == 2 and parts[1].startswith("test_")
        if parts[1] == "_support":
            continue
        text = p.read_text(encoding="utf-8")
        rel, tree = p.relative_to(root).as_posix(), None
        for hints, count, found in ((_RUNNER_HINTS, cli_runners, runners),
                                    (_BUILDER_HINTS, project_builders, builders)):
            if any(h in text for h in hints):
                # Parsed here, not through _tree's cache: a tree of the
                # tests is read once, and they are most of the repository.
                tree = tree or ast.parse(text, filename=str(p))
                n = len(count(tree)) if count is cli_runners else count(tree, root, rel)
                if n:
                    found[rel] = n
    return {"cli_runners": runners, "project_builders": builders,
            "top_level": {"tests": top} if top else {}}


def noqa_in_text(text: str) -> dict:
    """{code: count} of one file's suppression comments, as noqa_counts
    counts them."""
    counts: dict = defaultdict(int)
    for comment in _comments(text):
        for pattern, prefix in ((_FILE_NOQA, "file:"), (_RANGE_NOQA, "range:"), (_NOQA, "")):
            m = pattern.search(comment)
            if m:
                codes = re.split(r"[,\s]+", m.group(1)) if m.group(1) else ["blanket"]
                for code in codes:
                    counts[prefix + (code if code == "blanket" else code.upper())] += 1
                break
    return dict(counts)


def noqa_counts(root: Path) -> dict:
    """{code: {path: count}}; a marker with no code counts as `blanket`, a
    whole file's as `file:CODE` or `file:blanket`, a range's as `range:CODE`."""
    counts = defaultdict(lambda: defaultdict(int))
    for p in _py_files(root, LINT_DIRS):
        rel = p.relative_to(root).as_posix()
        for code, n in noqa_in_text(p.read_text(encoding="utf-8", errors="replace")).items():
            counts[code][rel] += n
    return {k: dict(v) for k, v in counts.items()}


# ----------------------------------------------------------------- length
class _Lengths(ast.NodeVisitor):
    def __init__(self):
        self.scope, self.found = [], []

    def _fn(self, node):
        name = ".".join(self.scope + [node.name])
        n = node.end_lineno - node.lineno + 1
        if n > MAX_LINES:
            self.found.append((name, n, node.lineno))
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _fn

    def visit_ClassDef(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()


@functools.lru_cache(maxsize=None)
def _tree(text: str, filename: str) -> ast.AST:
    return ast.parse(text, filename=filename)


def _parsed(p: Path) -> ast.AST:
    """A file's tree, parsed once for its text: long_functions and
    print_counts each walk src."""
    return _tree(p.read_text(encoding="utf-8"), str(p))


def long_functions(root: Path) -> dict:
    """{'path::qualified name': [(length, line), ...] longest first}."""
    found = defaultdict(list)
    for p in _py_files(root, LENGTH_DIRS):
        rel = p.relative_to(root).as_posix()
        if rel.startswith("packages/") and "/tests/" in rel:
            continue
        v = _Lengths()
        v.visit(_parsed(p))
        for name, n, line in v.found:
            found[rel + _KEY + name].append((n, line))
    return {k: sorted(v, reverse=True) for k, v in found.items()}


def _pair_lengths(cur: dict, base: dict) -> tuple:
    """(same-place pairs, new, gone, moved). A function is itself by file and
    qualified name, so one shrinking cannot pay for another growing. Two defs
    of one name in one file pair by length, longest first. A function gone
    from one file and in another under its name, at exactly its length, moved:
    anything else is a new function, and a shorter `main` elsewhere is one."""
    pairs, new, gone = [], [], []
    for key in sorted(set(cur) | set(base)):
        now, was = cur.get(key, []), sorted(base.get(key, []), reverse=True)
        pairs += [(key, n, line, w) for (n, line), w in zip(now, was)]
        new += [(key, n, line) for n, line in now[len(was):]]
        gone += [(key, w) for w in was[len(now):]]
    moved = []
    for item in list(new):
        name = item[0].split(_KEY, 1)[1]
        for old in gone:
            if old[1] == item[1] and old[0].split(_KEY, 1)[1] == name:
                moved.append((item[0], item[1], item[2], old[0]))
                new.remove(item)
                gone.remove(old)
                break
    return pairs, new, gone, moved


def _where(key: str, line: int) -> tuple:
    path, name = key.split(_KEY, 1)
    return f"{path}:{line}", name


def compare_lengths(cur: dict, base: dict, kind: str = "length", limit: int = MAX_LINES) -> tuple:
    pairs, new, gone, moved = _pair_lengths(cur, base)
    grew, shrank = [], []
    for key, n, line, was in pairs:
        where, name = _where(key, line)
        if n > was:
            grew.append(f"{kind}: {where}: {name} is {n} lines, baseline {was}")
        elif n < was:
            shrank.append(f"{kind}: {where}: {name} is {n} lines, baseline {was}")
    for key, n, line in new:
        where, name = _where(key, line)
        grew.append(f"{kind}: {where}: {name} is {n} lines, over {limit} and not on the list")
    for key, was in gone:
        where, name = key.split(_KEY, 1)
        shrank.append(f"{kind}: {where}: {name}: gone or under {limit} lines, baseline {was}")
    for key, n, line, old in moved:
        where, name = _where(key, line)
        shrank.append(f"{kind}: {where}: {name} moved from {old.split(_KEY, 1)[0]} at {n} lines")
    return grew, shrank


# ------------------------------------------------------------------ shell
# A first line that runs a shell: #!/bin/sh, #!/usr/bin/env bash, #!/usr/bin/env -S bash -e.
_SH_SHEBANG = re.compile(rb"#![ \t]*\S*/(?:env(?:[ \t]+-\S+)*[ \t]+)?(?:ba|da|k|z)?sh\b")
_SH_SUFFIXES = (".sh", ".bash")
_SH_DEF = re.compile(r"(\s*)(?:function\s+([A-Za-z_][\w.:-]*)(?:\s*\(\s*\))?|([A-Za-z_][\w.:-]*)\s*\(\s*\))"
                     r"\s*(\{)?(.*)")
_SH_ONE_LINE = re.compile(r"(?:^|[;&\s])\}\s*(?:[0-9]*[<>].*)?$")
_SH_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|\\?([A-Za-z_]\w*))")
_SH_SET = re.compile(r"(?:^|(?<=[\s;&|(){}]))set\s+([^;&|\n]*)")
_SH_PIPEFAIL = re.compile(r"(?:^|\s)-[A-Za-z]*o\s+pipefail\b")
_GREP_ARG = frozenset("efmABCdD")
_GREP_LONG_ARG = frozenset(("--regexp", "--file", "--max-count", "--after-context", "--before-context",
                            "--context", "--devices", "--directories", "--label", "--include",
                            "--exclude", "--exclude-from", "--exclude-dir", "--binary-files"))
# A reader that stops early (TJ-5727): head, and a sed whose script quits,
# however the pipe starts it: inside a group (`| { head -1; }`, `| (head -1)`),
# after variables, `command`, `exec` or `env` (and env's options and
# variables), by its path (`| /usr/bin/head`).
_SH_READER_START = (r"(?<!\|)\|&?(?:\s|\\\n)*(?:[{(](?:\s|\\\n)*)*(?:\w+=\S*\s+)*"
                    r"(?:(?:command|exec|env(?:\s+-\S+)*(?:\s+\w+=\S*)*)\s+)*(?:[\w.+-]*/)*")
_SH_PIPED_READER = re.compile(_SH_READER_START + r"(head|sed)(?![\w.+-])((?:[^;&|)\n\\]|\\\n)*)")
_SH_PIPED_GREP = re.compile(_SH_READER_START + r"([ef]?grep)(?![\w.+-])((?:[^;&|)\n\\]|\\\n)*)")
# What may follow such a reader before `|| true` (or `|| :`) discards the
# pipeline's status: the commands it pipes into, and the end of a group, of a
# command substitution or of a quote around one. Each blank, brace and line
# end can be read one way only, so text that ends otherwise fails at once
# (TJ-6402): a command's words take the blanks before the next `|`, and only
# a line end starts blanks of their own.
_SH_BLANKS = r"(?:\s|\\\n)*"
_SH_NEXT_COMMAND = r"\|(?!\|)&?(?:[^;&|)\n\\]|\\\n)*"
_SH_DISCARDED = re.compile(rf"(?:{_SH_BLANKS}{_SH_NEXT_COMMAND}(?:(?:\n{_SH_BLANKS})?{_SH_NEXT_COMMAND})*)?"
                           r"(?:[\s)\"}]|;(?=\s*\})|\\\n)*\|\|\s*(?:true|:)(?![\w-])")


def _sed_scripts(args: str):
    """The scripts a sed command's words give it (each -e and --expression,
    else its first word); None when they cannot be read (a -f file, words
    that do not split)."""
    try:
        words = shlex.split(args.replace("\\\n", " "))
    except ValueError:
        return None
    scripts, rest, i = [], [], 0
    while i < len(words):
        w = words[i]
        if w.startswith("--expression"):
            scripts.append(w.split("=", 1)[1] if "=" in w else (words[i + 1:i + 2] or [""])[0])
            i += "=" not in w
        elif w.startswith("--file"):
            return None
        elif w.startswith("-") and not w.startswith("--") and len(w) > 1:
            k = next((k for k, ch in enumerate(w[1:], 1) if ch in "efil"), 0)
            if k and w[k] == "f":
                return None
            if k and w[k] == "e":                  # -e SCRIPT, -eSCRIPT
                scripts.append(w[k + 1:] or (words[i + 1:i + 2] or [""])[0])
                i += not w[k + 1:]
            elif k and w[k] == "l" and not w[k + 1:]:   # -l N (-i[SUFFIX]: the word's own)
                i += 1
        elif w != "--" and not w.startswith("--"):
            rest.append(w)
        i += 1
    return scripts or rest[:1]


def _sed_after_address(s: str, i: int) -> int:
    """The index past the address at s[i] (i: none): a line number and a
    ~step, $, /regex/ or \\cregexc and its I, M; a second one after `,`
    (or +N, ~N); then `!`."""
    for second in (False, True):
        if s[i:i + 1] == "$":
            i += 1
        elif s[i:i + 1].isdigit() or (second and s[i:i + 1] in ("+", "~")):
            i += 1
            while s[i:i + 1].isdigit() or s[i:i + 1] == "~":
                i += 1
        elif s[i:i + 1] == "/" or (s[i:i + 1] == "\\" and i + 1 < len(s)):
            i += 1 if s[i] == "/" else 2
            end = s[i - 1]
            while i < len(s) and s[i] != end:
                i += 2 if s[i] == "\\" else 1
            i += 1
            while s[i:i + 1] in ("I", "M"):
                i += 1
        if second or s[i:i + 1] != ",":
            break
        i += 1
        while s[i:i + 1] in (" ", "\t"):
            i += 1
    while s[i:i + 1] in (" ", "\t", "!"):
        i += 1
    return i


def _sed_quits(script: str) -> bool:
    """Whether a sed script has a q or Q command (sed then stops reading its
    input): each command read past its address; the text of s and y, of a,
    i and c, of a comment, a label or a file name skipped."""
    i, n = 0, len(script)
    while i < n:
        if script[i] in " \t\n;{}":
            i += 1
            continue
        i = _sed_after_address(script, i)
        c = script[i:i + 1]
        if c in ("q", "Q"):
            return True
        if c in ("s", "y") and i + 1 < n:
            end, i, fields = script[i + 1], i + 2, 2
            while i < n and fields:
                fields -= script[i] == end
                i += 2 if script[i] == "\\" else 1
            while i < n and script[i] not in ";\n}":
                i += 1
        elif c and c in "aic#rRwWe":
            while i < n and (script[i] != "\n" or script[i - 1] == "\\"):
                i += 1
        elif c and c in ":btT":
            while i < n and script[i] not in ";\n":
                i += 1
        else:
            i += 1
    return False


def _hidden(text: str) -> str:
    """`text` where no pattern of code matches it (each character moved to
    the private use plane); _shown takes it back."""
    return "".join(chr(0xF0000 + min(ord(c), 0xFFFD)) for c in text)


def _shown(text: str) -> str:
    return "".join(chr(ord(c) - 0xF0000) if 0xF0000 <= ord(c) <= 0xFFFFD else c for c in text)


def _shell_code(text: str, keep=None) -> tuple:
    """(code, heredocs): each line's code, its comments gone and its quoted
    text emptied to the quotes ('' for a heredoc's body and end), a command
    substitution's text kept; and [(operator line, marker, first body line,
    last body line)], 1-based. A line's last `\\` (a continuation) stays.
    `keep` (_hidden): the quoted text, and a character a `\\` escapes, kept
    through it in place of emptied (what a sed script says)."""
    lines, stack, heredocs = text.split("\n"), [], []
    code = [""] * len(lines)
    i = 0
    while i < len(lines):
        line, out, pending, j = lines[i], [], [], 0
        while j < len(line):
            c, top = line[j], stack[-1] if stack else None
            if top and top[0] in ("'", "$'"):
                if c == "\\" and top[0] == "$'":
                    out.append(keep(line[j:j + 2]) if keep else "")
                    j += 1
                elif c == "'":
                    stack.pop()
                    out.append(c)
                elif keep:
                    out.append(keep(c))
                j += 1
                continue
            if top and top[0] == "((":
                top[1] += (c == "(") - (c == ")")
                if top[1] == 0:
                    stack.pop()
                out.append(c)
                j += 1
                continue
            in_dq = bool(top) and top[0] == '"'
            if c == "\\":
                out.append("\\" if j == len(line) - 1 and not in_dq else keep(line[j + 1:j + 2]) if keep
                           else "" if in_dq else "_")
                j += 2
                continue
            opens = next((o for o in ("$((", "((", "$(", "`") if line.startswith(o, j)
                          and not (in_dq and o == "((")), None)
            if opens and not (opens == "`" and top and top[0] == "`"):
                stack.append(["((", 2] if "((" in opens else [opens, 1])
                out.append(opens)
                j += len(opens)
                continue
            if in_dq:
                if c == '"':
                    stack.pop()
                    out.append(c)
                elif keep:
                    out.append(keep(c))
                j += 1
                continue
            if c == "#" and (j == 0 or line[j - 1] in " \t;&|()"):
                break
            if c in "'\"":
                stack.append(["$'" if c == "'" and line[j - 1:j] == "$" else c, 1])
            elif c == "`" or (c == ")" and top and top[0] == "$(" and top[1] == 1):
                stack.pop()
            elif c in "()" and top and top[0] == "$(":
                top[1] += 1 if c == "(" else -1
            elif line.startswith("<<", j) and not line.startswith("<<<", j):
                m = _SH_HEREDOC.match(line, j)
                if m:
                    pending.append((bool(m.group(1)), next(g for g in m.groups()[1:] if g is not None)))
                    out.append(m.group(0))
                    j = m.end()
                    continue
            elif line.startswith("<<<", j):
                out.append("<<<")
                j += 3
                continue
            out.append(c)
            j += 1
        code[i] = "".join(out)
        k = i + 1
        for dash, marker in pending:
            first = k
            while k < len(lines) and (lines[k].lstrip("\t") if dash else lines[k]) != marker:
                k += 1
            heredocs.append((i + 1, marker, first + 1, k))
            k += 1
        i = k
    return code, heredocs


def _shell_defs(code: list) -> tuple:
    """([(name, first line, last line)], [problem]) of the functions in
    these code lines, 1-based; a nested one named outer.inner. The body is
    `{` to the `}` at its definition's indent, as the audit read it."""
    found, problems, open_ = [], [], []
    for i, ln in enumerate(code):
        m = _SH_DEF.fullmatch(ln)
        if not m:
            continue
        indent, name, brace, rest = m.group(1), m.group(2) or m.group(3), m.group(4), m.group(5)
        if not brace:
            nxt = next((k for k in range(i + 1, len(code)) if code[k].strip()), None)
            if nxt is None or code[nxt].strip() != "{":
                continue
        last = i + 1 if brace and _SH_ONE_LINE.search(rest) else next(
            (k + 1 for k in range(i + 1, len(code)) if re.match(re.escape(indent) + r"\}(?![\w}])", code[k])),
            None)
        while open_ and open_[-1][2] < i + 1:
            open_.pop()
        qualified = ".".join([o[0] for o in open_] + [name])
        if last is None:
            problems.append((i + 1, f"{qualified}: no `}}` at the indent of its `{name}() {{` closes it, "
                                    "so its length cannot be read: close it there"))
            continue
        found.append((qualified, i + 1, last))
        open_.append((qualified, i + 1, last))
    return found, problems


def _sets_pipefail(code_line: str) -> bool:
    return any(_SH_PIPEFAIL.search(" " + m.group(1)) for m in _SH_SET.finditer(code_line))


def _quiet_grep(args: str) -> bool:
    """Whether grep's words name -q, --quiet or --silent (an option's own
    argument skipped)."""
    skip = False
    for w in args.replace("\\\n", " ").split():
        if skip:
            skip = False
        elif w.startswith("--"):
            if w in ("--quiet", "--silent"):
                return True
            skip = "=" not in w and w in _GREP_LONG_ARG
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 1):
                if ch == "q":
                    return True
                if ch in _GREP_ARG:
                    skip = k == len(w) - 1
                    break
    return False


def shell_report(text: str, prefix: str = "", offset: int = 0, pipefail_at: int = 0) -> tuple:
    """([(qualified name, first line, length)], [(line, function, set line)]
    of the `| grep -q` sites under pipefail, [(line, problem)], [(line,
    function, set line)] of the `| head` sites and of a `| sed` that quits,
    under pipefail, whose status is not discarded) of one script, and of
    each script a heredoc of it holds (one that starts with `#!` or defines
    a function), under the name `holder<<MARKER.`.
    `pipefail_at`: the line (of the file) where the shell that runs the
    whole script was given pipefail, when it was (a workflow's `shell:`)."""
    lines = text.split("\n")
    code, heredocs = _shell_code(text)
    defs, unread = _shell_defs(code)
    problems = [(offset + n, why) for n, why in unread]

    def owner(line: int) -> str:
        inside = [d for d in defs if d[1] <= line <= d[2]]
        return max(inside, key=lambda d: d[1])[0] if inside else ""

    functions, sites, held, early = [], [], [], []
    for op, marker, first, last in heredocs:
        body = "\n".join(lines[first - 1:last])
        if body.startswith("#!") or _shell_defs(_shell_code(body)[0])[0]:
            f, s, p, e = shell_report(body, f"{prefix}{owner(op)}<<{marker}.", offset + first - 1)
            functions, sites, problems, early = functions + f, sites + s, problems + p, early + e
            held.append((op, last - first + 1))
    for name, first, last in defs:
        n = last - first + 1 - sum(size for op, size in held if first <= op <= last)
        functions.append((prefix + name, offset + first, n))
    sets = [i + 1 for i, ln in enumerate(code) if _sets_pipefail(ln)]
    whole = next((s for s in sets if not owner(s)), None)

    def site(text: str, at_char: int):
        """(line, function, set line) of a site at `at_char` under pipefail;
        None when the script or function it is in does not set it."""
        line = text.count("\n", 0, at_char) + 1
        chain = [d for d in defs if d[1] <= line <= d[2]]
        at = whole or next((s for s in sets for d in chain if d[1] <= s <= d[2]), None)
        if not (at or pipefail_at):
            return None
        return (offset + line, prefix + owner(line) if owner(line) else prefix[:-1],
                offset + at if at else pipefail_at)

    joined = "\n".join(code)
    sites += [s for s in (site(joined, m.start(1)) for m in _SH_PIPED_GREP.finditer(joined)
                          if _quiet_grep(m.group(2))) if s]
    kept = "\n".join(_shell_code(text, _hidden)[0])
    early += [s for s in (site(kept, m.start(1)) for m in _SH_PIPED_READER.finditer(kept)
                          if (m.group(1) == "head" or any(map(_sed_quits, _sed_scripts(_shown(m.group(2)))
                                                               or ())))
                          and not _SH_DISCARDED.match(kept, m.end())) if s]
    return functions, sites, problems, early


def is_shell_script(p: Path) -> bool:
    """Whether `p` is a shell script: a .sh or .bash file, or one whose first
    line runs a shell, whatever its name (the one reading: this script's and
    tests/features/repo_checks/test_shell_lint.py's, which holds every one to
    scripts/check-shell.sh)."""
    if p.suffix in _SH_SUFFIXES:
        return True
    try:
        with p.open("rb") as fh:
            return bool(_SH_SHEBANG.match(fh.read(128)))
    except OSError:
        return False


def _shell_files(root: Path) -> list:
    """The shell scripts outside tests/ (its scripts are fixtures, older
    installers kept as they were): `is_shell_script`."""
    return [p for p in _all_files(root)
            if p.relative_to(root).parts[0] != "tests" and is_shell_script(p)]


_YML_KEY = re.compile(r"""( *)(- +)?(?:"([\w-]+)"|'([\w-]+)'|([\w-]+)):(?:[ \t]+(.*?))?[ \t]*""")
_YML_BLOCK = re.compile(r"[|>][0-9+-]*(?:[ \t]+#.*)?")
# GitHub runs `shell: bash` as `bash --noprofile --norc -eo pipefail {0}`, and
# no shell named as `bash -e {0}`: pipefail only where the script sets it. A
# shell given by an expression (`${{ matrix.shell }}`) may be bash.
_YML_PIPEFAIL_SHELL = re.compile(r"bash|.*\bpipefail\b.*|.*\$\{\{.*")


def _yml_key(line: str) -> tuple:
    """(key, its column, its value) of a YAML `key: value` line, the key
    quoted or not; (None, 0, '') for any other line."""
    m = _YML_KEY.fullmatch(line)
    if not m:
        return None, 0, ""
    return (m.group(3) or m.group(4) or m.group(5), len(m.group(1)) + len(m.group(2) or ""),
            m.group(6) or "")


def _yml_scalar(value: str) -> str:
    """A flow YAML scalar's text, its lines folded into one: quotes taken
    off, a plain one's comment too."""
    if len(value) > 1 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    if len(value) > 1 and value[0] == value[-1] == '"':
        return value[1:-1]
    return re.sub(r"[ \t]+#.*", "", value)


def workflow_runs(text: str) -> list:
    """[(run line, offset, script, pipefail line)] of each `run:` of a GitHub
    Actions workflow's text, 1-based: the `run:` key's line (its key quoted or
    not; CRLF line ends read as LF); the lines before the script's first (a
    block, `run: |`, starts on the next line and is dedented; a flow value,
    plain or quoted, is its line with the more-indented lines under it folded
    in, as YAML folds them); the script; and the line of a `shell:` that runs
    it under pipefail (`bash`, one that names pipefail, or an expression such
    as `${{ matrix.shell }}`, which may be bash), else 0.
    What it reads as it is not: a `shell:` anywhere in the file counts for
    every `run:` in it (a step's, a job's `defaults`, the workflow's: it
    reads more steps as bash than run as bash); a folded block (`run: >`) is
    read line by line, as a literal one. What it does not read: a `run:`
    whose value is an expression (`run: ${{ matrix.run }}`: the script is
    elsewhere), a flow mapping (`- {run: ...}`), anchors and aliases."""
    lines = text.replace("\r\n", "\n").split("\n")
    shell_at = next((n + 1 for n, ln in enumerate(lines)
                     if (k := _yml_key(ln))[0] == "shell"
                     and _YML_PIPEFAIL_SHELL.fullmatch(_yml_scalar(k[2]))), 0)
    runs, i = [], 0
    while i < len(lines):
        key, col, value = _yml_key(lines[i])
        if key != "run":
            i += 1
            continue
        end = i + 1
        while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip(" ")) > col):
            end += 1
        body = lines[i + 1:end]
        if not value or _YML_BLOCK.fullmatch(value):
            cut = min((len(b) - len(b.lstrip(" ")) for b in body if b.strip()), default=0)
            runs.append((i + 1, i + 1, "\n".join(b[cut:] for b in body).rstrip("\n"), shell_at))
        elif not value.startswith("${{"):
            folded = " ".join([value] + [b.strip() for b in body if b.strip()])
            runs.append((i + 1, i, _yml_scalar(folded), shell_at))
        i = end
    return runs


def _workflow_files(root: Path) -> list:
    return [p for p in _all_files(root)
            if p.relative_to(root).parts[:2] == (".github", "workflows") and p.suffix in (".yml", ".yaml")]


def shell_state(root: Path) -> dict:
    """The shell functions over MAX_SHELL_LINES ({'path::name': [(length,
    line)]}), the `| grep -q` sites under pipefail and the `| head` and
    quitting `| sed` ones ({path: [(line, function, set line)]}; a
    workflow's, in its `run:` scripts, named `run:LINE`), and what could
    not be read."""
    lengths, sites, heads, problems = defaultdict(list), {}, {}, []
    for p in _shell_files(root):
        rel = p.relative_to(root).as_posix()
        functions, found, unread, early = shell_report(p.read_text(encoding="utf-8", errors="replace"))
        for name, line, n in functions:
            if n > MAX_SHELL_LINES:
                lengths[rel + _KEY + name].append((n, line))
        if found:
            sites[rel] = sorted(found)
        if early:
            heads[rel] = sorted(early)
        problems += [f"shell: {rel}:{line}: {why}" for line, why in unread]
    for p in _workflow_files(root):
        reports = [shell_report(script, f"run:{line}.", offset, at)
                   for line, offset, script, at in workflow_runs(p.read_text(encoding="utf-8", errors="replace"))]
        for found, into in ((sum((r[1] for r in reports), []), sites), (sum((r[3] for r in reports), []), heads)):
            if found:
                into[p.relative_to(root).as_posix()] = sorted(found)
    return {"shell_function_length": {k: sorted(v, reverse=True) for k, v in lengths.items()},
            "pipefail_grep_q": sites, "pipefail_head": heads, "shell_problems": problems}


# The pipefail rules: each one's baseline key, the reader it finds, and why
# that reader under pipefail is a fault and what mends it.
PIPEFAIL_RULES = {
    "pipefail_grep_q": ("`| grep -q`", "grep stops at its first match, the writer can die of SIGPIPE, and "
                        "pipefail fails the pipeline (TJ-5609): grep a variable (<<<), or count it whole "
                        "(grep -c)"),
    "pipefail_head": ("`| head` (or a `| sed` that quits)", "it stops reading early, the writer can die of "
                      "SIGPIPE, and pipefail fails the pipeline: under `set -e` the script ends there "
                      "(TJ-5727): read it whole (sed -n 1,Np), or discard the status (|| true)"),
}


def pipefail_compare(sites: dict, allowed: dict, key: str = "pipefail_grep_q") -> tuple:
    """(problems, shrank): a file's sites of the pipefail rule `key` past
    the baseline's exceptions for it, and an exception no longer used."""
    what, why = PIPEFAIL_RULES[key]
    problems, shrank = [], []
    for path in sorted(set(sites) | set(allowed)):
        now, n = sites.get(path, []), (allowed.get(path) or {}).get("sites", 0)
        if len(now) > n:
            problems += [f"shell: {path}:{line}{f' ({fn})' if fn else ''}: {what} under pipefail "
                         f"(set at line {at}): {why}"
                         + (f"; {len(now)} in the file, {key} allows {n}" if n else "")
                         for line, fn, at in now]
        elif len(now) < n:
            shrank.append(f"shell: {path}: {len(now)} {what} under pipefail, {key} allows {n}")
    return problems, shrank


# ---------------------------------------------------------------- compare
def _totals(counts: dict) -> dict:
    return {k: sum(v.values()) for k, v in counts.items()}


def compare_counts(kind: str, cur: dict, base: dict) -> tuple:
    """(grew, shrank), per rule and file: a hit removed in one file does not
    pay for a new one in another."""
    grew, shrank = [], []
    for code in sorted(set(cur) | set(base)):
        now, was = cur.get(code, {}), base.get(code, {})
        for path in sorted(set(now) | set(was)):
            c, b = now.get(path, 0), was.get(path, 0)
            if c > b:
                grew.append(f"{kind}: {code}: {path}: {c}, baseline {b}")
            elif c < b:
                shrank.append(f"{kind}: {code}: {path}: {c}, baseline {b}")
    return grew, shrank


def compare_edges(cur: set, base: set) -> tuple:
    grew = [f"imports: new edge, not on the allow-list: {e}" for e in sorted(cur - base)]
    shrank = [f"imports: no longer in a cycle or gone: {e}" for e in sorted(base - cur)]
    return grew, shrank


def current_state(root: Path, runner=None) -> dict:
    src = root / "src"
    graph = import_graph(src)
    comps = cycles(graph)
    named = named_modules(src)
    return {
        "graph": graph,
        "cycles": comps,
        "named": named,
        "import_edges": allow_listed_edges(graph, comps, named),
        "parser_edges": parser_edges(graph, named),
        "plugin_violations": plugin_violations(root),
        "ruff_version": ruff_version(root, runner),
        "ruff": ruff_counts(root, runner),
        "ruff_config": ruff_config(root),
        "ruff_misplaced": misplaced_ruff_settings(root),
        "noqa": noqa_counts(root),
        "function_length": long_functions(root),
        "print_calls": print_counts(root),
        "money": money_counts(root),
        "engine": engine_counts(root),
        "engine_private_imports": engine_private_imports(root),
        "live_docs": live_doc_counts(root),
        "tests": suite_counts(root),
        **shell_state(root),
    }


def _sorted_counts(counts: dict) -> dict:
    return {k: dict(sorted(v.items())) for k, v in sorted(counts.items())}


def _doc(state: dict) -> dict:
    return {
        "_": "Written by scripts/check_architecture.py; see its docstring. Do not edit by hand, "
             "but for pipefail_grep_q's, pipefail_head's and parser_edges' exceptions (and each "
             "one's reason).",
        "max_function_lines": MAX_LINES,
        "ruff_version": state["ruff_version"],
        "ruff_config": dict(sorted(state["ruff_config"].items())),
        "import_edges": sorted(state["import_edges"]),
        "ruff": {k: dict(sorted(v.items())) for k, v in sorted(state["ruff"].items())},
        "noqa": {k: dict(sorted(v.items())) for k, v in sorted(state["noqa"].items())},
        "function_length": {k: [n for n, _ in v]
                            for k, v in sorted(state["function_length"].items())},
        "print_calls": {k: dict(sorted(v.items())) for k, v in sorted(state["print_calls"].items())},
        "money": {k: dict(sorted(v.items())) for k, v in sorted(state["money"].items())},
        "engine": _sorted_counts(state["engine"]),
        "live_docs": _sorted_counts(state["live_docs"]),
        "tests": _sorted_counts(state["tests"]),
        "max_shell_function_lines": MAX_SHELL_LINES,
        "shell_function_length": {k: [n for n, _ in v]
                                  for k, v in sorted(state["shell_function_length"].items())},
        "pipefail_grep_q": {},
        "pipefail_head": {},
        "parser_edges": {},
    }


def _accepted_doc(state: dict, base: dict, kinds) -> dict:
    """The baseline with the named kinds as they are now, the others as they were."""
    doc = dict(base)
    now = _doc(state)
    for kind in kinds:
        for key in _KIND_KEYS[kind]:
            doc[key] = now[key]
    return {**now, **doc}


def _shrunk_doc(state: dict, base: dict) -> dict:
    """The baseline with every improvement taken and nothing added. A long
    function that moved at its recorded length follows its new path."""
    doc = dict(base)
    doc["import_edges"] = sorted(state["import_edges"] & set(base["import_edges"]))
    for kind in _COUNT_KEYS.values():
        merged = {}
        for code, files in base.get(kind, {}).items():
            now = state.get(kind, {}).get(code, {})
            kept = {f: min(n, now.get(f, 0)) for f, n in sorted(files.items())}
            kept = {f: n for f, n in kept.items() if n}
            if kept:
                merged[code] = kept
        doc[kind] = dict(sorted(merged.items()))
    for key in ("function_length", "shell_function_length"):
        pairs, _new, _gone, moved = _pair_lengths(state.get(key, {}), base.get(key, {}))
        lengths = defaultdict(list)
        for k, n, _line, was in pairs:
            lengths[k].append(min(n, was))
        for k, n, _line, _old in moved:
            lengths[k].append(n)
        doc[key] = {k: sorted(v, reverse=True) for k, v in sorted(lengths.items())}
    for key in PIPEFAIL_RULES:
        allowed = {}
        for path, entry in sorted(base.get(key, {}).items()):
            n = min(entry.get("sites", 0), len(state.get(key, {}).get(path, [])))
            if n:
                allowed[path] = {**entry, "sites": n}
        doc[key] = allowed
    used = state.get("parser_edges", set())
    doc["parser_edges"] = {k: v for k, v in sorted(base.get("parser_edges", {}).items()) if k in used}
    return doc


def _compare(state: dict, base: dict) -> tuple:
    """({kind: what grew}, what shrank) of this state against this baseline."""
    grown, shrank = {}, []
    for kind, (g, s) in (("imports", compare_edges(state["import_edges"], set(base["import_edges"]))),
                         ("ruff", compare_counts("ruff", state["ruff"], base["ruff"])),
                         ("noqa", compare_counts("noqa", state["noqa"], base["noqa"])),
                         ("length", compare_lengths(state["function_length"], base["function_length"])),
                         ("print", compare_counts("print", state["print_calls"], base.get("print_calls", {}))),
                         *((k, compare_counts(k, state[k], base.get(k, {})))
                           for k in ("money", "engine", "live_docs", "tests")),
                         ("shell_length", compare_lengths(state["shell_function_length"],
                                                          base.get("shell_function_length", {}),
                                                          "shell_length", MAX_SHELL_LINES))):
        grown[kind] = list(g)
        shrank += s
    if state["ruff_config"] != base.get("ruff_config"):
        grown["ruff"].append("ruff: the rule set changed (ruff.toml, or [tool.ruff] in a "
                             "pyproject.toml): it decides what the counts mean")
    for kind, key, name, limit in (("length", "max_function_lines", "MAX_LINES", MAX_LINES),
                                   ("shell_length", "max_shell_function_lines", "MAX_SHELL_LINES",
                                    MAX_SHELL_LINES)):
        if base.get(key) != limit:
            grown[kind].append(f"{kind}: {name} is {limit}, the baseline was recorded at {base.get(key)}")
    for key in PIPEFAIL_RULES:
        shrank += pipefail_compare(state.get(key, {}), base.get(key, {}), key)[1]
    shrank += parser_edges_compare(state.get("parser_edges", set()), base.get("parser_edges", {}))[1]
    return grown, shrank


def _kinds(text: str) -> list:
    names = [k.strip() for k in text.split(",") if k.strip()]
    if names == ["all"]:
        return list(KINDS)
    bad = sorted(set(names) - set(KINDS))
    if bad or not names:
        raise argparse.ArgumentTypeError(
            f"{','.join(bad) or text!r}: name one or more of {', '.join(KINDS)}, or all")
    return names


def main(argv=None, root: Path = REPO, baseline: Path = BASELINE, runner=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--shrink", action="store_true",
                      help="record the improvements; adds nothing but a long function's move")
    mode.add_argument("--accept-growth", type=_kinds, metavar="KINDS",
                      help=f"record these as they are now: {', '.join(KINDS)} or all, comma-separated")
    args = ap.parse_args(argv)
    accept = args.accept_growth or []

    if not baseline.exists() and set(accept) != set(KINDS):
        print(f"check_architecture: {baseline.name} is missing: restore it from git "
              "(--accept-growth=all writes a new one, and forgives everything).")
        return 2
    try:
        state = current_state(root, runner)
    except SyntaxError as e:
        print(f"check_architecture: {e.filename}:{e.lineno}: {e.msg}\nNothing was recorded.")
        return 2
    base = json.loads(baseline.read_text(encoding="utf-8")) if baseline.exists() else _doc(state)
    other_ruff = base.get("ruff_version") != state["ruff_version"]
    if args.shrink and other_ruff:
        print(f"check_architecture: ruff {state['ruff_version']} here, the baseline is ruff "
              f"{base.get('ruff_version')}: its counts are not comparable, so nothing was recorded. "
              "Use the dev lock's ruff, or after a lock regeneration --accept-growth=ruff.")
        return 2
    if accept:
        base = _accepted_doc(state, base, accept)
        baseline.write_text(json.dumps(base, indent=1) + "\n", encoding="utf-8")
        other_ruff = base.get("ruff_version") != state["ruff_version"]

    allowed_edges = base.get("parser_edges", {})
    problems = (layer_violations(state["graph"], state["named"], excepted_parser_edges(allowed_edges))
                + parser_edges_compare(state["parser_edges"], allowed_edges)[0]
                + state["plugin_violations"]
                + state["ruff_misplaced"] + state["shell_problems"] + state["engine_private_imports"]
                + [p for key in PIPEFAIL_RULES for p in pipefail_compare(state[key], base.get(key, {}), key)[0]])
    grown, shrank = _compare(state, base)
    refused = args.shrink and (problems or any(grown.values()))
    if args.shrink and not refused:
        base = _shrunk_doc(state, base)
        baseline.write_text(json.dumps(base, indent=1) + "\n", encoding="utf-8")
        grown, shrank = _compare(state, base)

    biggest = len(state["cycles"][0]) if state["cycles"] else 0
    print(f"architecture: {len(state['graph'])} modules, largest import cycle {biggest}, "
          f"{len(state['import_edges'])} edges on the allow-list, "
          f"{sum(_totals(state['ruff']).values())} ruff hits, "
          f"{sum(_totals(state['noqa']).values())} noqa markers, "
          f"{sum(len(v) for v in state['function_length'].values())} functions over {MAX_LINES} lines, "
          f"{sum(_totals(state['print_calls']).values())} print calls in src, "
          f"{_totals(state['money']).get('round', 0)} bare round( and "
          f"{_totals(state['money']).get('float', 0)} money float( calls")
    e, d, t = (_totals(state[k]) for k in ("engine", "live_docs", "tests"))
    sites, heads = (sum(len(v) for v in state[k].values()) for k in PIPEFAIL_RULES)
    print(f"audit counts: {len(state['engine_private_imports'])} private engine names imported outside it, "
          f"{e.get('tolerances', 0)} tolerance literals in it, {e.get('country_literals', 0)} country "
          f"literals, {e.get('us_lot_writes', 0)} US lot writes, {e.get('gains_requests', 0)} "
          f"GainsRequest( sites, {d.get('live', 0)} live and {d.get('exact', 0)} exact Docs, "
          f"{t.get('top_level', 0)} top-level test modules, {t.get('cli_runners', 0)} CLI runners "
          f"and {t.get('project_builders', 0)} project builders in tests, "
          f"{sum(len(v) for v in state['shell_function_length'].values())} shell functions "
          f"over {MAX_SHELL_LINES} lines, {sites} `| grep -q` under pipefail "
          f"({sum(v.get('sites', 0) for v in base.get('pipefail_grep_q', {}).values())} excepted), "
          f"{heads} `| head` or quitting `| sed` under pipefail "
          f"({sum(v.get('sites', 0) for v in base.get('pipefail_head', {}).values())} excepted), "
          f"{len(state['parser_edges'])} parser edges out of their layer "
          f"({len(excepted_parser_edges(allowed_edges) & state['parser_edges'])} excepted)")
    grew_kinds = [k for k in KINDS if grown[k]]
    for line in problems + [g for k in grew_kinds for g in grown[k]] + shrank:
        print(line)
    if other_ruff and (grown["ruff"] or any(s.startswith("ruff:") for s in shrank)):
        print(f"Note: ruff {state['ruff_version']} here, the baseline is ruff "
              f"{base.get('ruff_version')}: that may be all this is. Use the dev lock's ruff; "
              "after a lock regeneration, --accept-growth=ruff records it (docs/releasing.md).")
    if problems:
        print("It got worse. A layer, placement, engine-surface or shell rule has no baseline: fix it.")
    if grew_kinds:
        print("It got worse. Fix it; if the growth is the point of the change, "
              f"scripts/check_architecture.py --accept-growth={','.join(grew_kinds)} records it.")
    if refused:
        print("Nothing was recorded: --shrink takes no improvement while something got worse.")
    elif shrank:
        print("It got better. scripts/check_architecture.py --shrink records it.")
    return 1 if (problems or grew_kinds or shrank) else 0


if __name__ == "__main__":
    sys.exit(main())
