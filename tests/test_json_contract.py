"""The `--json` contract (src/taxjson/lib/json_contract.py): every `--json`
output is one JSON object with a top-level integer `schema_version`, the
number the registry gives it (docs/settings.md, "`--json` outputs").

1. Every `--json` has an entry: each `tjs` command and taxjson-* tool that
   takes `--json` has a SCHEMAS id (a tool printing its command's document,
   through TOOL_OUTPUTS), and every id names a live command or tool and its
   mode's options.
2. Every `json_out` and `versioned` call names its output, under any
   name it is imported as: `schema=` (or versioned's second argument) is
   an id SCHEMAS knows. And every json.dump / json.dumps in
   src/taxjson/cli/ and bin/ is in a function that makes such a call, or
   in NOT_JSON_OUTPUT with why (a file it writes, a stage's book, a key):
   a `--json` written straight with json.dumps fails.
3. Every recorded `--json` view is versioned: each golden book's
   `_views/*.stdout.json` is an object whose `schema_version` is the
   registry's number for the view's output (the id whose words all appear
   in its argv, `YEAR` a 4-digit year other than the view's project's
   own and `a/b` either word; the longest). So is each `--json` step of
   the fixture projects (tests/_support/suite_json_contract_projects.py,
   run here: the keys no golden book's data gives), or it prints nothing,
   a refusal; and each ends with the exit code the step records, as a
   golden view's is held in its index.json.
4. Every output is held: a recorded view or a fixture step (any exit code
   whose stdout parsed) on each country json_contract.countries lists, or
   a test that pins its number (UNHELD).
5. The docs say it: settings.md's "`--json` outputs" table lists every id
   with its number.
6. A key goes only with a new number (backlog TJ-5627): KEY_PATHS records,
   for each output a golden view or a fixture step holds, every key path
   their documents carry (`accounts[].dividend`: `[]` an array's items) with the JSON types
   seen there (never a value), under the number they were recorded with. A
   recorded path gone from today's views, or a value of another type there,
   fails while SCHEMAS keeps that number: a key removed, renamed or moved
   asks for a new number. An added key passes. A moved number, a new output
   or one no view prints any more fails until the paths are recorded again:
   `TAXJSON_UPDATE_GOLDEN=json-paths` (which refuses to drop a path under the
   same number; `json-paths-force` drops it). An object keyed by data (an
   account, a currency, a symbol, a year, a box) is one path, `{*}`, so its
   data never moves the snapshot: one whose keys are not all field names
   (lower-case snake_case, `part_I` too) or are all the project's account
   names, in any view of the output.
   The fixture projects reach the keys the books' data never gives (T5 box
   18 entries: `tjs sum --json`'s `capital_gains_dividends`, the key its
   schema 2 is about; a lock that records them; a degraded run's
   documents: slip-audit with a native book gone, years with a damaged
   lock; stale books, the warned views' `box18_split` saying box 18 was
   not applied, TJ-5722), and two outputs no book prints (tax-logic,
   clean) (TJ-5695).
   What paths cannot see, each a held list the gate keeps, so a new gap is
   added on purpose: an output no golden view or fixture step prints
   (exactly UNHELD's: no paths recorded); the items of an array every one
   prints empty (EMPTY_ARRAYS, tests/fixtures/json_contract/empty_arrays.txt:
   its element keys are recorded once one prints an item, e.g. carryover's
   `rows[].carryback_candidates`); a key only a document none prints
   carries (a refusal's, a degraded state no fixture step makes); and a
   key whose VALUE changes meaning (TJ-5661: `tjs sum --json`'s
   `dividend` left out the T5 box 18 part under the same key) or unit.
   That last stays the writer's rule, said in the CHANGELOG:
7. A CHANGELOG line under Unreleased ("### Changed..." and "### Fixed..."
   sections) that names a `--json` output (`tjs sum --json`,
   `taxjson-sum-gains --json`, `tjs carryover`'s `--json`, the `--json` of
   `tjs sum`) whose SCHEMAS number is the last release's (KEY_PATHS'
   `release`) fails, unless that mention is followed by its own
   "(schema_version stays)" (an added key, a variant, a fix of a value):
   `taxjson-sum-gains --json` (schema_version stays). A `--json` in a
   parenthesis names the command the parenthesis follows (`tjs years`'
   (`--json` `totals.income`)), else the line's first command (`tjs
   handoff` ... nothing on stdout (`--json` too)); its parenthesis may say
   "schema_version stays". A change that names an output is a change of its
   document: its number moves, or the line says why not, of that output. A
   line that names a command and holds a `--json` none of these forms pairs
   with an output fails too: the check cannot tell whose document changed
   (TJ-5660's line was read as naming nothing). The baseline is recorded
   with the paths; once the CHANGELOG has a newer release, such a line asks
   for it again.

No output is exempt from 1, 2, 3 or 5. From 4 only: UNHELD, the outputs
a test pins instead of a view, and PENDING_HOLD, those no view holds yet
on a country, each with why. An id still in PENDING_HOLD that a view now
holds fails, so it leaves the list with the change that records the view.
"""
import ast
import copy
import json
import os
import re
import subprocess
import tempfile
import tomllib
import unittest
from functools import lru_cache
from pathlib import Path

import _golden
import _paths
from _support.cli_command_runs import _tjs
from _support.corp_elect_project import _project
from _support.release_changelog import RELEASE, cancelled_copy
from _support.suite_json_contract_projects import PROJECTS

from taxjson.lib import json_contract as J

SRC = _paths.SRC / "taxjson"
SETTINGS = _paths.REPO / "docs" / "settings.md"

# The outputs no golden view holds yet on every country, each with why.
PENDING_HOLD: dict = {
    "plot-tax": "held on Canada only: style-usa's document holds a figure the private figure "
                "list refuses (scripts/check-pii.sh), with every option; moving a price in its "
                "inputs re-records the book's other files, which C0 keeps byte-equal (TJ-4920)",
}

# Held by a test instead of a golden view: {id: (why, the test module that
# pins its number, `SCHEMAS["<id>"]`)}.
UNHELD = {
    "fetch --list": ("lists the installed fetcher plugins: CI's suite runs without taxjson-fetch",
                     "tests/test_fetch_dispatch.py"),
    "fetch": ("downloads (refused offline)", "tests/test_fetch_dispatch.py"),
    "channels": ("reads the git checkout and its remote", "tests/features/install/test_release_channels.py"),
    "versions": ("lists this machine's installs, by their folders", "tests/test_versions_side_by_side.py"),
    "default": ("names this machine's default install, by its folder", "tests/test_versions_default.py"),
    "compare-versions": ("runs this machine's installs on a copy of the project", "tests/test_compare_versions.py"),
    "watch": ("its as_of is today, and it writes its state", "tests/test_watch.py"),
    "buy-check": ("answers for today (no --date)",
                  "tests/features/planning/test_buy_check_and_sell_check_of_an_option_level_alias.py"),
    "sell-check": ("answers for today (no --date)",
                   "tests/features/planning/test_buy_check_and_sell_check_of_an_option_level_alias.py"),
    "harvest": ("today's radar and prices", "tests/test_harvest.py"),
    "technicals": ("Yahoo Finance's daily closes, or a history cache no golden book holds",
                   "tests/features/totals/test_technicals_command.py"),
    "stress": ("Yahoo Finance's daily closes, or a history cache no golden book holds",
               "tests/features/totals/test_stress_estimates_an_index_move.py"),
    "slip-audit --import-cra": ("needs pdftotext (poppler-utils), a program taxjson does not ship",
                                "tests/test_slip_audit_cra.py"),
    "taxjson-audit": ("the per-account document `tjs audit` merges into its own (held there)",
                      "tests/test_audit_command.py"),
}

