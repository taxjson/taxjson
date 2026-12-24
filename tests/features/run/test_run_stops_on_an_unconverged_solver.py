"""A superficial-loss solver that did not converge stops the run, and its books
are refused by the filing commands (backlog TJ-5615). The run warned only into
work/*.diag and the .sum, exited 0, and every filing command printed the
figures.

A synthetic Canadian project (one taxable account, one superficial loss: a sale
at a loss on a made-up ticker and its rebuy a week later), built and its year
closed by a converged run; then `tjs run` again in this process with the
solver's pass cap forced to 1 (engine/ca/solve `_MAX_PASSES`, private: no
setting reaches it), so the pass that finds the denial is the last one. The run
writes every book and report, records the account in the last full run's
record, ends with an Error naming it and exits 1. The filing commands refuse
(close-year with --force too, nothing written), the views warn at exit 0, the
checklist's run-clean step names it and its Next line is the report, not a
re-run. A run with the cap as shipped clears it. Synthetic data only."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_command_runs import _run_project, _tjs
from _support.cli_inproc import inproc

from taxjson.lib.checklist import SOLVER_NOT_CONVERGED_DO
from taxjson.lib.fingerprint_record import (FINGERPRINT_FILE, SOLVER_NOT_CONVERGED,
                                            SOLVER_NOT_CONVERGED_FIX, solver_not_converged,
                                            solver_not_converged_text)

# A loss on ZZQ.TO and its rebuy 7 days later, held at the year end: one
# superficial loss, which the solver's first pass finds and its second confirms.
_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.TO 10 CAD 100 -1000 0\n"
           "BUYSELL 2025-03-03 10:00:00 ZZQ.TO -10 CAD 80 800 0\n"
           "BUYSELL 2025-03-10 10:00:00 ZZQ.TO 10 CAD 82 -820 0\n")
_TEXT = solver_not_converged_text(["margin"])


def _run_capped(root: Path):
    """`tjs -C ROOT run --no-input` in this process (_support/cli_inproc), the
    solver's pass cap at 1: (exit code, stdout, stderr). The run's lock (held
    for the life of a process: pipeline/run `_acquire_run_lock`) is let go
    after it, as the process's end would."""
    from taxjson.pipeline import run_state
    held, run_state.run_lock = run_state.run_lock, None
    try:
        with mock.patch("taxjson.engine.ca.solve._MAX_PASSES", 1):
            return inproc(root, "run", "--no-input")
    finally:
        if run_state.run_lock is not None:
            run_state.run_lock.close()
        run_state.run_lock = held


