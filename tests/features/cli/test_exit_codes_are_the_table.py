"""The exit codes are one table in code (backlog TJ-5645): src/taxjson/lib/
exit_codes.py names each code, docs/commands.md's "Exit codes" table says
them, and the two are held equal here, read with `ast` (the module's names
and values) and from the page (its rows). Every exit code in src/taxjson
names its code (TJ-5891; the re-read of 2026-12-09 counted 169 literals
given to an exit, TJ-5645 took the 156 of cli/ and bin/, the re-read of
2026-12-10 found the rest where most of the contract's codes are made):

- no integer literal is given to `SystemExit`, `sys.exit` or `os._exit`;
- none as a call's `code=` (`fail(..., code=2)`) or a parameter's default
  (`def fail(..., code=1)`), but a row's field of that name;
- none returned by a tool's `main` (`return 2`: the console script's exit),
  nor as the code of the (stop, code) pair a tool's helper returns to it
  (`return True, 2`), nor assigned to a name that holds one (`rc = 2`,
  `code, tail = 1, ...`, `rc = max(rc, 1)`: the review of 2026-12-10 found 33
  the first rules did not read);
- none of the table's codes but 0 compared with a code (`.returncode`,
  `.code`, a name `code` / `rc`): a reader names it too, or a move of a code
  leaves it reading the old one (`e.returncode == 3`), and no other meaning
  rides on a code (exit 3 meant "no match" between `tjs audit` and its tool:
  TJ-5892). 0 is every program's success; another program's own code
  (git's) is named in its module as that program's;
- an upper-case name given to an exit is a table code's.

The three codes named before the table (the views' refusal, a broken pipe,
elections required) are the table's.

Nothing here is run: the tests read the source and the page."""
import ast
import re
import unittest

import _paths

SRC = _paths.SRC / "taxjson"
TABLE_MODULE = SRC / "lib" / "exit_codes.py"
COMMANDS = _paths.REPO / "docs" / "commands.md"


def _module_codes() -> dict:
    """{name: value} of the module's integer constants (`NAME = <int>`, or
    `NAME = OTHER` naming one), read with ast."""
    out: dict = {}
    for n in ast.parse(TABLE_MODULE.read_text(encoding="utf-8")).body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            name, v = n.targets[0].id, n.value
            if isinstance(v, ast.Constant) and type(v.value) is int:
                out[name] = v.value
            elif isinstance(v, ast.Name) and v.id in out:
                out[name] = out[v.id]
    return out


def _table() -> dict:
    """{code: its words} as TABLE says them, the codes by the names its keys
    are, in its order (read with ast)."""
    codes = _module_codes()
    for n in ast.parse(TABLE_MODULE.read_text(encoding="utf-8")).body:
        if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "TABLE":
            return {codes[k.id]: ast.literal_eval(v) for k, v in zip(n.value.keys, n.value.values)}
    raise AssertionError("lib/exit_codes.py: no TABLE")


def _table_keys() -> list:
    """The codes TABLE lists, in order."""
    return list(_table())


def _doc_rows() -> dict:
    """{code: its meaning} of docs/commands.md's exit-code table, in its
    order (a `\\|` in a cell is the page's escape of `|`)."""
    text = COMMANDS.read_text(encoding="utf-8")
    at = text.index("**Exit codes**")
    rows: dict = {}
    for line in text[at:].splitlines()[1:]:
        if rows and not line.startswith("|"):
            break
        m = re.match(r"^\| (\d+) \| (.*) \|$", line)
        if m:
            rows[int(m.group(1))] = m.group(2).replace("\\|", "|")
    return rows


def _doc_codes() -> list:
    """The codes of docs/commands.md's exit-code table, in its order."""
    return list(_doc_rows())


def _trees():
    """(file, its parsed tree) of each module in src/taxjson."""
    for p in sorted(SRC.rglob("*.py")):
        yield p.relative_to(_paths.REPO).as_posix(), ast.parse(p.read_text(encoding="utf-8"))


