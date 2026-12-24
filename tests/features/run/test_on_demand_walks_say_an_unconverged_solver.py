"""Every reader of an engine walk says a superficial-loss solver that did not
converge, as the run does (backlog TJ-5656). `tjs run` stops on it for its own
books (TJ-5615); the commands that walk the engine themselves showed such a
walk with no word of their own.

A synthetic Canadian project (one taxable account, one superficial loss),
built and closed by a converged run: its record and books are clean. Then each
command in this process with the solver's pass cap forced to 1 (engine/ca/solve
`_MAX_PASSES`, private: no setting reaches it), so only the command's own walk
does not converge. A filing command refuses (cli/books_state REFUSE: carryover
and t1135 exit 1 before any figure; check-filed says the year could not be
checked and exits non-zero); a view warns and goes on (audit, wash-sales
--explain, every view that builds the full-history books: a window outside the
tax year, and inside it the views that read the earlier years' rows, as
`tjs winners` with a call written the year before). `tjs close-year` and
`tjs handoff` refuse on their own year-end walk. A run that ends at its
elections (exit 3) says it first for the books it built. The words are the
run's (lib/fingerprint_record `solver_not_converged_text`). The run's summary
file carries the verdict. Synthetic data only."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_command_runs import _run_project, _tjs
from _support.cli_inproc import inproc

from taxjson.cli.books_state import BOOKS_STATE, REFUSE, WARN
from taxjson.lib.fingerprint_record import (SOLVER_NOT_CONVERGED, SOLVER_NOT_CONVERGED_FIX,
                                            solver_not_converged_text)
from taxjson.lib.pipeline import (SolverNotConverged, check_solver, solver_converged,
                                  unconverged_file_text)
from taxjson.model.result import Result

# A loss on ZZQ.TO and its rebuy 7 days later, held at the year end: one
# superficial loss, which the solver's first pass finds and its second confirms.
_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.TO 10 CAD 100 -1000 0\n"
           "BUYSELL 2025-03-03 10:00:00 ZZQ.TO -10 CAD 80 800 0\n"
           "BUYSELL 2025-03-10 10:00:00 ZZQ.TO 10 CAD 82 -820 0\n")
_TEXT = solver_not_converged_text(["margin"])
# The same loss a year earlier, a call written in 2024 that expires in 2025,
# and a loss of 2025: the in-year views read the earlier rows (the grant
# expiries, the pool's covers) from the full-history books.
_TWO_YEARS = ("BUYSELL 2024-01-08 10:00:00 ZZQ.TO 200 CAD 100 -20000 0\n"
              "BUYSELL 2024-03-04 10:00:00 ZZQ.TO -10 CAD 80 800 0\n"
              "BUYSELL 2024-03-11 10:00:00 ZZQ.TO 10 CAD 82 -820 0\n"
              "BUYSELL 2024-11-04 10:00:00 ZZQ250620C00120000.TO -1 CAD 2.00 200.00 0.00\n"
              "BUYSELL 2025-02-03 10:00:00 ZZQ.TO -10 CAD 90 900 0\n"
              "BUYSELL 2025-02-10 10:00:00 ZZQ.TO 10 CAD 91 -910 0\n")


def _capped(root: Path, *argv: str):
    """`tjs -C ROOT ARGV` in this process (`_support.cli_inproc.inproc`), the
    solver's pass cap at 1: (exit code, stdout, stderr). A run's lock is let
    go after it, as the process's end would."""
    from taxjson.pipeline import run_state
    held, run_state.run_lock = run_state.run_lock, None
    try:
        with mock.patch("taxjson.engine.ca.solve._MAX_PASSES", 1):
            return inproc(root, *argv)
    finally:
        if run_state.run_lock is not None:
            run_state.run_lock.close()
        run_state.run_lock = held


