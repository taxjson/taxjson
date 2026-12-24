"""The re-read of 2026-12-05, its first finding: every checklist step that
reads a sub-command's `--json` reads it through one reader (lib/checklist
`_step_doc`). Text that is no JSON object, nothing at exit 0, or a document
without a key the step reads (in the shape it reads it) is attention naming
the command, never an answer read as clean: `d_carryover` read such text as
`{}` and ended "manual" with no word that it read nothing; `d_check_dates`
read any object as "done: 0 rows checked", so a renamed `errors` key said
done. A refusal (nothing printed, an exit other than 0) is the step's to
say, as before, and a good document gives the verdict it gave.

Its review: the newer steps (sanity, the pending elections, missing-history,
audit) read theirs with the reader's parts (`_no_doc`, then `_sub_doc(out) or
{}`), which let nothing at exit 0 and a renamed key through: the sanity step
said "positions tie", the elections step "none pending". They go through the
reader with their keys, and a rule (`rule`, an AST walk of the module) holds
a step written later to it: the stdout of a sub-command run through
`Ctx.sub` goes to `_step_doc` and nowhere else.

Its second review: the rule still took the reader's None (a refusal) read
as `{}`, a key table without the key the verdict reads, and a run held by
a module-level lambda; and it refused correct code (a key table in a local
name, a conditional between two, `dict(BASE, key=...)`, a compiled
pattern's `.sub`). Each is planted here, refused (`_PLANTED`) or taken
(`_TAKEN`): the reader's answer is named and its None never given a dict,
and every key a step reads off the document by name, itself or in a
function of the module it hands the document to, is in the table the
reader checked. `tjs elections --pending --json` always prints
`wrong_country` (a renamed one read as none), and the option-boundary step
requires each row's `action`, `attention` and `question`.

What the rule does not hold: a step that runs its command past `Ctx.sub`
(a subprocess), reads the words of stderr, takes its verdict from the exit
code alone (`ctx.sub(...)[0]`: check-filed's is its exit code), reaches the
stdout through `locals()`, reads a key the rule cannot follow (a loop's, a
second helper's, one read in another module), or is written in another
module: lib/checklist.py is the one file it reads. A key table it cannot
read off the source (a call's result) is refused, not taken, and of a
conditional between two tables it takes either's keys.

Synthetic data only: made-up accounts, tickers and figures."""
import ast
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import _paths
from _support.filing_checklist_docs import (carryover_doc, form_export_doc,
                                            option_boundary_doc, option_boundary_row,
                                            pending_doc, reconcile_slips_doc, sanity_doc)

from taxjson.lib import checklist as cl

_CA = {"settings": {"year": 2025, "country": "canada", "province": "ON"},
       "accounts": {"margin": {"type": "taxable"}}}


class _Sub:
    """A sub-command runner answering by the command's words."""

    def __init__(self, table):
        self.table = table

    def __call__(self, argv, timeout=900):
        words = [a for a in argv if a != "--json"]
        for n in range(len(words), 0, -1):
            hit = self.table.get(" ".join(words[:n]))
            if hit is not None:
                return hit
        return (0, "", "")


def _ctx(root: Path, table: dict, cfg=None) -> cl.Ctx:
    return cl.Ctx(root=root, cfg=cfg or _CA, year=2025, today=date(2026, 9, 23),
                  run_sub=_Sub(table))


def _doc(**keys) -> tuple:
    return (0, json.dumps(keys), "")


class TestTheReader(unittest.TestCase):

    def test_what_it_refuses_and_what_it_gives(self):
        need = {"n": cl._NUMBER, "rows": cl._OBJECTS, "x.y": list,
                "maybe": (list, cl._Absent), "null": (str, type(None))}
        good = {"n": 3, "rows": [{}], "x": {"y": []}, "null": None}
        self.assertEqual(cl._step_doc("s", "c --json", 0, json.dumps(good), need), good)
        self.assertEqual(cl._step_doc("s", "c --json", 1, json.dumps(good), need), good)
        # A refusal: nothing printed at an exit other than 0.
        self.assertIsNone(cl._step_doc("s", "c --json", 1, "  \n", need))
        cases = (
            ("", "`tjs c --json` printed nothing at exit 0"),
            ("Error: not json\n", "`tjs c --json` printed no JSON document: Error: not json"),
            ("[1, 2]", "`tjs c --json` printed no JSON document"),
            (json.dumps(dict(good, n=True)), "without the key(s) this step reads: n"),
            (json.dumps(dict(good, n="3")), "without the key(s) this step reads: n"),
            (json.dumps(dict(good, rows=[1])), "without the key(s) this step reads: rows"),
            (json.dumps(dict(good, x={})), "without the key(s) this step reads: x.y"),
            (json.dumps(dict(good, x=[])), "without the key(s) this step reads: x.y"),
            (json.dumps(dict(good, maybe="a")), "without the key(s) this step reads: maybe"),
            (json.dumps({k: v for k, v in good.items() if k != "null"}),
             "without the key(s) this step reads: null"),
            ("{}", "without the key(s) this step reads: n, rows, x.y +1 more"),
        )
        for out, said in cases:
            with self.subTest(out=out):
                r = cl._step_doc("s", "c --json", 0, out, need)
                self.assertIsInstance(r, cl.Result)
                self.assertEqual(r.status, "attention")
                self.assertIn(said, r.detail)
        # A key a writer adds only with a value may be absent.
        self.assertEqual(cl._step_doc("s", "c --json", 0, json.dumps(dict(good, maybe=[])), need),
                         dict(good, maybe=[]))

    def test_a_star_is_every_value_of_an_object_or_item_of_a_list(self):
        need = {"rows.*.k": str}
        for good in ({"rows": [{"k": "a"}, {"k": "b"}]}, {"rows": []}, {"rows": {}},
                     {"rows": {"x": {"k": "a"}}}):
            with self.subTest(doc=good):
                self.assertEqual(cl._step_doc("s", "c --json", 0, json.dumps(good), need), good)
        for bad in ({"rows": [{"k": "a"}, {}]}, {"rows": [{"k": 1}]}, {"rows": ["a"]},
                    {"rows": {"x": {"j": "a"}}}, {"rows": "text"}, {}):
            with self.subTest(doc=bad):
                r = cl._step_doc("s", "c --json", 0, json.dumps(bad), need)
                self.assertIsInstance(r, cl.Result)
                self.assertIn("without the key(s) this step reads: rows.*.k", r.detail)