def _exit_calls():
    """(file, line, the argument node) of each exit call in src/taxjson:
    `SystemExit(x)`, `sys.exit(x)`, `os._exit(x)`."""
    for rel, tree in _trees():
        for n in ast.walk(tree):
            if not (isinstance(n, ast.Call) and n.args):
                continue
            f = n.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            if name == "SystemExit" or name == "_exit" or (
                    name == "exit" and isinstance(f, ast.Attribute)
                    and isinstance(f.value, ast.Name) and f.value.id in ("sys", "os")):
                yield rel, n.lineno, n.args[0]


def _int_in(node) -> bool:
    """An integer literal anywhere in `node`."""
    return any(isinstance(c, ast.Constant) and type(c.value) is int for c in ast.walk(node))


# A call whose `code=` is a field of the row it makes, not an exit's: {(file,
# the callee): what the code is}.
_FIELDS_NAMED_CODE = {
    ("src/taxjson/lib/brokerages/rbc_direct.py", "RbcRow"):
        "the activity code an RBC description carries (its `m.group(1)`)",
}
# What holds an exit code in a comparison: an attribute `.returncode` or
# `.code`, a name `code`, `rc`, `returncode`, `exit_code`.
_CODE_ATTRS = ("returncode", "code")
_CODE_NAMES = ("code", "rc", "returncode", "exit_code")


def _holds_a_code(n) -> bool:
    return ((isinstance(n, ast.Attribute) and n.attr in _CODE_ATTRS)
            or (isinstance(n, ast.Name) and n.id in _CODE_NAMES))


def _table_numbers(n) -> list:
    """The table's codes but 0 that `n` (one side of a comparison: a
    literal, or a tuple, list or set of them) names by number."""
    items = n.elts if isinstance(n, (ast.Tuple, ast.List, ast.Set)) else [n]
    return [c.value for c in items if isinstance(c, ast.Constant) and type(c.value) is int
            and c.value in _table_keys() and c.value != 0]


def _main_codes(v):
    """The integer literals in a `return`'s value positions: a constant, an
    `a if c else b`'s branches, an `x or y`'s operands (not a comparison
    inside it: `1 if len(x) == 1 else 2` counts its 1 and 2, not the test)."""
    if isinstance(v, ast.Constant) and type(v.value) is int:
        yield v
    elif isinstance(v, ast.IfExp):
        yield from _main_codes(v.body)
        yield from _main_codes(v.orelse)
    elif isinstance(v, ast.BoolOp):
        for x in v.values:
            yield from _main_codes(x)


def _value_codes(v):
    """`_main_codes`, and the arguments of a `max(...)` / `min(...)` (`rc =
    max(rc, 1)`: the worse of two codes)."""
    yield from _main_codes(v)
    if isinstance(v, ast.Call) and getattr(v.func, "id", "") in ("max", "min"):
        for x in v.args:
            yield from _value_codes(x)
    elif isinstance(v, ast.IfExp):
        yield from (c for x in (v.body, v.orelse) for c in _value_codes(x)
                    if not isinstance(x, ast.Constant))
    elif isinstance(v, ast.BoolOp):
        yield from (c for x in v.values for c in _value_codes(x) if not isinstance(x, ast.Constant))


def _code_assignments(tree):
    """(line, source) of each assignment of an integer literal to a name that
    holds an exit code (_CODE_NAMES), alone or in a tuple assignment."""
    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            for tg in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                pairs = ([(tg, n.value)] if isinstance(tg, ast.Name) else
                         list(zip(tg.elts, n.value.elts))
                         if isinstance(tg, ast.Tuple) and isinstance(n.value, ast.Tuple) else [])
                for name, value in pairs:
                    if (isinstance(name, ast.Name) and name.id in _CODE_NAMES
                            and list(_value_codes(value))):
                        yield n.lineno, ast.unparse(n)


def _stop_codes(tree):
    """(line, source) of each `return True, <int literal>, ...`: the (stop,
    code) pair a tool's helper returns to its main."""
    for n in ast.walk(tree):
        if (isinstance(n, ast.Return) and isinstance(n.value, ast.Tuple)
                and len(n.value.elts) >= 2 and isinstance(n.value.elts[0], ast.Constant)
                and n.value.elts[0].value is True and list(_value_codes(n.value.elts[1]))):
            yield n.lineno, ast.unparse(n)


