"""The walk of the engine checks the superficial-loss solver's verdict itself,
by a choice every walker has to name (the remainder of backlog TJ-5656).
`walk_engine` and `run_gains` returned the figures without looking at the
verdict; each caller had to remember `check_solver`, and nothing listed them.

Here: `unconverged` is a required keyword of both (no default: a new walker
that leaves it out is a TypeError before any book is read), every call in src
of a function that walks the engine is listed with its choice (`WALKERS`), a
walker that takes the result back says how it is said (`HANDED_BACK`), and each
choice does what it says on a made-up Canadian book whose one superficial loss
the solver, capped at one pass (engine/ca/solve `_MAX_PASSES`), does not
converge on. The engine's own line and the filter that drops it beside a
command's Error read one constant. Synthetic data only."""
import ast
import contextlib
import inspect
import io
import unittest
from unittest import mock

from taxjson.lib import pipeline as PL
from taxjson.lib.fingerprint_record import (SOLVER_NOT_CONVERGED, SOLVER_NOT_CONVERGED_ENGINE_LINE,
                                            SOLVER_NOT_CONVERGED_FIX)
from taxjson.model.transaction import TaxTransaction

import _paths

# Every call in src/taxjson of a function that walks the engine, the engines'
# own files aside: (module, enclosing function, the function called) -> what
# the call names for `unconverged` (and `prog`), as written. A direct
# `compute_gains` and the wrapper `run_gains_or_refuse` take no keyword: they
# are listed with what they do instead. A new walker is added here.
WALKERS = {
    # tjs run's own walk: the result is written with its verdict, which the
    # run reads from the gains file and stops on.
    ("bin/taxjson_gains.py", "_main", "run_gains"): ("UNCONVERGED_CALLER",),
    # The views: a warning, and the walk goes on.
    ("bin/taxjson_audit.py", "_audit_engine", "walk_engine"):
        ("UNCONVERGED_WARN", "prog='taxjson-audit'"),
    ("bin/taxjson_explain.py", "main", "walk_engine"):
        ("UNCONVERGED_WARN", "prog='taxjson-explain'"),
    # The filing commands. tjs carryover: the equity walk through the wrapper
    # (refused in one statement), the US crypto pass refused by the walk.
    ("bin/taxjson_carryover.py", "_carryover_gains", "run_gains_or_refuse"): ("refuses",),
    ("bin/taxjson_carryover.py", "_carryover_gains", "run_gains"):
        ("UNCONVERGED_REFUSE", "prog='taxjson-carryover'"),
    # tjs t1135 holds the walk's stderr: handed back, refused after it.
    ("bin/taxjson_t1135.py", "_walk", "run_gains"): ("UNCONVERGED_CALLER",),
    # lib/pipeline's own: the wrapper (stderr held: handed back, refused after
    # the held lines), the run's walk (its caller's choice, passed on), and
    # the engine calls inside the walk.
    ("lib/pipeline.py", "run_gains_or_refuse", "run_gains"): ("UNCONVERGED_CALLER",),
    ("lib/pipeline.py", "run_gains", "walk_engine"): ("unconverged", "prog=prog"),
    ("lib/pipeline.py", "walk_engine", "compute_gains"): ("the walk",),
    ("lib/pipeline.py", "_gains_with_stock_dividend_lines", "compute_gains"): ("the walk",),
    # Not through the walk. The US wash radar's what-if on the books as of a
    # date: it checks the result itself (a view: it warns).
    ("bin/taxjson_wash_radar.py", "_us_engine_losses", "compute_gains"): ("check_solver warn",),
    # The same-day order check's replays, made inside the walk: each is
    # compared with the walk's result and none is given to anyone.
    ("lib/untimed_trade_order.py", "_replay", "compute_gains"): ("compared only",),
}

# A walker that takes an unconverged result back says it itself: (module,
# function) -> how. "check_solver": the function calls it after the walk.
# "the run records it": taxjson-gains writes the result with its verdict, and
# the run reads the file and stops (pipeline/run `_solver_not_converged_in`,
# `_stop_on_unconverged_solver`; test_run_stops_on_an_unconverged_solver).
HANDED_BACK = {
    ("bin/taxjson_gains.py", "_main"): "the run records it",
    ("bin/taxjson_t1135.py", "_walk"): "check_solver",
    ("lib/pipeline.py", "run_gains_or_refuse"): "check_solver",
}

_WALKS = {"run_gains", "walk_engine", "run_gains_or_refuse", "compute_gains"}