class TestTheOlderStepsShareIt(unittest.TestCase):
    """Each step on output that is no document, or a document without a key
    it reads: attention naming the command. Before, check-dates said done,
    carryover manual, and the rest blocked or crashed."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "p"
        (self.root / "filed").mkdir(parents=True)       # (the handoff step's prior record)
        (self.root / "filed" / "2024.json").write_text("{}\n", encoding="utf-8")

    def step(self, fn, table):
        # (the t5008 step's slip file, the form-export step's books: given)
        with mock.patch.object(cl, "_books_for_this_year", return_value=None), \
                mock.patch.object(cl, "slip_files", return_value=[self.root / "t5008.csv"]), \
                mock.patch.object(cl, "_unread_slip_files", return_value=[]):
            return fn(_ctx(self.root, table))

    # (step, its id, the command it reads, the other commands it reads first)
    STEPS = (
        (cl.d_option_boundary, "option-boundary", "option-boundary", {}),
        (cl.d_check_dates, "check-dates", "check-dates", {}),
        (cl.d_handoff, "handoff", "handoff", {}),
        (cl.d_t5008, "t5008", "reconcile-slips", {}),
        (cl.d_form_export, "form-export", "form-export", {}),
        (cl.d_form_export, "form-export", "sum", {"form-export": _doc(
            **form_export_doc(rows=[], totals={}))}),
        (cl.d_t1135, "t1135", "t1135", {}),
        (cl.d_carryover, "carryover", "carryover", {}),
        (cl.d_fx_cash, "fx-cash", "fx-cash", {}),
        (cl.d_amt, "amt", "amt", {}),
        (cl.d_elections, "elections", "elections", {"elections --pending": _doc(**pending_doc(
            accounts={"margin": {"pending": [{"event_id": "20250102-zzqa-zzqb-0001"}]}}))}),
    )

    def test_text_is_never_read_as_an_answer(self):
        for fn, sid, cmd, first in self.STEPS:
            for out in ("NOT RECONCILED: 1 OK, 0 mismatch\n", "[]", '{"schema_version": 1}', ""):
                with self.subTest(step=sid, reads=cmd, out=out):
                    r = self.step(fn, dict(first, **{cmd: (0, out, "")}))
                    self.assertEqual((r.id, r.status), (sid, "attention"), r.detail)
                    self.assertIn(f"`tjs {cmd} ", r.detail)

    def test_t5008_reads_the_exit_code_of_a_run_that_printed_its_document(self):
        # reconcile-slips' verdict is its exit code, and the document names
        # the finding: `counts` and `rows`, which the command always prints.
        # Without them the step is not done on exit 0 ({} said "1 slip
        # file(s) reconcile together"), and a renamed `counts` is named, not
        # read as "0 mismatch" (the second review of the re-read's fixes).
        for out in ("{}", '{"schema_version": 1}'):
            r = self.step(cl.d_t5008, {"reconcile-slips": (0, out, "")})
            self.assertEqual(r.status, "attention", out)
            self.assertIn("`tjs reconcile-slips --json` printed a document without the key(s) "
                          "this step reads: counts, rows", r.detail)
        r = self.step(cl.d_t5008, {"reconcile-slips": _doc(**reconcile_slips_doc(counts=[]))})
        self.assertEqual(r.status, "attention")
        self.assertIn("this step reads: counts", r.detail)
        renamed = {"count": {"mismatch": 2}, "rows": []}
        r = self.step(cl.d_t5008, {"reconcile-slips": (1, json.dumps(renamed), "")})
        self.assertEqual(r.status, "attention")
        self.assertIn("this step reads: counts", r.detail)
        self.assertNotIn("0 mismatch", r.detail)
        r = self.step(cl.d_t5008, {"reconcile-slips": _doc(**reconcile_slips_doc())})
        self.assertEqual((r.status, r.detail), ("done", "1 slip file(s) reconcile together"))
        r = self.step(cl.d_t5008, {"reconcile-slips": (
            1, json.dumps(reconcile_slips_doc(counts={"mismatch": 2})), "")})
        self.assertEqual((r.status, r.detail), ("attention", "t5008.csv: 2 mismatch, 0 missing from "
                                                             "computed, 0 missing from slip"))

    def test_option_boundary_rows_without_their_keys_are_not_done(self):
        # A row whose `action` or `attention` was renamed counted as no
        # amendment and no finding: "done: no amendment required".
        row = option_boundary_row(symbol="ZZQ240920C00030000", action="T1-ADJ 2023",
                                  attention=True)

        def step(rows):
            return self.step(cl.d_option_boundary,
                             {"option-boundary": _doc(**option_boundary_doc(rows=rows))})
        r = step([row])
        self.assertEqual(r.status, "attention")
        self.assertIn("1 contract(s) require a T1-ADJ; 1 need attention", r.detail)
        for key in ("action", "attention", "question"):
            with self.subTest(renamed=key):
                renamed = dict(row)
                renamed[key + "s"] = renamed.pop(key)
                r = step([option_boundary_row(symbol="ZZR240920C00030000"), renamed])
                self.assertEqual(r.status, "attention", r.detail)
                self.assertIn("`tjs option-boundary --json` printed a document without the "
                              f"key(s) this step reads: rows.*.{key}", r.detail)
        r = step([])
        self.assertEqual((r.status, r.detail), ("done", "no amendment required"))
        r = step([option_boundary_row(symbol="ZZR240920C00030000", action="no amendment")])
        self.assertEqual((r.status, r.detail), ("done", "no amendment required"))

    def test_check_dates_without_its_counts_is_not_done(self):
        good = {"errors": 0, "warnings": 0, "checked": 12, "issues": [], "sources": {}}
        r = self.step(cl.d_check_dates, {"check-dates": _doc(**good)})
        self.assertEqual((r.status, r.detail), ("done", "12 rows checked"))
        renamed = dict(good, impossible=good.pop("errors"))
        r = self.step(cl.d_check_dates, {"check-dates": _doc(**renamed)})
        self.assertEqual(r.status, "attention")
        self.assertIn("this step reads: errors", r.detail)
        # A refusal is blocked by its error, as before.
        r = self.step(cl.d_check_dates, {"check-dates": (1, "", "tjs check-dates: error: no work/\n")})
        self.assertEqual((r.status, r.detail), ("blocked", "no work/"))

    def test_carryover_that_printed_no_ledger_is_not_manual(self):
        good = carryover_doc(rows=[{"year": 2025}], country="canada")
        r = self.step(cl.d_carryover, {"carryover": _doc(**good)})
        self.assertEqual(r.status, "manual")
        self.assertTrue(r.detail.startswith("[carryover] claimed absent — "), r.detail)
        for out in ("garbled", "", json.dumps({"country": "canada"}),
                    json.dumps(dict(good, claimed_ignored="ZZQA line 3"))):
            with self.subTest(out=out):
                r = self.step(cl.d_carryover, {"carryover": (0, out, "")})
                self.assertEqual(r.status, "attention", r.detail)
                self.assertIn("`tjs carryover --json`", r.detail)


def _called(n: ast.Call) -> str:
    """The name a call names: `f(...)`'s f, `x.f(...)`'s f."""
    return (n.func.id if isinstance(n.func, ast.Name)
            else n.func.attr if isinstance(n.func, ast.Attribute) else "")


# The reader's own parts, and the runner under `Ctx.sub`: who may call
# them. A step that calls one reads a document by hand (`_no_doc` +
# `_sub_doc(out) or {}` let nothing at exit 0, and a document without the
# step's keys, through), or runs a sub-command past the rule.
_PRIVATE = {"_sub_doc": {"_step_doc", "_no_doc"}, "_no_doc": {"_step_doc"},
            "run_sub": {"sub"}}
_PARSERS = {"loads", "load", "JSONDecoder", "raw_decode", "literal_eval"}
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
_ANSWER = ("takes a sub-command's answer other than as `code, out, err = "
           "ctx.sub(...)` or `ctx.sub(...)[0]`")
_NO_KEY = "gives _step_doc no key the step reads"
_UNREAD = ("gives _step_doc a key table the rule cannot read (a dict display, a "
           "module-level or local table, `dict(...)`, or a conditional or union of those)")
_NONE_AS_EMPTY = "reads the reader's None (a refusal) as an empty document"
_UNNAMED = "takes the reader's answer other than as `doc = _step_doc(...)`"
_OUTSIDE = "runs a sub-command outside a function (a lambda is no step)"


def _params(f: ast.AST) -> dict:
    """{parameter: its annotation as written, "" for none} of `f` and of
    every function and lambda inside it."""
    out = {}
    for n in ast.walk(f):
        if isinstance(n, _DEFS + (ast.Lambda,)):
            a = n.args
            for p in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]:
                out[p.arg] = ast.unparse(p.annotation) if p.annotation is not None else ""
    return out


def _is_ctx(node: ast.AST, params: dict) -> bool:
    """Whether `node`, what a `.sub` is called on, is a step's `Ctx`: the
    name `ctx` (or `Ctx` itself), a `.ctx` attribute, a parameter annotated
    `Ctx`, or a parameter with no annotation (a lambda's are). A compiled
    pattern is none of these: a module-level or local one, `re`, the
    `re.compile(...)` call itself, a parameter annotated as a pattern."""
    if isinstance(node, ast.Attribute):
        return node.attr == "ctx"
    if not isinstance(node, ast.Name):
        return False
    return node.id in ("ctx", "Ctx") or (
        node.id in params and (not params[node.id] or "Ctx" in params[node.id]))


def _runs(f: ast.AST, params: dict) -> list:
    """The sub-commands `f` runs: its `.sub(...)` calls on a `Ctx`."""
    return [n for n in ast.walk(f) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == "sub"
            and _is_ctx(n.func.value, params)]


def _module(tree: ast.Module) -> tuple:
    """({module-level name: its value's node} of the assignments, annotated
    ones too, {module-level function: its def})."""
    tables = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name)}
    tables.update({n.target.id: n.value for n in tree.body if isinstance(n, ast.AnnAssign)
                   and isinstance(n.target, ast.Name) and n.value is not None})
    return tables, {n.name: n for n in tree.body if isinstance(n, _DEFS)}


def _locals(f: ast.AST) -> dict:
    """{name: [the nodes `f` assigns it]} (`need = {...}`, `need |= {...}`)."""
    out: dict = {}
    for n in ast.walk(f):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            out.setdefault(n.targets[0].id, []).append(n.value)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign)) and isinstance(n.target, ast.Name) \
                and n.value is not None:
            out.setdefault(n.target.id, []).append(n.value)
    return out


class _Unread(Exception):
    """A key table whose keys the rule cannot read off the source."""


def _strings(node: ast.AST, tables: dict) -> set:
    """The strings of a tuple, list or set display (or of the module-level
    name of one): a comprehension's keys."""
    if isinstance(node, ast.Name) and node.id in tables:
        node = tables[node.id]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return {e.value.split(".")[0] for e in node.elts}
    raise _Unread


def _keys(node: ast.AST, tables: dict, local: dict, depth: int = 0) -> set:
    """The top-level keys of a key table given to `_step_doc` (a dotted
    path's first segment), read off the source: a dict display (its `**`
    parts too), a comprehension over a tuple of strings, a local or a
    module-level name of a table, `dict(TABLE, key=...)`, a conditional
    between two tables (either's keys: the rule does not know which) and a
    `|` union. Anything else is _Unread: the step is refused, with the
    forms the rule reads."""
    if depth > 8:
        raise _Unread
    if isinstance(node, ast.Name):
        if node.id in local:
            rest = {k: v for k, v in local.items() if k != node.id}
            return set().union(*(_keys(v, tables, rest, depth + 1) for v in local[node.id]))
        if node.id in tables:
            return _keys(tables[node.id], tables, {}, depth + 1)
        raise _Unread
    if isinstance(node, ast.Dict):
        out: set = set()
        for k, v in zip(node.keys, node.values):
            if k is None:
                out |= _keys(v, tables, local, depth + 1)
            elif isinstance(k, ast.Constant) and isinstance(k.value, str):
                out.add(k.value.split(".")[0])
            else:
                raise _Unread
        return out
    if isinstance(node, ast.DictComp):
        gen = node.generators
        if len(gen) == 1 and not gen[0].ifs and isinstance(node.key, ast.Name) \
                and isinstance(gen[0].target, ast.Name) and node.key.id == gen[0].target.id:
            return _strings(gen[0].iter, tables)
        raise _Unread
    if isinstance(node, ast.IfExp):
        return _keys(node.body, tables, local, depth + 1) | _keys(node.orelse, tables, local, depth + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _keys(node.left, tables, local, depth + 1) | _keys(node.right, tables, local, depth + 1)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
        out = set()
        for a in node.args:
            out |= _keys(a, tables, local, depth + 1)
        for kw in node.keywords:
            out |= _keys(kw.value, tables, local, depth + 1) if kw.arg is None else {kw.arg}
        return out
    raise _Unread


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _is_empty_doc(node: ast.AST) -> bool:
    """A dict in place of a document: `{}`, `{...}`, `dict(...)`."""
    return isinstance(node, (ast.Dict, ast.DictComp)) or (
        isinstance(node, ast.Call) and _called(node) == "dict")


def _defaulted(f: ast.AST, name: str) -> bool:
    """Whether `f` gives the reader's answer `name` a dict where it is
    None: `name or {}`, `name if name else {}`, `name = {}`."""
    for n in ast.walk(f):
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) \
                and any(_is_name(v, name) for v in n.values) \
                and any(_is_empty_doc(v) for v in n.values):
            return True
        if isinstance(n, ast.IfExp) and (
                (_is_name(n.body, name) and _is_empty_doc(n.orelse))
                or (_is_name(n.orelse, name) and _is_empty_doc(n.body))):
            return True
        if isinstance(n, ast.Assign) and any(_is_name(t, name) for t in n.targets) \
                and _is_empty_doc(n.value):
            return True
    return False


def _reads(f: ast.AST, name: str) -> set:
    """The keys `f` reads off the document `name`: `name.get("k")`,
    `name["k"]`, and either through `(name or {})`. A key that is no
    string in the source (a loop's) is not one the rule can check."""
    def of(node: ast.AST) -> bool:
        return _is_name(node, name) or (
            isinstance(node, ast.BoolOp) and bool(node.values) and _is_name(node.values[0], name))
    out = set()
    for n in ast.walk(f):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" \
                and of(n.func.value) and n.args and isinstance(n.args[0], ast.Constant) \
                and isinstance(n.args[0].value, str):
            out.add(n.args[0].value)
        if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load) and of(n.value) \
                and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            out.add(n.slice.value)
    return out


def _handed(f: ast.AST, name: str, defs: dict) -> list:
    """[(helper, its parameter)] for each call in `f` that hands the
    document `name` to a function of the module."""
    out = []
    for n in ast.walk(f):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in defs):
            continue
        a = defs[n.func.id].args
        positional = [p.arg for p in a.posonlyargs + a.args]
        out += [(n.func.id, positional[i]) for i, v in enumerate(n.args)
                if _is_name(v, name) and i < len(positional)]
        out += [(n.func.id, kw.arg) for kw in n.keywords if kw.arg and _is_name(kw.value, name)]
    return out