# The json.dump / json.dumps calls in src/taxjson/cli/ and bin/ that write
# no `--json` document: {(file, the function holding them): what they
# write}. Every other one is in a function that names its output.
NOT_JSON_OUTPUT = {
    ("src/taxjson/cli/file.py", "cmd_t1135"): "the cash events handed to taxjson-t1135, in a temp file",
    ("src/taxjson/cli/freeze.py", "_thaw_partial_freeze"): "a close-year lock, filed/<year>.json",
    ("src/taxjson/cli/migrate.py", "_record_migrate_edits"): "a close-year lock, filed/<year>.json",
    ("src/taxjson/cli/unclose.py", "_apply"): "the record of a reopening, unclosed.json in the backup folder",
    ("src/taxjson/bin/fill_crypto_prices.py", "_fill"): "a stage's book on stdout (the run writes it to work/)",
    ("src/taxjson/bin/taxjson_apply_distributions.py", "main"): "the books file it rewrites",
    ("src/taxjson/bin/taxjson_brokerage.py", "_dedup_evidence"): "a row's identity key, never written",
    ("src/taxjson/bin/taxjson_brokerage.py", "_write_cash_out"): "the cash events, work/<account>_<broker>.cash",
    ("src/taxjson/bin/taxjson_brokerage.py", "_brokerage_write"):
        "a stage's book on stdout, the rows it kept aside and its override log",
    ("src/taxjson/bin/taxjson_convert_currency.py", "main"): "a stage's book on stdout",
    ("src/taxjson/bin/taxjson_convert_tt.py", "_main"): "a .tt file's book, to --output or stdout",
    ("src/taxjson/bin/taxjson_corp_actions.py", "_log_saved"): "the saved elections' log, a line each",
    ("src/taxjson/bin/taxjson_corp_actions.py", "main"): "a stage's book on stdout",
    ("src/taxjson/bin/taxjson_corp_actions.py", "_corp_actions_refuse"):
        "the pending elections file (--pending-json), work/<account>_pending_elections.json",
    ("src/taxjson/bin/taxjson_diff.py", "make_key"): "a row's comparison key, never written",
    ("src/taxjson/bin/taxjson_diff.py", "main.sort_key"): "a row's sort key, never written",
    ("src/taxjson/bin/taxjson_filed.py", "write_snapshot"): "a close-year lock, filed/<year>.json",
    ("src/taxjson/bin/taxjson_filed.py", "_recompute_blended"): "the books handed to the engine, in a temp file",
    ("src/taxjson/bin/taxjson_gains.py", "_main"): "the cost timeline (--cost-timeline)",
    ("src/taxjson/bin/taxjson_merge.py", "main"): "a stage's book on stdout",
    ("src/taxjson/bin/taxjson_merge2.py", "main"): "a stage's book on stdout",
    ("src/taxjson/bin/taxjson_merge2.py", "_say_questrade_split_readings"):
        "the split-row check's fault, work/<account>_split_findings.state",
    ("src/taxjson/bin/taxjson_redact.py", "redact_record_paths"): "a redacted value in the copy of a JSON file",
    ("src/taxjson/bin/taxjson_sort.py", "main"): "a stage's book on stdout",
    ("src/taxjson/bin/taxjson_ticker_map.py", "main"): "a stage's book on stdout",
    ("src/taxjson/bin/taxjson_watch.py", "save_state"): "watch's state file",
    ("src/taxjson/bin/to_base_curr.py", "save_cache"): "the rate cache's text, kept to tell a change",
    ("src/taxjson/bin/to_base_curr.py", "build_rates"): "the rate cache's text, compared before and after",
}

_YEAR = re.compile(r"\d{4}\Z")


@lru_cache(maxsize=None)
def _json_commands() -> dict:
    """{command: its option strings} of each `tjs` command taking --json."""
    import argparse
    from taxjson.cli import parser as P
    _p, sub = P._build_parser()
    out = {}

    def walk(name, sp):
        opts = {s for a in sp._actions for s in a.option_strings}
        if "--json" in opts:
            out[name] = opts
        for a in sp._actions:
            if isinstance(a, argparse._SubParsersAction):
                for n, child in a.choices.items():
                    walk(f"{name} {n}", child)
    for name, sp in sub.choices.items():
        walk(name, sp)
    return out


@lru_cache(maxsize=None)
def _json_tools() -> frozenset:
    """The taxjson-* tools whose parser takes --json (an AST read of bin/)."""
    from taxjson.bin._entry import console_prog
    out = set()
    for p in sorted((SRC / "bin").glob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "add_argument"
               and any(isinstance(a, ast.Constant) and a.value == "--json" for a in n.args)
               for n in ast.walk(tree)):
            out.add(console_prog(p.stem))
    return frozenset(out)


# The two calls that name an output, and the argument that names it.
_NAMERS = {"json_out": "schema", "versioned": "output"}


def _aliases(tree) -> dict:
    """{a name a module calls: "json_out" or "versioned"}: the two names,
    and each name an import binds one of them to (`import ... as v`)."""
    out = {n: n for n in _NAMERS}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            out.update({a.asname: a.name for a in n.names if a.name in _NAMERS and a.asname})
    return out


def _namer(n, aliases):
    """("json_out" or "versioned", the node naming its output or None) of
    a call to either under any name (`J.versioned` too); else None."""
    if not isinstance(n, ast.Call):
        return None
    f = n.func
    fn = aliases.get(f.id) if isinstance(f, ast.Name) else (
        f.attr if isinstance(f, ast.Attribute) and f.attr in _NAMERS else None)
    if fn is None:
        return None
    return fn, next((k.value for k in n.keywords if k.arg == _NAMERS[fn]), n.args[1] if len(n.args) > 1 else None)


def _calls():
    """(file, line, function name, the output it names or None, named at
    all) of every json_out and versioned call in src/taxjson, under any
    name it is imported as; the call in json_out itself (it passes its
    own argument on) left out."""
    out = []
    for p in sorted(SRC.rglob("*.py")):
        rel = p.relative_to(_paths.REPO).as_posix()
        tree = ast.parse(p.read_text(encoding="utf-8"))
        aliases = _aliases(tree)
        inside = {id(c) for f in ast.walk(tree)
                  if isinstance(f, ast.FunctionDef) and f.name == "json_out" for c in ast.walk(f)}
        for n in ast.walk(tree):
            hit = None if id(n) in inside else _namer(n, aliases)
            if hit is None:
                continue
            fn, arg = hit
            named = arg.value if isinstance(arg, ast.Constant) else None
            out.append((rel, n.lineno, fn, named, arg is not None))
    return out


def _dump_sites():
    """({(file, function): [line, ...]} of the json.dump / json.dumps calls
    in src/taxjson/cli/ and bin/, under any name json or the function is
    imported as, by the innermost function holding each (`Class.method`,
    `outer.inner`, `<module>`); the set of those functions that name an
    output: a `json_out` / `versioned` call there with a literal id)."""
    sites, naming = {}, set()
    for d in ("cli", "bin"):
        for p in sorted((SRC / d).rglob("*.py")):
            rel = p.relative_to(_paths.REPO).as_posix()
            tree = ast.parse(p.read_text(encoding="utf-8"))
            aliases = _aliases(tree)
            mods = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
                    for a in n.names if a.name == "json"}
            funcs = {a.asname or a.name for n in ast.walk(tree)
                     if isinstance(n, ast.ImportFrom) and n.module == "json"
                     for a in n.names if a.name in ("dump", "dumps")}

            def visit(node, where):
                for ch in ast.iter_child_nodes(node):
                    inner = where
                    if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        inner = ch.name if where == "<module>" else f"{where}.{ch.name}"
                    elif isinstance(ch, ast.Call):
                        f = ch.func
                        if (isinstance(f, ast.Attribute) and f.attr in ("dump", "dumps")
                                and isinstance(f.value, ast.Name) and f.value.id in mods) or (
                                isinstance(f, ast.Name) and f.id in funcs):
                            sites.setdefault((rel, where), []).append(ch.lineno)
                        hit = _namer(ch, aliases)
                        if hit is not None and isinstance(hit[1], ast.Constant):
                            naming.add((rel, where))
                    visit(ch, inner)
            visit(tree, "<module>")
    return sites, naming


def _words_match(output: str, words: list, year=None) -> bool:
    """Whether every word of the id `output` is among `words` (the first
    one first): `YEAR` a 4-digit year other than `year` (the project's
    own: `tjs amt 2024` in the 2024 project prints `amt`'s document),
    `a/b` either word."""
    want = output.split()
    if not words or want[0] != words[0]:
        return False
    rest = words[1:]
    other = [x for x in rest if _YEAR.match(x) and x != str(year)]
    for w in want[1:]:
        alts = w.split("/") if w.startswith("--") and "/" in w else [w]
        if not any((a == "YEAR" and other) or a in rest for a in alts):
            return False
    return True


