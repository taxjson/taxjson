"""Tests for the 2026-07 safety fixes:

1. to_base.csv data-coverage staleness (rates never refreshed on a stable
   install → silent default-rate conversions).
2. taxjson.toml schema validation (typo'd account type silently dropped the
   account from the run).
3. corp-actions unavailable guard (country=usa + RBC merger rows vanished
   with no owner).
4. elections manifest canonical home in inputs/ (was defaulting into the
   disposable, gitignored work/ cache) + legacy migration.

Formerly: test_audit_safety_fixes
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path

from _run_patch import patch_run
from taxjson.lib.records import sha256_file, write_record
from taxjson.pipeline.config import validate_config
from taxjson.pipeline.inputs import _rates_coverage_stale
from taxjson.pipeline.stages import (
    _resolve_manifest, stage_account, stage_currency_rates,
)
from tax_rules import rule
from taxjson.rules import ids as R
from _style import CapturedWidth
from taxjson.project.settings import Settings


# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite):
# the module passes run alone too (_style.CapturedWidth).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()

TODAY = date(2026, 7, 5)


def rates_line(d, rate="1.3500"):
    return f"{d.isoformat()} 12:00:00 USD CAD {rate}\n"


class TestRatesCoverageStale(unittest.TestCase):
    def _file(self, td, content):
        p = Path(td) / "to_base.csv"
        p.write_text(content)
        return p

    def test_recent_data_is_fresh(self):
        # Fresh with the source's own rate for today; a file of yesterday
        # is asked again (TJ-6213: it was reused for 3 days).
        with tempfile.TemporaryDirectory() as td:
            p = self._file(td, rates_line(TODAY - timedelta(days=10)) + rates_line(TODAY))
            self.assertFalse(_rates_coverage_stale(p, TODAY))
            p = self._file(td, rates_line(TODAY - timedelta(days=1)))
            self.assertTrue(_rates_coverage_stale(p, TODAY))

    def test_weekend_gap_tolerated(self):
        # Sunday 2026-07-05: the weekend's rows are Friday's rate, filled.
        friday = (TODAY - timedelta(days=2)).isoformat()
        with tempfile.TemporaryDirectory() as td:
            p = self._file(td, rates_line(TODAY - timedelta(days=2))
                           + rates_line(TODAY - timedelta(days=1)).replace("\n", f" boc {friday}\n")
                           + rates_line(TODAY).replace("\n", f" boc {friday}\n"))
            self.assertFalse(_rates_coverage_stale(p, TODAY))

    def test_old_data_is_stale(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._file(td, rates_line(TODAY - timedelta(days=40)))
            self.assertTrue(_rates_coverage_stale(p, TODAY))

    def test_empty_and_malformed_are_stale(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(_rates_coverage_stale(self._file(td, ""), TODAY))
            self.assertTrue(_rates_coverage_stale(
                self._file(td, "not-a-date USD CAD 1.35\n"), TODAY))

    def test_missing_file_is_stale(self):
        self.assertTrue(_rates_coverage_stale(Path("/nonexistent/x.csv"),
                                              TODAY))


class TestStageCurrencyRates(unittest.TestCase):
    """stage_currency_rates with the subprocess + mtime seams patched out."""

    SETTINGS = Settings.from_table({"base_currency": "CAD", "source_currencies": ["USD"]})

    def setUp(self):
        self._fake("needs_rebuild", lambda *a, **k: False)  # mtime says fresh

    def _fake(self, name, new):
        p = patch_run(name, new)
        p.start()
        self.addCleanup(p.stop)

    def test_stale_coverage_triggers_refetch(self):
        fetched = []
        self._fake("run_capture", lambda cmd: (
            fetched.append(cmd) or rates_line(date.today()).encode()))
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / "to_base.csv").write_text(
                rates_line(date.today() - timedelta(days=60)))
            with redirect_stdout(io.StringIO()):
                out = stage_currency_rates(self.SETTINGS, cache)
            self.assertEqual(len(fetched), 1)
            self.assertIn(date.today().isoformat(), out.read_text())

    def test_fresh_coverage_not_refetched(self):
        def boom(cmd):
            raise AssertionError("refetched a fresh rates file")
        self._fake("run_capture", boom)
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            content = rates_line(date.today())
            (cache / "to_base.csv").write_text(content)
            # A completed run's file: one no record holds is fetched again
            # and moved to work/kept/ (TJ-6212).
            write_record(cache / "to_base.csv", {"out": sha256_file(cache / "to_base.csv"),
                                                 "inputs": {}, "config": None, "code": "t"})
            out = stage_currency_rates(self.SETTINGS, cache)
            self.assertEqual(out.read_text(), content)

    def test_refresh_failure_keeps_previous_file_with_warning(self):
        def offline(cmd):
            raise RuntimeError("no network")
        self._fake("run_capture", offline)
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            old = rates_line(date.today() - timedelta(days=60))
            (cache / "to_base.csv").write_text(old)
            # A file a run of taxjson wrote: its record, of the shape a run
            # writes, holds its bytes (one with none stops the run, TJ-6184;
            # a record of another shape is none, TJ-6212).
            write_record(cache / "to_base.csv", {"out": sha256_file(cache / "to_base.csv"),
                                                 "inputs": {}, "config": None, "code": "t"})
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                out = stage_currency_rates(self.SETTINGS, cache)
            self.assertEqual(out.read_text(), old)     # preserved
            self.assertIn("keeping the existing", err.getvalue())

    def test_refresh_failure_with_no_previous_file_raises(self):
        def offline(cmd):
            raise RuntimeError("no network")
        self._fake("run_capture", offline)
        with tempfile.TemporaryDirectory() as td:
            with redirect_stdout(io.StringIO()):
                with self.assertRaises(RuntimeError):
                    stage_currency_rates(self.SETTINGS, Path(td))


class TestValidateConfig(unittest.TestCase):
    def _cfg(self, **overrides):
        cfg = {"settings": {"year": 2025, "country": "canada",
                            "base_currency": "CAD"},
               "accounts": {"margin": {"type": "taxable"}}}
        cfg.update(overrides)
        return cfg

    def test_clean_config_no_warnings(self):
        self.assertEqual(validate_config(self._cfg()), [])

    def test_typo_type_is_fatal_with_suggestion(self):
        cfg = self._cfg(accounts={"margin": {"type": "Taxable"}})
        with self.assertRaises(SystemExit) as cm:
            validate_config(cfg)
        self.assertIn("silently dropped", str(cm.exception))
        self.assertIn("taxable", str(cm.exception))

    def test_bad_country_and_tax_date_fatal(self):
        with self.assertRaises(SystemExit):
            validate_config(self._cfg(settings={"year": 2025,
                                                "country": "germany",
                                                "base_currency": "EUR"}))
        with self.assertRaises(SystemExit):
            validate_config(self._cfg(settings={"year": 2025,
                                                "country": "canada",
                                                "base_currency": "CAD",
                                                "tax_date": "settled"}))

    def test_non_integer_year_fatal(self):
        with self.assertRaises(SystemExit):
            validate_config(self._cfg(settings={"year": "2025",
                                                "country": "canada",
                                                "base_currency": "CAD"}))

    def test_unknown_keys_warn_with_did_you_mean(self):
        cfg = self._cfg(settings={"year": 2025, "country": "canada",
                                  "base_currency": "CAD",
                                  "taxdate": "settle"})
        warnings = validate_config(cfg)
        self.assertEqual(len(warnings), 1)
        self.assertIn("taxdate", warnings[0])
        self.assertIn("tax_date", warnings[0])         # did-you-mean

    def test_missing_type_is_fatal(self):
        # Was a warning + silent "sheltered" default: an untyped taxable
        # account vanished from the return (2026-09 CLI audit B3).
        cfg = self._cfg(accounts={"margin": {}})
        with self.assertRaises(SystemExit) as cm:
            validate_config(cfg)
        self.assertIn("no `type`", str(cm.exception))
        self.assertIn("taxable | sheltered", str(cm.exception))

    def test_populated_unconfigured_inputs_dir_warns(self):
        with tempfile.TemporaryDirectory() as td:
            inputs = Path(td) / "inputs"
            (inputs / "cash").mkdir(parents=True)
            (inputs / "cash" / "jan.csv").write_text("a,b\n")
            (inputs / "margin").mkdir()
            warnings = validate_config(self._cfg(), inputs)
        self.assertTrue(any("inputs/cash/" in w for w in warnings))
        self.assertFalse(any("inputs/margin" in w for w in warnings))


class TestResolveManifest(unittest.TestCase):
    def test_creates_in_inputs_not_work(self):
        with tempfile.TemporaryDirectory() as td:
            acct = Path(td) / "inputs" / "margin"
            cache = Path(td) / "work"
            acct.mkdir(parents=True); cache.mkdir()
            with redirect_stdout(io.StringIO()):
                p = _resolve_manifest(acct, cache, "margin", create=True)
            self.assertEqual(p, acct / "elections.json")
            # Nothing written until an election is saved (2026-10
            # workflow audit: an empty file dirtied a frozen year's
            # committed inputs/ on every run); never in work/.
            self.assertFalse(p.exists())
            self.assertFalse((cache / "margin_manifest.json").exists())

    def test_a_legacy_work_manifest_is_never_read(self):
        # Since v3.0.0 `tjs migrate` moves work/<account>_manifest.json
        # (every command refuses it before: load_config); the stage
        # never reads or copies it.
        with tempfile.TemporaryDirectory() as td:
            acct = Path(td) / "inputs" / "margin"
            cache = Path(td) / "work"
            acct.mkdir(parents=True); cache.mkdir()
            legacy = {"elections": {"abc123": {"election": "rollover"}}}
            (cache / "margin_manifest.json").write_text(json.dumps(legacy))
            out = io.StringIO()
            with redirect_stdout(out):
                p = _resolve_manifest(acct, cache, "margin", create=False)
            self.assertEqual(p, acct / "elections.json")
            self.assertFalse(p.exists())
            self.assertEqual(out.getvalue(), "")

    def test_user_manifest_wins_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            acct = Path(td) / "inputs" / "margin"
            cache = Path(td) / "work"
            acct.mkdir(parents=True); cache.mkdir()
            user = {"elections": {"user": {"election": "taxable"}}}
            (acct / "elections.json").write_text(json.dumps(user))
            (cache / "margin_manifest.json").write_text('{"elections": {}}')
            p = _resolve_manifest(acct, cache, "margin", create=True)
            self.assertEqual(json.loads(p.read_text()), user)

    def test_read_only_mode_creates_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            acct = Path(td) / "inputs" / "margin"
            cache = Path(td) / "work"
            acct.mkdir(parents=True); cache.mkdir()
            p = _resolve_manifest(acct, cache, "margin", create=False)
            self.assertEqual(p, acct / "elections.json")
            self.assertFalse(p.exists())


class TestUndrainedAssignPremiumWarning(unittest.TestCase):
    """An ASSIGN option leg stages its premium for the stock leg; when the
    stock leg never arrives the premium used to vanish silently. Both
    engines now warn at end of run."""

    OPTION_ONLY = """
    BUYSELL 2025-01-01 10:00:00 AAPL250117C00160000.US -1.0 USD 5.00 500.00 0.00
    ASSIGN 2025-01-17 16:00:00 AAPL250117C00160000.US 1.0 USD 0.00 0.00 0.00
    """
    WITH_STOCK_LEG = OPTION_ONLY.rstrip() + """
    BUYSELL 2024-12-01 10:00:00 AAPL.US 100.0 USD 150.00 15000.00 0.00
    ASSIGN 2025-01-17 16:00:01 AAPL.US -100.0 USD 160.00 16000.00 0.00
    """

    def _gains(self, rules_cls, content):
        from _support.tt_ported import parse_tt_lines
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            rules_cls().compute_gains(parse_tt_lines(content))
        return err.getvalue()

    def test_canada_warns_on_missing_stock_leg(self):
        # 2026-08 deep-audit: an ASSIGN whose underlying never trades
        # as stock is now REALIZED directly (cash-settled semantics —
        # the old path dropped the entire P&L with only the
        # "unconsumed premium" warning). The missing-data case stays
        # diagnosable via the cash-settled note.
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        err = self._gains(CanadaTaxRules, self.OPTION_ONLY)
        self.assertIn("cash-settled", err)
        self.assertIn("AAPL.US", err)

    def test_canada_quiet_when_stock_leg_consumes(self):
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        err = self._gains(CanadaTaxRules, self.WITH_STOCK_LEG)
        self.assertNotIn("unconsumed option-assignment", err)

    @rule(R.US_OPT_03)
    def test_usa_warns_on_missing_stock_leg(self):
        # See the Canada twin: realized as cash-settled, note emitted.
        from taxjson.engine.us.taxrules import USATaxRules
        err = self._gains(USATaxRules, self.OPTION_ONLY)
        self.assertIn("cash-settled", err)

    def test_usa_quiet_when_stock_leg_consumes(self):
        from taxjson.engine.us.taxrules import USATaxRules
        err = self._gains(USATaxRules, self.WITH_STOCK_LEG)
        self.assertNotIn("unconsumed option-assignment", err)


class _StopStage(Exception):
    """Raised by the patched run_to_file at the merge stage so stage_account
    can be driven exactly far enough to cross the corp-actions block."""


class TestCorpActionsUnavailableGuard(unittest.TestCase):
    RBC_CSV = ("RBC Direct Investing\n"
               "Activity Export\n"
               "Account:,123456789\n"
               # A complete RBC header: detection keys on the columns
               # the RBC parser requires (Settlement Date among them).
               "Date,Activity,Symbol,Description,Quantity,Price,"
               "Settlement Date,Amount,Currency\n")

    def _run_stage(self, country):
        settings = Settings.from_table({"base_currency": "CAD", "country": country,
                    "year": 2025, "tax_date": "settle"})

        def fake_run_to_file(cmd, out, **kwargs):
            if any("merge" in str(c) for c in cmd):
                raise _StopStage()
            Path(out).write_text('{"transactions": []}\n')

        with patch_run("run_to_file", fake_run_to_file):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                acct = root / "inputs" / "margin"
                acct.mkdir(parents=True)
                (acct / "rbc.csv").write_text(self.RBC_CSV)
                (root / "work").mkdir()
                rates = root / "work" / "to_base.csv"
                rates.write_text("")
                err, out_ = io.StringIO(), io.StringIO()
                try:
                    with redirect_stdout(out_), redirect_stderr(err):
                        stage_account("margin", {"type": "taxable"},
                                      settings, root / "inputs",
                                      root / "work", root / "reports",
                                      rates, None, None)
                except _StopStage:
                    pass
                # The manifest's canonical home is inputs/<account>/:
                # nothing is written there until an election is saved,
                # and nothing ever lands in work/ (2026-10 audit).
                in_inputs = (not (root / "work" / "margin_manifest.json")
                             .exists())
                return err.getvalue(), out_.getvalue(), in_inputs

    def test_ruleless_country_is_refused_before_any_stage(self):
        # Canada AND the US both have election rules; any other country
        # is refused by the one resolver (lib/country) before a stage
        # runs, so a rule-less jurisdiction can no longer reach the
        # corp-actions block and lose merger rows (partition R1).
        with self.assertRaises(SystemExit) as cm:
            self._run_stage("germany")
        self.assertIn("country must be canada, ca, usa or us",
                      str(cm.exception.code))

    def test_usa_now_has_rules_no_warning_and_manifest_created(self):
        # The audit's shares-vanish scenario: country=usa + RBC merger
        # rows. With RULES_BY_COUNTRY['usa'] present the corp-actions
        # stage runs (patched here) instead of being skipped.
        err, _out, manifest_in_inputs = self._run_stage("usa")
        self.assertNotIn("no corp-action election rules", err)
        self.assertTrue(manifest_in_inputs)

    def test_canada_does_not_warn_and_creates_manifest_in_inputs(self):
        err, _out, manifest_in_inputs = self._run_stage("canada")
        self.assertNotIn("no corp-action election rules", err)
        # The corp stage ran (patched), and the manifest's canonical home
        # is inputs/<account>/elections.json — not the work/ cache.
        self.assertTrue(manifest_in_inputs)


if __name__ == "__main__":
    unittest.main()