def _arg(n: ast.Call, at: int, name: str):
    """A call's argument: positional `at`, or the keyword `name`."""
    return n.args[at] if len(n.args) > at else next(
        (k.value for k in n.keywords if k.arg == name), None)


def _documents(f: ast.AST, parent: dict, tables: dict, why: list) -> dict:
    """{the name `f` gives a `_step_doc` answer: the keys of the table(s)
    it was read with, None when one cannot be read} (`_doc_lacks`' table
    for the same name too), saying in `why` what breaks the rule."""
    local = _locals(f)
    docs: dict = {}

    def table(name: str, need):
        # (the keys of this table, None when the rule cannot read it)
        try:
            keys = _keys(need, tables, local) if need is not None else set()
        except _Unread:
            why.append(_UNREAD)
            docs[name] = None
            return None
        if docs.setdefault(name, set()) is not None:
            docs[name] |= keys
        return keys
    for n in ast.walk(f):
        if not (isinstance(n, ast.Call) and _called(n) == "_step_doc"):
            continue
        up = parent.get(n)
        target = (up.targets[0] if isinstance(up, ast.Assign) and len(up.targets) == 1
                  else up.target if isinstance(up, (ast.AnnAssign, ast.NamedExpr)) else None)
        if not (isinstance(target, ast.Name) and up.value is n):
            why.append(_UNNAMED)
            continue
        if table(target.id, _arg(n, 4, "need")) == set():
            why.append(_NO_KEY)
    for n in ast.walk(f):
        doc = _arg(n, 2, "doc") if isinstance(n, ast.Call) and _called(n) == "_doc_lacks" else None
        if isinstance(doc, ast.Name) and doc.id in docs:
            table(doc.id, _arg(n, 3, "need"))
    return docs