def output_of(words: list, year=None):
    """The SCHEMAS id a view's words print in a project of `year` (the
    longest that matches), or None."""
    hits = [o for o in J.SCHEMAS if _words_match(o, words, year)]
    return max(hits, key=lambda o: len(o.split()), default=None)


def _view_year(book: str, cwd: str):
    """The year of the project a view of `book` runs in: its taxjson.toml's
    `year`, or the folder's name for a year folder a view makes (`tjs
    new-year`); None when neither tells."""
    m = _golden.meta(book)
    folder = (_golden.GOLDEN / book / "project" / m.get("run_dir", ".") / cwd).resolve()
    toml = folder / "taxjson.toml"
    if toml.is_file():
        return tomllib.loads(toml.read_text(encoding="utf-8")).get("settings", {}).get("year")
    return int(folder.name) if _YEAR.match(folder.name) else None


def _book_country(book: str) -> str:
    m = _golden.meta(book)
    toml = _golden.GOLDEN / book / "project" / m.get("run_dir", ".") / "taxjson.toml"
    c = tomllib.loads(toml.read_text(encoding="utf-8"))["settings"]["country"].lower()
    return {"ca": "canada", "us": "usa"}.get(c, c)


@lru_cache(maxsize=None)
def recorded_views() -> tuple:
    """(book, country, view name, words, exit, its JSON or None, the
    output it prints) of every recorded --json view of the golden books:
    None when its stdout did not parse (recorded as .stdout.txt)."""
    out = []
    for book in _golden.books():
        index = _golden.GOLDEN / book / "expected" / "_views" / "index.json"
        if _golden.meta(book)["kind"] != "project" or not index.is_file():
            continue
        country = _book_country(book)
        for i in json.loads(index.read_text(encoding="utf-8")):
            argv = i["view"].split()
            if "--json" not in argv:
                continue
            view = {"argv": i["view"], "cwd": i["cwd"], "width": i.get("width", 0), "tool": i.get("tool")}
            name = _golden.view_name(view)
            words = _golden.view_argv(view)
            js = _golden.GOLDEN / book / "expected" / "_views" / f"{name}.stdout.json"
            doc = json.loads(js.read_text(encoding="utf-8")) if js.is_file() else None
            out.append((book, country, name, words, i["exit"], doc, output_of(words, _view_year(book, i["cwd"]))))
    return tuple(out)


# A fixture project's views' book: this, then its name (PROJECTS).
FIXTURE = "fixture:"


def _project_country(toml_text: str) -> str:
    c = tomllib.loads(toml_text)["settings"]["country"].lower()
    return {"ca": "canada", "us": "usa"}.get(c, c)


@lru_cache(maxsize=None)
def fixture_views() -> tuple:
    """recorded_views' tuples of the fixture projects' --json steps
    (tests/_support/suite_json_contract_projects.py PROJECTS), run now:
    each project written to a temp folder of its own, `tjs run --no-input`,
    then its steps in order, as a golden book's views run (its JSON None
    when the stdout did not parse). A step without --json (close-year)
    must succeed: the next ones read what it wrote."""
    out = []
    env = _golden._env(0)
    for name, (files, run_dir, steps) in sorted(PROJECTS.items()):
        with tempfile.TemporaryDirectory(prefix="json-contract-") as tmp:
            top = Path(tmp) / name
            for rel, text in files.items():
                (top / rel).parent.mkdir(parents=True, exist_ok=True)
                (top / rel).write_text(text, encoding="utf-8")
            root = top / run_dir
            toml = (root / "taxjson.toml").read_text(encoding="utf-8")
            country, year = _project_country(toml), tomllib.loads(toml)["settings"].get("year")
            r = _golden._tjs(["run", "--no-input"], root, env)
            if r.returncode != 0:
                raise AssertionError(f"{name}: tjs run exited {r.returncode}:\n{r.stderr[-1500:]}")
            for i, step in enumerate(steps):
                if isinstance(step, dict) and "remove" in step:
                    (root / step["remove"]).unlink()
                    continue
                if isinstance(step, dict) and "write" in step:
                    (root / step["write"]).parent.mkdir(parents=True, exist_ok=True)
                    (root / step["write"]).write_text(step["text"], encoding="utf-8")
                    continue
                if isinstance(step, dict) and "substitute" in step:
                    path = root / step["substitute"]
                    text, n = re.subn(step["pattern"], step["with"],
                                      path.read_text(encoding="utf-8"), count=1)
                    if n != 1:
                        raise AssertionError(f"{name}: {step['substitute']} holds no "
                                             f"{step['pattern']!r}")
                    path.write_text(text, encoding="utf-8")
                    continue
                words = _golden.view_argv(step)
                r = _golden._tjs(words, root, env)
                if "--json" not in words:
                    if r.returncode != 0:
                        raise AssertionError(f"{name}: {' '.join(words)} exited {r.returncode}:\n"
                                             f"{r.stderr[-1500:]}")
                    continue
                # A --json prints a document, or nothing (a refusal, exit
                # other than 0), never other text.
                try:
                    doc = json.loads(r.stdout) if r.stdout.strip() else None
                except ValueError:
                    raise AssertionError(f"{name}: {' '.join(words)} printed text that is not "
                                         f"JSON (exit {r.returncode}): {r.stdout[:300]}") from None
                if doc is None and r.returncode == 0:
                    raise AssertionError(f"{name}: {' '.join(words)} printed nothing at exit 0")
                out.append((FIXTURE + name, country, f"{i}_{_golden.view_name(step)}", words,
                            r.returncode, doc, output_of(words, year)))
    return tuple(out)


def _step_exit(book: str, name: str):
    """The exit code the fixture step of `book` a fixture view `name` ran
    records ("exit"), None when it records none."""
    step = PROJECTS[book[len(FIXTURE):]][2][int(name.split("_", 1)[0])]
    return step.get("exit") if isinstance(step, dict) else None


def all_views() -> tuple:
    """The golden books' recorded --json views and the fixture projects'."""
    return recorded_views() + fixture_views()


def _held() -> dict:
    """{id: the countries a recorded or fixture view holds it on}."""
    out: dict = {}
    for _book, country, _name, _words, _exit, doc, o in all_views():
        if o is not None and doc is not None:
            out.setdefault(o, set()).add(country)
    return out


class TestEveryJsonHasAnEntry(unittest.TestCase):
    def test_each_command_and_tool(self):
        firsts = {o.split()[0] for o in J.SCHEMAS}
        missing = sorted(c for c in _json_commands() if c not in firsts)
        self.assertEqual(missing, [], "a --json without a json_contract.SCHEMAS entry")
        for tool in sorted(_json_tools()):
            with self.subTest(tool=tool):
                own, prints = tool in firsts, J.TOOL_OUTPUTS.get(tool)
                self.assertTrue(own != (prints is not None),
                                f"{tool}: an id of its own in SCHEMAS, or the command's it prints in TOOL_OUTPUTS")
                if prints is not None:
                    self.assertIn(prints, J.SCHEMAS)

    def test_each_id_names_a_live_command_or_tool(self):
        cmds, tools = _json_commands(), _json_tools()
        for o in J.SCHEMAS:
            first, *rest = o.split()
            with self.subTest(output=o):
                self.assertTrue(first in cmds or first in tools, f"{o}: no command or tool {first!r} takes --json")
                for w in rest:
                    if w.startswith("--") and first in cmds:
                        for alt in w.split("/"):
                            self.assertIn(alt, cmds[first], f"{o}: `tjs {first}` has no {alt}")
        self.assertEqual(sorted(set(J.TOOL_OUTPUTS) - tools), [], "TOOL_OUTPUTS names a tool without --json")
        self.assertEqual(sorted(set(J.COUNTRIES) - set(J.SCHEMAS)), [])

    def test_the_numbers(self):
        for o, n in J.SCHEMAS.items():
            self.assertIs(type(n), int, o)
            self.assertGreaterEqual(n, 1, o)