def _functions():
    """{(module, function): [(its node, the parameter names in reach)]} for
    every function in src/taxjson, the engines' own files aside."""
    root, out = _paths.SRC / "taxjson", {}
    for p in sorted(root.rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        if rel.startswith("engine/"):
            continue

        def visit(node, params):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    a = child.args
                    mine = params | {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs}
                    out.setdefault((rel, child.name), []).append((child, mine))
                    visit(child, mine)
                else:
                    visit(child, params)
        visit(ast.parse(p.read_text(encoding="utf-8")), frozenset())
    return out


def _own_calls(fn):
    """The calls written in `fn` itself, not in a function nested in it."""
    out, todo = [], list(ast.iter_child_nodes(fn))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.Call):
            out.append(node)
        todo.extend(ast.iter_child_nodes(node))
    return out


def _name(call):
    return getattr(call.func, "id", None) or getattr(call.func, "attr", None)


def _calls_of(fns, where, name):
    return [c for fn, _params in fns[where] for c in _own_calls(fn) if _name(c) == name]


def _walker_calls():
    """{(module, function, called): [each call's node]}. A call of a
    parameter of that name is not the walk (lib/handoff's `run_gains` is
    the caller's runner of the taxjson-gains program, a child process)."""
    out = {}
    for (rel, fn_name), nodes in _functions().items():
        for fn, params in nodes:
            for call in _own_calls(fn):
                if _name(call) in _WALKS and not (
                        isinstance(call.func, ast.Name) and call.func.id in params):
                    out.setdefault((rel, fn_name, _name(call)), []).append(call)
    return out


def _trade(day, quantity, price):
    return TaxTransaction(action="BUYSELL", date=day, date_settle=day, time="10:00:00",
                          symbol="ZZQ.TO", quantity=quantity, price=price,
                          net_amount=-quantity * price, currency="CAD", account="margin",
                          id=f"{day}/{quantity}")


def _book():
    """A loss on ZZQ.TO and its rebuy 7 days later, held at the year end: one
    superficial loss, which the solver's first pass finds and its second
    confirms."""
    return [_trade("2025-01-06", 10, 100), _trade("2025-03-03", -10, 80),
            _trade("2025-03-10", 10, 82)]


def _req():
    return PL.GainsRequest(country="canada", year=2025, taxable=True, phantom_hint=False)


def _capped(call):
    """`call()` with the solver's pass cap at 1: (its result or the
    SystemExit, stderr)."""
    err = io.StringIO()
    with mock.patch("taxjson.engine.ca.solve._MAX_PASSES", 1), contextlib.redirect_stderr(err):
        try:
            got = call()
        except SystemExit as e:
            got = e
    return got, err.getvalue()