def rule(source: str) -> dict:
    """{function: [why it breaks the rule]} over `source` (lib/checklist.py):

    - a sub-command is run through `Ctx.sub` alone (`.sub(...)` on a `Ctx`,
      `_is_ctx`; `run_sub` is `Ctx.sub`'s), in a function (a module-level
      lambda is no step), whatever its arguments: a `--json` in a splatted
      tuple is no way round;
    - its answer is taken as `code, out, err = ctx.sub(...)`, or as its exit
      code alone (`ctx.sub(...)[0]`): nothing else, so no helper gets the
      stdout unnamed; `.sub` is called where it is named (no alias of it,
      no `getattr`);
    - the stdout name is read only as `_step_doc`'s fourth argument: not
      `_sub_doc(out)`, not `json.loads(out)`, not a helper that parses it;
    - `_sub_doc` and `_no_doc` are the reader's own, and a function that
      runs a sub-command parses no JSON itself;
    - the reader's answer is named (`doc = _step_doc(...)`), and its None
      (a refusal) is never given a dict in its place (`doc or {}`);
    - `_step_doc` is given a key table the rule can read (`_keys`), never an
      empty one, and every key the step reads off the document by name
      (`doc.get("k")`, `doc["k"]`), itself or in a function of the module
      it hands the document to, is in that table (or `_doc_lacks`' for it).

    What it does not hold (the test's docstring): a step that runs its
    command past `Ctx.sub`, reads the words of stderr, takes its verdict
    from the exit code alone, or does its reading in another module."""
    tree = ast.parse(source)
    tables, defs = _module(tree)
    bad: dict = {}
    for f in ast.walk(tree):
        if not isinstance(f, _DEFS):
            continue
        why: list = []
        parent = {c: n for n in ast.walk(f) for c in ast.iter_child_nodes(n)}
        params = _params(f)
        calls = [n for n in ast.walk(f) if isinstance(n, ast.Call)]
        for n in calls:
            if _called(n) in _PRIVATE and f.name not in _PRIVATE[_called(n)]:
                why.append(f"calls {_called(n)} (only "
                           f"{' and '.join(sorted(_PRIVATE[_called(n)]))} may)")
        subs = _runs(f, params)
        outs = set()
        for n in subs:
            up = parent.get(n)
            if isinstance(up, ast.Subscript) and up.value is n \
                    and isinstance(up.slice, ast.Constant) and up.slice.value == 0:
                continue                # (its exit code alone)
            target = up.targets[0] if isinstance(up, ast.Assign) and up.value is n \
                and len(up.targets) == 1 else None
            if isinstance(target, ast.Tuple) and len(target.elts) == 3 \
                    and all(isinstance(e, ast.Name) for e in target.elts):
                outs.add(target.elts[1].id)
                continue
            why.append(_ANSWER)
        for n in ast.walk(f):
            # (the runner taken without a call: an alias would run it unseen)
            if isinstance(n, ast.Attribute) and not (
                    isinstance(parent.get(n), ast.Call) and parent[n].func is n) and (
                    n.attr == "run_sub" or (n.attr == "sub" and _is_ctx(n.value, params))):
                why.append("takes the sub-command runner without calling it")
            if isinstance(n, ast.Call) and _called(n) == "getattr" and any(
                    isinstance(a, ast.Constant) and a.value in ("sub", "run_sub") for a in n.args):
                why.append("takes the sub-command runner without calling it")
        read = {id(_arg(n, 3, "out")) for n in calls if _called(n) == "_step_doc"}
        for n in ast.walk(f):
            if isinstance(n, ast.Name) and n.id in outs and isinstance(n.ctx, ast.Load) \
                    and id(n) not in read:
                why.append(f"reads a sub-command's stdout (`{n.id}`) outside _step_doc")
        if subs and {_called(n) for n in calls} & _PARSERS:
            why.append("parses JSON itself")
        for name, keys in _documents(f, parent, tables, why).items():
            if _defaulted(f, name):
                why.append(_NONE_AS_EMPTY)
            if keys is None:
                continue                # (a table the rule cannot read: said)
            lacks = [(k, "") for k in sorted(_reads(f, name) - keys)]
            lacks += [(k, f" (in {h})") for h, p in _handed(f, name, defs)
                      for k in sorted(_reads(defs[h], p) - keys)]
            why += [f"reads `{k}` off the reader's document{where}, a key not in the "
                    f"table it gave _step_doc" for k, where in lacks]
        if why:
            bad[f.name] = sorted(set(why))
    # Outside every function: a lambda (or a class body) that runs one.
    inside = {id(n) for f in ast.walk(tree) if isinstance(f, _DEFS) for n in ast.walk(f)}
    for stmt in tree.body:
        if isinstance(stmt, _DEFS):
            continue
        if any(id(n) not in inside for n in _runs(stmt, _params(stmt))):
            name = next((t.id for t in getattr(stmt, "targets", []) if isinstance(t, ast.Name)),
                        getattr(stmt, "name", "<module>"))
            bad[name] = sorted(set(bad.get(name, []) + [_OUTSIDE]))
    return bad