class TestOnDemandWalks(unittest.TestCase):
    """The project, built and closed clean, once for the class."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="taxjson-on-demand-"))
        cls.root = _run_project(cls._tmp, trades=_TRADES)
        r = _tjs(cls.root, "close-year", "--yes")
        assert r.returncode == 0, r.stderr[-2000:]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_a_clean_run_s_summary_says_converged(self):
        doc = json.loads((self.root / "reports/run_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["solver_not_converged"], [])

    def test_the_filing_commands_refuse(self):
        for cmd in ("carryover", "t1135"):
            with self.subTest(cmd):
                self.assertEqual(BOOKS_STATE[cmd].state, REFUSE)
                code, out, err = _capped(self.root, cmd)
                self.assertEqual(code, 1, err[-2000:])
                self.assertEqual(out, "")
                self.assertIn(f"error: {_TEXT}", err)
                self.assertIn(SOLVER_NOT_CONVERGED_FIX, err)
                # One statement: the engine's own line is not said beside it.
                self.assertEqual(err.count("did not converge"), 2, err)   # (the fix names it)
                # Converged, the same command prints its figures.
                r = _tjs(self.root, cmd)
                self.assertNotIn("did not converge", r.stderr)
                self.assertNotEqual(r.stdout, "")

    def test_check_filed_does_not_call_the_year_ok(self):
        self.assertEqual(BOOKS_STATE["check-filed"].state, REFUSE)
        code, out, err = _capped(self.root, "check-filed")
        self.assertNotEqual(code, 0, (out, err[-2000:]))
        self.assertIn(f"filed 2025: 2025.json could not be checked: {_TEXT}", err)
        self.assertIn(SOLVER_NOT_CONVERGED_FIX, err)
        self.assertNotIn("OK", out)
        self.assertNotIn("ValueError", err)
        r = _tjs(self.root, "check-filed")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])

    def test_the_views_warn_and_go_on(self):
        for argv in (("audit",), ("audit", "--json"), ("wash-sales", "--explain"),
                     ("stats", "all"), ("losers", "all")):
            with self.subTest(argv=argv):
                self.assertEqual(BOOKS_STATE[argv[0]].state, WARN)
                code, out, err = _capped(self.root, *argv)
                self.assertIn(f"warning: {_TEXT}", err)
                self.assertIn(SOLVER_NOT_CONVERGED_FIX, err)
                self.assertNotIn(f"error: {_TEXT}", err)
                self.assertNotEqual(out, "")
                if "--json" in argv:
                    json.loads(out)
                r = _tjs(self.root, *argv)
                self.assertNotIn("did not converge", r.stderr)
                if argv[0] != "audit":
                    # (the audit's tie-out fails on such a walk, as before:
                    # its figures are not the books')
                    self.assertEqual(code, r.returncode, err[-2000:])

    def test_the_native_books_take_no_verdict(self):
        # The run's native books are walked with the rule off (no --taxable):
        # the solver's one pass is the converged one, whatever the cap.
        for name in ("margin_raw_gains.json", "margin_raw_base_gains.json"):
            p = self.root / "work" / name
            if p.is_file():
                self.assertEqual(unconverged_file_text(p), "", name)


class TestInYearViewsAndTheYearsClose(unittest.TestCase):
    """A two-year book, built clean: the views of the tax year that build the
    full-history books, then the year's close and the next year's hand-off."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="taxjson-on-demand-years-"))
        cls.root = _run_project(cls._tmp, trades=_TWO_YEARS)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_1_an_in_year_view_warns_at_the_build(self):
        built = self.root / "work" / "margin_gains_all.json"
        for cmd in ("winners", "ccd-sum"):
            with self.subTest(cmd):
                self.assertEqual(BOOKS_STATE[cmd].state, WARN)
                built.unlink(missing_ok=True)
                code, out, err = _capped(self.root, cmd)
                self.assertEqual(code, 0, err[-2000:])
                self.assertIn("tax year 2025", out)             # (the default window)
                self.assertNotEqual(unconverged_file_text(built), "", "not built capped")
                self.assertEqual(err.count(f"warning: {_TEXT}"), 1, err)   # once a command
                self.assertIn(SOLVER_NOT_CONVERGED_FIX, err)
                r = _tjs(self.root, cmd)
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                self.assertNotIn("did not converge", r.stderr)

    def test_2_close_year_refuses_and_locks_nothing(self):
        self.assertEqual(BOOKS_STATE["close-year"].state, REFUSE)
        code, _out, err = _capped(self.root, "close-year", "--yes")
        self.assertEqual(code, 1, err[-2000:])
        self.assertIn(f"error: {_TEXT}", err)
        self.assertIn(f"{SOLVER_NOT_CONVERGED_FIX} Nothing was written.", err)
        self.assertNotIn("ValueError", err)
        self.assertFalse((self.root / "filed" / "2025.json").exists())

    def test_3_handoff_refuses(self):
        self.assertEqual(BOOKS_STATE["handoff"].state, REFUSE)
        r = _tjs(self.root, "close-year", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        # The next year's project, its prior record this one's lock.
        nxt = self._tmp / "next"
        (nxt / "inputs/margin").mkdir(parents=True)
        (nxt / "taxjson.toml").write_text(
            '[settings]\nyear = 2026\ncountry = "canada"\nbase_currency = "CAD"\n'
            'source_currencies = []\noption_grant_timing_since = 2025\n'
            'prior_year_record = "../p/filed/2025.json"\n[accounts.margin]\ntype = "taxable"\n')
        (nxt / "inputs/margin/trades.tt").write_text(_TWO_YEARS)
        r = _tjs(nxt, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        r = _tjs(nxt, "handoff")
        self.assertEqual(r.returncode, 0, (r.stdout[-1000:], r.stderr[-1000:]))
        self.assertNotIn("did not converge", r.stderr)
        code, out, err = _capped(nxt, "handoff")
        self.assertEqual(code, 1, err[-2000:])
        self.assertEqual(out, "")
        self.assertIn(f"error: {_TEXT}", err)
        self.assertIn(SOLVER_NOT_CONVERGED_FIX, err)
        self.assertNotIn("Traceback", err)


class TestTwoAccountsBlended(unittest.TestCase):
    """Two taxable accounts the run's pass across accounts blends: their
    full-history books are built in one walk, said once for both."""

    def test_a_view_of_the_blend_warns_once(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-on-demand-blend-") as tmp:
            root = _run_project(
                Path(tmp), trades=_TRADES, extra='[accounts.second]\ntype = "taxable"\n',
                more_inputs={"second": "BUYSELL 2025-01-07 10:00:00 ZZQ.TO 5 CAD 100 -500 0\n"})
            code, out, err = _capped(root, "stats", "all")
            self.assertEqual(code, 0, err[-2000:])
            self.assertNotEqual(out, "")
            said = f"warning: {solver_not_converged_text(['margin', 'second'])}"
            self.assertEqual(err.count(said), 1, err)
            self.assertEqual(err.count("did not converge on the books"), 1, err)


class TestARunThatEndsAtItsElections(unittest.TestCase):
    """`tjs run` on the demo project with its saved spin-off election gone: the
    account that needs it is deferred and the run exits 3. With the cap forced,
    the books it did build are said first."""

    def test_the_built_books_are_said_before_the_elections(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-on-demand-elections-") as tmp:
            demo = Path(tmp) / "demo"
            r = _tjs(None, "init", "--demo", str(demo))
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            saved = list(demo.rglob("elections.json"))
            self.assertTrue(saved, "the demo saves no election")
            for p in saved:
                p.unlink()
            code, _out, err = _capped(demo / "2024", "run", "--no-input")
            self.assertEqual(code, 3, err[-3000:])
            said = f"error: {SOLVER_NOT_CONVERGED} on the books of "
            self.assertEqual(err.count(said), 1, err[-3000:])
            self.assertIn(SOLVER_NOT_CONVERGED_FIX, err)
            needs = "corp-action elections before"
            self.assertIn(needs, err)
            self.assertLess(err.index(said), err.index(needs))          # the elections last
            # No full run is recorded, and its summary is not written.
            self.assertFalse((demo / "2024/reports/run_summary.json").exists())


class TestACappedRunsSummary(unittest.TestCase):
    """reports/run_summary.json of a run whose solver did not converge."""

    def test_the_summary_names_the_accounts(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-on-demand-run-") as tmp:
            root = _run_project(Path(tmp), trades=_TRADES)
            code, _out, err = _capped(root, "run", "--no-input")
            self.assertEqual(code, 1, err[-2000:])
            doc = json.loads((root / "reports/run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(doc["solver_not_converged"], ["margin"])


class TestTheOneCheck(unittest.TestCase):
    """lib/pipeline `check_solver` and model/result `solver_converged`."""

    BAD = {"transactions": [{"account": "margin"}, {"account": "tfsa"}, {}],
           "summary": {"wash_solver_converged": False}}

    def test_only_an_explicit_false_is_unconverged(self):
        self.assertFalse(solver_converged(self.BAD))
        self.assertFalse(Result.from_json(self.BAD).solver_converged)
        for doc in ({"summary": {"wash_solver_converged": True}}, {"summary": {}}, {}, None,
                    {"summary": []}):
            self.assertTrue(solver_converged(doc), doc)
        self.assertTrue(Result.from_json({"summary": {}}).solver_converged)

    def test_refuse_exits_1_and_warn_goes_on(self):
        text = solver_not_converged_text(["margin", "tfsa"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as c:
            check_solver(self.BAD, "taxjson-x", refuse=True)
        self.assertEqual(c.exception.code, 1)
        self.assertIn(f"taxjson-x: error: {text}", err.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_solver(self.BAD, "taxjson-x", refuse=False)
            check_solver({"summary": {}}, "taxjson-x", refuse=True)
        self.assertEqual(err.getvalue().count("did not converge"), 2, err.getvalue())
        self.assertIn(f"taxjson-x: warning: {text}", err.getvalue())

    def test_the_us_wash_radar_says_a_walk_that_did_not_converge(self):
        # The US engine has no solver today, so no book makes this state:
        # the verdict is stubbed into the radar's own walk (backlog TJ-5684).
        # The radar is a view: it warns in the run's words and goes on, its
        # records the engine's all the same.
        from taxjson.bin import taxjson_wash_radar as WR
        res = {"transactions": [{"id": "s1", "account": "margin", "qty": 10, "gain": -50.0}],
               "summary": {"wash_solver_converged": False}}
        seen = []

        class _Rules:
            def compute_gains(self, _transactions, **kw):
                seen.append(kw)
                return res
        err = io.StringIO()
        with mock.patch("taxjson.engine.by_country.get_tax_rules", lambda _c: _Rules()), \
                contextlib.redirect_stderr(err):
            out = WR._us_engine_losses([], [])
        self.assertEqual(len(seen), 1)
        self.assertEqual(err.getvalue().count("taxjson-wash-radar: warning:"), 1, err.getvalue())
        self.assertIn(f"taxjson-wash-radar: warning: {solver_not_converged_text(['margin'])}. "
                      f"{SOLVER_NOT_CONVERGED_FIX}", " ".join(err.getvalue().split()))
        self.assertEqual({k: (v["qty"], v["loss"]) for k, v in out.items()}, {"s1": (10.0, 50.0)})
        # A converged walk, and the US engine's own (no verdict): no word.
        for summary in ({"wash_solver_converged": True}, {}):
            res["summary"] = summary
            err = io.StringIO()
            with mock.patch("taxjson.engine.by_country.get_tax_rules", lambda _c: _Rules()), \
                    contextlib.redirect_stderr(err):
                WR._us_engine_losses([], [])
            self.assertEqual(err.getvalue(), "")

    def test_a_views_walk_carries_the_verdict_to_its_check(self):
        # taxjson-audit and taxjson-explain take the engine's result from
        # lib/pipeline `walk_engine`, the run's own walk: the verdict the
        # engine gave is the one their `check_solver` reads.
        from taxjson.lib import pipeline as PL

        class _Rules:
            def compute_gains(self, _transactions, **_kw):
                return {"transactions": [{"account": "margin"}],
                        "summary": {"wash_solver_converged": False}}
        with mock.patch.object(PL, "get_tax_rules", lambda _c: _Rules()):
            walk = PL.walk_engine([], [], [], PL.engine_request(None, country="canada"),
                                  view=True, unconverged='caller')
        self.assertFalse(solver_converged(walk.results))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_solver(walk.results, "taxjson-audit", refuse=False)
        self.assertIn(f"taxjson-audit: warning: {_TEXT}", " ".join(err.getvalue().split()))

    def test_the_run_says_it_before_it_ends_at_its_elections(self):
        from taxjson.pipeline.run import _child_error_line, _say_unconverged_before_elections
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _say_unconverged_before_elections([])
            self.assertEqual(err.getvalue(), "")
            _say_unconverged_before_elections(["margin"])       # no exit: the run's is 3
        self.assertIn(f"error: {_TEXT}", err.getvalue())
        self.assertIn(SOLVER_NOT_CONVERGED_FIX, err.getvalue())
        self.assertEqual(_child_error_line(SolverNotConverged(_TEXT)), _TEXT)


if __name__ == "__main__":
    unittest.main()