class TestEveryCallNamesItsOutput(unittest.TestCase):
    def test_a_named_output_is_one_the_registry_knows(self):
        bad = [f"{f}:{line}: {fn}(..., {named!r})" for f, line, fn, named, given in _calls()
               if given and named not in J.SCHEMAS]
        self.assertEqual(bad, [], "a schema= that is no json_contract.SCHEMAS id (a string literal)")

    def test_every_call_names_its_output(self):
        calls = _calls()
        self.assertTrue(any(fn == "json_out" for _f, _l, fn, _n, _g in calls), "no json_out call found")
        bad = [f"{f}:{line}: {fn}(doc) names no output" for f, line, fn, _named, given in calls if not given]
        self.assertEqual(bad, [], "name the output: json_out(doc, schema=ID), versioned(doc, ID)")

    def test_an_imported_name_is_counted(self):
        tree = ast.parse("from taxjson.lib.json_contract import versioned as v\n"
                         "from taxjson.lib.json_out import json_out as out\n"
                         "v(d, 'x')\nout(d)\nJ.versioned(d)\n")
        hits = [_namer(n, _aliases(tree)) for n in ast.walk(tree)]
        self.assertEqual([(fn, getattr(a, "value", a)) for fn, a in filter(None, hits)],
                         [("versioned", "x"), ("json_out", None), ("versioned", None)])

    def test_each_json_dump_names_its_output_or_says_what_it_writes(self):
        sites, naming = _dump_sites()
        self.assertIn(("src/taxjson/cli/tips.py", "cmd_tips"), naming)
        bad = sorted(f"{f}:{lines[0]}: {fn}" for (f, fn), lines in sites.items()
                     if (f, fn) not in naming and (f, fn) not in NOT_JSON_OUTPUT)
        self.assertEqual(bad, [], "a json.dump(s) in a function that names no output: print a --json document "
                                  "through versioned(doc, ID) or json_out(doc, schema=ID); a file it writes "
                                  "goes in NOT_JSON_OUTPUT with what it is")

    def test_not_json_output_is_true(self):
        sites, naming = _dump_sites()
        for key, why in sorted(NOT_JSON_OUTPUT.items()):
            with self.subTest(site=key):
                self.assertTrue(isinstance(why, str) and why)
                self.assertIn(key, sites, f"{key}: no json.dump(s) there now: remove it from NOT_JSON_OUTPUT")
                self.assertNotIn(key, naming, f"{key} names its output: remove it from NOT_JSON_OUTPUT")


class TestEveryRecordedViewIsVersioned(unittest.TestCase):
    def test_each_view(self):
        self.assertTrue(recorded_views())
        for book, _c, name, _words, code, doc, o in recorded_views():
            with self.subTest(book=book, view=name):
                self.assertIsNotNone(o, f"{book} {name}: no json_contract.SCHEMAS id prints it")
                if doc is None:
                    # Nothing parsed: a refusal prints nothing on stdout.
                    self.assertNotEqual(code, 0)
                    text = (_golden.GOLDEN / book / "expected" / "_views" / f"{name}.stdout.txt").read_text(
                        encoding="utf-8")
                    self.assertEqual(text, "", f"{book} {name}: --json printed text that is not JSON")
                    continue
                self.assertIsInstance(doc, dict, f"{book} {name}: a JSON object at the top")
                self.assertIs(type(doc.get("schema_version")), int,
                              f"{book} {name}: no integer schema_version at the top")
                self.assertEqual(doc["schema_version"], J.SCHEMAS[o], f"{book} {name}")

    def test_each_fixture_view(self):
        # A fixture project's step prints its document under the registry's
        # number, or nothing on a refusal (fixture_views refuses the rest),
        # at the exit code the step records.
        views = fixture_views()
        self.assertTrue(views)
        for book, _c, name, _words, code, doc, o in views:
            with self.subTest(book=book, view=name):
                self.assertIsNotNone(o, f"{book} {name}: no json_contract.SCHEMAS id prints it")
                self.assertEqual(code, _step_exit(book, name), f"{book} {name}: its exit code")
                if doc is None:
                    self.assertNotEqual(code, 0)
                    continue
                self.assertIsInstance(doc, dict)
                self.assertEqual(doc.get("schema_version"), J.SCHEMAS[o], f"{book} {name}")
        # The refusals it holds: carryover on a missing base book (TJ-5617);
        # sum, estimate and carryover on stale books, where divs-sum, plot-tax
        # and slip-audit print their documents and say box 18 was not applied
        # (TJ-5722).
        held = [(o, code, doc is None) for _b, _c, _n, _w, code, doc, o in views]
        for o, code in (("carryover", 2), ("carryover", 1), ("sum", 1), ("estimate", 1)):
            self.assertIn((o, code, True), held)
        said = [(o, doc["box18_split"]["applied"], doc["box18_split"]["why"])
                for _b, _c, _n, _w, _code, doc, o in views if o in ("divs-sum", "plot-tax", "slip-audit")]
        for o in ("divs-sum", "plot-tax", "slip-audit"):
            self.assertIn((o, True, None), said)
            self.assertIn((o, False, "missing"), said)

    def test_each_fixture_step_records_its_exit(self):
        for name, (_files, _dir, steps) in sorted(PROJECTS.items()):
            for i, step in enumerate(steps):
                if isinstance(step, dict) and ("remove" in step or "write" in step
                                               or "substitute" in step):
                    continue
                with self.subTest(project=name, step=i):
                    words = _golden.view_argv(step)
                    if "--json" in words:
                        self.assertIsInstance(step, dict, f"{words}: record its exit code")
                        self.assertIs(type(step.get("exit")), int, f"{words}: record its exit code")
                    else:
                        self.assertNotIn("exit", step if isinstance(step, dict) else {})

    def test_how_a_view_finds_its_output(self):
        self.assertEqual(output_of(["fx-cash", "--ledger", "v2", "--events", "--json"]), "fx-cash --ledger v2")
        self.assertEqual(output_of(["fx-cash", "--json"]), "fx-cash")
        self.assertEqual(output_of(["amt", "2024", "--json"]), "amt YEAR")
        self.assertEqual(output_of(["amt", "2024", "--json"], year=2025), "amt YEAR")
        self.assertEqual(output_of(["amt", "2024", "--json"], year=2024), "amt")
        self.assertEqual(_view_year("demo", "../2025"), 2025)
        self.assertEqual(_view_year("demo", "."), 2024)
        self.assertEqual(output_of(["amt", "--json"]), "amt")
        self.assertEqual(output_of(["compare", "--list", "--json"]), "compare --list")
        self.assertEqual(output_of(["checklist", "--reset", "--json"]), "checklist --done/--undo/--reset")
        self.assertEqual(output_of(["years", "--diff", "2024", "2025", "--json"]), "years --diff")
        self.assertEqual(output_of(["taxjson-sum-gains", "--json", "x.json"]), "taxjson-sum-gains")
        self.assertIsNone(output_of(["no-such", "--json"]))


class TestEveryOutputIsHeld(unittest.TestCase):
    def test_a_view_or_a_test(self):
        held = _held()
        for o in J.SCHEMAS:
            want = set(J.countries(o))
            with self.subTest(output=o):
                if o in UNHELD:
                    continue
                if o in PENDING_HOLD:
                    self.assertFalse(want <= held.get(o, set()), f"{o} is held now: remove it from PENDING_HOLD")
                    continue
                self.assertEqual(sorted(want - held.get(o, set())), [],
                                 f"{o}: no golden view holds it on these countries (tests/golden/*/book.json "
                                 f"`views`)")

    def test_the_lists(self):
        for name, ids in (("PENDING_HOLD", PENDING_HOLD), ("UNHELD", UNHELD)):
            self.assertEqual(sorted(set(ids) - set(J.SCHEMAS)), [], f"{name} names an id SCHEMAS does not")
        self.assertEqual(sorted(set(UNHELD) & set(PENDING_HOLD)), [])
        for o, why in PENDING_HOLD.items():
            self.assertTrue(isinstance(why, str) and why, o)

    def test_a_test_pins_each_unheld_output(self):
        for o, (why, module) in sorted(UNHELD.items()):
            with self.subTest(output=o):
                self.assertTrue(why)
                path = _paths.REPO / module
                self.assertTrue(path.is_file(), f"{o}: no {module}")
                text = path.read_text(encoding="utf-8")
                first = o.split()[0]
                self.assertTrue(first in text or first.replace("-", "_") in text, f"{module} never names {first}")
                pin = f'SCHEMAS["{o}"]'
                self.assertTrue("schema_version" in text and pin in text,
                                f"{module}: assert the document's schema_version is json_contract.{pin}")


