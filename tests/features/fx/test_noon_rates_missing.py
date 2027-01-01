"""With the Bank of Canada's noon rates missing (their download failed, or an
offline run on a rate cache without them), a row of a day before March 2017
converts at another source's rate, and the books are not clean until a run has
the noon rates (the owner's decision of 2026-12-29, TJ-6525): the rates file
marks such a rate (`yahoo-for-noon`, `boc-for-noon`), the run names the rows'
days and the currency, `tjs checklist` says the same line (kind
`rates-not-noon`) and the filing commands refuse. They were clean, with a
warning that said those dates had no rate, or, offline, none at all. The rates
are made up: noon 1.40, Yahoo 1.20, the daily average 1.30 in February 2017
and 1.50 from 2025."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _hermetic
from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project
from tax_rules import rule
from taxjson.rules import ids as R

_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# 10 bought at 10 USD settling 2016-06-15, 10 settling 2017-02-15, the 20 sold
# at 15 settling 2025-03-04.
TRADES = ("BUYSELL 2016-06-10 10:00:00 ZYQ.US 10 USD 10 -100 0 settled=2016-06-15\n"
          "BUYSELL 2017-02-10 10:00:00 ZYQ.US 10 USD 10 -100 0 settled=2017-02-15\n"
          "BUYSELL 2025-03-03 10:00:00 ZYQ.US -20 USD 15 300 0 settled=2025-03-04\n")
SAID = ("Bank of Canada noon rate missing: 2 USD->CAD rows converted at another rate, "
        "dated 2016-06-15, 2017-02-15")


def cache_with(noon: bool, *, average: str = "1.3000") -> dict:
    cache = _hermetic.rate_cache()
    obs = cache["_boc"]["USDCAD"]["obs"]
    for d in obs:
        obs[d] = "1.5000" if d >= "2025" else average
    for k in list(cache):
        if k.startswith("USDCAD-"):
            cache[k] = 1.2
    if noon:
        cache["_boc_noon"]["USDCAD"]["obs"] = {
            d: "1.4000" for d in cache["_boc_noon"]["USDCAD"]["obs"]}
    else:
        del cache["_boc_noon"]["USDCAD"], cache["_coverage"]["boc_noon:USDCAD"]
    return cache


class _Project(unittest.TestCase):
    TRADES = TRADES
    ACCOUNTS = {"margin": "taxable"}
    FILES = None
    YEAR = 2025

    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cache = self.tmp / "rate_cache.json"
        self.root = accounts_files_project(
            self.tmp / "p", year=self.YEAR, accounts=self.ACCOUNTS,
            files=self.FILES or {"margin/trades.tt": self.TRADES},
            settings='local_timezone = "America/Toronto"\nprovince = "ON"')
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))

    def run_with(self, cache: dict, *args: str) -> str:
        from taxjson.lib import rate_cache
        self.cache.write_text(json.dumps(cache))
        with mock.patch.object(rate_cache, "CACHE_FILE", str(self.cache)):
            code, out, err = inproc_let_go(self.root, "run", "--no-input", *args)
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def rates(self) -> str:
        return (self.root / "work" / "to_base.csv").read_text()

    def schedule3(self):
        """(exit code, its total gain or None, its problems' kinds, stderr)."""
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        doc = json.loads(out) if out.strip() else {}
        return (code, (doc.get("totals") or {}).get("gain_all"),
                [p["kind"] for p in (doc.get("books_state") or {}).get("problems") or []],
                " ".join(err.split()))


class TestTheNoonRatesMissing(_Project):

    @rule(R.CA_FX_03)
    def test_the_other_sources_rates_with_the_books_not_clean(self):
        # 450 - (120 + 130) = 200, the rows' days and the currency named, and
        # no filing command takes the books, `tjs close-year --force` neither.
        err = self.run_with(cache_with(False))
        self.assertIn(f"tjs: warning: {SAID}\n", err)
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.2 yahoo-for-noon\n", self.rates())
        self.assertIn("2017-02-15 12:00:00 USD CAD 1.3000 boc-for-noon\n", self.rates())
        self.assertIn("2017-03-01 12:00:00 USD CAD 1.3000 boc\n", self.rates())
        gains = json.loads((self.root / "work" / "margin_gains_wash.json").read_text())
        self.assertAlmostEqual(sum(t["gain"] for t in gains["transactions"]
                                   if t.get("gain") is not None), 200.0, places=2)
        for args in (("form-export", "--form", "schedule3", "--json"), ("sum",), ("estimate",),
                     ("close-year",), ("close-year", "--force")):
            with self.subTest(args):
                code, out, err = inproc_let_go(self.root, *args)
                self.assertEqual(code, 1, out[-800:] + err[-800:])
                said = " ".join(err.split())
                self.assertIn(SAID, said)
                self.assertNotIn("--force", err)
                if args[0] != "close-year":
                    self.assertIn("once it has the Bank of Canada's noon rates", said)
        code, out, err = inproc(self.root, "checklist", "--run", "--json")
        step = next(st for st in json.loads(out)["steps"] if st["id"] == "run-clean")
        self.assertIn({"kind": "rates-not-noon", "text": SAID}, step["problems"])
        # A later run that has the noon rates: 450 - 280 = 170, and clean.
        err = self.run_with(cache_with(True))
        self.assertNotIn("converted at another rate", err)
        self.assertEqual(self.schedule3()[:3], (0, 170.0, []))

    @rule(R.CA_FX_03)
    def test_the_rows_with_details(self):
        said = " ".join(self.run_with(cache_with(False), "--details").split())
        self.assertIn("- 2016-06-15 BUYSELL ZYQ.US (margin)", said)
        self.assertIn("- 2017-02-15 BUYSELL ZYQ.US (margin)", said)
        self.assertIn("refuse the books until a `tjs run` online that gets the Bank's noon "
                      "rates", said)

    @rule(R.CA_FX_03)
    def test_a_download_that_fails(self):
        # Online: the noon request times out, the others answer (the cache).
        from taxjson.bin import to_base_curr as T
        asked = []

        def timeout(cur, a, b):
            asked.append((cur, a, b))
            raise OSError("timed out")

        def main(noon, frm="2016-06-01"):
            import io
            from contextlib import redirect_stderr, redirect_stdout
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(T, "fetch_boc_noon", noon), \
                    mock.patch.object(T, "fetch_boc", lambda c, a, b: {}), \
                    mock.patch.object(T, "fetch_yahoo", lambda t, a, b: {}), \
                    mock.patch.object(T._RC, "CACHE_FILE", str(self.cache)), \
                    mock.patch.dict(os.environ, {"TAXJSON_OFFLINE": ""}), \
                    redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(T.main(["USD", "CAD", "--start", frm,
                                         "--end", "2017-03-10"]), 0)
            return out.getvalue(), " ".join(err.getvalue().split())
        self.cache.write_text(json.dumps(cache_with(False)))
        out, err = main(timeout)
        self.assertEqual(asked, [("USD", "2016-06-01", "2017-02-28")])
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.2 yahoo-for-noon\n", out)
        self.assertIn("timed out; dates it would have covered take another rate "
                      "this run.", err)
        self.assertNotIn("noon USDCAD 2016-06-01..2017-02-28: timed out; dates it would have "
                         "covered have no rate", err)
        self.assertIn("another rate, the Bank's noon rate missing, for 273", err)
        # An answer cut off in 2016: the dates past it are marked, not before.
        out, err = main(lambda c, a, b: {"2016-06-01": "1.4000", "2016-06-15": "1.4000"})
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.4000 boc-noon\n", out)
        self.assertIn("2016-06-17 12:00:00 USD CAD 1.2 yahoo-for-noon\n", out)

    def test_a_series_the_bank_answered_with_a_hole(self):
        # No missing download: the other source's rate, as CA-FX-03 has it.
        cache = cache_with(True)
        obs = cache["_boc_noon"]["USDCAD"]["obs"]
        for d in [d for d in obs if "2016-05-20" <= d <= "2016-06-20"]:
            del obs[d]
        self.assertNotIn("converted at another rate", self.run_with(cache))
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.2 yahoo\n", self.rates())
        self.assertEqual(self.schedule3()[:3], (0, 450 - 120 - 140.0, []))

    def test_a_cache_begun_again_never_replaces_the_noon_rates(self):
        # The run's own file has them: it is kept, and the books clean.
        self.run_with(cache_with(True))
        before = self.rates()
        self.run_with(cache_with(False))
        self.assertEqual(self.rates(), before)
        self.assertEqual(self.schedule3()[:3], (0, 170.0, []))


class TestTheNextRunAsks(unittest.TestCase):

    def test_a_standing_rate_is_asked_for_again_within_the_hour(self):
        import datetime as dt
        from taxjson.pipeline.inputs import _rates_coverage_stale
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "to_base.csv"
            for src, want in (("yahoo-for-noon", True), ("boc-noon", False), ("yahoo", False)):
                p.write_text(f"2016-06-15 12:00:00 USD CAD 1.2 {src}\n"
                             "2026-12-23 12:00:00 USD CAD 1.4 boc\n")
                self.assertEqual(_rates_coverage_stale(
                    p, dt.date(2026, 12, 23), currencies=["USD"], need="2025-12-31",
                    asked={"USD": 1000.0}, now=1060.0), want, src)
                self.assertFalse(_rates_coverage_stale(
                    p, dt.date(2026, 12, 23), currencies=["AUD"], need="2016-01-01",
                    asked={"AUD": 1000.0}, now=1060.0))


class TestAFileOfAnEarlierRun(_Project):
    """The next run's answer has no noon rates, and work/to_base.csv is there:
    the answer is written, with the noon rates the file holds of the Bank's own
    (source `boc-noon`) in it, day by day. The file was kept whole, an older
    release's unmarked `yahoo` and `boc` rows counted as noon rates."""

    def older_run(self, cache: dict) -> None:
        """A run of a release before the mark (another package)."""
        from taxjson.lib import rate_cache
        from taxjson.pipeline import run_state
        with mock.patch.object(rate_cache, "FOR_NOON", ""), \
                mock.patch.object(run_state, "package_fingerprint", "older"):
            self.run_with(cache)
        self.assertNotIn("-for-noon", self.rates())

    @staticmethod
    def ending(cache: dict, last: str) -> dict:
        obs = cache["_boc"]["USDCAD"]["obs"]
        for d in [d for d in obs if d > last]:
            del obs[d]
        cache["_coverage"]["boc:USDCAD"] = [["2017-01-03", last]]
        return cache

    @rule(R.CA_FX_03)
    def test_a_project_an_older_release_ran(self):
        self.older_run(cache_with(False))
        err = self.run_with(cache_with(False))
        self.assertIn(SAID, err)
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.2 yahoo-for-noon\n", self.rates())
        code, _gain, _kinds, said = self.schedule3()
        self.assertEqual(code, 1)
        self.assertIn(SAID, said)
        self.run_with(cache_with(True))
        self.assertEqual(self.schedule3()[:3], (0, 170.0, []))

    @rule(R.CA_FX_03)
    def test_kept_by_a_run_with_no_rates_at_all(self):
        # The project copied to another computer and run offline: the answer
        # is empty, and the older release's file kept, its rows unmarked.
        cut = cache_with(False)
        cut["_boc_noon"]["USDCAD"] = {"obs": {
            d: "1.4000" for d in cache_with(True)["_boc_noon"]["USDCAD"]["obs"]
            if d <= "2016-12-31"}}
        cut["_coverage"]["boc_noon:USDCAD"] = [["2007-05-01", "2016-12-31"]]
        for cache, said, later in (
                (cache_with(False), SAID, 170.0),
                (cut, "Bank of Canada noon rate missing: 1 USD->CAD row converted at "
                      "another rate, dated 2017-02-15", 170.0)):
            with self.subTest(said):
                self.older_run(cache)
                before = self.rates()
                self.assertIn(said, self.run_with({}))
                self.assertEqual(self.rates(), before)
                code, _gain, _kinds, err = self.schedule3()
                self.assertEqual(code, 1)
                self.assertIn(said, err)
                self.run_with(cache_with(True))
                self.assertEqual(self.schedule3()[:3], (0, later, []))
                (self.root / "work" / "to_base.csv").unlink()

    @rule(R.CA_FX_03)
    def test_a_later_row_has_its_rate(self):
        # A sale settling 2025-05-06 added, the daily rates up to date and the
        # noon rates still missing: 2 x (225 - 130), with no row on a noon day.
        first = ("BUYSELL 2017-03-01 10:00:00 ZYQ.US 20 USD 10 -200 0 settled=2017-03-06\n"
                 "BUYSELL 2025-03-03 10:00:00 ZYQ.US -10 USD 15 150 0 settled=2025-03-04\n")
        path = self.root / "inputs/margin/trades.tt"
        for noon, run in ((False, self.older_run), (False, self.run_with), (True, self.run_with)):
            with self.subTest(noon=noon, run=run.__name__):
                path.write_text(first)
                run(self.ending(cache_with(noon), "2025-03-31"))
                path.write_text(first + "BUYSELL 2025-05-05 10:00:00 ZYQ.US -10 USD 15 150 0 "
                                "settled=2025-05-06\n")
                self.run_with(cache_with(False))
                self.assertEqual(self.schedule3()[:3], (0, 190.0, []))
                self.assertEqual("boc-noon" in self.rates(), noon)
                (self.root / "work" / "to_base.csv").unlink()

    @rule(R.CA_FX_03)
    def test_the_noon_rates_the_file_has_go_on(self):
        # The file's noon rates to 2016-12-31, a later noon day's still
        # missing: that row alone is named, the other's figure stays the
        # Bank's (450 - 140 - 130).
        cut = cache_with(True)
        cut["_coverage"]["boc_noon:USDCAD"] = [["2007-05-01", "2016-12-31"]]
        self.run_with(cut)
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.4000 boc-noon\n", self.rates())
        err = self.run_with(cache_with(False))
        self.assertIn("2016-06-15 12:00:00 USD CAD 1.4000 boc-noon\n", self.rates())
        self.assertIn("1 USD->CAD row converted at another rate, dated 2017-02-15", err)
        gains = json.loads((self.root / "work" / "margin_gains_wash.json").read_text())
        self.assertAlmostEqual(sum(t["gain"] or 0 for t in gains["transactions"]), 180.0, places=2)

    def test_only_a_completed_runs_file_gives_its_noon_rates(self):
        from taxjson.lib import records
        from taxjson.pipeline.stages import _noon_carried
        answer = (b"2016-06-15 12:00:00 USD CAD 1.2 yahoo-for-noon\n"
                  b"2016-06-17 12:00:00 USD CAD 1.2 yahoo-for-noon\n"
                  b"2017-03-01 12:00:00 USD CAD 1.3 boc\n")
        p = self.tmp / "to_base.csv"
        p.write_text("2016-06-14 12:00:00 USD CAD 1.41 boc-noon\n"
                     "2016-06-15 12:00:00 USD CAD 1.42 boc-noon\n"
                     "2016-06-15 12:00:00 EUR CAD 1.52 boc-noon\n"
                     "2016-06-16 12:00:00 USD CAD 1.43 boc-noon\n"
                     "2016-06-17 12:00:00 USD CAD 1.2 yahoo\n")
        rec = {"out": records.sha256_file(p), "inputs": {}, "config": None, "code": "t"}
        self.assertEqual(_noon_carried(p, [answer], "2016-06-15"), [answer])     # no record
        records.write_record(p, rec)
        self.assertEqual(_noon_carried(p, [answer], "2016-06-15"), [
            b"2016-06-15 12:00:00 USD CAD 1.42 boc-noon\n"
            b"2016-06-16 12:00:00 USD CAD 1.43 boc-noon\n"
            b"2016-06-17 12:00:00 USD CAD 1.2 yahoo-for-noon\n"
            b"2017-03-01 12:00:00 USD CAD 1.3 boc\n"])
        whole = b"2016-06-15 12:00:00 USD CAD 1.42 boc-noon\n" + answer[-36:]
        self.assertEqual(_noon_carried(p, [b"", whole], "2016-06-17"), [b"", whole])


class TestAWindowThatBeginsOnAHoliday(unittest.TestCase):

    def refresh(self, bank, start="2016-12-26"):
        """refresh_boc_noon on a cache that starts on 2016-12-28, `bank` the
        noon rates it publishes: (cache, the ranges asked, the errors)."""
        from taxjson.bin import to_base_curr as T
        cache = {"_coverage": {"boc_noon:USDCAD": [["2016-12-28", "2017-02-28"]]},
                 "_boc_noon": {"USDCAD": {"obs": {"2016-12-28": "1.4000"}}}}
        asked = []

        def fetch(_cur, a, b):
            asked.append((a, b))
            return {d: r for d, r in bank.items() if a <= d <= b}
        errors = T.refresh_boc_noon(cache, "USD", start, "2017-03-10", "2026-12-31", fetch)
        return cache, asked, errors

    @rule(R.CA_FX_03)
    def test_the_banks_answer_that_a_holiday_has_no_rate(self):
        # 2016-12-26 and 27 were holidays: asked with the week before them,
        # their rate is that of the 23rd, never asked for again.
        from taxjson.lib.rate_cache import resolve_rows
        cache, asked, errors = self.refresh({"2016-12-22": "1.4200", "2016-12-23": "1.4100"})
        self.assertEqual((asked, errors), (
            [("2016-12-26", "2016-12-27"), ("2016-12-19", "2016-12-27")], []))
        self.assertEqual(cache["_coverage"]["boc_noon:USDCAD"], [["2016-12-19", "2017-02-28"]])
        rows = resolve_rows(cache, "USD", "CAD", "2016-12-26", "2016-12-28", "2026-12-31")
        self.assertEqual(rows, [("2016-12-26", "1.4100", "boc-noon"),
                                ("2016-12-27", "1.4100", "boc-noon"),
                                ("2016-12-28", "1.4000", "boc-noon")])

    def test_no_answer_for_the_week_before_either(self):
        cache, _asked, errors = self.refresh({})
        self.assertEqual(errors, [])
        self.assertEqual(cache["_coverage"]["boc_noon:USDCAD"], [["2016-12-28", "2017-02-28"]])


class TestNoRowBeforeMarch2017(_Project):
    TRADES = ("BUYSELL 2017-03-01 10:00:00 ZYQ.US 10 USD 10 -100 0 settled=2017-03-06\n"
              "BUYSELL 2025-03-03 10:00:00 ZYQ.US -10 USD 15 150 0 settled=2025-03-04\n")

    def test_nothing_changes(self):
        # The window begins in February 2017 (its two weeks' margin), and no
        # row converts there: 225 - 130.
        self.assertNotIn("converted at another rate", self.run_with(cache_with(False)))
        self.assertIn("boc-for-noon", self.rates())
        self.assertEqual(self.schedule3()[:3], (0, 95.0, []))


class TestBeforeMay2007(_Project):
    TRADES = ("BUYSELL 2007-04-20 10:00:00 ZYQ.US 10 USD 10 -100 0 settled=2007-04-25\n"
              "BUYSELL 2025-03-03 10:00:00 ZYQ.US -10 USD 15 150 0 settled=2025-03-04\n")

    @rule(R.CA_FX_03)
    def test_yahoo_is_the_rule(self):
        self.assertNotIn("converted at another rate", self.run_with(cache_with(False)))
        self.assertEqual(self.schedule3()[:3], (0, 105.0, []))


class TestAShelteredAccountsRow(_Project):
    ACCOUNTS = {"margin": "taxable", "tfsa": "sheltered"}
    FILES = {"margin/trades.tt": TestNoRowBeforeMarch2017.TRADES,
             "tfsa/trades.tt": "BUYSELL 2016-06-10 10:00:00 ZXQ.US 10 USD 10 -100 0\n"}

    def test_said_aside_and_refused_by_nothing(self):
        err = self.run_with(cache_with(False))
        self.assertIn("(sheltered: in no filed figure)", err)
        self.assertEqual(self.schedule3()[:3], (0, 95.0, []))


class TestFilingAnEarlierYear(_Project):
    YEAR = 2016
    TRADES = ("BUYSELL 2016-01-04 10:00:00 ZYQ.TO 10 CAD 10 -100 0\n"
              "BUYSELL 2016-03-04 10:00:00 ZYQ.TO -10 CAD 12 120 0\n"
              "BUYSELL 2017-02-10 10:00:00 ZXQ.US 10 USD 10 -100 0 settled=2017-02-15\n")

    def test_a_later_years_row_is_only_said(self):
        err = self.run_with(cache_with(False))
        self.assertIn("dated 2017-02-15 (not 2016's)", err)
        self.assertEqual(self.schedule3()[:3], (0, 20.0, []))


if __name__ == "__main__":
    unittest.main()