def _runners(source: str) -> list:
    """The functions of `source` that run a sub-command (`rule`'s test)."""
    tree = ast.parse(source)
    return [f.name for f in ast.walk(tree) if isinstance(f, _DEFS) and _runs(f, _params(f))]


# Steps a later change could add, each a shape the rule held nothing
# against (the two reviews of the re-read's first finding), and others like
# them: {the function the rule names: (the source, why it is refused)}.
_PLANTED = {
    # `_no_doc` + `_sub_doc(out) or {}` + `.get(...)`: the sanity step's
    # shape, which said done on nothing at exit 0.
    "d_new_by_no_doc": ("""
def d_new_by_no_doc(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    bad = _no_doc("new", "new-cmd --json", out)
    if bad is not None:
        return bad
    doc = _sub_doc(out) or {}
    return Result("new", "attention" if doc.get("errors") else "done", "")
""", "calls _no_doc (only _step_doc may)"),
    # `--json` in a splatted tuple: the rule looked for the word.
    "d_new_by_flag": ("""
def d_new_by_flag(ctx):
    flags = ("--json",)
    code, out, err = ctx.sub("new-cmd", *flags)
    doc = _sub_doc(out) or {}
    return Result("new", "done" if not doc.get("errors") else "attention", "")
""", "calls _sub_doc (only _no_doc and _step_doc may)"),
    # `json.loads` in a helper: `_slip_mismatch_summary`'s shape.
    "d_new_by_helper": ("""
def d_new_by_helper(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    return _read_by_hand(out)


def _read_by_hand(out):
    import json
    doc = json.loads(out or "{}")
    return Result("new", "done" if not doc.get("errors") else "attention", "")
""", "reads a sub-command's stdout (`out`) outside _step_doc"),
    "d_new_parsing": ("""
def d_new_parsing(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = json.loads(out)
    return Result("new", "done" if not doc.get("errors") else "attention", "")
""", "parses JSON itself"),
    "d_new_unnamed": ("""
def d_new_unnamed(ctx):
    doc = _read_by_hand(ctx.sub("new-cmd", "--json")[1])
    return Result("new", "done", "")
""", _ANSWER),
    "d_new_whole": ("""
def d_new_whole(ctx):
    answer = ctx.sub("new-cmd", "--json")
    return Result("new", "done" if answer[0] == 0 else "attention", "")
""", _ANSWER),
    "d_new_starred": ("""
def d_new_starred(ctx):
    code, *rest = ctx.sub("new-cmd", "--json")
    return Result("new", "done" if '"errors": 0' in rest[0] else "attention", "")
""", _ANSWER),
    "d_new_past_sub": ("""
def d_new_past_sub(ctx):
    code, out, err = ctx.run_sub(["new-cmd", "--json"])
    return Result("new", "done" if code == 0 else "attention", "")
""", "calls run_sub (only sub may)"),
    "d_new_without_keys": ("""
def d_new_without_keys(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", "")
    return Result("new", "attention" if doc.get("errors") else "done", "")
""", _NO_KEY),
    # An empty table in other spellings.
    "d_new_keys_of_nothing": ("""
def d_new_keys_of_nothing(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {k: list for k in ()})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", "")
    return Result("new", "done", "")
""", _NO_KEY),
    "d_new_keys_unpacked_from_nothing": ("""
def d_new_keys_unpacked_from_nothing(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {**{}})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", "")
    return Result("new", "done", "")
""", _NO_KEY),
    # A table the rule cannot read the keys of.
    "d_new_keys_from_a_call": ("""
def d_new_keys_from_a_call(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, _new_keys(ctx))
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", "")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", _UNREAD),
    "d_new_by_alias": ("""
def d_new_by_alias(ctx):
    run = ctx.sub
    answer = run("new-cmd", "--json")
    return Result("new", "done" if "OK" in answer[1] else "attention", "")
""", "takes the sub-command runner without calling it"),
    "d_new_by_getattr": ("""
def d_new_by_getattr(ctx):
    answer = getattr(ctx, "sub")("new-cmd", "--json")
    return Result("new", "done" if "OK" in answer[1] else "attention", "")
""", "takes the sub-command runner without calling it"),
    "d_new_text": ("""
def d_new_text(ctx):
    code, out, err = ctx.sub("new-cmd")
    return Result("new", "done" if "OK" in out else "attention", "")
""", "reads a sub-command's stdout (`out`) outside _step_doc"),
    # The Ctx under another name (no annotation says it is no Ctx).
    "d_new_ctx_by_another_name": ("""
def d_new_ctx_by_another_name(c):
    return Result("new", "done" if "OK" in c.sub("new-cmd")[1] else "attention", "")
""", _ANSWER),
    # The second review's: the run held by a module-level lambda (the rule
    # walked the functions only) ...
    "_new_out": ("""
_new_out = lambda ctx: ctx.sub("new-cmd", "--json")[1]


def d_new_by_lambda(ctx):
    doc = json.loads(_new_out(ctx) or "{}")
    return Result("new", "attention" if doc.get("errors") else "done", "")
""", _OUTSIDE),
    # ... the reader's None, a refusal, read as an empty document ...
    "d_new_none_as_empty": ("""
def d_new_none_as_empty(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"errors": _NUMBER})
    if isinstance(doc, Result):
        return doc
    return Result("new", "attention" if (doc or {}).get("errors") else "done", "")
""", _NONE_AS_EMPTY),
    "d_new_none_by_condition": ("""
def d_new_none_by_condition(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"errors": _NUMBER})
    if isinstance(doc, Result):
        return doc
    doc = doc if doc else dict()
    return Result("new", "attention" if doc["errors"] else "done", "")
