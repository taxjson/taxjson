"""The reports a run writes outside the stage table are this run's or none
(backlog TJ-5620).

`tjs run` writes reports/fx_cash.rpt (only with `fx_cash_gains`), the
exports (`exports_dir`) and reports/run_summary.json outside the stage table,
so its sweep and its records do not cover them (pipeline/run
`_fx_cash_after_run`, `_write_exports`, `_first_run_summary`). A run that
does not write one removes the one an earlier run wrote, before the run is
recorded:

- `fx_cash_gains` on, then off: the second run removes reports/fx_cash.rpt
  and says so, once. An export that fails part-way (a folder where a copy
  goes) is a warning at exit 0 and leaves none of the export's files, the
  earlier run's included; a file someone else put in the folder stays, and
  the next run writes the export again. reports/run_summary.json is there.
- An account no longer taxable: its radar, which the run's late sweep
  removes from reports/, is never copied into the exports (they are
  written after that sweep).
- The fx-cash hook: a ledger that stops (SystemExit) or fails leaves no
  report from before; the stop is said, the failure is the caller's to say.
- A closing summary that cannot be built leaves none from before and says
  so in a warning.

All data synthetic."""
import _hermetic  # (a synthetic HOME, offline: tests/_hermetic)

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_command_runs import _tjs
from _tmpfiles import private_dir

from taxjson.lib import first_run as FR
from taxjson.pipeline import run as pipeline_run

_SETTINGS = ('[settings]\nlocal_timezone = "America/Toronto"\nyear = 2024\n'
             'country = "canada"\nbase_currency = "CAD"\n'
             'source_currencies = ["USD"]\noption_grant_timing_since = 2024\n'
             'inputs_dir = "../inputs"\nexports_dir = "../exports"\n'
             'fx_cash_gains = {fx}\n'
             '[accounts.margin]\ntype = "taxable"\n')
_MARGIN = ("BUYSELL 2024-01-08 10:00:00 ZZQA.TO 100 CAD 10 -1000 0\n"
           "BUYSELL 2024-03-04 10:00:00 ZZQA.TO -40 CAD 12 480 0\n"
           "BUYSELL 2024-02-05 10:00:00 ZZQB.US 10 USD 50 -500 0\n"
           "BUYSELL 2024-04-08 10:00:00 ZZQB.US -10 USD 55 550 0\n")
_OTHER = ("BUYSELL 2024-02-05 10:00:00 ZZQC.TO 10 CAD 50 -500 0\n"
          "BUYSELL 2024-04-08 10:00:00 ZZQC.TO -5 CAD 55 275 0\n")


def setUpModule():
    # The runs and the hooks read the rate caches of a home: the synthetic one.
    assert os.environ.get("HOME") == os.environ.get(_hermetic.MARK), "no synthetic HOME"


def _project(*, fx: bool, other: str = "") -> Path:
    """A year folder (2024/) of one taxable account, `margin`, beside the
    shared inputs and the exports folder; `other` the TOML of a second
    account, `other`, when given. Returns the year folder."""
    top = Path(private_dir()) / "taxes"
    for name, text in (("margin", _MARGIN), ("other", _OTHER if other else "")):
        if text:
            (top / "inputs" / name).mkdir(parents=True)
            (top / "inputs" / name / "trades.tt").write_text(text, encoding="utf-8")
    year = top / "2024"
    year.mkdir()
    (year / "taxjson.toml").write_text(
        _SETTINGS.format(fx="true" if fx else "false") + other, encoding="utf-8")
    return year


def _run(year: Path, case: unittest.TestCase):
    r = _tjs(year, "run", "--no-input")
    case.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
    return r