class TestElectPendingFromItsFile(unittest.TestCase):
    """`tjs elections --pending --json` beside a work/pending_elections.json
    (the golden view holds the branch without one): the file's content
    under the registry's number, whatever number the file holds for its
    own format, or none. An account's entry is the file's as it is, and
    `wrong_country` (the saved elections the project's country does not
    know) is there for none too: [] (a reader could not tell none from a
    key it no longer knew; the re-read of 2026-12-05, its second review)."""

    PENDING = {"accounts": {"margin": {"schema_version": 1, "country": "canada", "pending": [
        {"event_id": "20251022-zza-zzb-51d7", "summary": "2025-10-22 merger: ZZA.TO to ZZB.US",
         "options": [{"election": "taxable_disposition", "description": "sale now", "hints": []}]}]}}}

    def test_the_file_under_the_registry_s_number(self):
        for own in (None, 7):
            with self.subTest(file_schema_version=own), tempfile.TemporaryDirectory() as d:
                pending = copy.deepcopy(self.PENDING)
                r = _tjs(_project(d, pending=pending if own is None else {"schema_version": own, **pending}),
                         "elections", "--pending", "--json")
                self.assertEqual(r.returncode, 0, r.stderr)
                doc = json.loads(r.stdout)
                self.assertEqual(doc.pop("schema_version"), J.SCHEMAS["elections --pending"])
                self.assertEqual(doc, {**self.PENDING, "wrong_country": []})


class TestTheDocsSayIt(unittest.TestCase):
    def test_settings_md_lists_every_output(self):
        text = SETTINGS.read_text(encoding="utf-8")
        i = text.find("\n## `--json` outputs\n")
        self.assertGreaterEqual(i, 0, "docs/settings.md: no `## `--json` outputs` section")
        section = text[i + 1:]
        stop = re.search(r"^## ", section[3:], re.M)
        section = section[:stop.start() + 3] if stop else section
        rows = re.findall(r"^\| `([^`]+)` \| (\d+) \|", section, re.M)
        listed = {o: int(n) for o, n in rows}
        self.assertEqual(len(rows), len(listed), "an output listed twice")
        self.assertEqual(listed, J.SCHEMAS)


# 6 and 7: the recorded key paths and the last release's numbers.
KEY_PATHS = _paths.FIXTURES / "json_contract" / "key_paths.json"
# The arrays every golden view prints empty, `<output>\t<path>` a line: their
# items' keys are recorded by no view (6). Kept by hand, never by the recorder.
EMPTY_ARRAYS = _paths.FIXTURES / "json_contract" / "empty_arrays.txt"
CHANGELOG = _paths.REPO / "CHANGELOG.md"
_RECORD = "TAXJSON_UPDATE_GOLDEN"           # = json-paths, or json-paths-force
_FIELD = re.compile(r"[a-z][a-z0-9]*(?:_[A-Za-z0-9]+)*\Z")
# The newest release: its "## vX.Y.Z (date)" heading, never a cancelled
# version's "## vX.Y.Z (cancelled)" (scripts/release.sh --cancel; backlog TJ-5830).
_RELEASE = RELEASE


def _kind(v) -> str:
    """A JSON value's type: a number is one type, int or float."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    return {str: "string", list: "array"}.get(type(v), "object")


@lru_cache(maxsize=None)
def _book_accounts(book: str) -> frozenset:
    """The account names of every taxjson.toml in a golden book's project,
    or in a fixture project's files."""
    if book.startswith(FIXTURE):
        files = PROJECTS[book[len(FIXTURE):]][0]
        texts = [t for rel, t in files.items() if Path(rel).name == "taxjson.toml"]
    else:
        texts = [p.read_text(encoding="utf-8")
                 for p in (_golden.GOLDEN / book / "project").rglob("taxjson.toml")]
    out: set = set()
    for t in texts:
        out |= set(tomllib.loads(t).get("accounts", {}))
    return frozenset(out)


def _keyed_by_data(d: dict, accounts: frozenset) -> bool:
    """Whether an object is keyed by data (6): a key that is no field name,
    or every key one of the project's accounts."""
    return bool(d) and (not all(_FIELD.match(k) for k in d) or set(d) <= accounts)


def _walk(nodes: list, path: str, out: dict) -> None:
    """Add to `out` ({path: types}) the paths under `path` of `nodes`, the
    values every view of one output has there ((value, its book's account
    names)), an object keyed by data in any of them as `{*}`."""
    if path:
        out.setdefault(path, set()).update(_kind(v) for v, _a in nodes)
    objs = [(v, a) for v, a in nodes if isinstance(v, dict)]
    if any(_keyed_by_data(v, a) for v, a in objs):
        groups = {"{*}": [(x, a) for v, a in objs for x in v.values()]}
    else:
        groups = {}
        for v, a in objs:
            for k, x in v.items():
                groups.setdefault(k, []).append((x, a))
    for k, xs in groups.items():
        _walk(xs, f"{path}.{k}" if path else k, out)
    items = [(x, a) for v, a in nodes if isinstance(v, list) for x in v]
    if items:
        _walk(items, path + "[]", out)


def key_paths(views=None) -> dict:
    """{output: {key path: its types, `|`-joined}} over every recorded and
    fixture view of each output (all_views, recorded_views' shape), both
    countries' together."""
    nodes: dict = {}
    for book, _c, _name, _words, _code, doc, o in (all_views() if views is None else views):
        if doc is not None and o is not None:
            nodes.setdefault(o, []).append((doc, _book_accounts(book)))
    out = {}
    for o, ns in sorted(nodes.items()):
        paths: dict = {}
        _walk(ns, "", paths)
        out[o] = {p: "|".join(sorted(t)) for p, t in sorted(paths.items())}
    return out


def empty_arrays(paths: dict) -> set:
    """{(output, path)} of the arrays no view prints an item of (`paths`:
    key_paths' answer): an `array` path with no `<path>[]` under it."""
    return {(o, p) for o, ps in paths.items() for p, t in ps.items()
            if "array" in t.split("|") and f"{p}[]" not in ps}