""", _NONE_AS_EMPTY),
    "d_new_none_by_assignment": ("""
def d_new_none_by_assignment(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"errors": _NUMBER})
    if isinstance(doc, Result):
        return doc
    if doc is None:
        doc = {}
    return Result("new", "attention" if doc.get("errors") else "done", "")
""", _NONE_AS_EMPTY),
    "d_new_reader_unnamed": ("""
def d_new_reader_unnamed(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    errors = (_step_doc("new", "new-cmd --json", code, out, {"errors": _NUMBER}) or {}).get("errors")
    return Result("new", "attention" if errors else "done", "")
""", _UNNAMED),
    # ... and a key table that names a key, not the one the verdict reads:
    # a renamed `errors` said done.
    "d_new_other_key": ("""
def d_new_other_key(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"schema_version": _NUMBER})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc.get("errors") else "done", "")
""", "reads `errors` off the reader's document, a key not in the table it gave _step_doc"),
    "d_new_other_key_of_a_module_table": ("""
_NEW_OTHER_KEYS = {"schema_version": _NUMBER, "rows.*.status": str}


def d_new_other_key_of_a_module_table(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, _NEW_OTHER_KEYS)
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] or doc["rows"] else "done", "")
""", "reads `errors` off the reader's document, a key not in the table it gave _step_doc"),
    "d_new_other_key_in_a_helper": ("""
def d_new_other_key_in_a_helper(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"schema_version": _NUMBER})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", _new_status(doc), "")


def _new_status(rep):
    return "attention" if (rep or {}).get("errors") else "done"
""", "reads `errors` off the reader's document (in _new_status), a key not in the table "
     "it gave _step_doc"),
}
# ...and correct code, which the rule takes: {name: (the source, whether it
# runs a sub-command)}. The second review's: the rule refused a key table
# in a local name or a conditional, `dict(BASE, key=...)`, and took a
# pattern's `.sub` for a sub-command.
_TAKEN = {
    "d_new_through_the_reader": ("""
def d_new_through_the_reader(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"errors": _NUMBER})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", True),
    "d_new_table_in_a_local_name": ("""
def d_new_table_in_a_local_name(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    need = {"errors": _NUMBER}
    doc = _step_doc("new", "new-cmd --json", code, out, need)
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", True),
    "d_new_table_in_a_module_constant": ("""
_NEW_KEYS = {"errors": _NUMBER, **{k: (list, _Absent) for k in ("rows", "notes")}}


def d_new_table_in_a_module_constant(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, _NEW_KEYS)
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] or doc.get("rows") else "done", "")
""", True),
    "d_new_table_by_country": ("""
_NEW_CA_KEYS = {"errors": _NUMBER, "t5": list}
_NEW_US_KEYS = {"errors": _NUMBER, "form_1099": list}


def d_new_table_by_country(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out,
                    _NEW_US_KEYS if is_us(ctx.settings.country) else _NEW_CA_KEYS)
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", True),
    "d_new_table_from_a_shared_one": ("""
_NEW_BASE = {"schema_version": _NUMBER}


def d_new_table_from_a_shared_one(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, dict(_NEW_BASE, errors=_NUMBER))
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", True),
    "d_new_table_by_union": ("""
_NEW_SHARED = {"schema_version": _NUMBER}


def d_new_table_by_union(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, _NEW_SHARED | {"errors": _NUMBER})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", True),
    "d_new_by_keywords": ("""
def d_new_by_keywords(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc(sid="new", argv="new-cmd --json", code=code, out=out, need={"errors": _NUMBER})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", "attention" if doc["errors"] else "done", "")
""", True),
    "d_new_two_documents": ("""
def d_new_two_documents(ctx):
    worst = "done"
    for cmd in ("new-a", "new-b"):
        code, out, err = ctx.sub(cmd, "--json")
        doc = _step_doc("new", f"{cmd} --json", code, out, {"errors": _NUMBER})
        if not isinstance(doc, dict):
            return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
        if doc["errors"]:
            worst = "attention"
    return Result("new", worst, "")
""", True),
    # A key of one form of the document, required once the form is known.
    "d_new_keys_of_a_form": ("""
def d_new_keys_of_a_form(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"form": str})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    lacks = _doc_lacks("new", "new-cmd --json", doc,
                       {"errors": _NUMBER} if doc["form"] == "a" else {"problems": list})
    if lacks is not None:
        return lacks
    return Result("new", "attention" if doc.get("errors") or doc.get("problems") else "done", "")
""", True),
    # The verdict in a helper, its keys in the step's table.
    "d_new_verdict_in_a_helper": ("""
def d_new_verdict_in_a_helper(ctx):
    code, out, err = ctx.sub("new-cmd", "--json")
    doc = _step_doc("new", "new-cmd --json", code, out, {"errors": _NUMBER, "rows": _OBJECTS})
    if not isinstance(doc, dict):
        return doc or Result("new", "blocked", _last_line(err) or f"exit {code}")
    return Result("new", _new_verdict(doc), "")


def _new_verdict(rep):
    return "attention" if rep["errors"] or any(r.get("open") for r in rep["rows"]) else "done"
""", True),
    # A pattern's `.sub` is a substitution: compiled in the function, on
    # the compile call itself, imported, or passed in as a pattern.
    "_new_tidy": ("""
def _new_tidy(text):
    spaces = re.compile(r"\\s+")
    return spaces.sub(" ", text).strip()
""", False),
    "_new_tidy_at_once": ("""
def _new_tidy_at_once(text):
    return re.compile(r"\\s+").sub(" ", text).strip()
""", False),
    "_new_plain": ("""
from taxjson.lib.out import _ANSI_RE as _NEW_ANSI


def _new_plain(text):
    return _NEW_ANSI.sub("", text)
""", False),
    "_new_strip": ("""
def _new_strip(pattern: "re.Pattern[str]", text: str) -> str:
    return pattern.sub("", text)
""", False),
}


