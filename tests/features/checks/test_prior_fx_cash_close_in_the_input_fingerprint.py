"""The run's FX-cash report opens from the prior year's close, and the run's
record of what the books were built from holds that close (the architecture
re-read of 2026-12-05, pipeline finding 1).

With `[settings] fx_cash_gains = true` and the ledger v2, `tjs run` writes
reports/fx_cash.rpt from the prior-year record's `fx_cash_v2` (filed/<year-1>
.json, or the record `prior_year_record` names). No stage reads that record in
a Canadian project and the setting is a planning one, so the record was in no
fingerprint: the prior year closed again with another cash close left the
report with the old openings while `tjs fx-cash --ledger v2` showed the new
ones, and `tjs checklist` called the run clean.

Here: a made-up two-year project (2025 closed, 2026 run), then 2025 reopened,
its deposit doubled, run and closed again. The 2026 books now read as older
than their inputs (lib/checklist `PRIOR_FX_CASH_KEY`), the checklist's
run-clean step and the commands that refuse such books say so, and a new run
writes the report the live command shows. The entry itself: only when the
report is the v2 ledger's, the two parts of the record the carry reads, and
never part of a lock's frozen record. Synthetic data only."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from _support.cli_command_runs import _tjs
from _support.suite_projects import fx_cash_project as _project
from _support.suite_projects import write_fx_cash_toml

from taxjson.lib import checklist as CL
from taxjson.project.toml_io import read_toml

_ON = 'fx_cash_gains = true\nfx_cash_ledger = "v2"\n'
_PRIOR = 'prior_year_record = "../2025/filed/2025.json"\n'
# 2025: a deposit of US dollars, a round trip in a made-up stock, the dollars
# held at the year end. 2026: one purchase from them.
_ROWS_2025 = ("CASHOPEN 2025-01-01 USD 0 0\nCASHMOVE 2025-01-15 USD {u} cost={c}\n"
              "BUYSELL 2025-02-12 09:30:00 XYZ.US 100 USD 100.0 -10000.0 0\n"
              "BUYSELL 2025-03-12 09:30:00 XYZ.US -100 USD 100.0 10000.0 0\n"
              "CASHBAL 2025-12-31 USD {u}\n")
_ROWS_2026 = ("BUYSELL 2026-02-12 09:30:00 XYZ.US 10 USD 100.0 -1000.0 0\n"
              "CASHBAL 2026-03-31 USD 9000\n")
_STALE = "inputs changed since the last full run"


def _ok(test, r):
    test.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
    return r


def _openings(text: str) -> list:
    """The report's OPENING rows."""
    lines = text.splitlines()
    at = lines.index("OPENING")
    return [ln.split() for ln in lines[at + 3:] if ln.startswith("margin/tt USD")][:1]