class TestEveryWalkerIsListed(unittest.TestCase):

    def test_every_walker_is_listed_with_its_choice(self):
        got = {}
        for where, calls in _walker_calls().items():
            for c in calls:
                named = {k.arg: ast.unparse(k.value) for k in c.keywords}
                if where[2] in ("run_gains", "walk_engine"):
                    # No call hands the choice over in a ** dict: it is written.
                    self.assertIn("unconverged", named, where)
                    shape = (named["unconverged"],
                             *(f"prog={named['prog']}" for _ in [0] if "prog" in named))
                else:
                    shape = WALKERS.get(where)
                got.setdefault(where, set()).add(shape)
        self.assertEqual({k: v for k, v in got.items() if len(v) != 1}, {})
        self.assertEqual({k: next(iter(v)) for k, v in got.items()}, WALKERS)

    def test_a_result_handed_back_is_said_by_the_one_that_took_it(self):
        fns = _functions()
        took = {(rel, fn) for (rel, fn, _called), shape in WALKERS.items()
                if shape[0] == "UNCONVERGED_CALLER"}
        self.assertEqual(took, set(HANDED_BACK))
        for where, how in HANDED_BACK.items():
            checks = _calls_of(fns, where, "check_solver")
            with self.subTest(where):
                if how == "check_solver":
                    self.assertEqual(len(checks), 1)
                    self.assertEqual({k.arg: ast.unparse(k.value) for k in checks[0].keywords},
                                     {"refuse": "True"})
                else:
                    self.assertEqual(checks, [])
        # The radar's own check, as the table says.
        radar = _calls_of(fns, ("bin/taxjson_wash_radar.py", "_us_engine_losses"), "check_solver")
        self.assertEqual([ast.unparse(k.value) for c in radar for k in c.keywords], ["False"])

    def test_the_keyword_is_required_and_is_one_of_three(self):
        for fn in (PL.walk_engine, PL.run_gains):
            with self.subTest(fn.__name__):
                p = inspect.signature(fn).parameters["unconverged"]
                self.assertIs(p.kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertIs(p.default, inspect.Parameter.empty)
        self.assertEqual(PL.UNCONVERGED_CHOICES, ("refuse", "warn", "caller"))
        with self.assertRaises(TypeError):
            PL.run_gains(_book(), req=_req())
        with self.assertRaises(TypeError):
            PL.walk_engine(_book(), [], [], _req(), view=True)
        # A word that is not a choice, and a choice that says something with
        # no command to say it: refused before the walk, converged or not.
        for kw in (dict(unconverged="ignore"), dict(unconverged=True),
                   dict(unconverged="refuse"), dict(unconverged="warn", prog="")):
            with self.subTest(kw), self.assertRaises(TypeError):
                PL.run_gains(_book(), req=_req(), **kw)


class TestEachChoiceOnAnUnconvergedWalk(unittest.TestCase):
    """The book above, the solver capped at one pass."""

    _TEXT = PL.unconverged_text({"transactions": [{"account": "margin"}]})

    def test_the_book_converges_as_shipped(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for choice in PL.UNCONVERGED_CHOICES:
                res = PL.run_gains(_book(), req=_req(), unconverged=choice, prog="taxjson-x")
                self.assertTrue(PL.solver_converged(res), choice)
        self.assertNotIn("did not converge", err.getvalue())

    def test_refuse_is_an_error_and_exit_1_before_any_figure(self):
        for label, call in (
                ("run_gains", lambda: PL.run_gains(_book(), req=_req(),
                                                   unconverged="refuse", prog="taxjson-x")),
                ("walk_engine", lambda: PL.walk_engine(_book(), [], [], _req(), view=True,
                                                       unconverged="refuse", prog="taxjson-x"))):
            with self.subTest(label):
                got, err = _capped(call)
                self.assertIsInstance(got, SystemExit)
                self.assertEqual(got.code, 1)
                self.assertIn(f"taxjson-x: error: {self._TEXT}. {SOLVER_NOT_CONVERGED_FIX}", err)

    def test_warn_says_it_and_goes_on(self):
        for label, call in (
                ("run_gains", lambda: PL.run_gains(_book(), req=_req(),
                                                   unconverged="warn", prog="taxjson-x")),
                ("walk_engine", lambda: PL.walk_engine(_book(), [], [], _req(), view=True,
                                                       unconverged="warn",
                                                       prog="taxjson-x").results)):
            with self.subTest(label):
                got, err = _capped(call)
                self.assertFalse(PL.solver_converged(got))
                self.assertIn(f"taxjson-x: warning: {self._TEXT}. {SOLVER_NOT_CONVERGED_FIX}", err)
                self.assertNotIn("taxjson-x: error:", err)

    def test_handed_back_the_walk_says_nothing_of_its_own(self):
        got, err = _capped(lambda: PL.run_gains(_book(), req=_req(), unconverged="caller"))
        self.assertFalse(PL.solver_converged(got))
        self.assertIs(got["summary"]["wash_solver_converged"], False)
        # (the engine's line only)
        self.assertEqual(err.count("did not converge"), 1, err)
        self.assertNotIn(SOLVER_NOT_CONVERGED_FIX, err)

    def test_the_engines_line_and_the_filter_read_one_constant(self):
        self.assertEqual(SOLVER_NOT_CONVERGED_ENGINE_LINE,
                         f"warning: {SOLVER_NOT_CONVERGED} within")
        _got, err = _capped(lambda: PL.run_gains(_book(), req=_req(), unconverged="caller"))
        said = [ln for ln in err.splitlines() if "did not converge" in ln]
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith(f"{SOLVER_NOT_CONVERGED_ENGINE_LINE} 1 iterations"),
                        said[0])
        # The wrapper drops that line beside its Error: one statement.
        got, err = _capped(lambda: PL.run_gains_or_refuse(_book(), [], _req(), "taxjson-x"))
        self.assertEqual(got.code, 1)
        self.assertNotIn(SOLVER_NOT_CONVERGED_ENGINE_LINE, err)
        self.assertIn(f"taxjson-x: error: {self._TEXT}.", err)
        # Neither the engine nor the wrapper spells the words again.
        from taxjson.engine.ca import solve
        for src in (inspect.getsource(solve),
                    inspect.getsource(PL.run_gains_or_refuse).split('"""')[2]):
            self.assertIn("SOLVER_NOT_CONVERGED_ENGINE_LINE", src)
            self.assertNotIn("did not converge", src)


if __name__ == "__main__":
    unittest.main()