class TestNoStepReadsADocumentByHand(unittest.TestCase):
    """Every function of lib/checklist.py that runs a sub-command through
    `Ctx.sub` takes its stdout to `_step_doc` and nowhere else, with a
    table holding the keys it reads (`rule`)."""

    @classmethod
    def setUpClass(cls):
        cls.source = (_paths.SRC / "taxjson" / "lib" / "checklist.py").read_text(encoding="utf-8")

    def test_no_function_of_the_checklist_breaks_it(self):
        self.assertEqual(rule(self.source), {})
        # (it looked at the steps: each of these runs a sub-command)
        runners = _runners(self.source)
        self.assertGreaterEqual(len(runners), 14, runners)
        for name in ("_sanity_verdict", "d_missing_history", "d_elections", "d_audit",
                     "d_t5008", "d_carryover", "d_filed_lock", "d_option_boundary"):
            self.assertIn(name, runners)
        # (a pattern's `.sub` is no sub-command)
        self.assertNotIn("_last_line", runners)
        self.assertNotIn("_act_line", runners)

    def test_it_reads_each_steps_key_table(self):
        # The keys of every table a step of the module gives the reader,
        # as the rule reads them off the source: the module's own, a
        # literal's, one with a comprehension unpacked into it, a
        # comprehension over a module-level tuple.
        tree = ast.parse(self.source)
        tables, _defs = _module(tree)
        for name, some in (("_SANITY_KEYS", {"groups", "incomplete"}),
                           ("_MH_KEYS", {"affects", "remove", "stale", "replaced"}),
                           ("_PENDING_KEYS", {"accounts", "wrong_country"}),
                           ("_HANDOFF_KEYS", {"problems", "carry_unchecked", "positions", "carry"}),
                           ("_T1135_KEYS", {"filing_required", "as_of"}),
                           ("_OPTION_BOUNDARY_KEYS", {"rows", "missing_books", "since_warning"})):
            with self.subTest(table=name):
                self.assertLessEqual(some, _keys(ast.Name(id=name), tables, {}))
        self.assertEqual(_keys(ast.Name(id="_MH_KEYS"), tables, {}), set(cl._MH_KEYS))
        self.assertEqual(_keys(ast.Name(id="_HANDOFF_KEYS"), tables, {}), set(cl._HANDOFF_KEYS))

    def test_each_planted_step_is_refused(self):
        for name, (step, why) in _PLANTED.items():
            with self.subTest(step=name):
                got = rule(self.source + "\n" + step)
                self.assertEqual(sorted(got), [name])
                self.assertIn(why, got[name])

    def test_correct_code_is_taken(self):
        for name, (step, runs) in _TAKEN.items():
            with self.subTest(step=name):
                self.assertEqual(rule(self.source + "\n" + step), {})
                self.assertEqual(name in _runners(self.source + "\n" + step), runs)

    def test_a_planted_step_gives_the_verdict_the_rule_refuses_it_for(self):
        # Two of the planted steps, run: each says done where its command
        # refused, or printed its finding under a renamed key.
        def run(name, answer):
            scope = dict(vars(cl))
            exec(compile(_PLANTED[name][0], "<planted>", "exec"), scope)
            d = tempfile.TemporaryDirectory()
            self.addCleanup(d.cleanup)
            return scope[name](_ctx(Path(d.name), {"new-cmd": answer}))
        self.assertEqual(run("d_new_none_as_empty",
                             (2, "", "tjs new-cmd: error: no books\n")).status, "done")
        self.assertEqual(run("d_new_other_key", _doc(schema_version=1, error_count=3)).status, "done")
        # ... and the step the rule takes says what its command said.
        scope = dict(vars(cl))
        exec(compile(_TAKEN["d_new_through_the_reader"][0], "<taken>", "exec"), scope)
        step = scope["d_new_through_the_reader"]
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(step(_ctx(Path(d), {"new-cmd": (
                2, "", "tjs new-cmd: error: no books\n")})).status, "blocked")
            r = step(_ctx(Path(d), {"new-cmd": _doc(schema_version=1, error_count=3)}))
            self.assertEqual(r.status, "attention")
            self.assertIn("this step reads: errors", r.detail)
            self.assertEqual(step(_ctx(Path(d), {"new-cmd": _doc(errors=0)})).status, "done")
            self.assertEqual(step(_ctx(Path(d), {"new-cmd": _doc(errors=2)})).status, "attention")

    def test_the_summary_of_a_slip_mismatch_reads_the_readers_document(self):
        # reconcile-slips' document is read once, by the reader: the summary
        # takes that document, never the stdout (it parsed it a second time).
        rep = reconcile_slips_doc(counts={"mismatch": 2, "missing_from_slip": 1},
                                  rows=[{"symbol": "ZZQA", "status": "MISMATCH"}])
        self.assertEqual(cl._slip_mismatch_summary(rep, 1, ""),
                         "2 mismatch, 0 missing from computed, 1 missing from slip, "
                         "e.g. ZZQA MISMATCH")
        self.assertEqual(cl._slip_mismatch_summary(None, 2, "tjs: error: no books\n"), "no books")
        self.assertEqual(cl._slip_mismatch_summary(None, 2, ""), "exit 2")


