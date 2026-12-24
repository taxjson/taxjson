"""The mutation harness's parser targets (PLAN step 16): scripts/mutation_audit.py
`--parser ID` mutates one parser (lib/cash_readers/ too until step 16 commit 11
moved its last reader into Kraken's parser), a sample of its sites
stratified by function, against the sets a line trace of every test module gives,
set B cut per mutant to the modules that ran the mutated line, without the modules
the run's control sets aside; each run's counts go in scripts/mutation-runs.json.
Nothing is mutated here: the harness is imported (its runs are guarded) and its
sampler, its sets, its cut, its instrument and its control are run on made-up
sites, traces and files. A parser whose code has moved more than STALE_SHARE
since its latest recorded run fails here until it is run again (TJ-5625), and
so does one whose latest run sampled fewer than MIN_SAMPLE mutants (TJ-5767)."""
import ast
import collections
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _paths
from taxjson.parsers import registry

REPO = _paths.REPO
RUNS = REPO / "scripts" / "mutation-runs.json"
RUN_KEYS = ("parser", "commit", "tree", "sites", "n", "seed", "sampled", "killed",
            "timeouts", "cut_misses", "survived", "equivalent", "set_aside",
            "set_aside_per_mutant", "flagged", "lost", "unflushed", "trace", "trace_jobs",
            "control_jobs", "triage")
# A record made since TJ-5841 also counts the trace's torn records (`torn`)
# and names the modules that were in every cut for one (`whole_cut`); the
# older ones have no such keys.
RUN_KEYS_TORN = RUN_KEYS + ("torn", "whole_cut")
# One made since TJ-5905 names the modules that failed in the trace and were
# traced once more, alone (`retraced`).
RUN_KEYS_RETRACED = RUN_KEYS_TORN + ("retraced",)
# lib/cash_readers/ was recorded as a row of its own until step 16 commits 7
# to 11 moved the readers into the parsers: the parsers alone since.
RECORDED = {s.id for s in registry.SPECS}


def _harness():
    spec = importlib.util.spec_from_file_location(
        "_mut_audit_parsers", REPO / "scripts" / "mutation_audit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _shallow() -> bool:
    r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--is-shallow-repository"],
                       capture_output=True, text=True)
    return r.returncode != 0 or r.stdout.strip() != "false"


def _commit_resolves(commit: str):
    """Whether `commit` is a commit of this checkout; None when that cannot be
    told (no git, or a shallow clone: CI's suite job checks out one commit)."""
    if _shallow():
        return None
    return subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", "--quiet",
                           commit + "^{commit}"], capture_output=True).returncode == 0


_ROOT_TREES: list = []


def _root_trees() -> set:
    """The trees of the commits this checkout's refs reach (a shallow clone:
    the ones it holds, HEAD's among them)."""
    if not _ROOT_TREES:
        r = subprocess.run(["git", "-C", str(REPO), "log", "--all", "--format=%T"],
                           capture_output=True, text=True)
        _ROOT_TREES.append(set(r.stdout.split()) if r.returncode == 0 else set())
    return _ROOT_TREES[0]


def _tree_resolves(entry):
    """Whether a record's tree is its commit's when the store holds that
    commit, else a commit's whole tree, one the refs reach (a rebase-merge
    gives a landed commit a new id and keeps its tree: the tree is what is
    checked), never a folder's (review H2: the docs/ subtree passed); None
    when the store lacks it and cannot be told to (a shallow clone holds
    HEAD's trees alone): the caller skips, it never passes."""
    git = ["git", "-C", str(REPO)]
    kind = subprocess.run(git + ["cat-file", "-t", entry["tree"]], capture_output=True,
                          text=True)
    if kind.returncode != 0:
        return None if _shallow() else False
    if kind.stdout.strip() != "tree":
        return False
    of = subprocess.run(git + ["rev-parse", "--verify", "--quiet", entry["commit"] + "^{tree}"],
                        capture_output=True, text=True)
    if of.returncode == 0:
        return of.stdout.strip() == entry["tree"]
    if entry["tree"] in _root_trees():
        return True
    return None if _shallow() else False


def _run_problems(entry, resolves=_tree_resolves) -> list:
    """What is wrong with one mutation-runs.json record ([] for none)."""
    if not isinstance(entry, dict) or tuple(sorted(entry)) not in (
            tuple(sorted(RUN_KEYS)), tuple(sorted(RUN_KEYS_TORN)), tuple(sorted(RUN_KEYS_RETRACED))):
        return [f"keys {sorted(entry) if isinstance(entry, dict) else entry!r}, "
                f"not {sorted(RUN_KEYS)} (and `torn` and `whole_cut`, since TJ-5841; "
                f"`retraced`, since TJ-5905)"]
    out = []
    if entry["parser"] not in RECORDED:
        out.append(f"parser {entry['parser']!r} is no registry id")
    if not isinstance(entry["commit"], str) or not re.fullmatch(r"[0-9a-f]{7,40}",
                                                                 entry["commit"]):
        out.append(f"commit {entry['commit']!r} is no commit id")
    elif not isinstance(entry["tree"], str) or not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?",
                                                                 entry["tree"]):
        out.append(f"tree {entry['tree']!r} is no tree id")
    elif resolves(entry) is False:
        out.append(f"tree {entry['tree']} is no tree of this repository, or not commit "
                   f"{entry['commit']}'s")
    for key in ("set_aside", "set_aside_per_mutant", "flagged", "whole_cut", "retraced"):
        if key not in entry:
            continue
        if not isinstance(entry[key], list) or not all(isinstance(v, str) and v
                                                       for v in entry[key]):
            out.append(f"{key} {entry[key]!r} is no list of names")
    if not out and not all(re.fullmatch(r"src/\S+\.py:\d+", v) for v in entry["flagged"]):
        out.append(f"flagged {entry['flagged']!r}: each a survivor's path:line")
    if not isinstance(entry["trace"], str) or not re.fullmatch(r"[0-9a-f]{64}", entry["trace"]):
        out.append(f"trace {entry['trace']!r} is no sha256 of the saved trace")  # TJ-4430
    for key in ("trace_jobs", "control_jobs"):          # TJ-4373
        if not isinstance(entry[key], int) or isinstance(entry[key], bool) or entry[key] < 1:
            out.append(f"{key} {entry[key]!r}: the --jobs the run's trace or control ran at")
    names = ("sites", "n", "seed", "sampled", "killed", "timeouts", "cut_misses", "survived",
             "equivalent", "lost", "unflushed")
    counts = [entry[k] for k in names]
    torn = entry.get("torn", 0)
    if not isinstance(torn, int) or isinstance(torn, bool) or torn < 0:
        out.append(f"torn {torn!r}: the trace's torn records, a whole number")
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in counts):
        return out + [f"counts {counts} are not whole numbers"]
    (sites, n, _seed, sampled, killed, timeouts, cut_misses, survived, equivalent, lost,
     _unflushed) = counts
    if lost:
        out.append(f"{lost} process(es) of the trace could not tell their module: such a run "
                   f"is not recorded")
    if not 1 <= n <= 150:
        out.append(f"a sample of {n}: 1 to 150")
    if not 0 < sampled <= min(sites, n):
        out.append(f"{sampled} sampled of {sites} sites, a sample of {n}: more than 0, "
                   f"and no more than either")
    if isinstance(entry["flagged"], list) and len(entry["flagged"]) > survived + equivalent:
        out.append(f"{len(entry['flagged'])} flagged of {survived + equivalent} survivors")
    if killed + timeouts + cut_misses + survived + equivalent != sampled:
        out.append(f"{killed} killed, {timeouts} timed out, {cut_misses} killed outside "
                   f"their cut, {survived} survived and {equivalent} equivalent of "
                   f"{sampled} sampled")
    if not isinstance(entry["triage"], str) or not re.fullmatch(r"(TJ-\d+)?", entry["triage"]):
        out.append(f"triage {entry['triage']!r} is no TJ id")
    elif survived + equivalent + cut_misses and not entry["triage"]:
        out.append("survivors and cut misses (each a bug of the trace) need the triage's "
                   "TJ id")
    return out


# A parser's latest recorded run stands for its code until the code has moved
# more than this share since (TJ-5625). A new statement can move the parser's
# true kill rate by at most its share of the code (all of it killed, or none),
# and a sample of 150 mutants already carries about 7 points of error at the
# kill rates recorded (95%: 1.96 * sqrt(p(1 - p) / 150), p from 0.55 to 0.8).
# A tenth of new code bounds the worst-case drift near that error, and is
# reached in practice only when whole functions arrive (a few edits are not).
STALE_SHARE = 0.10
# A parser's latest recorded run counts only if it sampled at least this many
# mutants (the owner's decision of 2026-12-08, TJ-5767); a smaller one is stale,
# and the parser owes a run of at least this many. At a kill rate near the
# recorded ones (0.55 to 0.8) a sample of 30 carries about 14 to 18 points of
# error at 95%; the runs of 10 to 15 it replaced carried 20 to 32. A parser of
# fewer sites can only be sampled whole: a run of every site counts.
MIN_SAMPLE = 30
# The first line the trace's instrument appends to each traced file
# (scripts/mutation_audit.py `instrument_source`). While a trace runs, the
# parsers' files hold it, and its sites and statements count as the parser's:
# the check says a trace is in place and judges nothing (TJ-5842).
TRACE_MARK = "def _mutation_trace_hook("
TRACE_IN_PLACE = "a mutation trace is in place: "


def _statements(src: str) -> collections.Counter:
    """A file's code as a multiset of statements: `ast.unparse`'s lines with
    every docstring dropped. A comment, a blank line, a docstring or a re-wrap
    moves none of them; a function moved whole within the file moves none."""
    tree = ast.parse(src)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            node.body = body[1:] or [ast.Pass()]
    return collections.Counter(ln.strip() for ln in ast.unparse(tree).splitlines()
                               if ln.strip())


def _new_share(old, new) -> float:
    """The share of the statements of the files `new` (their texts) that the
    files `old` do not hold, each counted as often as it occurs (an edited
    statement is a new one)."""
    now = sum((_statements(src) for src in new), collections.Counter())
    was = sum((_statements(src) for src in old), collections.Counter())
    return sum((now - was).values()) / max(1, sum(now.values()))


def _tree_file(tree: str, rel: str):
    """The text of `rel` in the git tree `tree`, or None when the store lacks
    it (a shallow clone holds HEAD's trees alone; no git)."""
    r = subprocess.run(["git", "-C", str(REPO), "cat-file", "blob", f"{tree}:{rel}"],
                       capture_output=True)
    return r.stdout.decode("utf-8") if r.returncode == 0 else None


def _stale_parsers(m, runs, read=_tree_file) -> list:
    """The parsers of the harness `m` whose latest record in `runs` (the last
    for its id) no longer stands for the code, each with why ([] for none):
    one with no record; one whose record sampled fewer than MIN_SAMPLE
    mutants (or, of a parser with fewer sites, not every one); one whose
    mutable sites (`parser_sites`, the population the run sampled) have come
    or gone by more than STALE_SHARE of the record's `sites`; one more than
    STALE_SHARE of whose statements are new since the record's `tree`, where
    `read` finds that tree's files (no git needed for the first three). While
    a trace's instrument is in a parser file (TRACE_MARK), one item alone,
    TRACE_IN_PLACE and the file, and no judgement."""
    for rel in sorted({r for rels in m.PARSER_TARGETS.values() for r in rels}):
        with open(os.path.join(m.REPO, rel), encoding="utf-8") as f:
            if TRACE_MARK in f.read():
                return [TRACE_IN_PLACE + rel]
    latest = {e["parser"]: e for e in runs if isinstance(e, dict) and "parser" in e}
    out = []
    for tid, rels in sorted(m.PARSER_TARGETS.items()):
        e = latest.get(tid)
        if e is None:
            out.append(f"{tid}: no run recorded")
            continue
        least = min(MIN_SAMPLE, e["sites"])
        if e["sampled"] < least:
            out.append(f"{tid}: {e['sampled']} mutants sampled at {e['commit']}, fewer than "
                       f"{least}: it owes a run of "
                       + (f"at least {MIN_SAMPLE}" if least == MIN_SAMPLE
                          else f"every one of its {e['sites']} sites"))
        sites = len(m.parser_sites(rels))
        moved = abs(sites - e["sites"]) / max(1, e["sites"])
        if moved > STALE_SHARE:
            out.append(f"{tid}: {sites} mutable sites, {e['sites']} when run at {e['commit']} "
                       f"({moved:.0%} moved)")
        old = [read(e["tree"], rel) for rel in rels]
        if None in old:
            continue                    # the store lacks the tree: the sites alone
        new = []
        for rel in rels:
            with open(os.path.join(m.REPO, rel), encoding="utf-8") as f:
                new.append(f.read())
        share = _new_share(old, new)
        if share > STALE_SHARE:
            out.append(f"{tid}: {share:.0%} of its statements are new since the run at "
                       f"{e['commit']}")
    return out