class TestThePriorYearClosedAgain(unittest.TestCase):
    """The two-year project, in order: one walk through it."""

    def test_the_report_is_not_left_on_the_old_openings_in_silence(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-prior-fx-") as tmp:
            a = _project(Path(tmp) / "2025", 2025, _ON, _ROWS_2025.format(u=10000, c=13000))
            b = _project(Path(tmp) / "2026", 2026, _ON + _PRIOR, _ROWS_2026)
            _ok(self, _tjs(a, "run", "--no-input"))
            _ok(self, _tjs(a, "close-year", "--yes"))
            _ok(self, _tjs(b, "run", "--no-input"))
            rpt = b / "reports" / "fx_cash.rpt"
            first = rpt.read_text(encoding="utf-8")
            self.assertEqual(_openings(first)[0][2], "10,000.00")
            live = _ok(self, _tjs(b, "fx-cash", "--ledger", "v2"))
            self.assertEqual(live.stdout.strip(), first.strip())
            cfg = read_toml(b / "taxjson.toml")
            self.assertEqual(CL.inputs_changed(b, cfg), "")
            was = CL.input_fingerprint(b, cfg)[CL.PRIOR_FX_CASH_KEY]

            # 2025 closed again from the same books: the same close, no change.
            _ok(self, _tjs(a, "unclose-year"))
            self.assertIn(f"removed: {CL.PRIOR_FX_CASH_KEY}", CL.inputs_changed(b, cfg))
            _ok(self, _tjs(a, "close-year", "--yes"))
            self.assertEqual(CL.input_fingerprint(b, cfg)[CL.PRIOR_FX_CASH_KEY], was)
            self.assertEqual(CL.inputs_changed(b, cfg), "")

            # 2025 closed again with another cash close.
            _ok(self, _tjs(a, "unclose-year"))
            (a / "inputs" / "margin" / "rows.tt").write_text(
                _ROWS_2025.format(u=20000, c=26000), encoding="utf-8")
            _ok(self, _tjs(a, "run", "--no-input"))
            _ok(self, _tjs(a, "close-year", "--yes"))
            self.assertEqual(rpt.read_text(encoding="utf-8"), first)     # (no run since)
            why = f"changed: {CL.PRIOR_FX_CASH_KEY}"
            self.assertEqual(CL.inputs_changed(b, cfg), why)
            # (a filing command's reading, which sets the year's own locks aside)
            self.assertEqual(CL.inputs_changed(b, cfg, read_upto=2026), why)
            r = _tjs(b, "checklist", "--run")
            self.assertIn(f"{_STALE} ({why})", r.stdout)
            self.assertNotIn("no validation errors", r.stdout)
            for cmd in (("fx-cash", "--ledger", "v2"), ("sum",)):
                with self.subTest(cmd=cmd):
                    r = _tjs(b, *cmd)
                    self.assertEqual(r.returncode, 1, r.stdout[-1000:])
                    self.assertIn(f"error: {_STALE} ({why})", r.stderr)
                    self.assertEqual(r.stdout, "")

            # A new run: the report is the live command's again.
            _ok(self, _tjs(b, "run", "--no-input"))
            second = rpt.read_text(encoding="utf-8")
            self.assertEqual(_openings(second)[0][2], "20,000.00")
            live = _ok(self, _tjs(b, "fx-cash", "--ledger", "v2"))
            self.assertEqual(live.stdout.strip(), second.strip())
            self.assertEqual(CL.inputs_changed(b, cfg), "")


class TestTheEntry(unittest.TestCase):
    """lib/checklist `_prior_fx_cash_entry` on a made-up record."""

    _CLOSE = {"year": 2025, "currency": "CAD", "accounts": {},
              "books": {"margin/tt": {"USD": {"units": 10000.0, "cost": 13500.0}}}}

    def setUp(self):
        self._tmp = Path(tempfile.mkdtemp(prefix="taxjson-prior-fx-entry-"))
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.root = self._tmp / "2026"
        self.root.mkdir()
        self.rec = self._tmp / "2025" / "filed" / "2025.json"
        self.rec.parent.mkdir(parents=True)

    def _record(self, **parts):
        doc = dict({"year": 2025, "country": "canada", "fx_cash_v2": self._CLOSE,
                    "closed": "2026-03-01"}, **parts)
        self.rec.write_text(json.dumps(doc), encoding="utf-8")

    def _entry(self, extra=_ON + _PRIOR, year=2026):
        write_fx_cash_toml(self.root, year, extra)
        cfg = read_toml(self.root / "taxjson.toml")
        got = CL._prior_fx_cash_entry(self.root, cfg)
        self.assertEqual(CL.input_fingerprint(self.root, cfg).get(CL.PRIOR_FX_CASH_KEY), got)
        return got

    def test_only_when_the_run_writes_the_v2_report(self):
        self._record()
        self.assertTrue(self._entry().startswith("prior-fx-cash:"))
        for label, extra in (("the report off", 'fx_cash_ledger = "v2"\n' + _PRIOR),
                             ("the default ledger", "fx_cash_gains = true\n" + _PRIOR),
                             ("v1 named", 'fx_cash_gains = true\nfx_cash_ledger = "v1"\n' + _PRIOR)):
            with self.subTest(label):
                self.assertIsNone(self._entry(extra))
        # The ledger word as the run reads it.
        self.assertEqual(self._entry('fx_cash_gains = true\nfx_cash_ledger = " V2 "\n' + _PRIOR),
                         self._entry())

    def test_the_parts_the_carry_reads_and_no_other(self):
        self._record()
        was = self._entry()
        self._record(closed="2026-04-02", frozen={"inputs": {}})
        self.assertEqual(self._entry(), was)
        close = json.loads(json.dumps(self._CLOSE))
        close["books"]["margin/tt"]["USD"]["cost"] = 13600.0
        self._record(fx_cash_v2=close)
        self.assertNotEqual(self._entry(), was)
        self._record(country="usa")
        self.assertNotEqual(self._entry(), was)

    def test_the_projects_own_lock_when_no_setting_names_one(self):
        self._record()
        named = self._entry()
        own = self.root / "filed" / "2025.json"
        own.parent.mkdir()
        shutil.copy(self.rec, own)
        self.assertEqual(self._entry(_ON), named)
        # (another year's project reads another year's lock)
        self.assertIsNone(self._entry(_ON, year=2027))

    def test_no_record_or_no_close_is_no_entry(self):
        self.assertIsNone(self._entry())                    # no record
        self._record(fx_cash_v2=None)                       # closed under the default ledger
        self.assertIsNone(self._entry())
        self._record()
        self.assertIsNotNone(self._entry())                 # (a close that appears adds it)

    def test_a_record_that_does_not_read_is_held_by_its_bytes(self):
        self.rec.write_text("{not json", encoding="utf-8")
        first = self._entry()
        self.assertTrue(first.startswith("prior-fx-cash:not-a-record:"))
        self.rec.write_text("[1, 2]", encoding="utf-8")
        second = self._entry()
        self.assertTrue(second.startswith("prior-fx-cash:not-a-record:"))
        self.assertNotEqual(first, second)

    def test_a_locks_frozen_record_never_holds_it(self):
        fp = {"taxjson.toml": "a", CL.PRIOR_FX_CASH_KEY: "prior-fx-cash:b",
              CL.LOCKED_YEARS_KEY: "locked-years:2024=c"}
        self.assertEqual(CL.frozen_files(fp), {"taxjson.toml": "a"})
        self.assertEqual(CL._without_locked_years(fp),
                         {"taxjson.toml": "a", CL.PRIOR_FX_CASH_KEY: "prior-fx-cash:b"})


if __name__ == "__main__":
    unittest.main()