class TestSanityAndThePendingElectionsShareIt(unittest.TestCase):
    """The sanity step and the elections step's pending read, through the
    reader with their keys: nothing printed at exit 0, or a renamed key,
    said "positions tie to the holdings files" and "none pending"."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "p"
        # (a positions snapshot of the year: the sanity step has files to tie)
        (self.root / "holdings").mkdir(parents=True)
        (self.root / "holdings" / "margin_2025-12-31.toml").write_text(
            '[meta]\naccount = "margin"\nas_of = 2025-12-31\n', encoding="utf-8")

    # A saved election of another country's rules, as `tjs elections
    # --pending --json` lists it (`wrong_country`).
    WRONG = {"account": "margin", "event_id": "20250102-zzqa-zzqb-0001",
             "election": "rollover_s_86_1", "summary": ""}

    def sanity(self, answer):
        return cl.d_sanity(_ctx(self.root, {"sanity": answer}))

    def elections(self, answer):
        return cl.d_elections(_ctx(self.root, {"elections --pending": answer}))

    def test_sanity_on_a_good_document_says_what_it_said(self):
        r = self.sanity(_doc(**sanity_doc(groups=[{"accounts": ["margin"], "paired": False}])))
        self.assertEqual((r.status, r.detail), ("done", "positions tie to the holdings files"))
        differ = sanity_doc(groups=[{"accounts": ["margin"], "paired": False}],
                            discrepancies=[{"symbol": "ZZQA.TO", "accounts": ["margin"]}])
        r = self.sanity((1, json.dumps(differ), ""))
        self.assertEqual((r.status, r.detail), ("attention", "1 differ: ZZQA.TO"))
        r = self.sanity(_doc(**sanity_doc(uncovered_accounts=["margin"])))
        self.assertEqual(r.status, "attention")
        self.assertIn("margin", r.detail)
        # A refusal (nothing printed, an exit other than 0) by its error.
        r = self.sanity((2, "", "tjs sanity: error: no books\n"))
        self.assertEqual((r.status, r.detail), ("attention", "no books"))

    def test_sanity_on_nothing_at_exit_0_is_not_done(self):
        r = self.sanity((0, "", ""))
        self.assertEqual((r.status, r.detail),
                         ("attention", "`tjs sanity --json` printed nothing at exit 0"))

    def test_sanity_on_a_renamed_key_is_not_done(self):
        good = sanity_doc(groups=[{"accounts": ["margin"], "paired": False}])
        for key in ("uncovered_accounts", "groups", "discrepancies", "incomplete"):
            with self.subTest(renamed=key):
                doc = dict(good)
                doc[key + "_"] = doc.pop(key)
                r = self.sanity(_doc(**doc))
                self.assertEqual(r.status, "attention", r.detail)
                self.assertIn("`tjs sanity --json` printed a document without the key(s) "
                              f"this step reads: {key}", r.detail)
        # (the counts its INCOMPLETE line says, one renamed)
        r = self.sanity(_doc(**dict(good, incomplete={"note": 1, "accounts": 0, "unread": 0})))
        self.assertEqual(r.status, "attention")
        self.assertIn("this step reads: incomplete.notes", r.detail)

    def test_the_pending_elections_on_a_good_document_say_what_they_said(self):
        for doc in (pending_doc(), pending_doc(accounts={"margin": {"pending": []}})):
            with self.subTest(doc=doc):
                r = self.elections(_doc(**doc))
                self.assertEqual((r.status, r.detail), ("done", "none pending"))
        r = cl.d_elections(_ctx(self.root, {
            "elections --pending": _doc(**pending_doc(accounts={"margin": {"pending": [
                {"event_id": "20250102-zzqa-zzqb-0001"}]}})),
            "elections": _doc(accounts={})}))
        self.assertEqual((r.status, r.detail), (
            "attention", "1 election pending: set each with `tjs elections ACCOUNT --set`, "
                         "then `tjs run`."))
        # A saved election the project's country does not know is pending
        # too, with no event waiting.
        r = self.elections(_doc(**pending_doc(wrong_country=[self.WRONG])))
        self.assertEqual(r.status, "attention", r.detail)
        # A refusal is blocked by its error, as before.
        r = self.elections((2, "", "tjs elections: error: a damaged work file\n"))
        self.assertEqual((r.status, r.detail), ("blocked", "a damaged work file"))

    def test_the_pending_elections_on_nothing_at_exit_0_are_not_none(self):
        r = self.elections((0, "", ""))
        self.assertEqual((r.status, r.detail), (
            "attention", "`tjs elections --pending --json` printed nothing at exit 0"))

    def test_the_pending_elections_on_a_renamed_key_are_not_none(self):
        event = {"event_id": "20250102-zzqa-zzqb-0001"}

        def without(key, **keys):
            return {k: v for k, v in pending_doc(**keys).items() if k != key}
        cases = ((without("accounts", acounts={"margin": {"pending": [event]}}), "accounts"),
                 (pending_doc(accounts={"margin": {"pendng": [event]}}), "accounts.*.pending"),
                 (pending_doc(accounts={"margin": [event]}), "accounts.*.pending"),
                 (pending_doc(accounts={"margin": {"pending": ["e1"]}}), "accounts.*.pending"),
                 (pending_doc(wrong_country="margin"), "wrong_country"),
                 (pending_doc(wrong_country=["margin"]), "wrong_country"),
                 # (printed for none too: one renamed, or left out, is not "none")
                 (without("wrong_country", wrong_countries=[self.WRONG]), "wrong_country"),
                 (without("wrong_country"), "wrong_country"))
        for doc, key in cases:
            with self.subTest(doc=doc):
                r = self.elections(_doc(**doc))
                self.assertEqual(r.status, "attention", r.detail)
                self.assertIn("`tjs elections --pending --json` printed a document without "
                              f"the key(s) this step reads: {key}", r.detail)


class TestTheOtherNewerStepsShareIt(unittest.TestCase):
    """The missing-history and audit steps read theirs through the reader
    too (they called `_no_doc` and `_sub_doc` themselves): nothing printed
    at exit 0 names the command."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "p"
        self.root.mkdir()

    def test_missing_history(self):
        def step(answer):
            return cl.d_missing_history(_ctx(self.root, {"find-missing-history": answer}))
        good = {k: [] for k in ("affects", "remove", "stale", "replaced")}
        self.assertEqual(step(_doc(**good)).status, "done")
        lacks = "printed a document without the key(s) this step reads: "
        for out, said in (("", "printed nothing at exit 0"), ("No rows\n", "printed no JSON document"),
                          (json.dumps(dict(good, affects=None)), lacks + "affects"),
                          (json.dumps({"schema_version": 1}),
                           lacks + "affects, remove, stale +1 more")):
            with self.subTest(out=out):
                r = step((0, out, ""))
                self.assertEqual(r.status, "attention", r.detail)
                self.assertIn("`tjs find-missing-history --json` " + said, r.detail)
        # A row that is not of its shape: in the step's own words, as before.
        r = step(_doc(**dict(good, affects=[{"symbol": "ZZQA.TO"}])))
        self.assertEqual(r.status, "attention")
        self.assertIn("printed no document of the rows to fix", r.detail)
        r = step((1, "", "tjs find-missing-history: error: no base files\n"))
        self.assertEqual((r.status, r.detail), ("blocked", "no base files"))

    def test_audit(self):
        def step(answer):
            with mock.patch.object(cl, "_books_for_this_year", return_value=None):
                return cl.d_audit(_ctx(self.root, {"audit": answer}))
        good = {"events": [{"id": "g1", "tie_out": {"records": 1, "ties": True}}], "failed": False}
        r = step(_doc(**good))
        self.assertEqual((r.status, r.detail), ("done", "1 disposition(s) tied"))
        for out, said in (("", "`tjs audit --json` printed nothing at exit 0"),
                          ("1 disposition(s) tied\n", "`tjs audit --json` printed no JSON document"),
                          (json.dumps(dict(good, events={})), "this step reads: events"),
                          (json.dumps(dict(good, failed="no")), "this step reads: failed"),
                          (json.dumps({"failed": False}), "without each disposition's tie-out")):
            with self.subTest(out=out):
                r = step((0, out, ""))
                self.assertEqual(r.status, "attention", r.detail)
                self.assertIn(said, r.detail)
        r = step((2, "", "tjs audit: error: no gains file\n"))
        self.assertEqual((r.status, r.detail), ("blocked", "no gains file"))


if __name__ == "__main__":
    unittest.main()