def held_empty_arrays() -> set:
    """EMPTY_ARRAYS' lines, as empty_arrays gives them."""
    return {tuple(ln.split("\t")) for ln in EMPTY_ARRAYS.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")}


def _retyped(was: str, now: str) -> bool:
    """A value of a type the path never had, where it had one (null aside:
    a value missing in today's data is no new type)."""
    before = set(was.split("|")) - {"null"}
    return bool(before and (set(now.split("|")) - {"null"}) - before)


def shape_problems(recorded: dict, now: dict, schemas: dict) -> list:
    """(kind, output, text) for each way today's paths (`now`, key_paths)
    are not the record's (KEY_PATHS' `outputs`): "same-number" (a path gone
    or retyped while the number stays), "re-record" (a moved number, an
    output new to the views or gone from them or from SCHEMAS)."""
    out = []
    redo = f"record them again: {_RECORD}=json-paths"
    for o, rec in sorted(recorded.items()):
        n = rec["schema_version"]
        if o not in schemas or o not in now:
            why = "not in SCHEMAS" if o not in schemas else "no golden view prints it"
            out.append(("re-record", o, f"{o}: recorded, but {why} now: {redo}"))
            continue
        if schemas[o] != n:
            out.append(("re-record", o, f"{o}: schema_version {n} -> {schemas[o]}: its paths are {n}'s: {redo}"))
            continue
        gone = sorted(set(rec["paths"]) - set(now[o]))
        retyped = sorted(f"{p} ({t} -> {now[o][p]})" for p, t in rec["paths"].items()
                         if p in now[o] and _retyped(t, now[o][p]))
        if gone or retyped:
            out.append(("same-number", o, f"{o}: " + "; ".join(
                ([f"gone: {', '.join(gone[:8])}" + (f" +{len(gone) - 8} more" if len(gone) > 8 else "")]
                 if gone else []) + ([f"another type: {', '.join(retyped[:8])}"] if retyped else []))
                + f" while schema_version stays {n}: a key removed, renamed or moved, or a value of "
                  f"another type, raises SCHEMAS[{o!r}] (docs/upgrading.md says it), then {redo}"))
    out += [("re-record", o, f"{o}: no key paths recorded: {redo}") for o in sorted(set(now) - set(recorded))]
    return out


_STAYS = "schema_version stays"


def _flag_words(words: list) -> bool:
    """Whether `words` (after the command, before `--json`) are flags,
    years or a flag's value: a mode's words, never prose."""
    return all(w.startswith("-") or _YEAR.match(w)
               or (k > 0 and words[k - 1].startswith("--") and re.fullmatch(r"[\w./-]+", w))
               for k, w in enumerate(words))


def _paren_span(raw: list, k: int):
    """(k, the raw token index closing the parenthesis token `k` opens)."""
    depth = 0
    for e in range(k, len(raw)):
        depth += raw[e].count("(") - raw[e].count(")")
        if depth <= 0:
            return k, e
    return k, len(raw) - 1


def _paren_of(raw: list, i: int):
    """(the raw token index of the "(" holding token `i`, of its ")") or
    None: `i` is in no parenthesis of the line."""
    depth = -raw[i].split("--json")[0].count("(")
    k = i
    while depth >= 0 and k > 0:
        k -= 1
        depth += raw[k].count(")") - raw[k].count("(")
    return None if depth >= 0 else _paren_span(raw, k)


def _stays_first(raw: list, a: int, b: int, jsons: set) -> bool:
    """Whether raw tokens a..b say "schema_version stays" before any other
    `--json` (their indices `jsons`): the exemption binds to the mention
    it follows, never to one after another mention."""
    for k in range(a, b + 1):
        if k in jsons:
            return False
        if "schema_version" in raw[k] and k < b and raw[k + 1].lstrip("`").startswith("stays"):
            return True
    return False


def _exempt(raw: list, i: int, end: int, jsons: set) -> bool:
    """Whether the mention whose `--json` is raw token `i` (its last word
    `end`) is followed by its own "(schema_version stays)", or, inside a
    parenthesis, by "schema_version stays" there before another mention."""
    if end + 1 < len(raw) and raw[end + 1].startswith("("):
        q = _paren_span(raw, end + 1)
        return _stays_first(raw, q[0], q[1], jsons - {i})
    p = _paren_of(raw, i)
    return p is not None and _stays_first(raw, i + 1, p[1], jsons)


def _command_words(toks: list, j: int) -> list:
    """The words of the command `toks[j]` starts (`tjs <command>` or
    `taxjson-<tool>`): the command and the flags, years and flag values
    after it."""
    k0 = j + 1 if toks[j] == "tjs" else j
    k = k0 + 1
    while k < len(toks) and _flag_words([toks[k]]) and toks[k] != "--json":
        k += 1
    return toks[k0:k]


def _scan(text: str) -> list:
    """[(SCHEMAS id or None, exempt)] for each `--json` a CHANGELOG line
    holds, in order (json_mentions); None where no form pairs it with an
    output (unpaired_json)."""
    raw = text.replace("`'s", "'s").replace("`", " ` ").split()
    raw = [t for t in raw if t != "`"]
    toks = [t.strip(".,;:()'\"") for t in raw]
    toks = [t[:-2] if t.endswith("'s") else t for t in toks]
    jsons = {k for k, t in enumerate(toks) if t == "--json"}
    out: list = []

    def cmd_at(k: int) -> bool:
        return (toks[k] == "tjs" and k + 1 < len(toks)) or toks[k].startswith("taxjson-")

    def last_word(j: int) -> int:
        return (j if toks[j] == "tjs" else j - 1) + len(_command_words(toks, j))

    def named(j: int) -> str:
        """The output command `toks[j]` names (a tool by the command whose
        document it prints)."""
        w = toks[j + 1] if toks[j] == "tjs" else toks[j]
        return J.TOOL_OUTPUTS.get(w, w)
    commands = {named(k): k for k in reversed(range(len(toks))) if cmd_at(k)}
    for i in sorted(jsons):
        words, end, paren = None, i, None
        j = next((k for k in range(i - 1, max(-1, i - 8), -1) if cmd_at(k)), None)
        if j is not None and toks[j + 1 if toks[j] == "tjs" else j:i] and \
                _flag_words(toks[j + 2 if toks[j] == "tjs" else j + 1:i]):
            words = toks[j + 1 if toks[j] == "tjs" else j:i + 1]
        elif i + 2 < len(toks) and toks[i + 1] == "of" and cmd_at(i + 2):
            # the `--json` of `tjs sum [flags]`
            words, end = _command_words(toks, i + 2) + ["--json"], last_word(i + 2)
        elif (paren := _paren_of(raw, i)) is not None and not any(
                cmd_at(k) for k in range(paren[0], i)):
            # In a parenthesis: the command the parenthesis follows (`tjs
            # years`' (`--json` `totals.income`)), or the line's one
            # command (`tjs handoff` ... (`--json` too)); with its flags
            # there (`tjs elections` ... (`--pending --json`)). A line
            # naming two commands says which by the first form.
            inner = [t for t in toks[paren[0]:i] if t]
            flags = inner if inner and _flag_words(inner) else []
            before = [k for k in range(paren[0] - 1, -1, -1) if toks[k]]
            j = next((k for k in before[:6] if cmd_at(k)), None)
            if j is not None and before[0] == last_word(j):
                words = _command_words(toks, j) + flags + ["--json"]
            elif len(commands) == 1:
                words = _command_words(toks, next(iter(commands.values()))) + flags + ["--json"]
        o = None if not words or words[0] == "--json" else (
            output_of(words) or J.TOOL_OUTPUTS.get(words[0]))
        out.append((o, o is not None and _exempt(raw, i, end, jsons)))
    return out


def json_mentions(text: str) -> list:
    """[(SCHEMAS id, exempt)] for each `--json` output a CHANGELOG line names,
    in order: `tjs <command> [flags] --json`, `taxjson-<tool> --json`, `tjs
    <command>`'s `--json` and the `--json` of `tjs <command> [flags]` (the
    words between the command and `--json` all flags, years or a flag's
    value: a line's prose between two commands names neither); a `--json` in
    a parenthesis, with no command before it there: the command the
    parenthesis follows (`tjs years`' (`--json` `totals.income`)), else the
    one command the line names (`tjs handoff` ... nothing on stdout
    (`--json` too)), the flags before it there kept (`tjs elections` ...
    (`--pending --json`)). `exempt`: the mention is followed by its own
    "(schema_version stays)", or, inside a parenthesis, by "schema_version
    stays" there with no other mention between: the exemption is the
    mention's own, never another's."""
    return [(o, x) for o, x in _scan(text) if o is not None]


def unpaired_json(text: str) -> int:
    """How many `--json` a CHANGELOG line holds that no form of
    json_mentions pairs with an output, when the line names a command
    (`tjs <command>`, `taxjson-<tool>`): a change to a document the check
    cannot see, or one it cannot tell whose (a bracketed `--json` in a line
    naming two commands, not right after either). A line naming no command
    (the contract's own tooling) has none."""
    words = text.replace("`", " ").split()
    if not any(w.strip(".,;:()'\"") == "tjs" or w.strip(".,;:()'\"").startswith("taxjson-")
               for w in words):
        return 0
    return sum(1 for o, _x in _scan(text) if o is None)


def json_outputs_named(text: str) -> list:
    """The SCHEMAS ids a CHANGELOG line names (json_mentions), each once."""
    out: list = []
    for o, _x in json_mentions(text):
        if o not in out:
            out.append(o)
    return out


def _unreleased_lines(text: str) -> list:
    """The bullets of every "### Changed..." and "### Fixed..." section
    under "## Unreleased" (a bullet's later lines joined to it)."""
    m = re.search(r"^## Unreleased[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    out: list = []
    for sec in re.split(r"^(?=### )", m.group(1) if m else "", flags=re.M):
        if not sec.startswith(("### Changed", "### Fixed")):
            continue
        for ln in sec.splitlines()[1:]:
            if ln.startswith("- "):
                out.append(ln[2:])
            elif ln.strip() and out:
                out[-1] += " " + ln.strip()
    return out


def changelog_problems(text: str, schemas: dict, release: dict) -> list:
    """Each output an Unreleased "### Changed" or "### Fixed" line names
    (json_mentions) whose number is `release`'s (KEY_PATHS' {"name",
    "schemas"}), unless that mention says "(schema_version stays)"; when one
    is named and the CHANGELOG's newest release is not `release`, the
    baseline is to record again. And each such line that names a command
    and holds a `--json` no form pairs with an output (unpaired_json): the
    check cannot tell whose document changed, so it never passes it."""
    lines = _unreleased_lines(text)
    out = [f"an Unreleased line holds a `--json` the check cannot pair with one output "
           f"({ln[:90]}...): a `--json` is read as a command's right after it (`tjs sum --json`, "
           f"`tjs sum`'s `--json`, `tjs years`' (`--json` `totals.income`)), or in a parenthesis "
           f"of a line naming that one command; a line naming two commands, or a command with no "
           f"--json, fails even when it is right: write it `tjs <command> --json` "
           f"(e.g. \"nothing on stdout (`tjs handoff --json` too; schema_version stays)\")"
           for ln in lines if unpaired_json(ln)]
    named = [(ln, o) for ln in lines for o, exempt in json_mentions(ln) if not exempt]
    newest = _RELEASE.search(text)
    if named and (newest is None or newest.group(1) != release["name"]):
        return out + [f"the release baseline is {release['name']}, the CHANGELOG's newest release "
                      f"{newest.group(1) if newest else 'none'}: record it again: {_RECORD}=json-paths"]
    for ln, o in named:
        if o in schemas and release["schemas"].get(o) == schemas[o]:
            p = (f"{o}: schema_version is still {schemas[o]}, the {release['name']} number, but an "
                 f"Unreleased line names its --json ({ln[:90]}...): raise SCHEMAS[{o!r}], or follow "
                 f"the mention with \"({_STAYS})\" (an added key, a fixed value)")
            if p not in out:
                out.append(p)
    return out


def _release_schemas(tag: str) -> dict:
    """SCHEMAS as release `tag` had it (git show; for recording only)."""
    src = subprocess.run(["git", "-C", str(_paths.REPO), "show", f"{tag}:src/taxjson/lib/json_contract.py"],
                         capture_output=True, text=True, check=True).stdout
    for n in ast.parse(src).body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and "SCHEMAS" in [
                getattr(t, "id", "") for t in (n.targets if isinstance(n, ast.Assign) else [n.target])]:
            return ast.literal_eval(n.value)
    raise LookupError(f"{tag}: no SCHEMAS in its json_contract.py")


def _record(force: bool) -> None:
    """Write KEY_PATHS: today's paths under today's numbers, and the
    CHANGELOG's newest release with its SCHEMAS. Refused when an output
    would lose a path under the same number, unless `force`."""
    now = key_paths()
    if KEY_PATHS.is_file() and not force:
        old = json.loads(KEY_PATHS.read_text(encoding="utf-8"))["outputs"]
        bad = [t for kind, _o, t in shape_problems(old, now, J.SCHEMAS) if kind == "same-number"]
        if bad:
            raise AssertionError(f"not recorded ({_RECORD}=json-paths-force drops them):\n" + "\n".join(bad))
    tag = _RELEASE.search(CHANGELOG.read_text(encoding="utf-8")).group(1)
    doc = {"about": "tests/test_json_contract.py (6, 7): each --json output's key paths and their "
                    "types in the golden views and the fixture projects' steps, and SCHEMAS at the "
                    f"last release; {_RECORD}=json-paths records them",
           "release": {"name": tag, "schemas": _release_schemas(tag)},
           "outputs": {o: {"schema_version": J.SCHEMAS[o], "paths": p} for o, p in now.items()}}
    KEY_PATHS.parent.mkdir(parents=True, exist_ok=True)
    KEY_PATHS.write_text(json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def _recorded() -> dict:
    mode = os.environ.get(_RECORD, "")
    if mode in ("json-paths", "json-paths-force"):
        _record(force=mode == "json-paths-force")
    return json.loads(KEY_PATHS.read_text(encoding="utf-8"))


class TestEveryOutputKeepsItsKeyPaths(unittest.TestCase):
    """6: today's golden views against KEY_PATHS."""

    maxDiff = None

    def test_the_recorded_paths(self):
        problems = shape_problems(_recorded()["outputs"], key_paths(), J.SCHEMAS)
        self.assertEqual([t for _k, _o, t in problems], [])

    def test_a_removed_or_renamed_key_fails_and_an_added_one_passes(self):
        doc = {"schema_version": 1, "rows": [{"symbol": "ZZQA.TO", "amount": 1.5}],
               "totals": {"CAD": 1.5}, "by_account": {"margin": {"n": 1}}}
        views = [("demo", "canada", "x", ["x", "--json"], 0, doc, "x")]
        rec = {o: {"schema_version": 1, "paths": p} for o, p in key_paths(views).items()}
        self.assertEqual(sorted(rec["x"]["paths"]), [
            "by_account", "by_account.{*}", "by_account.{*}.n", "rows", "rows[]", "rows[].amount",
            "rows[].symbol", "schema_version", "totals", "totals.{*}"])

        def now(**change):
            d = copy.deepcopy(doc)
            d["rows"][0].update(change)
            return key_paths([("demo", "canada", "x", ["x", "--json"], 0, d, "x")])
        self.assertEqual(shape_problems(rec, now(added="y"), {"x": 1}), [])
        self.assertEqual(shape_problems(rec, now(amount=None), {"x": 1}), [])
        renamed = now(sym="ZZQA.TO")
        del renamed["x"]["rows[].symbol"]
        kinds = [(k, o) for k, o, _t in shape_problems(rec, renamed, {"x": 1})]
        self.assertEqual(kinds, [("same-number", "x")])
        self.assertEqual([(k, o) for k, o, _t in shape_problems(rec, now(amount="1.50"), {"x": 1})],
                         [("same-number", "x")])
        self.assertEqual([(k, o) for k, o, _t in shape_problems(rec, renamed, {"x": 2})], [("re-record", "x")])

    def test_what_no_view_reaches_is_held(self):
        # The outputs no golden view prints have no recorded paths: exactly
        # UNHELD's, so one more is added there on purpose, with why.
        recorded = _recorded()["outputs"]
        self.assertEqual(sorted(set(J.SCHEMAS) - set(recorded)), sorted(UNHELD))
        # The arrays every view prints empty: their items' keys are unseen.
        # One newly empty (a new key, or one that lost its items) is added
        # to EMPTY_ARRAYS on purpose; one a view now fills leaves it.
        now = empty_arrays(key_paths())
        held = held_empty_arrays()
        self.assertEqual(sorted(now - held), [], f"newly always empty: add to {EMPTY_ARRAYS.name}")
        self.assertEqual(sorted(held - now), [], f"a view prints their items now: take them out of "
                                                 f"{EMPTY_ARRAYS.name} and record the paths")

    def test_an_object_keyed_by_data_is_one_path(self):
        acc = _book_accounts("demo")
        self.assertIn("margin", acc)
        self.assertTrue(_keyed_by_data({"CAD": 1, "USD": 2}, acc))
        self.assertTrue(_keyed_by_data({"2024": 1}, acc))
        self.assertTrue(_keyed_by_data({"margin": 1, "tfsa": 2}, acc))
        self.assertFalse(_keyed_by_data({"margin": 1, "year": 2}, acc))
        self.assertFalse(_keyed_by_data({"part_I": [], "part_II_totals": {}}, acc))
        self.assertFalse(_keyed_by_data({}, acc))


class TestAChangedLineMovesTheNumber(unittest.TestCase):
    """7: the CHANGELOG's Unreleased "### Changed" and "### Fixed" lines
    naming a --json, and those holding one the check cannot pair."""

    maxDiff = None

    def test_the_changelog(self):
        self.assertEqual(changelog_problems(CHANGELOG.read_text(encoding="utf-8"), J.SCHEMAS,
                                            _recorded()["release"]), [])

    def test_a_cancelled_version_is_no_release(self):
        """Backlog TJ-5830: `scripts/release.sh vX.Y.Z --cancel` leaves "## vX.Y.Z
        (cancelled)" above the newest release and gives the version's notes,
        `--json` lines among them, back to "## Unreleased". Read as the newest
        release, the cancel's record failed this check ("record it again", from
        a tag already gone) in its own pull request. The copy is that record,
        made by the script's own merge on today's CHANGELOG.md."""
        real = CHANGELOG.read_text(encoding="utf-8")
        copy = cancelled_copy(real)
        self.assertRegex(copy, r"\n## v\d+\.\d+\.\d+ \(cancelled\)\n")
        self.assertEqual(_RELEASE.search(copy).group(1), _RELEASE.search(real).group(1))
        self.assertEqual(_unreleased_lines(copy), _unreleased_lines(real))
        release = _recorded()["release"]
        self.assertEqual(changelog_problems(copy, J.SCHEMAS, release),
                         changelog_problems(real, J.SCHEMAS, release))
        # A line naming a --json under a cancelled version passes as under the
        # release before it; a release's heading there asks to record again.
        log = ("# Changelog\n\n## Unreleased\n\n### Changed\n\n- `tjs sum --json` drops `x`.\n\n"
               "## v9.0.1 (cancelled)\n\nNot released: what it held is in the next release.\n\n"
               "## v9.0.0 (2026-01-01)\n\n- Old.\n")
        rel = {"name": "v9.0.0", "schemas": {"sum": 1}}
        self.assertEqual(changelog_problems(log, {"sum": 2}, rel), [])
        said = changelog_problems(log.replace(" (cancelled)", " (2026-01-02)"), {"sum": 2}, rel)
        self.assertIn("the CHANGELOG's newest release v9.0.1: record it again", said[0])

    def test_the_lines_it_reads(self):
        self.assertEqual(json_outputs_named("`tjs sum --json`'s `dividend` and `tjs estimate --json`"),
                         ["sum", "estimate"])
        self.assertEqual(json_outputs_named("tjs elections --pending --json; `taxjson-sum-gains --json`"),
                         ["elections --pending", "taxjson-sum-gains"])
        self.assertEqual(json_outputs_named("`tjs fx-cash --ledger v2 --json` and tjs amt 2024 --json"),
                         ["fx-cash --ledger v2", "amt YEAR"])
        self.assertEqual(json_outputs_named("tjs sum and the estimate --json; its --json"), [])
        # A command's `--json` and the `--json` of a command name it too.
        self.assertEqual(json_outputs_named("`tjs carryover`'s `--json` drops `x`; the --json of "
                                            "`tjs sum` and the `--json` of `tjs elections --pending`"),
                         ["carryover", "sum", "elections --pending"])
        # The exemption is the mention's own: it names one output.
        self.assertEqual(json_mentions("`taxjson-sum-gains --json` (schema_version stays) and "
                                       "`taxjson-sum-income --json` gain `box18` (an added key: "
                                       "schema_version stays)"),
                         [("taxjson-sum-gains", True), ("taxjson-sum-income", False)])
        self.assertEqual(json_mentions("`tjs carryover`'s `--json` (an added key; schema_version "
                                       "stays)"), [("carryover", True)])
        # A tool printing its command's document names that output.
        self.assertEqual(json_outputs_named("`tjs carryover --json` (and `taxjson-carryover --json`) "
                                            "is `schema_version` 3"), ["carryover"])
        # A `--json` in a parenthesis: of the command the parenthesis follows,
        # else of the one command the line names (TJ-5660's line, the first
        # one, was read as naming nothing).
        self.assertEqual(json_mentions("Leave T5 box 18 out of `tjs close-year`'s Income and "
                                       "`tjs years`' (`--json` `totals.income`), as `tjs sum`'s "
                                       "taxable SUBTOTAL leaves them out"), [("years", False)])
        # A line naming two commands says whose its bracketed `--json` is:
        # left to the reader it is unpaired (the first command was taken,
        # and was the wrong one where a later command's document changed).
        loose = ("Refuse stale books in `tjs handoff`, as `tjs sum` and `tjs carryover` do: exit "
                 "1, nothing on stdout (`--json` too; schema_version stays), before it reads")
        self.assertEqual((json_mentions(loose), unpaired_json(loose)), ([], 1))
        self.assertEqual(json_mentions(loose.replace("(`--json` too", "(`tjs handoff --json` too")),
                         [("handoff", True)])
        for line in ("Make `tjs sum` agree with `tjs divs-sum`, whose total moved (`--json` "
                     "`capital_gains_dividends.totals`).",
                     "After `tjs run`, `tjs divs-sum` shows box 18 apart (`--json` "
                     "`capital_gains_dividends`)."):
            with self.subTest(line=line):
                self.assertEqual((json_mentions(line), unpaired_json(line)), ([], 1))
        self.assertEqual(json_outputs_named("Name the problem in `tjs checklist`'s handoff step when "
                                            "`tjs handoff` refuses (`tjs checklist --json`: the "
                                            "step's `detail` is the error, `do` the fix)"),
                         ["checklist"])
        # The flags in the parenthesis are the mode's.
        self.assertEqual(json_outputs_named("`tjs elections` now lists the pending ones first "
                                            "(`--pending --json` `events`)."), ["elections --pending"])
        # "schema_version stays" exempts the mention it follows, never one
        # before another mention.
        self.assertEqual(json_mentions("Leave box 18 out of `tjs years`' (`--json` `totals.income`; "
                                       "`tjs sum --json` keeps its keys, schema_version stays)."),
                         [("years", False), ("sum", True)])
        self.assertEqual(json_mentions("`tjs sum --json` (and `tjs estimate --json`, schema_version "
                                       "stays)"), [("sum", False), ("estimate", True)])
        self.assertEqual(json_outputs_named("Leave out of `tjs slip-audit`, and say so, an account "
                                            "whose book is missing: \"not compared\" (exit 1, `--json` "
                                            "`not_compared` kind `no-books`), as for a base book"),
                         ["slip-audit"])
        self.assertEqual(json_outputs_named("Stop `tjs carryover` with exit 2: it left that account's "
                                            "sales out (`--json`: `missing_books`)."), ["carryover"])
        # A `--json` no form pairs, in a line naming a command: the check
        # cannot tell whose document changed, so the line fails (below).
        self.assertEqual(unpaired_json("tjs sum and the estimate --json; its --json"), 2)
        self.assertEqual(unpaired_json("`tjs form-export`: `--json` readiness"), 1)
        self.assertEqual(unpaired_json("Fix `tjs close-year` (`--json` too)"), 1)     # no output of its own
        self.assertEqual(unpaired_json("A `--json` document can no longer lose a key"), 0)
        self.assertEqual(unpaired_json("`tjs years`' (`--json` `totals.income`)"), 0)
        log = ("# Changelog\n\n## Unreleased\n\n### Fixed\n\n- `tjs gains --json` fixed.\n"
               "- `tjs dil --json` (schema_version stays) gives the right figure.\n\n"
               "### Changed\n\n- `tjs sum --json` drops `x`.\n- `tjs divs --json` (an added key:\n  "
               "schema_version stays) gains `y`.\n- `tjs roc --json` gains `v` (schema_version "
               "stays).\n\n### Changed: tools\n\n- `tjs list --json` gains `z`.\n\n"
               "### Added\n\n- `tjs fees --json` is new.\n\n"
               "## v9.0.0 (2026-01-01)\n\n### Changed\n\n- `tjs stats --json` drops `w`.\n")
        rel = {"name": "v9.0.0", "schemas": {"sum": 1, "divs": 1, "list": 1, "stats": 1, "gains": 1,
                                             "dil": 1, "roc": 1, "fees": 1}}
        now = {"sum": 1, "divs": 1, "list": 2, "stats": 1, "gains": 1, "dil": 1, "roc": 1, "fees": 1}
        # A Fixed line too; a "schema_version stays" that is not the mention's own exempts nothing.
        self.assertEqual([p.split(":")[0] for p in changelog_problems(log, now, rel)],
                         ["gains", "sum", "roc"])
        self.assertEqual(changelog_problems(log, dict(now, sum=2, gains=2, roc=2), rel), [])
        self.assertEqual(len(changelog_problems(log, now, dict(rel, name="v8.0.0"))), 1)
        self.assertIn("record it again", changelog_problems(log, now, dict(rel, name="v8.0.0"))[0])
        # An unpaired `--json` fails its line, whatever the numbers.
        odd = log.replace("- `tjs gains --json` fixed.\n",
                          "- `tjs gains --json` fixed.\n- `tjs fees`: `--json` gains `v`.\n")
        said = changelog_problems(odd, dict(now, sum=2, gains=2, roc=2), rel)
        self.assertEqual([p[:40] for p in said], ["an Unreleased line holds a `--json` the "])
        # ...saying a correct line worded loosely fails too, and the form taken.
        self.assertIn("fails even when it is right", said[0])
        self.assertIn("(`tjs handoff --json` too; schema_version stays)", said[0])


if __name__ == "__main__":
    unittest.main()