class TestParserTargets(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.m = _harness()

    def test_the_targets_are_the_registrys_parsers_and_the_cash_readers(self):
        targets = self.m.PARSER_TARGETS
        self.assertEqual(set(targets), RECORDED)
        for s in registry.SPECS:
            self.assertEqual(targets[s.id], ("src/" + s.module.replace(".", "/") + ".py",), s.id)
        # The cash readers were a target until step 16 commit 11 moved the last
        # into its parser: none is left, so none is a target. A broker's cash
        # events are built with lib/cash_lines' builders (conv, move, balance,
        # flow): every module that imports them is a target's, so a reader
        # added back fails here until it is one.
        builders = []
        for p in sorted((REPO / "src" / "taxjson").rglob("*.py")):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if (isinstance(n, ast.ImportFrom) and n.module == "taxjson.lib"
                        and any(a.name == "cash_lines" for a in n.names)) or (
                        isinstance(n, ast.ImportFrom) and n.module == "taxjson.lib.cash_lines"
                        and {a.name for a in n.names} & {"conv", "move", "balance", "flow"}) or (
                        isinstance(n, ast.Import)
                        and any(a.name == "taxjson.lib.cash_lines" for a in n.names)):
                    builders.append(p.relative_to(REPO).as_posix())
                    break
        self.assertEqual(sorted(set(builders) - set(self.m.TRACED_FILES)), [],
                         "a cash reader is back: make it a target")
        self.assertEqual(len(builders), 5)
        self.assertNotIn("cash_readers", targets)
        # One trace records every target's files.
        self.assertEqual(set(self.m.TRACED_FILES), {f for fs in targets.values() for f in fs})
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "mutation_audit.py"),
                            "--list-targets"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for tid in targets:
            self.assertIn(f"parser {tid}: ", r.stdout)
        # The sites of a real target sit in its functions, each one's lines its node's.
        sites = self.m.parser_sites(targets["coinbase"])
        self.assertGreater(len(sites), 100)
        self.assertTrue(all(s.line <= s.end_line and s.kind != "unaryneg" for s in sites))
        self.assertIn("CoinbaseBrokerage._col", {s.func for s in sites})

    def _sites(self, sizes):
        return [self.m.Site("src/x.py", i, "cmp", 10 * k + i, 10 * k + i, f"f{k}")
                for k, n in enumerate(sizes) for i in range(n)]

    def test_the_sample_is_stratified_repeatable_and_whole_below_n(self):
        sample, sites = self.m.stratified_sample, self._sites((10, 5, 1, 4))
        self.assertEqual(sample(sites, 20, 3), list(range(20)))
        self.assertEqual(sample(sites, 150, 3), list(range(20)))
        picked = sample(sites, 8, 1)
        self.assertEqual(picked, sample(sites, 8, 1))
        self.assertEqual(picked, sorted(set(picked)))
        by_func = {}
        for i in picked:
            by_func[sites[i].func] = by_func.get(sites[i].func, 0) + 1
        # One each, the other four in proportion to the other sites (9, 4, 0, 3 of 16:
        # floors 2, 1, 0, 0, the one left to the largest remainder, f3's).
        self.assertEqual(by_func, {"f0": 3, "f1": 2, "f2": 1, "f3": 2})
        self.assertGreater(len({tuple(sample(sites, 8, s)) for s in range(10)}), 1)
        # Fewer sites than functions: one each from as many functions.
        two = sample(sites, 2, 5)
        self.assertEqual(len({sites[i].func for i in two}), 2)

    def test_with_more_functions_than_the_sample_the_draw_weighs_their_sites(self):
        # A 45-site function beside twenty 1-site ones, 5 drawn: it is drawn
        # nearly always, a 1-site one about one draw in five (not 5 in 21 for
        # each, as an unweighted draw gave).
        sites = self._sites((45,) + (1,) * 20)
        drawn = {"f0": 0, "f1": 0}
        for seed in range(200):
            picked = self.m.stratified_sample(sites, 5, seed)
            funcs = [sites[i].func for i in picked]
            self.assertEqual(len(funcs), len(set(funcs)), seed)      # one site each
            for f in drawn:
                drawn[f] += f in funcs
        self.assertGreater(drawn["f0"], 190, drawn)
        self.assertLess(drawn["f1"], 80, drawn)
        self.assertEqual(self.m.stratified_sample(sites, 5, 7), self.m.stratified_sample(sites, 5, 7))

    def test_every_test_module_is_a_candidate(self):
        mods = self.m.candidate_modules()
        on_disk = [p for p in (REPO / "tests").rglob("test_*.py")
                   if not any(part.startswith("_") for part in p.relative_to(REPO / "tests").parts[:-1])]
        self.assertEqual(len(mods), len(on_disk))
        # One that names no parser (review F2: it ran Coinbase's code in a child).
        self.assertIn("features.planning.test_demo_project_view_wording_and_usage_lines", mods)
        self.assertIn("test_golden_views", mods)

    def test_the_cut_keeps_every_module_that_ran_the_line(self):
        trace = {"m1": {"lines": {"src/x.py": [10, 11]}}, "m2": {"lines": {"src/x.py": [20]}},
                 "m3": {"lines": {"src/y.py": [11]}}, "m4": {"lines": {"src/x.py": [12]}},
                 "m5": {"lines": {}}}
        mods = list(trace)
        cut = self.m.cut_to_line
        self.assertEqual(cut(mods, trace, "src/x.py", 11, 12), ["m1", "m4"])
        self.assertEqual(cut(mods, trace, "src/x.py", 30, 30), [])
        for mod, rec in trace.items():
            for rel, lines in rec["lines"].items():
                for ln in lines:
                    self.assertIn(mod, cut(mods, trace, rel, ln, ln))
                    self.assertIn(mod, cut(mods, trace, rel, ln - 1, ln + 1))
        # A node outside every function body runs at import: every module that
        # ran a line of the file ran it (the instrument starts after it).
        body = {10, 11, 12, 20}
        self.assertEqual(cut(mods, trace, "src/x.py", 3, 3, body), ["m1", "m2", "m4"])
        self.assertEqual(cut(mods, trace, "src/x.py", 11, 12, body), ["m1", "m4"])

    def test_the_sets_come_from_the_trace(self):
        def rec(rc, seconds, lines):
            return {"rc": rc, "seconds": seconds, "lines": {"src/x.py": lines}}
        trace = {"quick": rec(0, 1.5, [1, 6]), "slow": rec(0, 40.0, [7]),
                 "test_golden_views": rec(0, 90.0, [5]), "imports_only": rec(0, 2.0, [1, 2]),
                 "broken": rec(1, 3.0, [6]), "hung": rec("timeout", 900.0, [6]),
                 "no_tests": rec(5, 0.1, [])}
        a, b, c, failed = self.m.parser_sets(trace, {"src/x.py": {5, 6, 7}})
        self.assertEqual((a, b, c), (["quick"], ["slow"], ["test_golden_views"]))
        self.assertEqual(failed, ["broken", "hung"])

    # The made-up traced file of the instrument's tests: f's body on line 2,
    # g's on 6, h's on 10.
    PROBE_SRC = ("def f(x):\n    return x < 3\n\n\ndef g():\n    return 1\n\n\n"
                 "def h():\n    return 2\n")
    PROBE = "src/mt_probe.py"

    def _traced(self, td, body, files=None, lost="", env=None):
        """Run `body` (after a head that puts td/code first on sys.path) in a
        child of its own under the trace (MUTATION_TRACE_OUT td/out), each of
        `files` ({repo-relative name: source}; PROBE_SRC as PROBE unless
        given) instrumented in td/code by its base name: (the child's
        CompletedProcess, the out folder)."""
        code, out = Path(td, "code"), Path(td, "out")
        for d in (code, out):
            d.mkdir(exist_ok=True)
        for rel, src in (files or {self.PROBE: self.PROBE_SRC}).items():
            Path(code, os.path.basename(rel)).write_text(self.m.instrument_source(src, rel, lost))
        Path(code, "main.py").write_text(
            f"import os, sys\nsys.path.insert(0, {str(code)!r})\n" + body)
        r = subprocess.run([sys.executable, "-I", str(code / "main.py")],
                           env=dict(os.environ, MUTATION_TRACE_OUT=str(out), **(env or {})),
                           capture_output=True, text=True, timeout=120)
        return r, out

    @unittest.skipUnless(os.path.isdir("/proc/self"), "a child's ancestors are read from /proc")
    def test_the_instrument_records_the_lines_a_child_runs(self):
        # The instrument is in the traced file itself: a child a helper gives a
        # PYTHONPATH and an environment of its own (no MUTATION_TRACE_OUT) is
        # traced too, through its parent's environment (review F2). Each row
        # names the file by the name baked into its instrument.
        with tempfile.TemporaryDirectory() as td:
            code, out = Path(td, "code"), Path(td, "out")
            for d in (code, out):
                d.mkdir()
            src = ("def f(x):\n    return x < 3\n\n\ndef g():\n    return 1\n\n\n"
                   "def never():\n    return 2\n")
            target = code / "mt_probe.py"
            target.write_text(self.m.instrument_source(src, self.PROBE))
            self.assertEqual(target.read_text().splitlines()[:10], src.splitlines())
            (code / "mt_main.py").write_text(
                "import subprocess, sys\nimport mt_probe\nmt_probe.f(1)\n"
                "subprocess.run([sys.executable, '-c', 'import mt_probe; mt_probe.g()'],"
                f" check=True, env={{'PYTHONPATH': {str(code)!r}, 'PATH': '/usr/bin:/bin'}})\n")
            env = dict(os.environ, PYTHONPATH=str(code), MUTATION_TRACE_OUT=str(out))
            r = subprocess.run([sys.executable, str(code / "mt_main.py")], env=env, cwd=td,
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            records = [self.m._record_lines(p.read_bytes(), {self.PROBE})
                       for p in out.glob("*.lines")]
            self.assertEqual(len(records), 2)                   # the child's own record
            self.assertEqual([torn for _got, torn in records], [False, False])
            ran = {ln for got, _torn in records for rel, ln in got if rel == self.PROBE}
            self.assertTrue({2, 6} <= ran, ran)                 # f's body, and g's in the child
            self.assertNotIn(10, ran)                           # never()'s body
            self.assertLessEqual(max(ran), 10)                  # none of the instrument's own
            self.assertEqual(self.m._records(str(out), {self.PROBE})[1:], (0, 0))
            # Outside a trace the instrumented file records nothing. The run is
            # an orphan with an empty environment (its parent gone before the
            # import), so neither it nor its child finds a trace's folder among
            # their ancestors: true when this module is itself traced too
            # (TJ-5841's re-check: the child of a plain run found the harness's
            # folder through this test's process, and wrote two torn records
            # into every trace). Shown under a trace: the step runs in a
            # made-up module that `_trace_one` traces, which records nothing.
            tree, done = Path(td, "tree"), Path(td, "done")
            Path(tree, "tests", "_hermetic").mkdir(parents=True)
            Path(tree, "tests", "_hermetic", "__init__.py").write_text("")
            head = f"import os, subprocess, sys, time\nsys.path.insert(0, {str(code)!r})\n"
            (code / "grandchild.py").write_text(head + "import mt_probe\nmt_probe.g()\n")
            (code / "orphan.py").write_text(
                head + "parent = int(sys.argv[1])\nt0 = time.time()\n"
                "while os.getppid() == parent and time.time() - t0 < 20:\n    time.sleep(0.02)\n"
                "import mt_probe\nmt_probe.f(1)\n"
                f"subprocess.run([sys.executable, '-I', {str(code / 'grandchild.py')!r}], env={{}}, "
                "check=True)\n"
                f"open({str(done)!r} + '.part', 'w').write('ok')\n"
                f"os.replace({str(done)!r} + '.part', {str(done)!r})\n")
            (code / "launch.py").write_text(
                head + f"subprocess.Popen([sys.executable, '-I', {str(code / 'orphan.py')!r}, "
                "str(os.getpid())], env={}, start_new_session=True)\n")
            Path(tree, "tests", "test_untraced.py").write_text(
                "import os\nimport subprocess\nimport sys\nimport time\nimport unittest\n\n\n"
                "class T(unittest.TestCase):\n\n    def test_an_orphan_records_nothing(self):\n"
                f"        subprocess.run([sys.executable, '-I', {str(code / 'launch.py')!r}], "
                "check=True)\n"
                "        for _ in range(1500):\n"
                f"            if os.path.exists({str(done)!r}):\n                break\n"
                "            time.sleep(0.02)\n"
                f"        self.assertEqual(open({str(done)!r}).read(), 'ok')\n")
            nested = Path(td, "nested")
            with mock.patch.object(self.m, "PY", sys.executable), \
                    mock.patch.object(self.m, "TEST_CWD", str(tree / "tests")):
                rec = self.m._trace_one("test_untraced", (self.PROBE,), str(nested))
            self.assertEqual({k: rec[k] for k in ("rc", "lines", "unflushed", "torn")},
                             {"rc": 0, "lines": {}, "unflushed": 0, "torn": 0})
            self.assertEqual(sorted(p.name for p in nested.iterdir()), [])
            self.assertEqual(len(list(out.glob("*.lines"))), 2)
            # Nor anywhere else: no record of any process outside the first run's folder.
            self.assertEqual(sorted(str(p.relative_to(td)) for p in Path(td).rglob("*")
                                    if p.suffix in (".started", ".lines", ".done")
                                    and out not in p.parents), [])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "an environment is read from /proc")
    def test_a_process_that_cannot_tell_its_module_is_counted(self):
        # Review G3: a process that found no MUTATION_TRACE_OUT recorded nothing,
        # silently. One that cleared os.environ before the import still finds
        # its own first environment; a child with a cleared environment whose
        # parent has exited finds none, and records into the trace's lost
        # folder; one that ends by os._exit is counted as unflushed, and keeps
        # the lines it ran (TJ-5841: they are written through).
        with tempfile.TemporaryDirectory() as td:
            code, out, lost = Path(td, "code"), Path(td, "out"), Path(td, "lost")
            for d in (code, out, lost):
                d.mkdir()
            src = "def f(x):\n    return x < 3\n"
            (code / "mt_probe.py").write_text(self.m.instrument_source(src, self.PROBE,
                                                                       str(lost)))
            head = f"import os, sys, time\nsys.path.insert(0, {str(code)!r})\n"
            (code / "cleared.py").write_text(head + "os.environ.clear()\nimport mt_probe\n"
                                             "mt_probe.f(1)\n")
            (code / "exits.py").write_text(head + "import mt_probe\nmt_probe.f(1)\n"
                                           "os._exit(0)\n")
            (code / "orphan.py").write_text(
                head + "parent = int(sys.argv[1])\nt0 = time.time()\n"
                "while os.getppid() == parent and time.time() - t0 < 20:\n"
                "    time.sleep(0.02)\nimport mt_probe\nmt_probe.f(1)\n")
            (code / "parent.py").write_text(
                head + "import subprocess\n"
                f"child = subprocess.Popen([sys.executable, '-I', {str(code / 'orphan.py')!r}, "
                "str(os.getpid())], env={}, start_new_session=True)\n"
                f"open({str(Path(td, 'child.pid'))!r}, 'w').write(str(child.pid))\n")
            env = dict(os.environ, MUTATION_TRACE_OUT=str(out))
            for script in ("cleared.py", "exits.py", "parent.py"):
                r = subprocess.run([sys.executable, "-I", str(code / script)], env=env,
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
            pid = Path(td, "child.pid").read_text()
            for _ in range(1000):
                if (lost / (pid + ".done")).exists():
                    break
                time.sleep(0.02)
            self.assertEqual(self.m._records(str(out), {self.PROBE}),
                             ({self.PROBE: {2}}, 1, 0))         # ended by os._exit, counted
            self.assertEqual(len(list(out.glob("*.lines"))), 2)  # cleared.py's and exits.py's
            self.assertEqual(sorted(p.name for p in lost.iterdir()),
                             [pid + ".done", pid + ".lines", pid + ".started"])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "a child's ancestors are read from /proc")
    def test_a_process_killed_after_its_lines_keeps_them(self):
        # TJ-5841: a process killed by SIGKILL wrote no `.done` and, before
        # write-through, lost the lines it had not flushed; a run with one in
        # A or B was refused. Each line is written as it is reached, before
        # it runs: the killed process keeps them all, and is counted, not
        # refused. A forked child inherits the lines its parent reached
        # (written by the parent before the fork) and writes only its own.
        with tempfile.TemporaryDirectory() as td:
            code, out = Path(td, "code"), Path(td, "out")
            for d in (code, out):
                d.mkdir()
            (code / "mt_probe.py").write_text(self.m.instrument_source(self.PROBE_SRC,
                                                                       self.PROBE))
            (code / "killed.py").write_text(
                f"import os, sys, time\nsys.path.insert(0, {str(code)!r})\nimport mt_probe\n"
                "mt_probe.f(1)\npid = os.fork()\nif pid == 0:\n"
                "    mt_probe.f(1)\n    mt_probe.g()\n    os._exit(0)\n"
                "os.waitpid(pid, 0)\nmt_probe.h()\nprint('ready', flush=True)\n"
                "time.sleep(60)\n")
            p = subprocess.Popen([sys.executable, "-I", str(code / "killed.py")],
                                 env=dict(os.environ, MUTATION_TRACE_OUT=str(out)),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                ready = p.stdout.readline() if p.stdout else ""
            finally:
                p.kill()
                _out, err = p.communicate()
            self.assertEqual((ready, p.returncode), ("ready\n", -signal.SIGKILL), err)
            self.assertEqual(self.m._records(str(out), {self.PROBE}),
                             ({self.PROBE: {2, 6, 10}}, 1, 0))
            # The child's record holds g's line alone: f's was its parent's.
            by_pid = {q.stem: {ln for _r, ln in self.m._record_lines(q.read_bytes(),
                                                                     {self.PROBE})[0]}
                      for q in out.glob("*.lines")}
            self.assertEqual(by_pid.pop(str(p.pid)), {2, 10})
            self.assertEqual(list(by_pid.values()), [{6}])
            self.assertEqual(sorted(q.name for q in out.glob(f"{p.pid}.*")),
                             [f"{p.pid}.lines", f"{p.pid}.started"])    # no .done

    def test_lines_run_in_a_copy_of_the_tree_land_under_the_files_name(self):
        # TJ-5841's review, P1-1: a test that copies the tree during the trace
        # (test_views_ab, the atomic writers' test) ran the parser from the
        # copy, whose instrument recorded the copy's path; the reader kept
        # only the tree's names, so the lines were dropped, silently, and the
        # module was in no set. Each row now names the file by the name baked
        # into its instrument: the module's lines land under it, and it is in
        # its set. A row that names no traced file makes its record torn.
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td, "tree")
            for d in ("src", "tests/_hermetic"):
                Path(tree, d).mkdir(parents=True)
            Path(tree, "tests/_hermetic/__init__.py").write_text("")
            Path(tree, self.PROBE).write_text(self.m.instrument_source(
                self.PROBE_SRC, self.PROBE, str(Path(td, "lost"))))
            Path(tree, "tests/test_copy_probe.py").write_text(
                "import os\nimport shutil\nimport subprocess\nimport sys\nimport tempfile\n"
                "import unittest\n\n\nclass T(unittest.TestCase):\n\n"
                "    def test_a_copy_runs_the_parser(self):\n"
                "        with tempfile.TemporaryDirectory() as cp:\n"
                f"            shutil.copytree({str(tree / 'src')!r}, os.path.join(cp, 'src'))\n"
                "            r = subprocess.run([sys.executable, '-c', 'import mt_probe; "
                "mt_probe.g()'], env=dict(os.environ, PYTHONPATH=os.path.join(cp, 'src')))\n"
                "            self.assertEqual(r.returncode, 0)\n")
            out = str(Path(td, "out"))
            with mock.patch.object(self.m, "PY", sys.executable), \
                    mock.patch.object(self.m, "TEST_CWD", str(tree / "tests")):
                rec = self.m._trace_one("test_copy_probe", (self.PROBE,), out)
            self.assertEqual({k: rec[k] for k in ("rc", "lines", "unflushed", "torn")},
                             {"rc": 0, "lines": {self.PROBE: [6]}, "unflushed": 0, "torn": 0})
            self.assertEqual(self.m.parser_sets({"test_copy_probe": rec}, {self.PROBE: {6}}),
                             (["test_copy_probe"], [], [], []))
            # A row whose file is no traced file's: torn, never dropped silently.
            Path(out, "77.lines").write_bytes(b'["src/elsewhere.py", 3]\n["src/mt_probe.py", 2]\n')
            self.assertEqual(self.m._records(out, (self.PROBE,)),
                             ({self.PROBE: {2, 6}}, 0, 1))

    @unittest.skipUnless(os.path.isdir("/proc/self"), "a child's ancestors are read from /proc")
    def test_a_function_called_during_its_files_import_is_traced_after(self):
        # TJ-5841's review, P2-1: with another traced file imported first, a
        # function a file calls during its own import was turned off for good
        # (its file was not traced yet), and a generator a file started
        # before its instrument ran was never traced on resuming. The
        # instrument restarts the events at each later traced file's end (a
        # second and a third here), and starts a code object on PY_RESUME, and
        # on PY_THROW (a generator closed: its `finally`), too.
        a = ("def gen():\n    yield 1\n    yield 2\n\n\ndef gen2():\n    try:\n        yield 1\n"
             "    finally:\n        DONE.append(1)\n\n\nDONE = []\nIT = gen()\nnext(IT)\n"
             "IT2 = gen2()\nnext(IT2)\n")
        b = "def g(x):\n    return x + 1\n\n\nY = g(1)\n"
        files = {"src/mt_a.py": a, "src/mt_b.py": b, "src/mt_c.py": b}
        with tempfile.TemporaryDirectory() as td:
            r, out = self._traced(td, "import mt_a\nimport mt_b\nimport mt_c\nmt_b.g(2)\n"
                                  "mt_c.g(2)\nnext(mt_a.IT)\nmt_a.IT2.close()\n"
                                  "assert mt_a.DONE == [1]\n", files)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines, unflushed, torn = self.m._records(str(out), set(files))
            self.assertEqual((lines.get("src/mt_b.py"), lines.get("src/mt_c.py"), unflushed, torn),
                             ({2}, {2}, 0, 0))
            self.assertTrue({3, 10} <= lines.get("src/mt_a.py", set()), lines)

    @unittest.skipUnless(os.path.isdir("/proc/self"), "a child's ancestors are read from /proc")
    def test_the_instrument_keeps_its_record_whatever_the_traced_code_does(self):
        # TJ-5841 and its review: the record is whole and the traced code's
        # own files untouched when the code patches os.write (before the
        # import: the trace's own write; after: not the trace's), when a
        # write writes part of a row, or is held up in one thread while
        # another runs the line (that thread writes it: a line joins the
        # seen-set only once written), when the code closes the record's
        # descriptor and another file takes its number, and when the process
        # began with stdout closed. The descriptor is never 0, 1 or 2 and
        # never inherited by a program the process runs. A write that fails
        # is never raised into the traced code: the process runs on, writes
        # no more, and leaves PID.torn.
        find = ("[int(n) for n in os.listdir('/proc/self/fd') if os.path.realpath("
                "'/proc/self/fd/' + n).endswith('.lines')]")
        own = ("def own(fd):\n    try:\n        return os.readlink('/proc/self/fd/%d' % fd)"
               ".endswith('.lines')\n    except OSError:\n        return False\n"
               "real = os.write\n")
        cases = {
            "a write fails": (
                own + "failed = []\n\n\ndef flaky(fd, data):\n"
                "    if own(fd) and not failed:\n        failed.append(fd)\n"
                "        raise OSError(28, 'no space left on the device')\n"
                "    return real(fd, data)\n\n\nos.write = flaky\nimport mt_probe\n"
                "mt_probe.f(1)\nmt_probe.g()\nassert failed\n", []),
            "a write held up in one thread while another runs the line": (
                own + "import threading\nimport time\ngate, calls = threading.Event(), []\n\n\n"
                "def slow(fd, data):\n    if own(fd):\n        calls.append(fd)\n"
                "        if len(calls) == 1:\n            gate.wait(30)\n"
                "    return real(fd, data)\n\n\nos.write = slow\nimport mt_probe\n"
                "threading.Thread(target=mt_probe.f, args=(1,), daemon=True).start()\n"
                "t0 = time.time()\nwhile not calls and time.time() - t0 < 20:\n    time.sleep(0.01)\n"
                "assert calls, 'the held write never began'\nmt_probe.f(1)\nos._exit(0)\n", [2]),
            "a write takes 5 bytes at a time": (
                own + "\n\ndef short(fd, data):\n"
                "    return real(fd, data[:5] if own(fd) else data)\n\n\n"
                "os.write = short\nimport mt_probe\nmt_probe.f(1)\nmt_probe.g()\n", [2, 6]),
            "os.write patched after the import": (
                own + "import mt_probe\n\n\ndef broken(fd, data):\n"
                "    raise OSError(5, 'patched')\n\n\nos.write = broken\nmt_probe.f(1)\n"
                "mt_probe.g()\n", [2, 6]),
            "the record's number taken by another file": (
                "import mt_probe\nmt_probe.f(1)\n"
                f"(fd,) = {find}\nassert not os.get_inheritable(fd)\nos.close(fd)\n"
                "other = os.open(os.path.join(os.path.dirname(sys.path[0]), 'other'), "
                "os.O_WRONLY | os.O_CREAT, 0o600)\nassert other == fd, (other, fd)\n"
                "mt_probe.g()\nmt_probe.h()\n", [2, 6, 10]),
            "stdout closed at the start": (
                "os.close(1)\nimport mt_probe\nmt_probe.f(1)\n"
                f"(fd,) = {find}\nassert fd >= 3 and not os.get_inheritable(fd), fd\n"
                "other = os.open(os.path.join(os.path.dirname(sys.path[0]), 'other'), "
                "os.O_WRONLY | os.O_CREAT, 0o600)\nassert other == 1, other\n"
                "os.write(1, b'not a row\\n')\nmt_probe.g()\n", [2, 6])}
        for name, (body, rows) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as td:
                r, out = self._traced(td, body)
                self.assertEqual(r.returncode, 0, r.stderr)
                (record,) = out.glob("*.lines")
                self.assertEqual(record.read_bytes(), b"".join(
                    b'["src/mt_probe.py", %d]\n' % ln for ln in rows))
                self.assertEqual(len(list(out.glob("*.torn"))), int(name == "a write fails"))
                other = Path(td, "other")
                self.assertEqual(other.read_bytes() if other.exists() else b"",
                                 b"not a row\n" if name == "stdout closed at the start" else b"")

    @unittest.skipUnless(os.path.isdir("/proc/self"), "a child's ancestors are read from /proc")
    def test_a_record_the_process_cannot_write_is_marked_torn(self):
        # TJ-5841, the trace of 6a535ddbc: a test runs `tjs` under a file-size
        # limit of 400 bytes (test_a_log_cut_short); the record's write that
        # crossed it raised EFBIG into the traced code (the module failed in
        # every trace) and left a cut row, and one that failed on a row's
        # boundary would have left a record that reads as whole. The process
        # now runs on as it would untraced, stops writing, and leaves an empty
        # PID.torn (else, the mark not made either, PID.started in the lost
        # folder): torn, or lost, either way.
        src = "\n" * 9 + "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(20))
        body = ("import resource\nresource.setrlimit(resource.RLIMIT_FSIZE, ({0}, {0}))\n"
                "import mt_probe\n{1}print(sum(getattr(mt_probe, 'f%d' % i)() for i in range(20)))\n")
        row = len(b'["src/mt_probe.py", 11]\n')
        self.assertEqual(row, 24)                          # every body line has two digits
        for limit, cut in ((5 * row, False), (5 * row + 10, True)):
            with self.subTest(limit=limit), tempfile.TemporaryDirectory() as td:
                r, out = self._traced(td, body.format(limit, ""), {self.PROBE: src})
                self.assertEqual((r.returncode, r.stdout), (0, "190\n"), r.stderr)
                (record,) = out.glob("*.lines")
                self.assertEqual(record.stat().st_size, limit)
                self.assertEqual(self.m._record_lines(record.read_bytes(), {self.PROBE})[1], cut)
                self.assertEqual([p.suffix for p in out.glob(record.stem + ".torn")], [".torn"])
                self.assertEqual(self.m._records(str(out), {self.PROBE}),
                                 ({self.PROBE: {11, 15, 19, 23, 27}}, 0, 1 + cut))
        with tempfile.TemporaryDirectory() as td:
            lost = Path(td, "lost")
            lost.mkdir()
            shut = ("mt_probe.f0()\nos.chmod(os.environ['MUTATION_TRACE_OUT'], 0o500)\n")
            r, out = self._traced(td, body.format(5 * row, shut), {self.PROBE: src}, lost=str(lost))
            out.chmod(0o700)
            self.assertEqual((r.returncode, r.stdout), (0, "190\n"), r.stderr)
            self.assertEqual(list(out.glob("*.torn")), [])
            self.assertEqual([p.suffix for p in lost.iterdir()], [".started"])
        # A limit under the 2 bytes of PID.started: the process cannot say it
        # started, runs untraced, and counts as lost.
        with tempfile.TemporaryDirectory() as td:
            lost = Path(td, "lost")
            lost.mkdir()
            r, out = self._traced(td, body.format(1, ""), {self.PROBE: src}, lost=str(lost))
            self.assertEqual((r.returncode, r.stdout), (0, "190\n"), r.stderr)
            self.assertEqual(list(out.iterdir()), [])
            self.assertEqual([p.suffix for p in lost.iterdir()], [".started"])
        # Nor in the lost folder: the import says so, loudly.
        with tempfile.TemporaryDirectory() as td:
            lost = Path(td, "lost")
            lost.mkdir()
            lost.chmod(0o500)
            r, out = self._traced(td, body.format(1, "").replace(
                "import mt_probe\n", "try:\n    import mt_probe\nexcept OSError as e:\n"
                "    print('raised', e.errno)\n    raise SystemExit(0)\n"),
                {self.PROBE: src}, lost=str(lost))
            lost.chmod(0o700)
            self.assertEqual((r.returncode, r.stdout), (0, "raised 27\n"), r.stderr)
            self.assertEqual(list(lost.iterdir()), [])
        # No descriptor left at the first traced line (RLIMIT_NOFILE): the mark
        # is a hard link, which needs none; the process runs on, marked torn.
        with tempfile.TemporaryDirectory() as td:
            r, out = self._traced(td, "import resource\nimport mt_probe\nfree = os.dup(0)\n"
                                  "os.close(free)\n_soft, hard = resource.getrlimit("
                                  "resource.RLIMIT_NOFILE)\nresource.setrlimit("
                                  "resource.RLIMIT_NOFILE, (free, hard))\n"
                                  "print(sum(getattr(mt_probe, 'f%d' % i)() for i in range(20)))\n",
                                  {self.PROBE: src})
            self.assertEqual((r.returncode, r.stdout), (0, "190\n"), r.stderr)
            self.assertEqual(len(list(out.glob("*.torn"))), 1)
            lines, _unflushed, torn = self.m._records(str(out), {self.PROBE})
            self.assertEqual((lines, torn), ({}, 1))
        # Neither folder takes a mark: what the process runs cannot be
        # recorded or said, so the write's error is raised into the traced
        # code, at each line, as it was before the marks.
        with tempfile.TemporaryDirectory() as td:
            lost = Path(td, "lost")
            lost.mkdir()
            r, out = self._traced(
                td, "import mt_probe\nfor d in (os.environ['MUTATION_TRACE_OUT'], LOST):\n"
                "    os.chmod(d, 0o500)\nfor f in (mt_probe.f0, mt_probe.f1):\n    try:\n"
                "        f()\n        print('ran')\n    except OSError as e:\n"
                "        print('raised', e.errno)\n".replace("LOST", repr(str(lost))),
                {self.PROBE: src}, lost=str(lost))
            for d in (out, lost):
                d.chmod(0o700)
            self.assertEqual((r.returncode, r.stdout), (0, "raised 13\nraised 13\n"), r.stderr)
            self.assertEqual(self.m._records(str(out), {self.PROBE})[0], {})
            self.assertEqual(list(lost.iterdir()), [])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "a child's ancestors are read from /proc")
    def test_a_process_with_no_free_tool_id_is_lost_and_atexit_lines_are_kept(self):
        # TJ-5841's review, P3-1 and P3-3: a process where every tool id the
        # trace may take is another monitor's cannot be traced; it is counted
        # as lost, never read as clean. The instrument's end leaves the
        # events on: a function an atexit handler that runs after it calls
        # is recorded.
        with tempfile.TemporaryDirectory() as td:
            lost = Path(td, "lost")
            lost.mkdir()
            r, out = self._traced(td, "for t in (3, 4, 5):\n"
                                  "    sys.monitoring.use_tool_id(t, 'another monitor')\n"
                                  "import mt_probe\nmt_probe.f(1)\n", lost=str(lost))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(list(out.iterdir()), [])
            self.assertEqual([p.suffix for p in lost.iterdir()], [".started"])
        # Nor can the lost folder take it: the import says so, loudly.
        with tempfile.TemporaryDirectory() as td:
            lost = Path(td, "lost")
            lost.mkdir()
            lost.chmod(0o500)
            r, out = self._traced(td, "for t in (3, 4, 5):\n"
                                  "    sys.monitoring.use_tool_id(t, 'another monitor')\n"
                                  "try:\n    import mt_probe\nexcept OSError as e:\n"
                                  "    print('raised', e.errno)\n", lost=str(lost))
            lost.chmod(0o700)
            self.assertEqual((r.returncode, r.stdout), (0, "raised 13\n"), r.stderr)
            self.assertEqual(list(lost.iterdir()), [])
        with tempfile.TemporaryDirectory() as td:
            r, out = self._traced(td, "import atexit\n"
                                  "atexit.register(lambda: sys.modules['mt_probe'].g())\n"
                                  "import mt_probe\nmt_probe.f(1)\n")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.m._records(str(out), {self.PROBE}),
                             ({self.PROBE: {2, 6}}, 0, 0))

    def test_a_torn_record_is_counted_and_its_good_lines_kept(self):
        # TJ-5841: a record whose last write was cut short (no newline at its
        # end), that holds a line that is no [file, line] pair or names no
        # traced file, or that cannot be read, is torn: counted apart, its
        # other lines kept, none dropped silently.
        known = {"src/a.py", "src/b.py"}
        whole = b'["src/a.py", 3]\n["src/a.py", 7]\n'
        self.assertEqual(self.m._record_lines(whole, known),
                         ([("src/a.py", 3), ("src/a.py", 7)], False))
        self.assertEqual(self.m._record_lines(b"", known), ([], False))
        for torn, kept in ((whole + b'["src/a.py", 1', 2),           # the last write cut short
                           (whole[:-1], 1),                          # its newline missing
                           (b'["src/a.py", 3]\n{"src/a.py": 4}\n', 1),  # no pair
                           (b'["src/a.py", 3]\n7\n', 1),             # no pair either
                           (b'["src/a.py", 3]\n["src/a.py", "4"]\n', 1),
                           (b'["src/a.py", 3]\n["src/a.py", true]\n', 1),
                           (b'["src/a.py", 3]\n["src/a.py", 0]\n', 1),
                           (b'["src/a.py", 3]\n["/x/src/a.py", 4]\n', 1),  # no traced file
                           (b'["src/a.py", 3]\n[["src/a.py"], 4]\n', 1),   # a list for a name
                           (b'["src/a.py", 3]\n[{"src/a.py": 1}, 4]\n', 1),
                           (b'["src/a.py", 3]\n"ab"\n', 1),
                           (b'["src/a.py", 3]\n\xff\n', 1)):
            got, cut = self.m._record_lines(torn, known)
            self.assertTrue(cut, torn)
            self.assertEqual(len(got), kept, torn)
        with tempfile.TemporaryDirectory() as td:
            Path(td, "11.lines").write_bytes(whole)
            Path(td, "12.lines").write_bytes(b'["src/b.py", 5]\n["src/b.py", 9')
            Path(td, "12.started").write_text("{}")
            Path(td, "13.lines").write_bytes(b'["src/b.py", 6]\n')
            Path(td, "13.started").write_text("{}")
            Path(td, "13.done").write_text("{}")
            self.assertEqual(self.m._records(td, known),
                             ({"src/a.py": {3, 7}, "src/b.py": {5, 6}}, 1, 1))
            Path(td, "14.lines").mkdir()                    # cannot be read: torn too
            self.assertEqual(self.m._records(td, known)[2], 2)
            Path(td, "15.torn").write_bytes(b"")             # a process that stopped writing
            self.assertEqual(self.m._records(td, known)[2], 3)

    def test_a_modules_trace_says_what_its_records_say(self):
        # _trace_one: the lines of the traced files, the processes that did
        # not end, the torn records, as `_records` reads them.
        def run_set(cmd, timeout, env=None, root=None, reap=False, output=None):
            self.assertEqual((cmd[-1], reap), ("test_m", True))
            out = env["MUTATION_TRACE_OUT"]
            Path(out, "1.lines").write_bytes(b'["src/a.py", 4]\n')
            Path(out, "1.started").write_text("{}")
            Path(out, "2.lines").write_bytes(b'["src/a.py", 5]\n["src/a.py", 6')
            return 0
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(self.m, "_run_set", run_set):
            rec = self.m._trace_one("test_m", ("src/a.py", "src/b.py"), str(Path(td, "out")))
        self.assertEqual({k: rec[k] for k in ("rc", "lines", "unflushed", "torn")},
                         {"rc": 0, "lines": {"src/a.py": [4, 5]}, "unflushed": 1, "torn": 1})

    def test_a_set_the_trace_ran_leaves_no_process_behind(self):
        # TJ-5841's review, P2-3: a process a module left running after it
        # ended would go on writing lines the trace no longer reads, and its
        # missing `.done` is only said: the trace ends the set's group before
        # it reads the records (`reap`). A set of a mutant run is left as it
        # was.
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td, "pid")
            cmd = [sys.executable, "-c",
                   "import subprocess, sys\n"
                   "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                   f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"]
            for reap in (True, False):
                pid_file.unlink(missing_ok=True)
                self.assertEqual(self.m._run_set(cmd, 30, reap=reap), 0)
                pid = int(pid_file.read_text())
                try:                    # gone when the set returns: the group is waited for
                    os.kill(pid, 0)
                    alive = True
                except ProcessLookupError:
                    alive = False
                if alive:
                    os.kill(pid, signal.SIGKILL)
                self.assertEqual(alive, not reap, reap)

    def test_the_trace_fingerprint_holds_the_instrument(self):
        # A saved trace is reused only while its fingerprint is the tree's:
        # the instrument and the shape of its records are part of it, so a
        # trace made by another instrument (before write-through, TJ-5841) is
        # traced again.
        with tempfile.TemporaryDirectory() as td:
            Path(td, "src").mkdir()
            Path(td, "src", "a.py").write_text("A = 1\n")
            with mock.patch.object(self.m, "REPO", td):
                before = self.m._fingerprint()
                self.assertEqual(self.m._fingerprint(), before)
                with mock.patch.object(self.m, "_INSTRUMENT", self.m._INSTRUMENT + "\n"):
                    self.assertNotEqual(self.m._fingerprint(), before)
                with mock.patch.object(self.m, "TRACE_FORMAT", self.m.TRACE_FORMAT + "+"):
                    self.assertNotEqual(self.m._fingerprint(), before)

    # A made-up target of three functions: f's site on line 2, g's on line 6,
    # h with none (line 10, a body line a B module can run outside every cut).
    FAKE = ("def f(x):\n    return x < 3\n\n\ndef g(x):\n    return x > 1\n\n\n"
            "def h():\n    pass\n")

    def _planted(self, lines, fails, aside=(), unflushed=(), lost=0, shard=(0, 1), torn=(),
                 no_record=False, failing=()):
        """parser_main on FAKE (a sample of 2: one site of f, one of g) with a
        trace whose modules ran `lines`, a set's run (`_run_modules`, its
        modules in order, stopping at the first failure) failing a module when
        `fails(module, mutant)` is true (mutant 'f', 'g' or None: unmutated),
        running out when it is "timeout", the control setting `aside` aside,
        the trace's `unflushed` modules, `lost` processes and modules with
        a `torn` record, the modules `failing` in the trace, `no_record` the
        switch: (stdout, the report ('' when
        the run was refused before it wrote one), the modules of each run, the
        record or None, the control's calls)."""
        with tempfile.TemporaryDirectory() as td:
            rel = "src/fake.py"
            Path(td, "src").mkdir()
            Path(td, rel).write_text(self.FAKE)
            trace = {mod: {"rc": int(mod in failing),
                           "seconds": 40.0 if mod.startswith("b_") else 1.0,
                           "lines": {rel: hit}, "unflushed": int(mod in unflushed),
                           "torn": int(mod in torn)}
                     for mod, hit in lines.items()}
            runs, controls = [], []

            def run_modules(mods, limit, root=None):
                self.assertEqual(root, td)
                text = Path(td, rel).read_text()
                mutant = ("f" if "x < 3" not in text else "g" if "x > 1" not in text
                          else None)
                runs.append((tuple(mods), mutant))
                for m in mods:
                    got = fails(m, mutant)
                    if got == "crash":
                        raise self.m.CopyCrashed("signal 9")
                    if got:
                        return ("timeout" if got == "timeout" else "fail"), m
                return "pass", ""

            def control(rels, a, b, c, jobs=1, root=None):
                controls.append((list(a), list(b), list(c)))
                return ([m for m in aside if m in a + b + c],
                        dict.fromkeys(["A", "C", *b], 1.0))
            said = io.StringIO()
            with mock.patch.object(self.m, "REPO", td), \
                    mock.patch.object(self.m, "REPORT", str(Path(td, "report.txt"))), \
                    mock.patch.dict(self.m.PARSER_TARGETS, {"fake": (rel,)}), \
                    mock.patch.dict(self.m.TRACE_LOSSES, {"lost": lost,
                                                          "unflushed": len(unflushed),
                                                          "torn": len(torn)}), \
                    mock.patch.dict(self.m.TRACE_MADE, {"jobs": 2, "sha256": "e" * 64}), \
                    mock.patch.object(self.m, "record_commit",
                                      lambda _c=None: ("abc1234", "f" * 40, "")), \
                    mock.patch.object(self.m, "load_trace", lambda *a, **k: trace), \
                    mock.patch.object(self.m, "install_restore_handlers", lambda: None), \
                    mock.patch.object(self.m, "_check_imports_here", lambda root=None: None), \
                    mock.patch.object(self.m, "make_copies", lambda n: [td] * n), \
                    mock.patch.object(self.m, "_make_copy", lambda dest: dest), \
                    mock.patch.object(self.m, "control_run", control), \
                    mock.patch.object(self.m, "_run_modules", run_modules), \
                    contextlib.redirect_stdout(said):
                try:
                    self.m.parser_main("fake", 2, 0, shard=shard, no_record=no_record)
                except SystemExit as e:
                    self.assertEqual(e.code, 2)
            out = said.getvalue()
            self.assertEqual(Path(td, rel).read_text(), self.FAKE)
            record = None
            if "survivors to equivalent): " in out:
                record = json.loads(out.split("survivors to equivalent): ", 1)[1]
                                    .splitlines()[0])
            report = Path(td, "report.txt")
            return out, report.read_text() if report.exists() else "", runs, record, controls

    LINES = {"a_near": [2], "a_far": [6], "b_slow": [2], "b_far": [6], "b_idle": [10],
             "test_golden_views": [2, 6, 10]}

    def test_a_killer_the_cut_misses_is_found_and_counted(self):
        # TJ-4333: set A is cut per mutant as B is, so the trace decides the
        # work; a mutant that passes its cuts is confirmed against the rest of
        # A before it is called a survivor. A killer planted outside the cut
        # (its trace says it never ran the mutated line) kills f's mutant
        # there: a cut miss, not a kill or a survivor. With a cut miss in the
        # run, g's survivor runs against the rest of B too (review of 5b), the
        # B module no cut held first run alone unmutated, and b_slow, outside
        # g's cut, kills it. Each kill is confirmed (5d, review H1): the module
        # that failed fails again alone with the mutant, and passes alone
        # without; the report names it.
        out, report, runs, record, controls = self._planted(
            self.LINES, lambda m, mutant: (m, mutant) in {("a_far", "f"), ("b_slow", "g")})
        self.assertEqual(runs, [
            (("a_near",), "f"), (("b_slow",), "f"), (("test_golden_views",), "f"),
            (("a_far",), "f"), (("a_far",), "f"), (("a_far",), None),  # the kill, confirmed
            (("a_far",), "g"), (("b_far",), "g"), (("test_golden_views",), "g"),
            (("a_near",), "g"),                                     # g survives A, B, C
            (("b_idle", "b_slow"), "g"),                            # longest first, by name
            (("b_slow",), "g"), (("b_slow",), None)])
        self.assertEqual(controls[1:], [([], ["b_idle"], [])])
        self.assertIn("killed by A (outside its cut): a_far", out)
        self.assertIn("killed by B (outside its cut): b_slow", out)
        self.assertIn("1 cut miss(es): the 1 survivor(s) run against the rest of B too", report)
        self.assertEqual({k: record[k] for k in ("sampled", "killed", "cut_misses", "survived",
                                                  "tree", "set_aside", "flagged")},
                         {"sampled": 2, "killed": 0, "cut_misses": 2, "survived": 0,
                          "tree": "f" * 40, "set_aside": [], "flagged": []})
        self.assertIn("cut misses (killed outside the cut: the trace missed the killer): 2",
                      report)

    def test_a_kill_counts_only_once_its_set_passes_unmutated(self):
        # Review of 5b: the control ran B's modules alone and each set once; a
        # set that fails together, or a flaky module, killed a mutant it did not
        # catch. a_near fails whatever the file holds: no kill. Since 5e
        # (TJ-4370) it is set aside for each mutant, named, and the judgement
        # goes on: both survive, flagged (it was set aside for each), and the
        # run is recorded; it is set aside per mutant, not for the whole run
        # (TJ-4432).
        out, report, runs, record, _c = self._planted(
            self.LINES, lambda m, mutant: m == "a_near")
        self.assertEqual(runs[:3], [(("a_near",), "f"), (("a_near",), "f"),
                                    (("a_near",), None)])
        self.assertIn("f: survived (A: 1 of 2, B: 1 of 3); set aside for it (failed, "
                      "unconfirmed): a_near", report)
        self.assertIn("unconfirmed (a set ran out before it named a module: no record): 0",
                      report)
        self.assertEqual({k: record[k] for k in ("killed", "survived", "set_aside",
                                                  "set_aside_per_mutant", "flagged")},
                         {"killed": 0, "survived": 2, "set_aside": [],
                          "set_aside_per_mutant": ["a_near"],
                          "flagged": ["src/fake.py:2", "src/fake.py:6"]})
        self.assertIn("src/fake.py:2 [cmp] (flagged: a_near set aside for it)", report)
        self.assertIn("src/fake.py:6 [cmp] (flagged: a_near set aside for it)", report)

    def test_a_module_that_fails_every_other_run_kills_nothing(self):
        # Review H1: a module failing on alternate runs passed the control,
        # failed under the mutant and passed the one unmutated rerun: "killed
        # by B". The module that failed must fail again alone with the mutant
        # before the unmutated rerun counts; here it passes: unconfirmed.
        ran = []

        def alternating(m, mutant):
            if m != "a_near":
                return False
            ran.append(mutant)
            return len(ran) % 2 == 1                # fails on its odd runs
        out, report, runs, record, _c = self._planted(self.LINES, alternating)
        self.assertEqual(runs[:2], [(("a_near",), "f"), (("a_near",), "f")])
        self.assertNotIn(None, ran)                # never rerun unmutated: no kill to confirm
        self.assertIn("set aside for it (failed, unconfirmed): a_near", out)
        self.assertNotIn("killed", report.split("\nkilled: ")[0])
        self.assertEqual((record["killed"], record["survived"], record["set_aside_per_mutant"]),
                         (0, 2, ["a_near"]))

    def test_a_module_that_fails_once_is_set_aside_and_the_set_goes_on(self):
        # Recheck of 5d, J1 (TJ-4370): the first module of f's cut failed once
        # (a flaky or order-dependent module), and judge returned "unconfirmed"
        # at it: the module after it, which kills f's mutant, never ran, and the
        # whole run went unrecorded. The module is set aside for that mutant
        # and named; the rest of the set runs; the kill counts.
        failed = []

        def fails(m, mutant):
            if m == "a_near" and not failed:
                failed.append(mutant)
                return True                         # its first run only
            return (m, mutant) == ("a_two", "f")
        lines = dict(self.LINES, a_two=[2])
        out, report, runs, record, _c = self._planted(lines, fails)
        self.assertEqual(runs[:5], [(("a_near", "a_two"), "f"), (("a_near",), "f"),
                                    (("a_two",), "f"), (("a_two",), "f"), (("a_two",), None)])
        self.assertIn("f: killed by A: a_two (A: 2 of 3, B: 1 of 3); set aside for it "
                      "(failed, unconfirmed): a_near", report)
        self.assertIsNotNone(record, out)
        self.assertEqual({k: record[k] for k in ("killed", "survived", "set_aside_per_mutant",
                                                  "flagged")},
                         {"killed": 1, "survived": 1, "set_aside_per_mutant": ["a_near"],
                          "flagged": []})

    def test_a_module_set_aside_for_one_mutant_flags_only_that_one(self):
        # Recheck of 5e, K3 (TJ-4432): a module set aside for one mutant (it
        # failed once, under f) joined the run's set_aside, and flagged g's
        # survivor too, whose line it reaches, though it ran and passed for g.
        # It flags f alone, and the record keeps it apart from the modules set
        # aside for the whole run.
        failed = []

        def fails(m, mutant):
            if m == "a_both" and not failed:
                failed.append(mutant)
                return True                         # its first run only, under f
            return False
        out, report, runs, record, _c = self._planted(dict(self.LINES, a_both=[2, 6]), fails)
        self.assertEqual(runs[:2], [(("a_both", "a_near"), "f"), (("a_both",), "f")])
        self.assertIn((("a_both", "a_far"), "g"), runs)        # it ran for g, and passed
        self.assertEqual({k: record[k] for k in ("survived", "set_aside", "set_aside_per_mutant",
                                                  "flagged")},
                         {"survived": 2, "set_aside": [], "set_aside_per_mutant": ["a_both"],
                          "flagged": ["src/fake.py:2"]})
        self.assertIn("src/fake.py:6 [cmp]\n", report)                # g: not flagged

    def test_a_module_that_runs_out_unmutated_too_is_set_aside_and_said(self):
        # Review H4: a module that ran out under a mutant was a kill ("timeout")
        # without a rerun. It is rerun alone unmutated: passing there, the
        # mutant ran it out; running out there too, it is set aside for that
        # mutant, named in its line and the record, and its set goes on.
        out, report, runs, record, _c = self._planted(
            self.LINES, lambda m, mutant: "timeout" if m == "b_slow" else False)
        self.assertEqual(runs[:4], [(("a_near",), "f"), (("b_slow",), "f"),
                                    (("b_slow",), None), (("test_golden_views",), "f")])
        self.assertIn("survived (A: 1 of 2, B: 1 of 3); set aside for it (ran out unmutated "
                      "too): b_slow", report)
        self.assertEqual((record["set_aside"], record["set_aside_per_mutant"]), ([], ["b_slow"]))
        self.assertEqual(record["flagged"], ["src/fake.py:2"])     # b_slow ran f's line
        self.assertEqual((record["timeouts"], record["survived"]), (0, 2))
        out, report, runs, record, _c = self._planted(
            self.LINES, lambda m, mutant: "timeout" if (m, mutant) == ("b_slow", "f")
            else False)
        self.assertIn("timeout by B: b_slow", report)
        self.assertEqual(runs[2], (("b_slow",), None))             # passes unmutated
        self.assertEqual((record["timeouts"], record["set_aside"]), (1, []))

    def test_a_mutant_whose_copy_is_killed_each_time_is_not_counted(self):
        # 5d: a set's process killed from outside (the OOM killer, a kill) is
        # no verdict of the mutant's: its copy is made again and the mutant
        # run again, twice; then it is "crashed", counted apart, and the run
        # is not recorded.
        out, report, runs, record, _c = self._planted(
            self.LINES, lambda m, mutant: "crash" if mutant == "g" else False)
        self.assertEqual(runs.count((("a_far",), "g")), 3)
        self.assertEqual(out.count("the copy is made again, and the mutant run again"), 2)
        self.assertIn("g: crashed by signal 9, 3 times (A: 1 of 2", report)
        self.assertIn("crashed (the copy was killed from outside 3 times: not counted, no "
                      "record): 1", report)
        self.assertIsNone(record)
        self.assertIn("no record: 1 mutant(s) crashed", out)

    def test_a_trace_that_lost_lines_of_a_cut_module_is_not_recorded(self):
        # Review H3: the trace's lost and unflushed processes were printed, not
        # recorded, and did not block a record. The record carries them and
        # the torn records; a process that could not tell its module refuses
        # the run before any mutant runs (TJ-5841's review, P2-2), unless
        # --no-record. A process that ended before its last record lost
        # nothing since its lines are written through (TJ-5841): said in the
        # report, counted in the record, not refused.
        def never(_m, _mutant):
            return False
        _o, _r, _runs, record, _c = self._planted(self.LINES, never)
        self.assertEqual((record["lost"], record["unflushed"], record["torn"], record["whole_cut"]),
                         (0, 0, 0, []))
        lines = dict(self.LINES, elsewhere=[])                # in no set
        _o, _r, _runs, record, _c = self._planted(lines, never, unflushed=("elsewhere",))
        self.assertEqual((record["lost"], record["unflushed"]), (0, 1))
        out, report, _runs, record, _c = self._planted(self.LINES, never, unflushed=("b_idle",))
        self.assertEqual((record["lost"], record["unflushed"]), (0, 1))
        said = ("ended a process before its last record in the trace (its lines kept: said, "
                "not refused): b_idle")
        self.assertIn(said, out)
        self.assertIn(said, report)
        self.assertIn("1 ended before their last record (their lines written through: kept), "
                      "0 torn record(s)", report)
        out, report, runs, record, _c = self._planted(self.LINES, never, lost=2)
        self.assertEqual((record, report, runs), (None, "", []))
        self.assertIn("refusing to run: the trace lost 2 process(es)", out)
        out, _r, _runs, record, _c = self._planted(self.LINES, never, lost=2, no_record=True)
        self.assertIn("no record: the trace lost 2 process(es)", out)

    def test_a_module_with_a_torn_record_is_in_every_cut(self):
        # TJ-5841, after the trace of 6a535ddbc: a torn record refused every
        # run, though its module was one the trace already left out. A torn
        # record's lines are not all known, so its module is in every
        # mutant's cut (run for each mutant, named in the record's
        # `whole_cut`), whatever lines it recorded; one set aside for failing
        # the trace flags every survivor. No torn record refuses the run.
        def never(_m, _mutant):
            return False
        lines = dict(self.LINES, elsewhere=[])
        for where in ("b_idle", "a_near", "elsewhere"):         # B, A, and no line recorded
            out, report, runs, record, _c = self._planted(lines, never, torn=(where,))
            self.assertEqual((record["torn"], record["whole_cut"]), (1, [where]), where)
            for mutant in ("f", "g"):
                self.assertTrue(any(where in mods for mods, mu in runs if mu == mutant),
                                (where, mutant, runs))
            self.assertIn("a torn record in the trace (its lines not all known: in every mutant's "
                          f"cut): {where}", report)
        _o, _r, runs, record, _c = self._planted(dict(self.LINES, test_golden_ledgers=[]), never,
                                                 torn=("test_golden_ledgers",))
        self.assertEqual(record["whole_cut"], ["test_golden_ledgers"])      # a golden book: C
        self.assertIn((("test_golden_ledgers", "test_golden_views"), "f"), runs)
        _o, report, runs, record, _c = self._planted(dict(lines, broken=[]), never,
                                                     torn=("broken",), failing=("broken",))
        self.assertIn("src/fake.py:2 [cmp] (flagged: broken in every cut (its record is torn), "
                      "left out of the run)", report)
        self.assertEqual((record["whole_cut"], record["set_aside"], record["survived"]),
                         ([], ["broken"], 2))
        self.assertEqual(record["flagged"], ["src/fake.py:2", "src/fake.py:6"])   # every survivor
        self.assertFalse(any("broken" in mods for mods, _mu in runs))
        # The sets and the cut themselves.
        trace = {"t_a": {"rc": 0, "seconds": 1.0, "lines": {}, "torn": 1},
                 "t_b": {"rc": 0, "seconds": 40.0, "lines": {"src/x.py": [99]}, "torn": 2},
                 "m": {"rc": 0, "seconds": 1.0, "lines": {"src/x.py": [5]}, "torn": 0},
                 "idle": {"rc": 0, "seconds": 1.0, "lines": {}, "torn": 0},
                 "gone": {"rc": 1, "seconds": 1.0, "lines": {}, "torn": 1}}
        self.assertEqual(self.m.parser_sets(trace, {"src/x.py": {5, 6}}),
                         (["m", "t_a"], ["t_b"], [], ["gone"]))
        cut = self.m.cut_to_line
        self.assertEqual(cut(sorted(trace), trace, "src/x.py", 6, 6), ["gone", "t_a", "t_b"])
        self.assertEqual(cut(sorted(trace), trace, "src/x.py", 3, 3, {5, 6}),
                         ["gone", "m", "t_a", "t_b"])

    def test_the_trace_only_report_says_the_losses(self):
        # TJ-5841's review, P2-2: --trace-only printed the sets and no loss;
        # it says the trace's losses, the modules that ended a process early,
        # the modules in every cut for a torn record, and whether a run from
        # the trace would be refused (a lost process alone refuses one).
        trace = {"a_m": {"rc": 0, "seconds": 1.0, "lines": {"src/fake.py": [2]},
                         "unflushed": 1, "torn": 0},
                 "b_m": {"rc": 0, "seconds": 40.0, "lines": {"src/fake.py": [6]},
                         "unflushed": 0, "torn": 1},
                 "f_m": {"rc": 1, "seconds": 1.0, "lines": {}, "unflushed": 0, "torn": 1}}
        with tempfile.TemporaryDirectory() as td:
            Path(td, "src").mkdir()
            Path(td, "src", "fake.py").write_text(self.FAKE)
            for lost in (0, 1):
                said = io.StringIO()
                with mock.patch.object(self.m, "REPO", td), \
                        mock.patch.dict(self.m.PARSER_TARGETS, {"fake": ("src/fake.py",)}), \
                        mock.patch.dict(self.m.TRACE_LOSSES, {"lost": lost, "unflushed": 1,
                                                              "torn": 2}), \
                        mock.patch.dict(self.m.TRACE_MADE, {"jobs": 2, "sha256": "e" * 64}), \
                        mock.patch.object(self.m, "load_trace", lambda *a, **k: trace), \
                        contextlib.redirect_stdout(said):
                    self.m.trace_report("fake", 2)
                out = said.getvalue()
                self.assertIn(f"trace: {lost} process(es) could not tell their test module (their "
                              "lines are in no cut), 1 ended before their last record (their lines "
                              "written through: kept), 2 torn record(s)", out)
                self.assertIn("ended a process before its last record (said, not refused): a_m",
                              out)
                self.assertIn("a torn record (in every mutant's cut): b_m; failed in the trace "
                              "with a torn record (set aside, flags every survivor): f_m", out)
                self.assertEqual("a run from this trace is refused: the trace lost 1 process(es)"
                                 in out, bool(lost), out)
                # b_m, in every cut for its torn record, is not counted for the
                # sites no set's module ran: a_m ran line 2 alone.
                self.assertIn("1 of 2 sites ran in no set's module (the 1 in every cut for a torn "
                              "record not counted: what they ran is not known)", out)

    def test_a_survivor_a_module_left_out_reaches_is_flagged(self):
        # Review of 5b: a survivor whose line a set-aside module ran was never
        # run against that module. The report and the record flag it, and name
        # the modules set aside; no cut miss, so no B pass.
        out, report, runs, record, controls = self._planted(
            self.LINES, lambda m, mutant: False, aside=("b_far",))
        self.assertEqual(len(controls), 1)
        self.assertEqual(record["set_aside"], ["b_far"])
        self.assertEqual(record["flagged"], ["src/fake.py:6"])
        self.assertEqual(record["survived"], 2)
        self.assertIn("set aside (failed in the control): b_far", report)
        self.assertIn("src/fake.py:6 [", report)
        self.assertIn("(flagged: reached by b_far, left out of the run)", report)
        self.assertEqual(report.count("(flagged"), 1)

    # A made-up target of six sites, each its function's body (lines 2 to 22),
    # and the test modules of a tree that runs them: f and g are killed by
    # test_fg, h and k by test_hk (which, under h's mutant, kills its own
    # process the first time MARK is there: a copy killed mid-run), p by the
    # slow test_pq_slow; q's mutant survives.
    SIX = ("def f(x):\n    return x < 3\n\n\ndef g(x):\n    return x > 1\n\n\n"
           "def h(x, y):\n    return x + y\n\n\ndef k(x, y):\n    return x * y\n\n\n"
           "def p(a, b):\n    return a and b\n\n\ndef q(x):\n    return x - 1\n")
    SIX_TESTS = {
        "test_fg": ("    def test_f(self):\n        self.assertEqual((t.f(2), t.f(3)), (True, False))\n"
                    "\n    def test_g(self):\n        self.assertEqual((t.g(1), t.g(2)), (False, True))\n"),
        "test_hk": ("    def test_h(self):\n        if t.h(2, 3) != 5:\n            try:\n"
                    "                os.rename(MARK, MARK + '.taken')\n"
                    "            except OSError:\n                pass\n            else:\n"
                    "                os.kill(os.getpid(), signal.SIGKILL)\n"
                    "        self.assertEqual(t.h(2, 3), 5)\n\n"
                    "    def test_k(self):\n        self.assertEqual(t.k(2, 3), 6)\n"),
        "test_pq_slow": ("    def test_p(self):\n        self.assertIs(t.p(True, False), False)\n\n"
                         "    def test_q_runs(self):\n        t.q(5)\n"),
        "test_golden_views": "    def test_f_runs(self):\n        t.f(1)\n"}

    def test_mutants_in_parallel_copies_report_as_one_at_a_time(self):
        # 5d: --jobs N runs N mutants at once, each in its own copy of the tree,
        # with real test processes. The report and the record are the same for
        # any N; a copy killed mid-run is made again and its mutant run again,
        # never counted; each kill names the module that made it.
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as marks:
            mark = str(Path(marks, "kill-once"))
            rel = "src/six_target.py"
            for d in ("src", "tests/_hermetic"):
                Path(td, d).mkdir(parents=True)
            Path(td, rel).write_text(self.SIX)
            Path(td, "tests/_hermetic/__init__.py").write_text("")
            for mod, body in self.SIX_TESTS.items():
                Path(td, "tests", mod + ".py").write_text(
                    f"import os\nimport signal\nimport unittest\n\nimport six_target as t\n\n"
                    f"MARK = {mark!r}\n\n\nclass T(unittest.TestCase):\n\n{body}")
            ran = {"test_fg": [2, 6], "test_hk": [10, 14], "test_pq_slow": [18, 22],
                   "test_golden_views": [2]}
            trace = {mod: {"rc": 0, "seconds": 40.0 if mod == "test_pq_slow" else 1.0,
                           "lines": {rel: lines}, "unflushed": 0}
                     for mod, lines in ran.items()}

            def run(jobs):
                said = io.StringIO()
                with mock.patch.object(self.m, "REPO", td), \
                        mock.patch.object(self.m, "PY", sys.executable), \
                        mock.patch.object(self.m, "REPORT", str(Path(td, "report.txt"))), \
                        mock.patch.dict(self.m.PARSER_TARGETS, {"six": (rel,)}), \
                        mock.patch.dict(self.m.TRACE_LOSSES, {"lost": 0, "unflushed": 0}), \
                        mock.patch.dict(self.m.TRACE_MADE, {"jobs": 2, "sha256": "e" * 64}), \
                        mock.patch.object(self.m, "record_commit",
                                          lambda _c=None: ("abc1234", "f" * 40, "")), \
                        mock.patch.object(self.m, "load_trace", lambda *a, **k: trace), \
                        mock.patch.object(self.m, "install_restore_handlers", lambda: None), \
                        mock.patch.object(self.m, "_check_imports_here",
                                          lambda root=None: None), \
                        contextlib.redirect_stdout(said):
                    self.m.parser_main("six", 150, 0, jobs=jobs)
                self.assertEqual(Path(td, rel).read_text(), self.SIX)
                out = said.getvalue()
                return (Path(td, "report.txt").read_text(),
                        out.split("survivors to equivalent): ", 1)[1].splitlines()[0], out)
            one, record_one, _out = run(1)
            Path(mark).write_text("")
            three, record_three, out = run(3)
            self.assertFalse(Path(mark).exists())                   # a copy was killed
            self.assertTrue(Path(mark + ".taken").exists())
            self.assertIn("the copy is made again, and the mutant run again", out)
            # The same but for the line that says the jobs (TJ-4373).
            made = "trace eeeeeeeeeeeeeeee made at --jobs 2, the control run at --jobs {}"
            self.assertIn(made.format(1), one)
            self.assertEqual(three, one.replace(made.format(1), made.format(3)))
            self.assertEqual(json.loads(record_three),
                             dict(json.loads(record_one), control_jobs=3))
            verdicts = re.findall(r"\] (\w+): (\w+(?: by [^(]+)?) \(", one)
            self.assertEqual(verdicts, [
                ("f", "killed by A: test_fg"), ("g", "killed by A: test_fg"),
                ("h", "killed by A: test_hk"), ("k", "killed by A: test_hk"),
                ("p", "killed by B: test_pq_slow"), ("q", "survived")])
            self.assertIn("crashed (the copy was killed from outside 3 times: not counted, "
                          "no record): 0", one)
            self.assertEqual(json.loads(record_one)["killed"], 5)
            # The tree itself is never mutated nor run; the copies are removed.
            self.assertEqual(sorted(p.name for p in Path(td).iterdir()),
                             ["report.txt", "src", "tests"])
            self.assertEqual(self.m._COPY_BASES, [])

    def test_the_control_sets_aside_what_fails_unmutated(self):
        # Review F1: a slow module that fails unmutated (a helper broken since
        # the trace) killed every mutant it ran on. The control runs the sets
        # once with the target unparsed and unmutated and sets aside the
        # modules that fail; the file is restored after.
        with tempfile.TemporaryDirectory() as td:
            rel = "src/t.py"
            Path(td, "src").mkdir()
            original = "x = 1  # a comment\n\n\ndef f():\n    return x\n"
            Path(td, rel).write_text(original)
            seen = []

            def passes(mods, limit, root=None):
                seen.append((tuple(mods), Path(td, rel).read_text()))
                return not set(mods) & {"b_broken", "a_broken"}
            with mock.patch.object(self.m, "REPO", td), \
                    mock.patch.object(self.m, "_passes", passes):
                aside, secs = self.m.control_run([rel], ["a_ok", "a_broken"],
                                                 ["b_ok", "b_broken"], ["c_ok"], jobs=2)
                self.assertEqual(aside, ["a_broken", "b_broken"])
                self.assertEqual(set(secs), {"A", "C", "b_ok", "b_broken"})
                self.assertEqual(Path(td, rel).read_text(), original)
                self.assertTrue(all(text == "x = 1\n\ndef f():\n    return x" for _m, text in seen))
                # A set that fails whole though no module fails alone aborts the run.
                said = io.StringIO()
                with mock.patch.object(self.m, "_passes",
                                       lambda mods, limit, root=None: len(mods) == 1), \
                        contextlib.redirect_stdout(said), self.assertRaises(SystemExit):
                    self.m.control_run([rel], ["a1", "a2"], [], [])
                self.assertIn("CONTROL FAILS (set A", said.getvalue())
                self.assertEqual(Path(td, rel).read_text(), original)

    def test_a_record_names_a_commit_only_for_its_own_tree(self):
        # Review F1: the record named HEAD for a tree that was not HEAD's.
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["git", "init", "-q", td], check=True)
            with mock.patch.object(self.m, "REPO", td):
                sha, tree, why = self.m.record_commit()
                self.assertEqual((sha, tree), (None, None))
                self.assertIn("HEAD is no commit of this repository", why)
        sha, tree, why = self.m.record_commit("0" * 40)
        self.assertEqual((sha, why.split(" is ")[0]), (None, "0" * 40))
        if _commit_resolves("HEAD"):
            dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain",
                                    "--untracked-files=all", "--", "src", "tests", "scripts"],
                                   capture_output=True, text=True).stdout.strip()
            ignored = self.m._git_files("--others", "--ignored", "--exclude-standard",
                                        tops=("src", "tests", "scripts"))
            sha, tree, why = self.m.record_commit()
            self.assertEqual(sha is None, bool(dirty or ignored), why)
            if sha:
                self.assertEqual(tree, subprocess.run(
                    ["git", "-C", str(REPO), "rev-parse", "HEAD^{tree}"],
                    capture_output=True, text=True).stdout.strip())
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "mutation_audit.py"),
                            "--parser", "coinbase", "--yes", "--commit", "0" * 40],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("refusing to run: " + "0" * 40 + " is no commit", r.stdout)
        self.assertIn("--no-record", r.stdout)

    def test_a_file_git_ignores_is_part_of_the_tree(self):
        # Review G1: an ignored tests/taxjson.toml or src/.../tmpx/json.py (a
        # `tmp*/` ignore) changed neither the record's check nor the trace's
        # fingerprint; a test reads it all the same. The tools' caches apart.
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["git", "init", "-q", td], check=True)
            Path(td, ".gitignore").write_text("tmp*/\n__pycache__/\n.ruff_cache/\n")
            Path(td, "src", "pkg").mkdir(parents=True)
            Path(td, "src", "pkg", "a.py").write_text("A = 1\n")
            with mock.patch.object(self.m, "REPO", td):
                before = self.m._fingerprint()
                for cache in ("src/pkg/__pycache__/a.cpython-312.pyc", "src/.ruff_cache/x"):
                    Path(td, cache).parent.mkdir(parents=True, exist_ok=True)
                    Path(td, cache).write_text("cache")
                self.assertEqual(self.m._fingerprint(), before)
                Path(td, "src", "pkg", "tmpx").mkdir()
                Path(td, "src", "pkg", "tmpx", "json.py").write_text("planted = 1\n")
                self.assertNotEqual(self.m._fingerprint(), before)
                self.assertEqual(self.m._git_files("--others", "--ignored", "--exclude-standard"),
                                 ["src/pkg/tmpx/json.py"])
        # The record's check refuses it (git's answers made up: no commit here).
        answers = {("rev-parse", "HEAD^{commit}"): "1" * 40, ("rev-parse", "1" * 40 + "^{tree}"):
                   "2" * 40, ("diff",): "", ("ls-files", "--exclude-standard"): "",
                   ("ls-files", "--ignored"): "src/pkg/tmpx/json.py\0tests/.ruff_cache/x\0"}

        def git(argv, **kw):
            for key, said in answers.items():
                if all(k in argv for k in key):
                    if key == ("ls-files", "--exclude-standard") and "--ignored" in argv:
                        continue
                    data = said.encode() if not kw.get("text") else said
                    return subprocess.CompletedProcess(argv, 0, data, b"" if not kw.get("text")
                                                       else "")
            raise AssertionError(argv)
        with mock.patch.object(self.m.subprocess, "run", git):
            sha, tree, why = self.m.record_commit()
            self.assertEqual((sha, tree), (None, None))
            self.assertIn("1 file(s) git ignores below src/, tests/ or scripts/", why)
            self.assertIn("the first src/pkg/tmpx/json.py", why)
            answers[("ls-files", "--ignored")] = "tests/.ruff_cache/x\0"
            self.assertEqual(self.m.record_commit(), ("1" * 10, "2" * 40, ""))

    def test_a_saved_trace_missing_a_candidate_is_traced_again(self):
        # Review G4: a saved trace with the tree's fingerprint but fewer modules
        # than the candidates was used: the modules it lacks were in no set.
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, "trace.json")
            fp = "9" * 64
            path.write_text(json.dumps({"fingerprint": fp, "lost": 0, "jobs": 1,
                                        "modules": {"m1": {"rc": 0, "seconds": 1, "lines": {},
                                                           "torn": 0}}}))
            traced = []

            def trace_target(rels, modules, jobs=1, tails=None):
                traced.append(list(modules))
                return {m: {"rc": 0, "seconds": 1, "lines": {}, "unflushed": 0, "torn": 0}
                        for m in modules}, 3
            said = io.StringIO()
            with mock.patch.object(self.m, "_fingerprint", lambda: fp), \
                    mock.patch.object(self.m, "trace_target", trace_target), \
                    contextlib.redirect_stdout(said):
                with mock.patch.object(self.m, "candidate_modules", lambda: ["m1"]):
                    self.assertEqual(set(self.m.load_trace(path=str(path))), {"m1"})
                    self.assertEqual(traced, [])
                with mock.patch.object(self.m, "candidate_modules", lambda: ["m1", "m2"]):
                    self.assertEqual(set(self.m.load_trace(path=str(path))), {"m1", "m2"})
            self.assertEqual(traced, [["m1", "m2"]])
            self.assertIn("the saved trace holds 1 of the 2 test modules", said.getvalue())
            self.assertEqual(self.m.TRACE_LOSSES["lost"], 3)
            self.assertEqual(json.loads(path.read_text())["lost"], 3)

    def test_a_saved_trace_says_its_torn_records_or_is_traced_again(self):
        # TJ-5841's review, P3-5: the losses of a saved trace are its own,
        # torn records counted; a saved trace whose records hold no torn
        # count (another reader's) is traced again, never read as clean.
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, "trace.json")
            fp = "9" * 64
            rec = {"rc": 0, "seconds": 1, "lines": {}, "unflushed": 1, "torn": 2}
            path.write_text(json.dumps({"fingerprint": fp, "lost": 3, "jobs": 2,
                                        "modules": {"m1": rec, "m2": dict(rec, torn=1)}}))
            traced = []

            def trace_target(rels, modules, jobs=1, tails=None):
                traced.append(list(modules))
                return {m: dict(rec, torn=4) for m in modules}, 0
            with mock.patch.object(self.m, "_fingerprint", lambda: fp), \
                    mock.patch.object(self.m, "trace_target", trace_target), \
                    mock.patch.object(self.m, "candidate_modules", lambda: ["m1", "m2"]), \
                    mock.patch.dict(self.m.TRACE_LOSSES, {"lost": 0, "unflushed": 0, "torn": 0}), \
                    mock.patch.dict(self.m.TRACE_MADE, {"jobs": 0, "sha256": ""}), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.m.load_trace(2, path=str(path))
                self.assertEqual((traced, dict(self.m.TRACE_LOSSES)),
                                 ([], {"lost": 3, "unflushed": 2, "torn": 3}))
                saved = json.loads(path.read_text())
                del saved["modules"]["m2"]["torn"]
                path.write_text(json.dumps(saved))
                self.m.load_trace(2, path=str(path))
                self.assertEqual((traced, dict(self.m.TRACE_LOSSES)),
                                 ([["m1", "m2"]], {"lost": 0, "unflushed": 2, "torn": 8}))

    def test_the_record_says_the_jobs_of_its_trace_and_control(self):
        # Recheck of 5d, J5 (TJ-4373): the trace's seconds (the A/B split, the
        # order a set runs in) and the control's (B's limits) are the
        # machine's under their jobs, so the report is the same for any --jobs
        # only for one saved trace. The saved trace says its jobs; one that
        # does not is traced again; the report and the record say both.
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, "trace.json")
            fp = "9" * 64
            path.write_text(json.dumps({"fingerprint": fp, "lost": 0, "modules": {
                "m1": {"rc": 0, "seconds": 1, "lines": {}, "unflushed": 0, "torn": 0}}}))
            traced = []

            def trace_target(rels, modules, jobs=1, tails=None):
                traced.append(jobs)
                return {m: {"rc": 0, "seconds": 1, "lines": {}, "unflushed": 0, "torn": 0}
                        for m in modules}, 0
            said = io.StringIO()
            with mock.patch.object(self.m, "_fingerprint", lambda: fp), \
                    mock.patch.object(self.m, "trace_target", trace_target), \
                    mock.patch.object(self.m, "candidate_modules", lambda: ["m1"]), \
                    mock.patch.dict(self.m.TRACE_MADE, {"jobs": 0, "sha256": ""}), \
                    contextlib.redirect_stdout(said):
                self.m.load_trace(3, path=str(path))
                self.assertEqual((traced, json.loads(path.read_text())["jobs"]), ([3], 3))
                made = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertEqual(dict(self.m.TRACE_MADE), {"jobs": 3, "sha256": made})
                self.m.TRACE_MADE.update(jobs=0, sha256="")
                self.m.load_trace(1, path=str(path))          # reused: made at 3
                self.assertEqual((traced, dict(self.m.TRACE_MADE)),
                                 ([3], {"jobs": 3, "sha256": made}))
            self.assertIn("does not say the --jobs it was made with: tracing again",
                          said.getvalue())
        _o, report, _runs, record, _c = self._planted(self.LINES, lambda _m, _mutant: False)
        self.assertIn("trace eeeeeeeeeeeeeeee made at --jobs 2, the control run at --jobs 1",
                      report)
        self.assertEqual((record["trace_jobs"], record["control_jobs"]), (2, 1))

    def test_a_failed_modules_output_keeps_its_tail(self):
        # TJ-5905: a module that failed in the trace kept its exit code alone
        # (its output went nowhere); its run's stdout and stderr go to a file,
        # and the trace keeps the last TAIL_LINES lines of a failed one.
        cmd = [sys.executable, "-c", "import sys\nfor i in range(100):\n    print(i)\n"
               "sys.stdout.flush()\nsys.stderr.write('Ran 1 test: FAILED\\n')\nsys.exit(3)\n"]
        with tempfile.TemporaryDirectory() as td:
            log = str(Path(td, "out.txt"))
            self.assertEqual(self.m._run_set(cmd, 60, output=log), 3)
            self.assertEqual(self.m._tail(log), [str(i) for i in range(41, 100)] + ["Ran 1 test: FAILED"])
            self.assertEqual(self.m._tail(str(Path(td, "none.txt"))), [])

            def run_set(cmd, timeout, env=None, root=None, reap=False, output=None):
                Path(output).write_text(f"{cmd[-1]} said this\n")
                return {"m_ok": 0, "m_empty": self.m.NO_TESTS_RAN}.get(cmd[-1], 1)
            tails = {}
            with mock.patch.object(self.m, "_run_set", run_set), \
                    mock.patch.object(self.m, "install_restore_handlers", lambda: None):
                recs, lost = self.m.trace_target((), ["m_ok", "m_bad", "m_empty"], 1, tails=tails)
            self.assertEqual(({m: r["rc"] for m, r in recs.items()}, lost),
                             ({"m_ok": 0, "m_bad": 1, "m_empty": self.m.NO_TESTS_RAN}, 0))
            self.assertEqual(tails, {"m_bad": ["m_bad said this"]})

    def test_a_module_that_fails_in_the_trace_is_traced_once_more_alone(self):
        # TJ-5905: a module that failed in the trace was left out of every
        # cut, though some pass in every run since (TJ-5903): each is traced
        # once more, alone; one that passes then takes that record, one that
        # fails again is left out. The trace says which (`retraced`), and the
        # file beside it keeps each failed run's tail.
        calls = []

        def trace_target(rels, modules, jobs=1, tails=None):
            calls.append((list(modules), jobs))
            first = len(calls) == 1
            recs = {}
            for m in modules:
                rc = 1 if m == "m_bad" or (m == "m_flaky" and first) else 0
                recs[m] = {"rc": rc, "seconds": 1.0 if first else 2.0, "lines": {},
                           "unflushed": 0, "torn": 0}
                if rc and tails is not None:
                    tails[m] = [f"{m} {'among others' if first else 'alone'}"]
            return recs, 0
        with tempfile.TemporaryDirectory() as td:
            path, kept = Path(td, "trace.json"), Path(td, "trace.failed.json")
            said = io.StringIO()
            with mock.patch.object(self.m, "_fingerprint", lambda: "9" * 64), \
                    mock.patch.object(self.m, "trace_target", trace_target), \
                    mock.patch.object(self.m, "candidate_modules",
                                      lambda: ["m_ok", "m_flaky", "m_bad"]), \
                    mock.patch.dict(self.m.TRACE_LOSSES, {"lost": 0, "unflushed": 0, "torn": 0}), \
                    mock.patch.dict(self.m.TRACE_MADE, {"jobs": 0, "sha256": ""}), \
                    mock.patch.dict(self.m.TRACE_FAILED, {"retraced": {}, "tails": ""}), \
                    contextlib.redirect_stdout(said):
                trace = self.m.load_trace(2, path=str(path))
                self.assertEqual(calls, [(["m_ok", "m_flaky", "m_bad"], 2), (["m_bad", "m_flaky"], 1)])
                self.assertEqual({m: (r["rc"], r["seconds"]) for m, r in trace.items()},
                                 {"m_ok": (0, 1.0), "m_flaky": (0, 2.0), "m_bad": (1, 1.0)})
                retraced = {"m_bad": False, "m_flaky": True}
                self.assertEqual(json.loads(path.read_text())["retraced"], retraced)
                self.assertEqual(dict(self.m.TRACE_FAILED), {"retraced": retraced, "tails": str(kept)})
                self.assertEqual(json.loads(kept.read_text()),
                                 {"m_bad": {"trace": ["m_bad among others"], "alone": ["m_bad alone"]},
                                  "m_flaky": {"trace": ["m_flaky among others"]}})
                self.assertEqual(self.m.TRACE_MADE["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(self.m._failed_said(),
                                 ["traced again, alone (failed in the trace): m_bad failed again, "
                                  "m_flaky passed (its record replaced)",
                                  f"the output's last 60 lines of each failed run: {kept}"])
                # Reused: traced no more, the same said.
                self.m.TRACE_FAILED.update(retraced={}, tails="")
                self.assertEqual(self.m.load_trace(2, path=str(path)), trace)
                self.assertEqual((len(calls), dict(self.m.TRACE_FAILED)),
                                 (2, {"retraced": retraced, "tails": str(kept)}))
                # A trace saved before (no `retraced`): its failed modules are
                # traced alone when it is read, and it is saved with them.
                saved = json.loads(path.read_text())
                del saved["retraced"]
                saved["modules"]["m_flaky"]["rc"] = 1
                path.write_text(json.dumps(saved))
                kept.unlink()
                calls[:] = [(["m_ok", "m_flaky", "m_bad"], 2)]
                self.assertEqual(self.m.load_trace(2, path=str(path))["m_flaky"]["rc"], 0)
                self.assertEqual(calls[1:], [(["m_bad", "m_flaky"], 1)])
                self.assertEqual(json.loads(path.read_text())["retraced"], retraced)
                self.assertEqual(json.loads(kept.read_text()), {"m_bad": {"alone": ["m_bad alone"]}})
                # A trace made again where nothing fails keeps no tails.
                with mock.patch.object(self.m, "trace_target", lambda r, mods, jobs=1, tails=None: (
                        {m: {"rc": 0, "seconds": 1.0, "lines": {}, "unflushed": 0, "torn": 0}
                         for m in mods}, 0)):
                    self.m.load_trace(2, retrace=True, path=str(path))
                self.assertFalse(kept.exists())
                self.assertEqual(dict(self.m.TRACE_FAILED), {"retraced": {}, "tails": ""})
            self.assertIn("2 module(s) failed in the trace, each traced once more, alone: "
                          "m_bad, m_flaky", said.getvalue())
        # The run's report and record name them.
        with mock.patch.dict(self.m.TRACE_FAILED, {"retraced": {"a_far": False, "b_far": True},
                                                   "tails": "trace.failed.json"}):
            _o, report, _runs, record, _c = self._planted(
                self.LINES, lambda _m, _mutant: False, failing=("a_far",))
        self.assertEqual((record["retraced"], record["set_aside"]), (["a_far", "b_far"], ["a_far"]))
        self.assertIn("traced again, alone (failed in the trace): a_far failed again, b_far passed "
                      "(its record replaced)\nthe output's last 60 lines of each failed run: "
                      "trace.failed.json\n", report)
        self.assertFalse([f for f in _run_problems(dict(record, parser="questrade"), lambda _e: True)
                          if f.startswith("keys")])

    def test_a_record_names_its_trace_and_a_part_prints_none(self):
        # Recheck of 5e, K1 (TJ-4430): "reproducible for one saved trace" could
        # not be checked from a record, which named no trace, and a --shard K/N
        # part printed a record as if it were the whole run. The record names
        # the saved trace's sha256; a part prints none (a record is a whole
        # run's; --jobs runs one in parallel); a trace in no file refuses one.
        def never(_m, _mutant):
            return False
        _o, _r, _runs, record, _c = self._planted(self.LINES, never)
        self.assertEqual(record["trace"], "e" * 64)
        out, report, _runs, record, _c = self._planted(self.LINES, never, shard=(0, 2))
        self.assertIsNone(record)
        self.assertIn("no record: a part of the sample (--shard 1/2): only a whole run is "
                      "recorded", out)
        self.assertIn("(sample 2, seed 0, part 1 of 2)", report)
        with mock.patch.dict(self.m.TRACE_MADE, {"jobs": 2, "sha256": ""}):
            self.assertEqual(self.m._why_no_record("", (), 2, dict.fromkeys(
                ("unconfirmed", "crashed"), 0)), "the trace is in no saved file")

    def test_a_copy_has_a_git_store_of_its_own(self):
        # Recheck of 5d, J3 (TJ-4351): a copy left git's folder out, so a module
        # that runs git on the tree (test_parser_check's checkout) failed in
        # every copy and was set aside, its kills lost. A copy gets a store of
        # its own that sees it as the tree's git sees the tree: its index (a
        # file staged, a mutant a change), its HEAD and its refs, the objects
        # read from the tree's store, which the copy never writes to.
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            tree = Path(td, "tree")
            for rel in ("src/pkg/a.py", "tests/test_a.py"):
                Path(tree, rel).parent.mkdir(parents=True, exist_ok=True)
                Path(tree, rel).write_text("A = 1\n")
            Path(tree, ".gitignore").write_text("__pycache__/\n")
            subprocess.run(["git", "init", "-q", str(tree)], check=True)
            subprocess.run(["git", "-C", str(tree), "add", "src/pkg/a.py"], check=True)

            def git(where, *args):
                return subprocess.run(["git", "-C", str(where), *args], capture_output=True,
                                      text=True).stdout
            with mock.patch.object(self.m, "REPO", str(tree)), \
                    mock.patch.object(self.m, "PY", sys.executable):
                copy = self.m._make_copy(str(Path(out, "tree")))
            self.assertTrue(Path(copy, ".git").is_dir())
            for args in (("ls-files",), ("status", "--porcelain"), ("symbolic-ref", "HEAD")):
                self.assertEqual(git(copy, *args), git(tree, *args), args)
            self.assertIn("A  src/pkg/a.py", git(copy, "status", "--porcelain"))
            Path(copy, "src/pkg/a.py").write_text("A = 2\n")
            self.assertIn("AM src/pkg/a.py", git(copy, "status", "--porcelain"))
            self.assertIn("A  src/pkg/a.py", git(tree, "status", "--porcelain"))
            # A folder that is no checkout of its own gives a copy without git.
            plain = Path(td, "plain")
            Path(plain, "src").mkdir(parents=True)
            with mock.patch.object(self.m, "REPO", str(plain)), \
                    mock.patch.object(self.m, "PY", sys.executable):
                copy = self.m._make_copy(str(Path(out, "plain")))
            self.assertFalse(Path(copy, ".git").exists())
            # This tree's HEAD, refs and history, when it is a checkout.
            if _commit_resolves("HEAD"):
                dest = Path(out, "here")
                dest.mkdir()
                self.assertTrue(self.m._copy_git(str(dest)))
                for args in (("rev-parse", "HEAD", "HEAD^{tree}"), ("tag", "--list"),
                             ("for-each-ref", "--format=%(objectname) %(refname)")):
                    self.assertEqual(git(dest, *args), git(REPO, *args), args)
                common = git(REPO, "rev-parse", "--path-format=absolute",
                             "--git-common-dir").strip()
                self.assertEqual(Path(dest, ".git/objects/info/alternates").read_text(),
                                 str(Path(common, "objects")) + "\n")

    def test_a_copy_leaves_the_runs_outputs_out(self):
        # The review of TJ-5905 (its item 10): the trace's failed output
        # (`_tails_path`) is left out of each copy as the trace and the report
        # are; a file of the same name below the tree's top is the tree's own.
        outputs = (os.path.basename(self.m.REPORT), "mutation_trace_all.json",
                   os.path.basename(self.m._tails_path("mutation_trace_all.json")))
        self.assertEqual(outputs[2], "mutation_trace_all.failed.json")
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            tree = Path(td, "tree")
            Path(tree, "src").mkdir(parents=True)
            for name in outputs:
                Path(tree, name).write_text("{}\n")
                Path(tree, "src", name).write_text("{}\n")
            with mock.patch.object(self.m, "REPO", str(tree)), \
                    mock.patch.object(self.m, "PY", sys.executable), \
                    contextlib.redirect_stdout(io.StringIO()):
                copy = self.m._make_copy(str(Path(out, "tree")))
            self.assertEqual([n for n in outputs if Path(copy, n).exists()], [])
            self.assertEqual([n for n in outputs if Path(copy, "src", n).exists()], list(outputs))

    def test_git_location_variables_never_reach_a_copy(self):
        # Recheck of 5e, K4 (TJ-4433): a harness started with GIT_DIR or
        # GIT_INDEX_FILE set (from a git hook) would have pointed the copies'
        # git, and its own, at another store and index. Started with them set
        # to a decoy repository, the harness's git and a copy's read the copy,
        # and the decoy's index is not written.
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            tree, decoy = Path(td, "tree"), Path(td, "decoy")
            for root, rel in ((tree, "src/pkg/a.py"), (decoy, "src/pkg/other.py")):
                Path(root, rel).parent.mkdir(parents=True)
                Path(root, rel).write_text("A = 1\n")
                Path(root, ".gitignore").write_text("__pycache__/\n")
                subprocess.run(["git", "init", "-q", str(root)], check=True)
                subprocess.run(["git", "-C", str(root), "add", rel], check=True)
            index = Path(decoy, ".git", "index").read_bytes()
            git_dir = str(Path(decoy, ".git"))
            planted = {"GIT_DIR": git_dir, "GIT_WORK_TREE": str(decoy),
                       "GIT_INDEX_FILE": str(Path(git_dir, "index")), "GIT_COMMON_DIR": git_dir,
                       "GIT_OBJECT_DIRECTORY": str(Path(git_dir, "objects"))}
            with mock.patch.dict(os.environ, planted):
                m = _harness()                          # its TEST_ENV made under them
                self.assertEqual(set(planted) & set(m.TEST_ENV), set())
                with mock.patch.object(m, "REPO", str(tree)), \
                        mock.patch.object(m, "PY", sys.executable):
                    copy = m._make_copy(str(Path(out, "tree")))
                    env = m._env_for(copy)
                files = subprocess.run(["git", "-C", copy, "ls-files"], env=env,
                                       capture_output=True, text=True).stdout
            self.assertTrue(Path(copy, ".git").is_dir())
            self.assertEqual(files, "src/pkg/a.py\n")
            self.assertEqual(Path(decoy, ".git", "index").read_bytes(), index)
        # Every variable git itself names as a repository's place is dropped.
        local = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True,
                               text=True, env=self.m._git_env())
        if local.returncode == 0:
            self.assertEqual(set(local.stdout.split()) - self.m.GIT_LOCATION_VARS, set())