class TestRunStopsOnAnUnconvergedSolver(unittest.TestCase):
    """The project, closed, then run with the cap forced, once for the class."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="taxjson-unconverged-"))
        cls.root = _run_project(cls._tmp, trades=_TRADES)
        r = _tjs(cls.root, "close-year", "--yes")
        assert r.returncode == 0, r.stderr[-2000:]
        cls.lock = (cls.root / "filed" / "2025.json").read_bytes()
        cls.code, cls.out, cls.err = _run_capped(cls.root)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_the_run_writes_the_books_and_ends_with_an_error(self):
        self.assertEqual(self.code, 1, self.err[-3000:])
        self.assertIn(f"error: {_TEXT}", self.err)
        # Its last words: after every book, report and the closing list.
        self.assertTrue(self.err.rstrip().endswith(SOLVER_NOT_CONVERGED_FIX), self.err[-800:])
        self.assertIn("Done. Reports are in reports/", self.out)
        work, reports = self.root / "work", self.root / "reports"
        for p in (reports / "margin.sum", reports / "margin_wash.sum",
                  work / "margin_gains.json", work / "margin_gains_wash.json"):
            self.assertTrue(p.is_file(), p)
        for name in ("margin_gains.json", "margin_gains_wash.json"):
            doc = json.loads((work / name).read_text(encoding="utf-8"))
            self.assertIs(doc["summary"]["wash_solver_converged"], False, name)
        record = json.loads((work / FINGERPRINT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(record["solver_not_converged"], ["margin"])

    def test_the_filing_commands_refuse(self):
        for argv in (("sum",), ("sum", "--json"), ("form-export",), ("t1135",),
                     ("check-filed",)):
            with self.subTest(argv=argv):
                r = _tjs(self.root, *argv)
                self.assertEqual(r.returncode, 1, (r.stdout[-1000:], r.stderr[-1000:]))
                self.assertEqual(r.stdout, "")
                self.assertIn(f"error: {_TEXT}", r.stderr)
                self.assertIn(SOLVER_NOT_CONVERGED_FIX, r.stderr)

    def test_close_year_never_locks_them(self):
        for argv in (("close-year", "--yes"), ("close-year", "--force", "--yes")):
            with self.subTest(argv=argv):
                r = _tjs(self.root, *argv)
                self.assertEqual(r.returncode, 1, r.stderr[-2000:])
                self.assertIn(f"error: {_TEXT}", r.stderr)
                self.assertIn("--force never locks them. Nothing was written.", r.stderr)
                self.assertEqual((self.root / "filed" / "2025.json").read_bytes(), self.lock)

    def test_the_views_warn_and_exit_0(self):
        r = _tjs(self.root, "gains")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("these books are not the clean result", r.stderr)
        self.assertIn(f"- {_TEXT}", r.stderr)
        self.assertIn("ZZQ.TO", r.stdout)
        r = _tjs(self.root, "gains", "--json")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn(f"- {_TEXT}", r.stderr)
        json.loads(r.stdout)

    def test_shown_to_a_person_the_headline_names_it(self):
        r = _tjs(self.root, "gains", env_extra={"TAXJSON_WIDTH": "120"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        said = " ".join(r.stderr.split())
        self.assertIn(f"(1 problem; {SOLVER_NOT_CONVERGED}): `tjs checklist --run`", said)

    def test_the_checklist_run_clean_step_names_it(self):
        r = _tjs(self.root, "checklist", "--run", "--only", "run-clean", "--json")
        doc = json.loads(r.stdout)
        step, = [s for s in doc["steps"] if s["id"] == "run-clean"]
        self.assertEqual((step["status"], step["detail"]), ("attention", _TEXT))
        self.assertEqual(doc["next"]["do"], SOLVER_NOT_CONVERGED_DO)


class TestTheRecordsVerdict(unittest.TestCase):
    """lib/fingerprint_record `solver_not_converged` over the record's
    `solver_not_converged`: a damaged value is said, never read as converged."""

    def _said(self, value=None, *, text=None):
        with tempfile.TemporaryDirectory(prefix="taxjson-unconverged-") as td:
            root = Path(td)
            (root / "work").mkdir()
            doc = {"version": 2, "files": {"taxjson.toml": "0" * 64}}
            if value is not None:
                doc["solver_not_converged"] = value
            (root / "work" / FINGERPRINT_FILE).write_text(
                text if text is not None else json.dumps(doc), encoding="utf-8")
            return solver_not_converged(root)

    def test_each_value(self):
        self.assertEqual(self._said(), "")
        self.assertEqual(self._said([]), "")
        self.assertEqual(self._said(["margin", "crypto"]),
                         solver_not_converged_text(["margin", "crypto"]))
        unnamed = solver_not_converged_text(["an account the record does not name"])
        for damaged in ("margin", [1], [""], {"margin": True}, True):
            with self.subTest(value=damaged):
                self.assertEqual(self._said(damaged), unnamed)
        # (A record that does not read is inputs_changed's: "the books are
        # older than the inputs", refused before this is asked.)
        self.assertEqual(self._said(text="{"), "")


class TestARunThatConvergesClearsIt(unittest.TestCase):
    """The same project after a capped run: a run as shipped converges,
    exits 0, records nothing and `tjs sum` answers."""

    def test_a_converged_run_clears_it(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-unconverged-") as td:
            root = _run_project(Path(td), trades=_TRADES)
            code, _out, err = _run_capped(root)
            self.assertEqual(code, 1, err[-2000:])
            r = _tjs(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            self.assertNotIn(SOLVER_NOT_CONVERGED, r.stderr)
            record = json.loads((root / "work" / FINGERPRINT_FILE).read_text(encoding="utf-8"))
            self.assertNotIn("solver_not_converged", record)
            r = _tjs(root, "sum")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertNotIn(SOLVER_NOT_CONVERGED, r.stderr)


if __name__ == "__main__":
    unittest.main()