def _returns(node):
    """The `return` statements of a function, not of a function in it."""
    for ch in ast.iter_child_nodes(node):
        if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(ch, ast.Return):
            yield ch
        yield from _returns(ch)


class TestTheTableIsTheDocs(unittest.TestCase):

    def test_each_code_once_in_both(self):
        doc, table = _doc_codes(), _table_keys()
        self.assertEqual(doc, sorted(set(doc)), "the page lists a code twice, or out of order")
        self.assertEqual(table, doc)

    def test_each_codes_words_are_the_pages(self):
        # The words too, not the numbers alone (the review of 2026-12-10).
        self.assertEqual(_table(), _doc_rows())

    def test_every_named_code_is_in_the_table(self):
        codes = _module_codes()
        self.assertLessEqual(set(codes.values()), set(_table_keys()))
        self.assertEqual(codes["VIEW_REFUSED"], codes["EXIT_FAILURE"])

    def test_the_codes_named_before_the_table_are_its_own(self):
        from taxjson.bin import taxjson_corp_actions
        from taxjson.lib import cli_diag, exit_codes, pipeline
        self.assertIs(pipeline.VIEW_REFUSED, exit_codes.VIEW_REFUSED)
        self.assertEqual(cli_diag.BROKEN_PIPE_EXIT, exit_codes.EXIT_BROKEN_PIPE)
        self.assertEqual(taxjson_corp_actions.EXIT_ELECTIONS_REQUIRED,
                         exit_codes.EXIT_ELECTIONS_REQUIRED)
        for module, name in ((pipeline, "VIEW_REFUSED"), (cli_diag, "BROKEN_PIPE_EXIT"),
                             (taxjson_corp_actions, "EXIT_ELECTIONS_REQUIRED")):
            with self.subTest(module=module.__name__):
                with open(module.__file__, encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                self.assertFalse([n for n in tree.body if isinstance(n, ast.Assign)
                                  and any(getattr(t, "id", "") == name for t in n.targets)],
                                 f"{name} is defined in {module.__name__}: lib/exit_codes holds it")


class TestEveryExitNamesItsCode(unittest.TestCase):

    def test_no_literal_exit_number(self):
        # Anywhere in the argument (`2 if unscanned else 0` too: the review
        # of 2026-12-10 found three such the direct reading passed); in every
        # folder: lib/cli_diag's guards gave every tool its 2 and 130, and
        # pipeline/run `tjs run`'s 3, as literals (TJ-5891).
        bad = [f"{f}:{line}: exit {ast.unparse(a)}" for f, line, a in _exit_calls()
               if _int_in(a)]
        self.assertEqual(bad, [], "name the code: lib/exit_codes")

    def test_no_literal_exit_code_keyword(self):
        # An exit code given by keyword (`fail(..., code=2)`,
        # `VersionsError(..., code=1)`) names it too.
        bad = []
        for rel, tree in _trees():
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                callee = getattr(n.func, "id", getattr(n.func, "attr", ""))
                if (rel, callee) in _FIELDS_NAMED_CODE:
                    continue
                bad += [f"{rel}:{k.value.lineno}: code={ast.unparse(k.value)}"
                        for k in n.keywords
                        if k.arg in ("code", "exit_code") and _int_in(k.value)]
        self.assertEqual(bad, [], "name the code: lib/exit_codes")

    def test_no_literal_default_exit_code(self):
        # A parameter that takes an exit code defaults to a named one
        # (lib/out `fail`'s 1, lib/versions VersionsError's 2: TJ-5891).
        bad = []
        for rel, tree in _trees():
            for n in ast.walk(tree):
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                a = n.args
                pairs = list(zip(reversed(a.posonlyargs + a.args), reversed(a.defaults))) \
                    + [(x, d) for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
                bad += [f"{rel}:{n.lineno}: {n.name}({x.arg}={ast.unparse(d)})"
                        for x, d in pairs if x.arg in ("code", "exit_code") and _int_in(d)]
        self.assertEqual(bad, [], "name the code: lib/exit_codes")

    def test_a_tools_main_returns_a_named_code(self):
        # What a console script's `main` returns is its exit code (42 `return
        # 1` / `return 2` in the tools: the re-read of 2026-12-10, TJ-5891).
        bad, mains = [], 0
        for rel, tree in _trees():
            if not rel.startswith("src/taxjson/bin/"):
                continue
            for n in tree.body:
                if isinstance(n, ast.FunctionDef) and n.name == "main":
                    mains += 1
                    bad += [f"{rel}:{r.lineno}: {ast.unparse(r)}" for r in _returns(n)
                            if r.value is not None and list(_main_codes(r.value))]
        self.assertGreater(mains, 30)
        self.assertEqual(bad, [], "return the code by its name: lib/exit_codes")

    def test_a_code_is_assigned_by_its_name(self):
        # `rc = 2` / `rc = max(rc, 1)` / `code, tail = 1, ...` (redact, the
        # in-process dispatch, the command log, tjs audit) and the (stop,
        # code) pairs of carryover's and merge2's helpers: the review of
        # 2026-12-10 found 33 the rules above did not read (TJ-5891).
        bad = [f"{rel}:{line}: {src}" for rel, tree in _trees()
               for line, src in (*_code_assignments(tree), *_stop_codes(tree))]
        self.assertEqual(bad, [], "name the code: lib/exit_codes")

    def test_a_code_is_read_by_its_name(self):
        # `e.returncode == 3` (pipeline/stages: the elections' deferral),
        # `res.returncode == 2`, `e.code == 1`, and `tjs audit`'s private 3
        # for "no match" (TJ-5892: now its tool's file says it).
        bad = []
        for rel, tree in _trees():
            for n in ast.walk(tree):
                if not isinstance(n, ast.Compare):
                    continue
                sides = [n.left, *n.comparators]
                if any(_holds_a_code(s) for s in sides):
                    bad += [f"{rel}:{n.lineno}: {ast.unparse(n)}" for s in sides
                            if _table_numbers(s)]
        self.assertEqual(sorted(set(bad)), [], "compare with the code's name: lib/exit_codes")

    def test_a_named_exit_is_a_table_code(self):
        codes = _module_codes()
        aliases = {"BROKEN_PIPE_EXIT"}         # (lib/cli_diag's name for EXIT_BROKEN_PIPE)
        bad = [f"{f}:{line}: exit {a.id}" for f, line, a in _exit_calls()
               if isinstance(a, ast.Name) and a.id.isupper() and a.id not in codes
               and a.id not in aliases]
        self.assertEqual(bad, [])

    def test_the_rules_see_what_they_hold(self):
        # Each rule above, on made-up source: the forms it refuses and the
        # forms it lets pass, so a rule that reads nothing cannot pass.
        refused = ast.parse("def main():\n    return 2 if bad else 1\n").body[0]
        self.assertEqual(len([c for r in _returns(refused) for c in _main_codes(r.value)]), 2)
        kept = ast.parse("def main():\n    return EXIT_INPUT if len(a) == 1 else EXIT_OK\n"
                         "    def f():\n        return 3\n").body[0]
        self.assertEqual([c for r in _returns(kept) for c in _main_codes(r.value)], [])
        cmp = ast.parse("res.returncode == 3").body[0].value
        self.assertEqual(_table_numbers(cmp.comparators[0]), [3])
        self.assertTrue(_holds_a_code(cmp.left))
        self.assertEqual(_table_numbers(ast.parse("(0, 3)").body[0].value), [3])
        self.assertEqual(_table_numbers(ast.parse("404").body[0].value), [])
        seen = ast.parse("rc = 2\nrc = max(rc, 1)\ncode, tail = 1, ''\nrc = x or 0\n"
                         "def f():\n    return True, 2, None\n")
        self.assertEqual(len(list(_code_assignments(seen))), 4)
        self.assertEqual(len(list(_stop_codes(seen))), 1)
        named = ast.parse("rc = EXIT_INPUT\nrc = max(rc, EXIT_FAILURE)\nn = 2\n"
                          "def f():\n    return True, EXIT_INPUT, None\n    return False, 2\n")
        self.assertEqual(list(_code_assignments(named)) + list(_stop_codes(named)), [])