class TestMutationRuns(unittest.TestCase):

    def test_the_runs_file_holds_its_keys_to_the_registry(self):
        runs = json.loads(RUNS.read_text(encoding="utf-8"))
        self.assertIsInstance(runs, list)
        unknown = []

        def resolves(entry):
            got = _tree_resolves(entry)
            if got is None:
                unknown.append(entry)
            return got
        for entry in runs:
            self.assertEqual(_run_problems(entry, resolves), [], entry)
        good = {"parser": "coinbase", "commit": "3e1e201a", "tree": "a" * 40, "sites": 139,
                "n": 150, "seed": 0, "sampled": 139, "killed": 117, "timeouts": 2,
                "cut_misses": 1, "survived": 15, "equivalent": 4,
                "set_aside": ["test_ci_scripts_and_workflows"],
                "set_aside_per_mutant": ["test_cli_polish"],
                "flagged": ["src/taxjson/lib/brokerages/coinbase.py:928"], "lost": 0,
                "unflushed": 2, "trace": "c" * 64, "trace_jobs": 3, "control_jobs": 3,
                "triage": "TJ-4321"}

        def ok(_entry):                         # the tree resolves
            return True
        self.assertEqual(_run_problems(good, ok), [])
        self.assertEqual(_run_problems(dict(good, torn=1, whole_cut=["m1"]), ok), [])
        self.assertEqual(_run_problems(dict(good, torn=0, whole_cut=[], retraced=["m2"]), ok), [])
        self.assertIn("keys", _run_problems(dict(good, torn=1), ok)[0])
        self.assertIn("keys", _run_problems(dict(good, retraced=[]), ok)[0])
        # The cash readers' row is gone with the readers (step 16 commit 11).
        self.assertIn("no registry id",
                      " ".join(_run_problems(dict(good, parser="cash_readers", sites=209), ok)))
        for change, said in (({"parser": "kraken_ledgers"}, "no registry id"),
                             ({"n": 151, "sites": 400, "sampled": 151, "killed": 130},
                              "1 to 150"),
                             ({"sampled": 0, "killed": 0, "timeouts": 0, "survived": 0,
                               "equivalent": 0}, "more than 0"),
                             ({"n": 100}, "no more than either"),
                             ({"killed": 0, "timeouts": 0, "survived": 0, "equivalent": 0},
                              "of 139 sampled"),
                             ({"killed": 120}, "of 139 sampled"),
                             ({"triage": ""}, "need the triage"),
                             ({"survived": 0, "equivalent": 19, "triage": ""}, "need the triage"),
                             ({"survived": 0, "equivalent": 0, "killed": 136, "triage": ""},
                              "need the triage"),
                             ({"seed": -1}, "whole numbers"),
                             ({"unflushed": -1}, "whole numbers"),
                             ({"torn": -1, "whole_cut": []}, "the trace's torn records"),
                             ({"torn": True, "whole_cut": []}, "the trace's torn records"),
                             ({"tom": 0}, "keys"),
                             ({"torn": 0, "whole_cut": "m1"}, "no list of names"),
                             ({"torn": 0, "whole_cut": [""]}, "no list of names"),
                             ({"torn": 0, "whole_cut": [], "retraced": "m1"}, "no list of names"),
                             ({"lost": 1}, "is not recorded"),
                             ({"trace_jobs": 0}, "the --jobs the run's trace"),
                             ({"control_jobs": None}, "the --jobs the run's trace"),
                             ({"commit": "main"}, "no commit id"),
                             ({"tree": "3e1e201a"}, "no tree id"),
                             ({"set_aside": "m1"}, "no list of names"),
                             ({"set_aside_per_mutant": [""]}, "no list of names"),
                             ({"trace": "c" * 16}, "no sha256 of the saved trace"),
                             ({"flagged": ["coinbase.py"]}, "a survivor's path:line"),
                             ({"survived": 0, "equivalent": 0, "killed": 136,
                               "flagged": ["src/x.py:1"]}, "1 flagged of 0 survivors")):
            found = _run_problems(dict(good, **change), ok)
            self.assertTrue(any(said in f for f in found), (change, found))
        self.assertIn("is no tree of this repository", _run_problems(good, lambda _e: False)[0])
        self.assertIn("keys", _run_problems({"parser": "ib"})[0])
        # Review G2: the tree is checked where the object store holds it. The
        # store's own HEAD tree resolves; a made-up one is refused in a full
        # clone and, in a shallow one, skips: it never passes.
        git = ["git", "-C", str(REPO)]
        head = subprocess.run(git + ["rev-parse", "HEAD", "HEAD^{tree}"], capture_output=True,
                              text=True)
        if head.returncode == 0:
            sha, tree = head.stdout.split()
            self.assertTrue(_tree_resolves({"commit": sha[:10], "tree": tree}))
            self.assertTrue(_tree_resolves({"commit": "0" * 10, "tree": tree}))  # rebased
            self.assertFalse(_tree_resolves({"commit": sha[:10], "tree": sha}))  # a commit
            # Review H2: a folder's tree is a tree of the store, no commit's.
            docs = subprocess.run(git + ["rev-parse", "HEAD:docs"], capture_output=True,
                                  text=True).stdout.strip()
            self.assertEqual(_tree_resolves({"commit": "0" * 10, "tree": docs}),
                             None if _shallow() else False)
            self.assertEqual(_tree_resolves({"commit": sha[:10], "tree": "e" * 40}),
                             None if _shallow() else False)
        if unknown:
            self.skipTest(f"{len(unknown)} record(s) name a tree this shallow clone lacks: "
                          f"checked in a full clone")

    def test_each_parsers_latest_run_still_stands_for_its_code(self):
        # TJ-5625: the runs were hand-run and nothing compared them with the
        # tree, so about 3,900 lines of parser code arrived that no run had
        # sampled. A parser that has moved more than STALE_SHARE since its
        # latest run owes a new one, and so does one whose latest run sampled
        # fewer than MIN_SAMPLE mutants (TJ-5767). Where the store lacks a
        # record's tree (a shallow clone), its sites are compared alone.
        stale = _stale_parsers(_harness(), json.loads(RUNS.read_text(encoding="utf-8")))
        if stale[:1] and stale[0].startswith(TRACE_IN_PLACE):
            self.fail(stale[0] + " (its instrument counts as the parser's code: run the check "
                      "once the trace has ended and the harness has restored the file; if no "
                      "trace runs, one was stopped before it could: restore the file with "
                      "`git checkout -- " + stale[0][len(TRACE_IN_PLACE):] + "`)")
        if stale:
            self.fail("a parser's latest mutation run no longer stands: run "
                      f"scripts/mutation_audit.py --parser ID --sample N (N {MIN_SAMPLE} or "
                      "more: `sampled` counts the mutants that ran, so give more if one does "
                      "not compile) --yes on a clean checkout of the commit to land and add "
                      "the record it prints to scripts/mutation-runs.json in a commit of its "
                      "own:\n" + "\n".join(stale))

    # A made-up parser of three functions, seven mutable sites, thirteen statements.
    OLD = ("def f(x):\n    if x < 3:\n        return x + 1\n    return x - 1\n\n\n"
           "def g(x, y):\n    a = x * y\n    b = a > 10\n    return b and x\n\n\n"
           "def h(rows):\n    total = 0\n    for r in rows:\n        total = total + r\n"
           "    return total\n")

    def test_a_moved_parser_is_stale_and_comments_move_nothing(self):
        m = _harness()
        rel = "src/fake.py"
        # Seven sites, all sampled: fewer than MIN_SAMPLE, and whole.
        record = {"parser": "fake", "commit": "abc1234", "tree": "t" * 40, "sites": 7,
                  "sampled": 7}

        def stale(text, runs=(record,), read=lambda _tree, _rel: self.OLD):
            Path(td, rel).write_text(text)
            with mock.patch.object(m, "REPO", td), \
                    mock.patch.dict(m.PARSER_TARGETS, {"fake": (rel,)}, clear=True):
                return _stale_parsers(m, list(runs), read)
        with tempfile.TemporaryDirectory() as td:
            Path(td, "src").mkdir()
            self.assertEqual(stale(self.OLD), [])
            # Comments, blank lines, docstrings, a re-wrap and a function moved
            # whole within the file: nothing moved.
            h_at = self.OLD.index("def h")
            dressed = ('"""A module."""\n# a comment\n\n\n' + self.OLD[h_at:] + "\n\n"
                       + self.OLD[:h_at].replace("def f(x):\n", 'def f(x):\n    """F."""\n\n')
                       .replace("return b and x", "return (b  # and\n            and x)"))
            self.assertEqual(stale(dressed), [])
            # One statement in thirteen edited (8%): within the share.
            self.assertEqual(stale(self.OLD.replace("x - 1", "x - 2")), [])
            # Two comparisons edited: the sites are as many, but two statements
            # in thirteen (15%) are new.
            edited = self.OLD.replace("x < 3", "x <= 3").replace("a > 10", "a >= 10")
            self.assertEqual(stale(edited),
                             ["fake: 15% of its statements are new since the run at abc1234"])
            # A store without the record's tree: the sites alone, which held.
            self.assertEqual(stale(edited, read=lambda _tree, _rel: None), [])
            # A function added: two sites more (29%), two statements in fifteen.
            grown = self.OLD + "\n\ndef k(x):\n    return x * 2 - 1\n"
            self.assertEqual(stale(grown), [
                "fake: 9 mutable sites, 7 when run at abc1234 (29% moved)",
                "fake: 13% of its statements are new since the run at abc1234"])
            # A function removed: no statement is new, but three of the seven
            # sites the run sampled are gone, without git too.
            shrunk = self.OLD[:self.OLD.index("def g")] + self.OLD[h_at:]
            self.assertEqual(stale(shrunk, read=lambda _tree, _rel: None),
                             ["fake: 4 mutable sites, 7 when run at abc1234 (43% moved)"])
            # The latest record for the parser decides; none at all is stale.
            older = dict(record, commit="0ld0000", sites=4, sampled=4)
            self.assertEqual(stale(grown, runs=(older, dict(record, sites=9, sampled=9))), [
                "fake: 13% of its statements are new since the run at abc1234"])
            self.assertEqual(stale(self.OLD, runs=(dict(record, parser="other"),)),
                             ["fake: no run recorded"])

    def test_a_trace_in_place_is_said_and_nothing_judged(self):
        # TJ-5842: while a trace runs, its instrument is in every parser file,
        # and its sites and statements read as the parser's: the check named
        # parsers that had not moved. It says the trace is in place, once,
        # and judges nothing, whatever the record.
        m = _harness()
        self.assertIn(TRACE_MARK, m._INSTRUMENT)
        self.assertIn("\n" + TRACE_MARK, m.instrument_source(self.OLD, "src/fake.py"))
        rel = "src/fake.py"
        record = {"parser": "fake", "commit": "abc1234", "tree": "t" * 40, "sites": 7,
                  "sampled": 7}
        with tempfile.TemporaryDirectory() as td:
            Path(td, "src").mkdir()
            Path(td, "src", "other.py").write_text(self.OLD)
            with mock.patch.object(m, "REPO", td), \
                    mock.patch.dict(m.PARSER_TARGETS, {"fake": (rel,), "other": ("src/other.py",)},
                                    clear=True):
                for runs in ([record, dict(record, parser="other")],
                             [dict(record, sampled=3, sites=3)]):
                    Path(td, rel).write_text(m.instrument_source(self.OLD, rel))
                    self.assertEqual(_stale_parsers(m, runs, lambda _t, _r: self.OLD),
                                     ["a mutation trace is in place: src/fake.py"])
                    Path(td, rel).write_text(self.OLD)      # restored: judged again
                    self.assertEqual(_stale_parsers(m, runs, lambda _t, _r: self.OLD),
                                     [] if len(runs) == 2 else
                                     ["fake: 7 mutable sites, 3 when run at abc1234 "
                                      "(133% moved)", "other: no run recorded"])
                # The mark in any parser file, the last one too.
                Path(td, "src", "other.py").write_text(m.instrument_source(self.OLD,
                                                                           "src/other.py"))
                self.assertEqual(_stale_parsers(m, runs, lambda _t, _r: self.OLD),
                                 ["a mutation trace is in place: src/other.py"])
                Path(td, "src", "other.py").write_text(self.OLD)

    def test_a_run_of_fewer_than_min_sample_mutants_is_stale(self):
        # TJ-5767 (the owner's decision of 2026-12-08): a record counts only if
        # it sampled at least MIN_SAMPLE mutants. A parser whose latest record
        # sampled fewer owes a run of at least that many though its code has
        # not moved; the latest record decides, and an older, larger one does
        # not stand in for it. A parser of fewer sites counts a run of every one.
        self.assertEqual(MIN_SAMPLE, 30)
        m = _harness()
        rel = "src/fake.py"
        # One site a function (no constant the harness mutates).
        wide, narrow, grown = ("".join(f"def f{i}(x):\n    return x < {i + 100}\n\n\n"
                                       for i in range(k)) for k in (40, 12, 50))

        def stale(text, *records):
            Path(td, rel).write_text(text)
            with mock.patch.object(m, "REPO", td), \
                    mock.patch.dict(m.PARSER_TARGETS, {"fake": (rel,)}, clear=True):
                sites = len(m.parser_sites((rel,)))
                runs = [dict({"parser": "fake", "commit": "abc1234", "tree": "t" * 40,
                              "sites": sites}, **r) for r in records]
                return _stale_parsers(m, runs, lambda _tree, _rel: text)
        owes = ("fake: {} mutants sampled at abc1234, fewer than 30: it owes a run of at "
                "least 30")
        with tempfile.TemporaryDirectory() as td:
            Path(td, "src").mkdir()
            self.assertEqual(stale(wide, {"sampled": 30}), [])
            self.assertEqual(stale(wide, {"sampled": 40}), [])
            self.assertEqual(stale(wide, {"sampled": 29}), [owes.format(29)])
            self.assertEqual(stale(wide, {"sampled": 10}), [owes.format(10)])
            # The latest record decides, either way.
            self.assertEqual(stale(wide, {"sampled": 40, "commit": "0ld0000"},
                                   {"sampled": 12}), [owes.format(12)])
            self.assertEqual(stale(wide, {"sampled": 12, "commit": "0ld0000"},
                                   {"sampled": 30}), [])
            # Twelve sites: a run of all twelve counts, one of eleven does not.
            self.assertEqual(stale(narrow, {"sampled": 12}), [])
            self.assertEqual(stale(narrow, {"sampled": 11}), [
                "fake: 11 mutants sampled at abc1234, fewer than 12: it owes a run of every "
                "one of its 12 sites"])
            # A small sample and moved code: both are said.
            self.assertEqual(stale(grown, {"sampled": 20, "sites": 40}), [
                owes.format(20), "fake: 50 mutable sites, 40 when run at abc1234 (25% moved)"])


if __name__ == "__main__":
    unittest.main()