class TestTheRunsReports(unittest.TestCase):
    """Whole runs."""

    def test_fx_cash_off_and_a_failed_export_leave_no_earlier_file(self):
        year = _project(fx=True)
        exports = year.parent / "exports"
        exports.mkdir()
        (exports / "notes.txt").write_text("mine\n", encoding="utf-8")
        _run(year, self)
        rpt = year / "reports" / "fx_cash.rpt"
        self.assertTrue(rpt.is_file())
        made = json.loads((exports / ".taxjson-exports.json").read_text(encoding="utf-8"))["files"]
        self.assertIn("wash_radar_margin.rpt", made)
        # The setting off, and a folder where the export's last copy goes:
        # kept and named, never written over, the other copies this run's
        # (TJ-6193; a copy that cannot be written leaves none of an earlier
        # run's: features.run.test_run_exports_only_the_files_it_wrote).
        cfg = year / "taxjson.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace(
            "fx_cash_gains = true", "fx_cash_gains = false"), encoding="utf-8")
        (exports / "wash_radar_margin.rpt").unlink()
        (exports / "wash_radar_margin.rpt").mkdir()
        r = _run(year, self)
        self.assertFalse(rpt.exists(), "an earlier run's FX-cash report")
        self.assertIn("note: removed reports/fx_cash.rpt, an earlier run's: "
                      "fx_cash_gains is off", r.stdout)
        self.assertIn("tjs: warning: kept 1 file(s) in ../exports/ that no export of "
                      "taxjson's wrote as they are: ../exports/wash_radar_margin.rpt", r.stderr)
        self.assertEqual(sorted(p.name for p in exports.iterdir()),
                         sorted([*made, ".taxjson-exports.json", "notes.txt"]))
        self.assertTrue((exports / "wash_radar_margin.rpt").is_dir())
        self.assertNotIn("wash_radar_margin.rpt", json.loads(
            (exports / ".taxjson-exports.json").read_text(encoding="utf-8"))["files"])
        self.assertTrue((year / "reports" / FR.SUMMARY_FILE).is_file())
        # The folder gone: the export again, and the removal said once.
        (exports / "wash_radar_margin.rpt").rmdir()
        r = _run(year, self)
        self.assertNotIn("removed reports/fx_cash.rpt", r.stdout)
        self.assertEqual(sorted(p.name for p in exports.iterdir()),
                         sorted([*made, ".taxjson-exports.json", "notes.txt"]))
        self.assertFalse(rpt.exists())

    def test_the_exports_hold_no_radar_the_late_sweep_removed(self):
        year = _project(fx=False, other='[accounts.other]\ntype = "taxable"\n')
        exports = year.parent / "exports"
        _run(year, self)
        self.assertTrue((exports / "wash_radar_other.rpt").is_file())
        cfg = year / "taxjson.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace(
            '[accounts.other]\ntype = "taxable"', '[accounts.other]\ntype = "sheltered"'),
            encoding="utf-8")
        r = _run(year, self)
        self.assertIn("reports/wash_radar_other.rpt", r.stdout)     # the late sweep's note
        for name in ("wash_radar_other.rpt", "wash_radar_other.json"):
            self.assertFalse((year / "reports" / name).exists(), name)
            self.assertFalse((exports / name).exists(), name)
        self.assertNotIn("wash_radar_other.rpt", json.loads(
            (exports / ".taxjson-exports.json").read_text(encoding="utf-8"))["files"])
        self.assertTrue((exports / "wash_radar_margin.rpt").is_file())


def _tx(date: str, net: float, qty: float) -> dict:
    return dict(action="BUYSELL", date=date, date_settle=date, time="10:00:00",
                symbol="ZZQB.US", quantity=qty, currency="USD", net_amount=net,
                account="margin")


class TestTheHooks(unittest.TestCase):
    """The run's closing steps, called on books a test wrote."""

    def _books(self) -> Path:
        root = Path(private_dir()) / "p"
        (root / "work").mkdir(parents=True)
        (root / "reports").mkdir()
        (root / "taxjson.toml").write_text(
            '[settings]\nyear = 2026\ncountry = "canada"\nbase_currency = "CAD"\n'
            'source_currencies = ["USD"]\nfx_cash_gains = true\n'
            '[accounts.margin]\ntype = "taxable"\n', encoding="utf-8")
        (root / "work" / "margin_raw.json").write_text(json.dumps(
            {"transactions": [_tx("2026-01-10", 1000.0, -10),
                              _tx("2026-02-10", 1000.0, 5)]}), encoding="utf-8")
        (root / "work" / "to_base.csv").write_text(
            "2026-01-10 12:00:00 USD CAD 1.30\n2026-02-10 12:00:00 USD CAD 1.40\n",
            encoding="utf-8")
        return root

    def _hook(self, root: Path):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            pipeline_run._fx_cash_after_run(root, root / "work", root / "reports")
        return out.getvalue(), err.getvalue()

    def test_a_ledger_that_stops_or_fails_leaves_no_report_from_before(self):
        root = self._books()
        rpt = root / "reports" / "fx_cash.rpt"
        self._hook(root)
        self.assertTrue(rpt.is_file())
        with mock.patch.object(pipeline_run, "_fx_cash_doc",
                               side_effect=SystemExit("made-up stop")):
            _out, err = self._hook(root)
        self.assertFalse(rpt.exists())
        self.assertIn("warning: FX gains on cash skipped, so reports/fx_cash.rpt "
                      "is not written: made-up stop", err)
        self._hook(root)
        self.assertTrue(rpt.is_file())
        # A failure: raised to the run, which says it (`_run_finish`).
        with mock.patch.object(pipeline_run, "_fx_cash_doc",
                               side_effect=RuntimeError("made-up failure")), \
                self.assertRaises(RuntimeError):
            self._hook(root)
        self.assertFalse(rpt.exists())

    def test_a_summary_that_cannot_be_built_leaves_none(self):
        root = self._books()
        old = root / "reports" / FR.SUMMARY_FILE
        old.write_text("{}\n", encoding="utf-8")
        err = io.StringIO()
        with mock.patch.object(FR, "collect", side_effect=ValueError("made-up failure")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            pipeline_run._first_run_summary(root, {"accounts": {}}, root / "work", None)
        self.assertFalse(old.exists())
        self.assertIn("tjs: warning: the closing summary could not be built, so "
                      "reports/run_summary.json is not written (ValueError: "
                      "made-up failure)", err.getvalue())


if __name__ == "__main__":
    unittest.main()
