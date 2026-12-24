"""A row dated after the last rate its source has published (a dividend paid
today before the Bank publishes today's rate, a trade settling after today)
converts at that rate, every reader of the rates file alike, fx-cash's and
the audit's included, and the books are not clean until a run's rates hold
its day's own (the owner's decision of 2026-12-23, TJ-6213): the run says the
rows in one line, `tjs sum`, `tjs checklist` and the filing commands say the
same (lib/report_model `rates_after_published`, kind `rates-not-published`),
and the filing commands refuse (`tjs sum` and `tjs estimate` say it and
answer while the project's year still runs: the owner's decision of
2026-12-23): for the rows whose figures land in the project's year or
before it, read as the gains' year filter reads each row
(Canada's settlement date, the US's trade date, income by its income date);
a later year's row is said by the run alone, and filing an earlier year
reads none of it. The run keeps its verdict in its list (`rates_late`), so
no view reads every book again. Today's row is no published rate (the file
fills it from the day before until the source publishes: `published_end`), so
`tjs run` asks for the rates again until the file holds the source's own rate
for today, whatever the file's age, where the base reused a file up to 3 days
old; and an answer that ends before taxjson's own file (a download that
failed, answered from the cache) never replaces it, the books as that file's
last run left them. It asks only while a currency's published rates end
before the last day the books need a rate for (the project year's end, or
today while it runs, or a later row's day), and online once an hour at most;
a sheltered account's late row is said and refuses nothing; a weekend's or a
holiday's end names the day the source published. The runs at a fixed clock
read a rate cache of their own (the Bank's synthetic 1.35, its 2026-12-23 rate
1.40, its 2026-12-24 rate 1.45 when published). Synthetic data only: made-up
tickers, amounts under 1,000."""
import calendar
import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import _hermetic
import _paths
from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project
from tax_rules import rule
from taxjson.lib.dispatch import python_module_argv
from taxjson.rules import ids as R

_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# 10 ZZQ.US bought at 100 USD, 4 sold at 90 on March 6: a loss of 54.00 at
# the synthetic 1.35.
TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
          "BUYSELL 2025-03-06 10:00:00 ZZQ.US -4 USD 90 360 0\n")
LATE = "1 row dated after 2025-03-05, the last published USD->CAD rate, converted at it"


def cache_through(day: str) -> dict:
    """The synthetic rate cache with the Bank's USD/CAD rates ending on
    `day`: its observations after it and its coverage trimmed, as a source
    whose rates end there leaves it."""
    cache = _hermetic.rate_cache()
    blk = cache["_boc"]["USDCAD"]
    blk["obs"] = {d: v for d, v in blk["obs"].items() if d <= day}
    cache["_coverage"]["boc:USDCAD"] = [[lo, min(hi, day)] for lo, hi in
                                        cache["_coverage"]["boc:USDCAD"]]
    return cache


class _Project(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = accounts_files_project(
            self.tmp / "p", files={"margin/trades.tt": TRADES},
            settings='local_timezone = "America/Toronto"')
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))

    def run_with(self, cache: dict):
        from taxjson.lib import rate_cache
        path = self.tmp / "rate_cache.json"
        path.write_text(json.dumps(cache))
        with mock.patch.object(rate_cache, "CACHE_FILE", str(path)):
            return inproc_let_go(self.root, "run", "--no-input")

    def schedule3(self) -> float:
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["readiness"]["complete"], doc["readiness"])
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc["totals"]["gain_all"]


class TestRatesThatEndBeforeASale(_Project):

    @rule(R.CA_FX_02)
    def test_the_last_rate_with_the_books_not_clean(self):
        # The sale of March 6 takes March 5's rate, the Bank's last (pass 2:
        # the books clean). The run says it, and every filing command
        # refuses the books, `tjs close-year --force` too.
        code, out, err = self.run_with(cache_through("2025-03-05"))
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn(f"tjs: warning: {LATE}\n", err)
        book = json.loads((self.root / "work" / "margin_base.json").read_text())
        self.assertEqual([r["net_amount"] for r in book["transactions"]
                          if r["date"] == "2025-03-06"], [486.0])
        for args in (("form-export", "--form", "schedule3", "--json"), ("sum",),
                     ("close-year",), ("close-year", "--force")):
            with self.subTest(args[0]):
                code, out, err = inproc(self.root, *args)
                self.assertEqual(code, 1, out[-1000:] + err[-1000:])
                self.assertIn(LATE, " ".join(err.split()))
                # (--force locks no such books, so close-year offers none)
                self.assertNotIn("--force", err)
                if args[0] != "close-year":
                    self.assertIn("once the source publishes the day's rate (the Bank of "
                                  "Canada about 16:30 Toronto time), a run online converts "
                                  "the row at it.", " ".join(err.split()))

    @rule(R.CA_FX_02)
    def test_a_gap_inside_the_rates_is_filled_from_the_day_before(self):
        # The helper's answer with no row on March 6 and rows after it: a
        # gap inside the rates, so the sale takes March 5's, as before.
        from taxjson.pipeline import stages
        real = stages.run_capture

        def capture(cmd, *a, **kw):
            got = real(cmd, *a, **kw)
            return b"".join(ln for ln in got.splitlines(True)
                            if not ln.startswith(b"2025-03-06"))
        with mock.patch.object(stages, "run_capture", capture):
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        rates = (self.root / "work" / "to_base.csv").read_text()
        self.assertNotIn("2025-03-06 12:00:00 USD", rates)
        self.assertIn("2025-03-07 12:00:00 USD", rates)
        self.assertEqual(self.schedule3(), -54.0)


class TestEveryReaderOfTheRates(unittest.TestCase):
    """The converter, the audit's recomputation, the crypto sends' rates,
    the corporate actions' converter, the run's reader of the native books'
    withholding and fx-cash's ledger: the day's rate, a gap filled from up to
    five days before, and a day after the last published rate at that rate,
    as the books took it. Tuesday March 4 is a fill of Monday's rate."""
    ROWS = ("2025-03-03 12:00:00 USD CAD 1.3400 boc\n"
            "2025-03-04 12:00:00 USD CAD 1.3400 boc 2025-03-03\n")

    def setUp(self):
        from taxjson.bin import taxjson_convert_currency as C
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rates = Path(tmp.name) / "to_base.csv"
        self.rates.write_text(self.ROWS)
        self.addCleanup(C.reset_fallback_tally)

    def answers(self):
        """{reader: (March 3, March 4, March 5)} as each reads them."""
        from taxjson.bin import taxjson_audit as A
        from taxjson.bin import taxjson_convert_currency as C
        from taxjson.bin import taxjson_fx_cash as F
        from taxjson.lib import base_rates as B
        from taxjson.lib import corp_actions as CA
        from taxjson.lib.exchange_rates import load_exchange_rates
        from taxjson.pipeline import inputs as I
        history = load_exchange_rates(self.rates, "CAD")
        days = ("2025-03-03", "2025-03-04", "2025-03-05")
        raw = I._raw_rate_lookup(self.rates, "CAD")
        sends = B.Rates(B.load_rates(self.rates, "CAD"), "CAD")
        fx = CA.rates_converter(self.rates, "CAD")

        def cash(d):
            sale = dict(action="BUYSELL", date=d, date_settle=d, time="10:00:00",
                        symbol="ZZQ.US", quantity=-1.0, currency="USD", net_amount=100.0,
                        account="margin")
            doc = F.build_ledger([sale], "CAD", load_exchange_rates(self.rates, "CAD"), 2025)
            pool = doc["pools"].get("USD")
            return (None if doc["unrated"].get("USD") or not pool
                    else Decimal(str(round(pool["acb"] / pool["units"], 4))))
        got = {
            "convert": tuple(C.get_rate_for_date("USD", d, history, None) for d in days),
            "audit": tuple(A.rate_with_provenance("USD", d, history, None)[0] for d in days),
            "sends": tuple(None if (r := sends.get("USD", d)) is None else Decimal(str(r[0]))
                           for d in days),
            "corp": tuple(None if (r := fx(1.0, "USD", "CAD", d)) is None
                          else Decimal(str(r)) for d in days),
            "raw": tuple(raw("USD", d) for d in days),
            "fx-cash": tuple(cash(d) for d in days),
        }
        C.reset_fallback_tally()
        return got

    @rule(R.CA_FX_02)
    def test_every_reader_takes_the_last_rate(self):
        # Pass 1: none on March 5, after the file's last row.
        want = (Decimal("1.34"), Decimal("1.34"), Decimal("1.34"))
        for reader, got in self.answers().items():
            with self.subTest(reader):
                self.assertEqual(got, want)

    def test_no_switch_left(self):
        # The owner's decision leaves no setting that changes a figure.
        from taxjson.lib import exchange_rates
        self.assertFalse(hasattr(exchange_rates, "PAST_PUBLISHED"))
        self.assertFalse(hasattr(exchange_rates, "past_published"))


def books_found(rates: str, rows, settings=None, later=False, base="CAD"):
    """lib/report_model `rates_late` of a work/ holding `rates` and the base
    book of margin's `rows`, read by `rates_after_published` (`settings`:
    a Canadian project with no year by default)."""
    from taxjson.lib.report_model import rates_after_published, rates_late
    settings = settings or {"country": "canada"}
    with tempfile.TemporaryDirectory() as td:
        work = Path(td) / "work"
        work.mkdir()
        (work / "to_base.csv").write_text(rates)
        (work / "margin_base.json").write_text(json.dumps({"transactions": [
            dict(dict(symbol="ZZQ.US", currency=base), **r) for r in rows]}))
        late = rates_late(work, settings)
        return rates_after_published(work, settings, later=later, late=late)


class TestTheBooksReader(unittest.TestCase):
    """lib/report_model `rates_late`: each converted row of a base book (its
    `trade_currency`, a calendar key's too) whose rate date (the converter's
    `rate_date`: a trade's settlement, income's pay day) is after its
    currency's published end in work/to_base.csv."""

    def found(self, rates: str, *rows: dict):
        return books_found(rates, rows)

    def test_rows_after_the_published_end(self):
        rates = ("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
                 "2026-12-23 12:00:00 USD CAD 1.3500 boc 2026-12-22\n")
        got = self.found(
            rates,
            # paid Wednesday, settling Thursday: Wednesday's rate, a fill
            dict(action="DIVIDEND", date="2026-12-23", date_settle="2026-12-24",
                 trade_currency="USD"),
            # traded Tuesday, settling Wednesday, on a Canadian market
            dict(action="BUYSELL", date="2026-12-22", date_settle="2026-12-23",
                 trade_currency="CAD+USD"),
            # Tuesday's own rate; a row in the base currency; another currency
            dict(action="BUYSELL", date="2026-12-22", date_settle="2026-12-22",
                 trade_currency="USD"),
            dict(action="DIVIDEND", date="2026-12-23", trade_currency=""),
            dict(action="DIVIDEND", date="2026-12-23", trade_currency="CAD"),
            dict(action="DIVIDEND", date="2026-12-23", trade_currency="AUD"))
        self.assertEqual(got, [("USD", "CAD", "2026-12-22",
                                ["2026-12-23 BUYSELL ZZQ.US (margin)",
                                 "2026-12-23 DIVIDEND ZZQ.US (margin)"], "2026-12-22")])

    def test_a_weekend_is_published(self):
        rates = ("2026-12-18 12:00:00 USD CAD 1.3500 boc\n"
                 "2026-12-19 12:00:00 USD CAD 1.3500 boc 2026-12-18\n")
        sat = dict(action="DIVIDEND", date="2026-12-19", trade_currency="USD")
        mon = dict(action="BUYSELL", date="2026-12-18", date_settle="2026-12-21",
                   trade_currency="USD")
        self.assertEqual(self.found(rates, sat), [])
        # (the Saturday's rate the Bank's of Friday: named so in the line)
        self.assertEqual(self.found(rates, sat, mon),
                         [("USD", "CAD", "2026-12-19", ["2026-12-21 BUYSELL ZZQ.US (margin)"],
                           "2026-12-18")])

    def test_the_line(self):
        from taxjson.lib.report_model import rates_after_published_text as text
        self.assertEqual(text("USD", "CAD", "2026-12-22", ["a", "b"]),
                         "2 rows dated after 2026-12-22, the last published USD->CAD rate, "
                         "converted at it")
        self.assertEqual(text("USD", "CAD", "2026-12-22", ["a"], later_than=2025),
                         "1 row dated after 2026-12-22, the last published USD->CAD rate, "
                         "converted at it (not 2025's)")
        self.assertEqual(text("USD", "CAD", "2026-12-22", ["a"], "2026-12-22"),
                         text("USD", "CAD", "2026-12-22", ["a"]))

    def test_a_weekends_end_names_the_day_published(self):
        # The review's Sk: the rates run to Saturday, a fill of Friday's; no
        # source publishes on a Saturday (pass 4: "after 2027-01-09, the last
        # published USD->CAD rate").
        from taxjson.lib.report_model import rates_after_published_text as text
        self.assertEqual(text("USD", "CAD", "2027-01-09", ["a"], "2027-01-08"),
                         "1 row dated after 2027-01-09, converted at the last published "
                         "USD->CAD rate, 2027-01-08's")
        self.assertEqual(text("USD", "CAD", "2027-01-09", ["a"], "2027-01-08", later_than=2026),
                         "1 row dated after 2027-01-09, converted at the last published "
                         "USD->CAD rate, 2027-01-08's (not 2026's)")

    def test_a_sheltered_accounts_rows(self):
        # The review's Z1: no filed figure reads them; the run says them
        # apart, and nothing refuses.
        from taxjson.lib.report_model import rates_after_published_text as text
        from taxjson.lib.report_model import sheltered_books
        self.assertEqual(text("USD", "CAD", "2026-12-22", ["a"], sheltered=True),
                         "1 row dated after 2026-12-22, the last published USD->CAD rate, "
                         "converted at it (sheltered: in no filed figure)")
        accounts = {"margin": {"type": "taxable"}, "tfsa": {"type": "sheltered"}}
        self.assertEqual(sheltered_books(accounts), {"tfsa", "sheltered"})
        rows = [dict(action="DIVIDEND", date="2026-12-23", trade_currency="USD")]
        rates = ("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
                 "2026-12-23 12:00:00 USD CAD 1.3500 boc 2026-12-22\n")
        from taxjson.lib.report_model import rates_after_published, rates_late
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            work.mkdir()
            (work / "to_base.csv").write_text(rates)
            for a in ("margin", "tfsa"):
                (work / f"{a}_base.json").write_text(json.dumps({"transactions": [
                    dict(dict(symbol="ZZQ.US", currency="CAD"), **r) for r in rows]}))
            late = rates_late(work, {"country": "canada"})
            shel = sheltered_books(accounts)
            self.assertEqual([r for c in rates_after_published(
                work, {"country": "canada"}, late=late, sheltered=shel) for r in c[3]],
                ["2026-12-23 DIVIDEND ZZQ.US (margin)"])
            self.assertEqual([r for c in rates_after_published(
                work, {"country": "canada"}, late=late, sheltered=shel, of_sheltered=True)
                for r in c[3]], ["2026-12-23 DIVIDEND ZZQ.US (tfsa)"])


# The rates of a run on Friday 2026-01-02 before the source publishes the
# day's: published through the holiday, January 1 (Wednesday's rate, the
# Bank publishes nothing that day); Yahoo's rows name the day they are from.
NEW_YEAR_BOC = ("2025-12-31 12:00:00 USD CAD 1.3500 boc\n"
                "2026-01-01 12:00:00 USD CAD 1.3500 boc\n"
                "2026-01-02 12:00:00 USD CAD 1.3500 boc 2025-12-31\n")
NEW_YEAR_YAHOO = ("2025-12-31 12:00:00 CAD USD 0.7407 yahoo\n"
                  "2026-01-01 12:00:00 CAD USD 0.7407 yahoo 2025-12-31\n"
                  "2026-01-02 12:00:00 CAD USD 0.7407 yahoo 2025-12-31\n")
# Sold on the year's last day, settling on Friday; paid on Friday.
YEAR_END_SALE = dict(action="BUYSELL", date="2025-12-31", date_settle="2026-01-02")
JANUARY_DIVIDEND = dict(action="DIVIDEND", date="2026-01-02", date_settle="2026-01-02",
                        symbol="ZZR.US")


class TestTheYearAFigureLandsIn(unittest.TestCase):
    """`rates_after_published` of a project's year: the rows whose figures land
    in it or before it make the books not clean; a later year's are the
    run's alone (`later`). Each row's year is the gains' year filter's (lib/
    pipeline `in_year`): Canada's settlement date (CA-DATE-01), the US's trade
    date, income by its income date (a US January RIC dividend on Dec 31)."""

    def rows(self, found):
        return [r for _c, _t, _e, rows, _d in found for r in rows]

    @rule(R.CA_FX_02)
    def test_canada_files_the_year_before_a_settlement_after_it(self):
        ca = {"country": "canada", "year": 2025}
        rows = [dict(YEAR_END_SALE, trade_currency="USD"),
                dict(JANUARY_DIVIDEND, trade_currency="USD")]
        self.assertEqual(books_found(NEW_YEAR_BOC, rows, ca), [])
        self.assertEqual(self.rows(books_found(NEW_YEAR_BOC, rows, ca, later=True)),
                         ["2026-01-02 BUYSELL ZZQ.US (margin)",
                          "2026-01-02 DIVIDEND ZZR.US (margin)"])
        # Filing 2026, the same rows hold it back.
        self.assertEqual(len(self.rows(books_found(NEW_YEAR_BOC, rows, dict(ca, year=2026)))), 2)
        self.assertEqual(books_found(NEW_YEAR_BOC, rows, dict(ca, year=2026), later=True), [])
        # A project with no year: every row, none later.
        self.assertEqual(len(self.rows(books_found(NEW_YEAR_BOC, rows))), 2)
        self.assertEqual(books_found(NEW_YEAR_BOC, rows, later=True), [])

    @rule(R.US_FX_02)
    def test_the_us_trade_date_and_yahoos_same_day(self):
        us = {"country": "usa", "year": 2025}
        rows = [dict(YEAR_END_SALE, trade_currency="CAD"),
                dict(JANUARY_DIVIDEND, trade_currency="CAD")]
        # The sale is 2025's (its trade date), the dividend 2026's.
        self.assertEqual(books_found(NEW_YEAR_YAHOO, rows, us, base="USD"),
                         [("CAD", "USD", "2026-01-01", ["2026-01-02 BUYSELL ZZQ.US (margin)"],
                           "2025-12-31")])
        self.assertEqual(self.rows(books_found(NEW_YEAR_YAHOO, rows, us, later=True, base="USD")),
                         ["2026-01-02 DIVIDEND ZZR.US (margin)"])
        # A January dividend the project lists as its fund's (received Dec 31).
        ric = dict(us, ric_january_dividends=["ZZR.US"])
        self.assertEqual(len(self.rows(books_found(NEW_YEAR_YAHOO, rows, ric, base="USD"))), 2)

    def test_the_runs_verdict_kept(self):
        # The run's list holds the verdict: a view reads it, never the books;
        # a book its commit swept gives no row; a field of another shape is
        # the books read again.
        from taxjson.lib.records import DEPS_DIR, RUN_FILE, run_list_shape
        from taxjson.lib.report_model import RATES_LATE_FIELD, rates_after_published, rates_late
        ca = {"country": "canada", "year": 2026}
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            (work / DEPS_DIR).mkdir(parents=True)
            (work / "to_base.csv").write_text(NEW_YEAR_BOC)
            book = work / "margin_base.json"
            book.write_text(json.dumps({"transactions": [dict(
                JANUARY_DIVIDEND, trade_currency="USD", currency="CAD")]}))
            late = rates_late(work, ca)
            self.assertEqual(late, {"USD": {"to": "CAD", "published": "2026-01-01",
                                            "day": "2026-01-01", "rows": [
                ["2026-01-02 DIVIDEND ZZR.US", "margin", 2026]]}})
            run = {"format": 2, "instances": {}, RATES_LATE_FIELD: late}
            self.assertTrue(run_list_shape(run))
            (work / DEPS_DIR / RUN_FILE).write_text(json.dumps(run))
            said = [("USD", "CAD", "2026-01-01", ["2026-01-02 DIVIDEND ZZR.US (margin)"],
                     "2026-01-01")]
            book.write_text(json.dumps({"transactions": []}))
            self.assertEqual(rates_after_published(work, ca), said)
            book.unlink()
            self.assertEqual(rates_after_published(work, ca), [])
            book.write_text(json.dumps({"transactions": []}))
            (work / DEPS_DIR / RUN_FILE).write_text(json.dumps(dict(run, **{RATES_LATE_FIELD: {
                "USD": {"rows": "?"}}})))
            self.assertEqual(rates_after_published(work, ca), [])


class TestThePublishedEnd(unittest.TestCase):
    """`published_end`: a weekday the file fills from an earlier day is no
    published rate on its last row; a weekend's fill, and a fill before the
    last row, are the source's last word."""

    def end(self, rows: str) -> str:
        from taxjson.lib.exchange_rates import load_exchange_rates, published_end
        from taxjson.lib.base_rates import load_rates
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "to_base.csv"
            p.write_text(rows)
            ends = {published_end(load_exchange_rates(p, "CAD"), "USD"),
                    published_end(load_rates(p, "CAD"), "USD")}
        self.assertEqual(len(ends), 1, ends)
        return ends.pop()

    def test_todays_fill(self):
        # Wednesday 2026-12-23 before the Bank publishes: Tuesday's rate.
        self.assertEqual(self.end("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
                                  "2026-12-23 12:00:00 USD CAD 1.3500 boc 2026-12-22\n"),
                         "2026-12-22")
        self.assertEqual(self.end("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
                                  "2026-12-23 12:00:00 USD CAD 1.4000 boc\n"), "2026-12-23")

    def test_a_weekend_and_a_holiday_before_the_last_row(self):
        self.assertEqual(self.end("2026-12-18 12:00:00 USD CAD 1.3500 boc\n"
                                  "2026-12-19 12:00:00 USD CAD 1.3500 boc 2026-12-18\n"),
                         "2026-12-19")
        self.assertEqual(self.end("2026-12-24 12:00:00 USD CAD 1.3500 boc\n"
                                  "2026-12-25 12:00:00 USD CAD 1.3500 boc 2026-12-24\n"
                                  "2026-12-28 12:00:00 USD CAD 1.3600 boc\n"), "2026-12-28")

    def test_yahoos_today(self):
        # The Yahoo cache never holds today: its row names the day it is from.
        from taxjson.lib.rate_cache import resolve_rows
        cache = {"CADUSD-2026-12-22": 0.74,
                 "_coverage": {"yahoo:CADUSD": [["2026-12-01", "2026-12-22"]]}}
        rows = resolve_rows(cache, "CAD", "USD", "2026-12-22", "2026-12-23", "2026-12-23",
                            with_obs=True)
        self.assertEqual([r[0] for r in rows], ["2026-12-22", "2026-12-23"])
        self.assertEqual([r[3] for r in rows], ["2026-12-22", "2026-12-22"])


class TestTheRunAsksAgain(unittest.TestCase):
    """`_rates_coverage_stale`: stale until the file holds the source's own
    rate for today, whatever its age (pass 1: a file up to 3 days old was
    reused, and a row dated after it stopped the run)."""

    def stale(self, rows: str, today: str) -> bool:
        from taxjson.pipeline.inputs import _rates_coverage_stale
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "to_base.csv"
            p.write_text(rows)
            return _rates_coverage_stale(p, dt.date.fromisoformat(today), currencies=["USD"])

    def test_todays_fill_and_yesterdays_file(self):
        fill = ("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
                "2026-12-23 12:00:00 USD CAD 1.3500 boc 2026-12-22\n")
        self.assertTrue(self.stale(fill, "2026-12-23"))
        published = "2026-12-23 12:00:00 USD CAD 1.4000 boc\n"
        self.assertFalse(self.stale(published, "2026-12-23"))
        self.assertTrue(self.stale(published, "2026-12-24"))

    def test_a_weekend(self):
        self.assertFalse(self.stale("2026-12-18 12:00:00 USD CAD 1.3500 boc\n"
                                    "2026-12-19 12:00:00 USD CAD 1.3500 boc 2026-12-18\n",
                                    "2026-12-19"))


class TestTheLastDayTheBooksNeed(unittest.TestCase):
    """lib/rates_window `need_end`: the project year's last day, or today
    while it runs, or a later date in its files; the rates are asked for
    again only while a currency's published rates end before it, and online
    once an hour at most (pipeline/inputs `_rates_asked`). The review's
    finding 3: the run asked on every run before the source published, all
    day on a holiday, every weekday for a Yahoo pair, past years too."""

    FILL = ("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
            "2026-12-23 12:00:00 USD CAD 1.3500 boc 2026-12-22\n")

    def test_need_end(self):
        from taxjson.lib.rates_window import need_end
        today = dt.date(2026, 4, 15)
        self.assertEqual(need_end(2025, None, today), dt.date(2025, 12, 31))
        self.assertEqual(need_end(2025, dt.date(2025, 6, 2), today), dt.date(2025, 12, 31))
        # A later row a past year's project holds; never after today.
        self.assertEqual(need_end(2025, dt.date(2026, 4, 10), today), dt.date(2026, 4, 10))
        self.assertEqual(need_end(2025, dt.date(2026, 5, 1), today), today)
        self.assertEqual(need_end(2026, None, today), today)
        self.assertEqual(need_end(None, None, today), today)

    def test_the_files_read_once(self):
        from taxjson.lib.rates_window import PAD_DAYS, rates_span
        with tempfile.TemporaryDirectory() as td:
            tt = Path(td) / "trades.tt"
            tt.write_text("BUYSELL 2024-11-04 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
                          "DIVIDEND 2026-02-02 10:00:00 ZZQ.US 10 USD 1.8 18.00 0\n")
            self.assertEqual(rates_span(2025, [tt], dt.date(2026, 4, 15)),
                             (dt.date(2024, 11, 4) - dt.timedelta(days=PAD_DAYS),
                              dt.date(2026, 2, 2)))

    def test_a_date_after_today_is_no_rows(self):
        # An option's expiry (or any date after today) written in a past
        # year's export is no row of the books: it asks nothing. A trade
        # settling after today is dated today too.
        from taxjson.lib.rates_window import rates_span
        today = dt.date(2026, 4, 15)
        with tempfile.TemporaryDirectory() as td:
            csv = Path(td) / "activity.csv"
            csv.write_text("Date,Action,Symbol,Settlement\n"
                           "2025-06-02,Buy,ZZQ 2027-01-15 100 C,2025-06-03\n")
            self.assertEqual(rates_span(2025, [csv], today)[1], dt.date(2025, 12, 31))
            csv.write_text("Date,Action,Symbol,Settlement\n"
                           "2026-04-15,Sell,ZZQ.US,2026-04-16\n")
            self.assertEqual(rates_span(2025, [csv], today)[1], today)

    def stale(self, rows: str, **kw) -> bool:
        from taxjson.pipeline.inputs import _rates_coverage_stale
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "to_base.csv"
            p.write_text(rows)
            return _rates_coverage_stale(p, dt.date(2026, 12, 23), currencies=["USD"], **kw)

    def test_published_through_the_last_day_needed(self):
        self.assertTrue(self.stale(self.FILL))
        self.assertTrue(self.stale(self.FILL, need="2026-12-23"))
        self.assertFalse(self.stale(self.FILL, need="2026-12-22"))
        self.assertFalse(self.stale(self.FILL, need="2025-12-31"))

    def test_asked_within_the_hour(self):
        from taxjson.pipeline.inputs import RATES_ASK_AGAIN
        self.assertFalse(self.stale(self.FILL, asked={"USD": 1000.0},
                                    now=1000.0 + RATES_ASK_AGAIN - 1))
        self.assertTrue(self.stale(self.FILL, asked={"USD": 1000.0},
                                   now=1000.0 + RATES_ASK_AGAIN))
        # Another currency's ask, or one dated after now (a clock set back).
        self.assertTrue(self.stale(self.FILL, asked={"AUD": 1000.0}, now=1001.0))
        self.assertTrue(self.stale(self.FILL, asked={"USD": 1000.0}, now=999.0))

    def test_the_rates_row_reads_the_stamp(self):
        # stage_table `_rates_grounds`: the file a completed run wrote, its
        # USD rates published to Tuesday, Wednesday needed; asked a minute
        # ago, not asked again.
        import time
        from taxjson.lib.records import OK, sha256_file, vouched, write_record
        from taxjson.pipeline import stage_table as ST
        from taxjson.pipeline.inputs import RATES_ASKED_STAMP, _rates_asked
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            work.mkdir()
            rates = work / "to_base.csv"
            rates.write_text(self.FILL)
            write_record(rates, {"out": sha256_file(rates), "inputs": {}, "config": None,
                                 "code": "t"})
            self.assertEqual(vouched(rates, completed=True), OK)
            inst = ST.Inst("rates", ST.StageCtx(work=work, currencies=["USD"],
                                                rates_need="2026-12-23"))
            self.assertTrue(ST._rates_grounds(inst))
            (work / RATES_ASKED_STAMP).write_text(f"USD {int(time.time()) - 60}\nAUD x\n")
            self.assertEqual(set(_rates_asked(work)), {"USD"})
            self.assertFalse(ST._rates_grounds(inst))


# The runs at a fixed clock: Wednesday 2026-12-23 and Thursday 2026-12-24 in
# Toronto, before (10:00) and after (17:00) the Bank publishes the day's rate.
ZONE = ZoneInfo("America/Toronto")
BUY = "BUYSELL 2026-12-01 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"


def at(day: str, hour: int) -> str:
    local = dt.datetime.fromisoformat(day).replace(hour=hour, tzinfo=ZONE)
    return str(calendar.timegm(local.utctimetuple()))


def bank(published: str, covered: str) -> dict:
    """The synthetic cache as a fetch leaves it: the Bank's rates through
    `published` (1.35; 2026-12-23 1.40, 2026-12-24 1.45), its coverage through
    `covered` (a fetch never marks its own day covered)."""
    cache = _hermetic.rate_cache(today=dt.date(2026, 12, 17))
    blk = cache["_boc"]["USDCAD"]
    blk["obs"] = {d: v for d, v in blk["obs"].items() if d <= published}
    blk["obs"].update({d: v for d, v in (("2026-12-23", "1.4000"), ("2026-12-24", "1.4500"))
                       if d <= published})
    cache["_coverage"]["boc:USDCAD"] = [["2017-01-03", covered]]
    return cache


class _AtAClock(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.env = _hermetic.home_env(str(self.home))
        self.root = accounts_files_project(
            self.tmp / "p", year=2026, files={"margin/trades.tt": BUY},
            settings='local_timezone = "America/Toronto"')
        self.toml = self.root / "taxjson.toml"
        self.toml.write_text(self.toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))

    def add(self, line: str):
        tt = self.root / "inputs" / "margin" / "trades.tt"
        tt.write_text(tt.read_text() + line)

    def tjs(self, when: str, cache: dict, *args: str):
        (self.home / ".currency_price_cache.json").write_text(json.dumps(cache))
        env = dict(_hermetic.environ(), **self.env, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                   TZ="America/Toronto", TAXJSON_TEST_CLOCK_AT=when,
                   PYTHONPATH=os.pathsep.join([str(_paths.TESTS / "_clockshift"),
                                               str(_paths.SRC)]))
        env.pop("TAXJSON_TEST_CLOCK_DAYS", None)
        got = subprocess.run(python_module_argv("taxjson.bin.taxjson_run")
                             + ["-C", str(self.root)] + list(args or ("run", "--no-input")),
                             capture_output=True, text=True, env=env,
                             stdin=subprocess.DEVNULL, timeout=600)
        return got.returncode, got.stdout, got.stderr

    def run_ok(self, when: str, cache: dict) -> str:
        code, out, err = self.tjs(when, cache)
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return out + err

    def dividend(self) -> float:
        book = json.loads((self.root / "work" / "margin_base.json").read_text())
        return [r["gross_amount"] for r in book["transactions"] if r["action"] == "DIVIDEND"][0]

    def rates(self) -> str:
        return (self.root / "work" / "to_base.csv").read_text()


class TestARowOfTheNextDay(_AtAClock):
    LATE = "1 row dated after 2026-12-23, the last published USD->CAD rate, converted at it"

    def state(self, when: str, cache: dict, *args: str):
        """(exit code, the run-state problems of `args`'s document, stderr)."""
        code, out, err = self.tjs(when, cache, *args)
        doc = json.loads(out) if out.strip() else {}
        # (checklist's run-clean step is its check of the books)
        state = doc.get("books_state") or next(
            (st for st in doc.get("steps", []) if st["id"] == "run-clean"), {})
        return code, [(p["kind"], p["text"]) for p in state.get("problems") or []], err

    @rule(R.CA_FX_02)
    def test_the_run_asks_again(self):
        # The review's Y1. Wednesday after the Bank published: the file ends
        # with its 1.40.
        self.run_ok(at("2026-12-23", 17), bank("2026-12-23", "2026-12-22"))
        self.assertIn("2026-12-23 12:00:00 USD CAD 1.4000 boc\n", self.rates())
        # Thursday morning, a dividend paid that day: the run asks again
        # (pass 1: no, and the row stopped the run for 3 days) and takes
        # Wednesday's rate, the Bank's last; the books not clean (pass 2:
        # clean), said in one line, the row behind --details.
        self.add("DIVIDEND 2026-12-24 10:00:00 ZZQ.US 10 USD 1.8 18.00 0\n")
        morning, before = at("2026-12-24", 10), bank("2026-12-23", "2026-12-23")
        said = self.run_ok(morning, before)
        self.assertIn("2026-12-24 12:00:00 USD CAD 1.4000 boc 2026-12-23\n", self.rates())
        self.assertEqual(self.dividend(), 25.2)
        line = f"tjs: warning: {self.LATE}"
        self.assertEqual([ln for ln in said.splitlines() if "last published" in ln], [line])
        self.assertLess(len(line), 100)
        self.assertNotIn("2026-12-24 DIVIDEND ZZQ.US (margin)", said)
        late = ("rates-not-published", self.LATE)
        code, probs, err = self.state(morning, before, "form-export", "--form", "schedule3",
                                      "--json")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn(self.LATE, " ".join(err.split()))
        # 2026 still runs: `tjs sum` says it and answers (TestTheYearStillRunning).
        code, probs, err = self.state(morning, before, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertIn(late, probs)
        self.assertIn(self.LATE, " ".join(err.split()))
        # The views, fx-cash's ledger and the audit among them, say the same.
        for args in (("checklist", "--run", "--json"), ("fx-cash", "--json"), ("audit", "--json")):
            with self.subTest(args[0]):
                code, probs, err = self.state(morning, before, *args)
                self.assertIn(late, probs, err[-1000:])
        code, out, err = self.tjs(morning, before, "run", "--no-input", "--details")
        self.assertEqual(code, 0, err[-1000:])
        self.assertIn("- 2026-12-24 DIVIDEND ZZQ.US (margin)", err)
        self.assertIn("once the source has published the rate of 2026-12-24", " ".join(err.split()))
        # Thursday evening, the Bank's rate for the day out: asked again (the
        # base reused the file for 3 days), the dividend at the day's own, and
        # the books clean.
        evening, after = at("2026-12-24", 17), bank("2026-12-24", "2026-12-23")
        said = self.run_ok(evening, after)
        self.assertIn("2026-12-24 12:00:00 USD CAD 1.4500 boc\n", self.rates())
        self.assertEqual(self.dividend(), 26.1)
        self.assertNotIn("last published", said)
        code, probs, err = self.state(evening, after, "checklist", "--run", "--json")
        self.assertNotIn(late, probs)
        code, out, err = self.tjs(evening, after, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertTrue(json.loads(out)["books_state"]["clean"], out[:1000])

    @rule(R.CA_FX_02)
    def test_a_sale_settling_after_today(self):
        # The review's Sa: sold Wednesday, settling Thursday. Pass 1: exit 1;
        # pass 2: Wednesday's rate with the books clean. Wednesday's rate, the
        # books not clean until Thursday's run after the Bank publishes.
        self.add("BUYSELL 2026-12-23 10:00:00 ZZQ.US -4 USD 90 360 0 settled=2026-12-24\n")
        wednesday = at("2026-12-23", 17), bank("2026-12-23", "2026-12-22")
        self.run_ok(*wednesday)
        code, out, err = self.tjs(*wednesday, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn("1 row dated after 2026-12-23, the last published USD->CAD rate, "
                      "converted at it", " ".join(err.split()))
        thursday = at("2026-12-24", 17), bank("2026-12-24", "2026-12-23")
        self.run_ok(*thursday)
        code, out, err = self.tjs(*thursday, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        # Proceeds 360 at Thursday's 1.45, the cost of 4 at 1.35: a loss of
        # 18.00 (denied: the 6 bought within 30 days are still held).
        doc = json.loads(out)
        self.assertEqual((doc["totals"]["proceeds_all"], doc["denied_unrounded"]), (522.0, 18.0))


class TestARowOfALaterYear(_AtAClock):
    """Filing 2025 in December 2026 while still trading: Thursday morning's
    dividend, before the Bank publishes the day's rate, is 2026's. Pass 3
    refused filing 2025 until the evening's run."""

    SAID = ("tjs: warning: 1 row dated after 2026-12-23, the last published USD->CAD rate, "
            "converted at it (not 2025's)")

    def setUp(self):
        super().setUp()
        self.toml.write_text(self.toml.read_text().replace("year = 2026", "year = 2025"))
        # 10 bought at 100 in June 2025, 4 sold at 120 in September: a gain
        # of 108.00 at the synthetic 1.35.
        tt = self.root / "inputs" / "margin" / "trades.tt"
        tt.write_text("BUYSELL 2025-06-02 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
                      "BUYSELL 2025-09-02 10:00:00 ZZQ.US -4 USD 120 480 0\n"
                      "DIVIDEND 2026-12-24 10:00:00 ZZQ.US 6 USD 1.8 10.80 0\n")

    @rule(R.CA_FX_02)
    def test_filing_the_year_before(self):
        morning, before = at("2026-12-24", 10), bank("2026-12-23", "2026-12-23")
        said = self.run_ok(morning, before)
        self.assertEqual([ln for ln in said.splitlines() if "last published" in ln], [self.SAID])
        code, out, err = self.tjs(morning, before, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        self.assertEqual(doc["totals"]["gain_all"], 108.0)
        code, _out, err = self.tjs(morning, before, "sum")
        self.assertEqual(code, 0, err[-1000:])
        self.assertNotIn("last published", err)
        code, out, err = self.tjs(morning, before, "checklist", "--run", "--json")
        step = next(st for st in json.loads(out)["steps"] if st["id"] == "run-clean")
        self.assertNotIn("rates-not-published", [p["kind"] for p in step.get("problems") or []])
        code, out, err = self.tjs(morning, before, "run", "--no-input", "--details")
        self.assertIn("- 2026-12-24 DIVIDEND ZZQ.US (margin)", err)
        self.assertIn("filing 2025 reads none of them", " ".join(err.split()))
        # (its checklist items passed over: a made-up project has no holdings)
        code, out, err = self.tjs(morning, before, "close-year", "--yes")
        self.assertEqual(code, 0, err[-1000:])
        # Filing 2026, the same row holds the books back.
        self.toml.write_text(self.toml.read_text().replace("year = 2025", "year = 2026"))
        said = self.run_ok(morning, before)
        self.assertIn(f"tjs: warning: {TestARowOfTheNextDay.LATE}\n", said)
        code, out, err = self.tjs(morning, before, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn(TestARowOfTheNextDay.LATE, " ".join(err.split()))


class TestAUsRowOfALaterYear(_AtAClock):
    """The same in a US project: Yahoo's CAD/USD row of Thursday is
    Wednesday's until the day's close is in its cache."""

    def setUp(self):
        super().setUp()
        self.root = accounts_files_project(
            self.tmp / "us", country="usa", files={"margin/trades.tt": (
                "BUYSELL 2025-06-02 10:00:00 ZZC.TO 10 CAD 100 -1000 0\n"
                "BUYSELL 2025-09-02 10:00:00 ZZC.TO -4 CAD 120 480 0\n"
                "DIVIDEND 2026-12-24 10:00:00 ZZC.TO 6 CAD 1.8 10.80 0\n")},
            settings='local_timezone = "America/Toronto"')
        self.toml = self.root / "taxjson.toml"
        self.toml.write_text(self.toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["CAD"]'))

    @rule(R.US_FX_02)
    def test_filing_the_year_before(self):
        cache = _hermetic.rate_cache(today=dt.date(2026, 12, 17))
        cache = {k: v for k, v in cache.items() if not k.startswith("CADUSD-2026-12-2")
                 or k <= "CADUSD-2026-12-23"}
        cache["_coverage"]["yahoo:CADUSD"] = [["2000-01-03", "2026-12-23"]]
        morning = at("2026-12-24", 10)
        said = self.run_ok(morning, cache)
        self.assertEqual([ln for ln in said.splitlines() if "last published" in ln],
                         [TestARowOfALaterYear.SAID.replace("USD->CAD", "CAD->USD")])
        code, out, err = self.tjs(morning, cache, "form-export", "--form", "8949", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertTrue(json.loads(out)["books_state"]["clean"], out[:1000])
        self.toml.write_text(self.toml.read_text().replace("year = 2025", "year = 2026"))
        self.run_ok(morning, cache)
        code, out, err = self.tjs(morning, cache, "form-export", "--form", "8949", "--json")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn(TestARowOfTheNextDay.LATE.replace("USD->CAD", "CAD->USD"),
                      " ".join(err.split()))


class TestAnAnswerShorterThanTheFile(_AtAClock):

    def test_the_file_is_kept(self):
        # The review's Sh: a dividend paid Wednesday, converted at the Bank's
        # 1.40. Thursday, the network down (the cache as Wednesday's fetch
        # left it, its coverage to Tuesday) and taxjson.toml edited: the
        # answer ends on Tuesday. Pass 1 wrote it, and the dividend had no
        # rate (exit 1). Kept, and said; the books are those of the file's
        # last run, so they stay clean.
        self.add("DIVIDEND 2026-12-23 10:00:00 ZZQ.US 10 USD 1.8 18.00 0\n")
        self.run_ok(at("2026-12-23", 17), bank("2026-12-23", "2026-12-22"))
        self.assertEqual(self.dividend(), 25.2)
        written = self.rates()
        self.toml.write_text(self.toml.read_text() + "# a note\n")
        said = " ".join(self.run_ok(at("2026-12-24", 10),
                                    bank("2026-12-23", "2026-12-22")).split())
        self.assertIn("note: kept work/to_base.csv: the refresh gave less (its USD rates end on "
                      "2026-12-22, published to 2026-12-22; the file's on 2026-12-23, published "
                      "to 2026-12-23); offline, or after a download that failed, the rates come "
                      "from the rate cache", said)
        self.assertEqual(self.rates(), written)
        self.assertEqual(self.dividend(), 25.2)
        code, out, err = self.tjs(at("2026-12-24", 10), bank("2026-12-23", "2026-12-22"),
                                  "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertTrue(json.loads(out)["books_state"]["clean"], out[:1000])


class TestAskedOnlyWhenAFigureCanMove(_AtAClock):
    """The review's finding 3: a past year's project whose rates are
    published through its year asks nothing (pass 4 asked on every run until
    the source published the day's rate); the year still running asks while
    its rates end before today, and so does a past year's holding a later
    row."""
    STEP = "Loading cached USD"

    def project(self, name: str, year: int, tt: str):
        self.root = accounts_files_project(
            self.tmp / name, year=year, files={"margin/trades.tt": tt},
            settings='local_timezone = "America/Toronto"')
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))

    def two_runs(self) -> str:
        """Wednesday 2026-04-15 before the Bank publishes, then after: the
        second run's output."""
        self.assertIn(self.STEP, self.run_ok(at("2026-04-15", 10),
                                             bank("2026-04-14", "2026-04-14")))
        self.assertIn("2026-04-15 12:00:00 USD CAD 1.3500 boc 2026-04-14\n", self.rates())
        return self.run_ok(at("2026-04-15", 17), bank("2026-04-15", "2026-04-14"))

    def test_a_past_years_project_whose_rates_cover_its_year(self):
        self.project("p25", 2025, "BUYSELL 2025-06-02 10:00:00 ZZQ.US 10 USD 100 -1000 0\n")
        self.assertNotIn(self.STEP, self.two_runs())
        self.assertIn("2026-04-15 12:00:00 USD CAD 1.3500 boc 2026-04-14\n", self.rates())

    def test_the_year_still_running(self):
        self.project("p26", 2026, "BUYSELL 2026-03-02 10:00:00 ZZQ.US 10 USD 100 -1000 0\n")
        self.assertIn(self.STEP, self.two_runs())
        self.assertIn("2026-04-15 12:00:00 USD CAD 1.3500 boc\n", self.rates())

    def test_a_past_years_project_holding_a_later_row(self):
        self.project("p25b", 2025, "BUYSELL 2025-06-02 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
                     "DIVIDEND 2026-04-15 10:00:00 ZZQ.US 10 USD 1.8 18.00 0\n")
        self.assertIn(self.STEP, self.two_runs())
        self.assertIn("2026-04-15 12:00:00 USD CAD 1.3500 boc\n", self.rates())


class TestTheStampOfAnAnswer(unittest.TestCase):
    """pipeline/stages `_rates_build` stamps when each source answered
    (pipeline/inputs RATES_ASKED_STAMP), online only: an answer from the rate
    cache alone (TAXJSON_OFFLINE) costs nothing to ask again."""

    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = accounts_files_project(
            Path(tmp.name) / "p", files={"margin/trades.tt": TRADES},
            settings='local_timezone = "America/Toronto"')
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))

    def test_online_only(self):
        import time
        from taxjson.pipeline.inputs import RATES_ASKED_STAMP
        stamp = self.root / "work" / RATES_ASKED_STAMP
        code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, err[-2000:])
        self.assertFalse(stamp.exists())
        (self.root / "work" / "to_base.csv").unlink()
        before = int(time.time())
        with mock.patch("taxjson.lib.offline.offline_enabled", return_value=False):
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, err[-2000:])
        cur, when = stamp.read_text().split()
        self.assertEqual(cur, "USD")
        self.assertTrue(before <= int(when) <= time.time(), when)


class TestAShelteredAccountsLateRow(_AtAClock):
    """The review's Z1: a TFSA's dividend paid before the Bank publishes the
    day's rate moves no filed figure. Said beside the run's line, as a
    sheltered account's unapplied row is (TJ-6125); `tjs sum` and
    `tjs form-export` answer (pass 4: both refused, exit 1)."""

    SAID = ("tjs: warning: 1 row dated after 2026-12-23, the last published USD->CAD rate, "
            "converted at it (sheltered: in no filed figure)")

    def setUp(self):
        super().setUp()
        self.root = accounts_files_project(
            self.tmp / "z1", year=2026, accounts={"margin": "taxable", "tfsa": "sheltered"},
            files={"margin/trades.tt": BUY, "tfsa/trades.tt": (
                "BUYSELL 2026-12-01 10:00:00 ZZT.US 10 USD 100 -1000 0\n"
                "DIVIDEND 2026-12-24 10:00:00 ZZT.US 10 USD 1.8 18.00 0\n")},
            settings='local_timezone = "America/Toronto"')
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))

    def test_said_and_nothing_refused(self):
        morning, before = at("2026-12-24", 10), bank("2026-12-23", "2026-12-23")
        said = self.run_ok(morning, before)
        self.assertEqual([ln for ln in said.splitlines() if "last published" in ln], [self.SAID])
        code, _out, err = self.tjs(morning, before, "sum")
        self.assertEqual(code, 0, err[-1000:])
        code, out, err = self.tjs(morning, before, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertTrue(json.loads(out)["books_state"]["clean"], out[:1000])
        code, out, err = self.tjs(morning, before, "checklist", "--run", "--json")
        step = next(st for st in json.loads(out)["steps"] if st["id"] == "run-clean")
        self.assertNotIn("rates-not-published", [p["kind"] for p in step.get("problems") or []])
        code, out, err = self.tjs(morning, before, "run", "--no-input", "--details")
        self.assertIn("- 2026-12-24 DIVIDEND ZZT.US (tfsa)", err)
        self.assertIn("No filed figure reads them (a sheltered account's).", " ".join(err.split()))


class TestAWeekendsRow(_AtAClock):
    """The review's Sk: sold Friday, settling Monday, run Saturday. The
    rates run to Saturday, a fill of Friday's: the line names Friday as the
    day the Bank published (pass 4 called Saturday the last published
    rate), in the run, in `tjs form-export`'s refusal and in `tjs sum`'s
    warning alike."""

    LINE = ("1 row dated after 2026-12-19, converted at the last published USD->CAD rate, "
            "2026-12-18's")

    def test_the_day_the_bank_published(self):
        self.add("BUYSELL 2026-12-18 10:00:00 ZZQ.US -4 USD 90 360 0 settled=2026-12-21\n")
        saturday = at("2026-12-19", 10), bank("2026-12-18", "2026-12-18")
        said = self.run_ok(*saturday)
        self.assertIn("2026-12-19 12:00:00 USD CAD 1.3500 boc 2026-12-18\n", self.rates())
        self.assertEqual([ln for ln in said.splitlines() if "last published" in ln],
                         [f"tjs: warning: {self.LINE}"])
        code, _out, err = self.tjs(*saturday, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn(self.LINE, " ".join(err.split()))
        code, _out, err = self.tjs(*saturday, "sum")
        self.assertEqual(code, 0, err[-1000:])
        self.assertIn(self.LINE, " ".join(err.split()))


class TestTheYearStillRunning(_AtAClock):
    """The owner's decision of 2026-12-23 (TJ-6213): while the project's
    tax year still runs, `tjs sum` and `tjs estimate` answer a late row with
    the run's line as a warning, exit 0, `books_state` keeping its kind (not
    clean); the filing commands refuse it in every year, and so do the
    commands that build on the estimate (`tjs amt`; `tjs instalments` and
    `tjs close-year`'s carry-forwards alike, cli/estimate `_estimate_run`).
    Once the year has ended, `tjs sum` and `tjs estimate` refuse it too.
    (Pass 5 refused them in the year still running: for someone who trades
    most weekdays, nearly every day.)"""

    def setUp(self):
        super().setUp()
        self.toml.write_text(self.toml.read_text().replace(
            "[accounts.", 'province = "ON"\n[accounts.', 1))
        self.add("DIVIDEND 2026-12-24 10:00:00 ZZQ.US 10 USD 1.8 18.00 0\n")

    def said(self, code: int, out: str, err: str, refused: bool):
        self.assertEqual(code, 1 if refused else 0, out[-1000:] + err[-1000:])
        self.assertIn(TestARowOfTheNextDay.LATE, " ".join(err.split()))
        if not refused:
            said = " ".join(err.split())
            self.assertIn("once the source publishes their day's rate (the Bank of Canada about "
                          "16:30 Toronto time), a `tjs run` online converts them at it.", said)
            self.assertNotIn("may leave sales out", said)
            state = json.loads(out)["books_state"]
            self.assertFalse(state["clean"], state)
            self.assertIn(("rates-not-published", TestARowOfTheNextDay.LATE),
                          [(p["kind"], p["text"]) for p in state["problems"]])

    def test_sum_and_estimate_answer_with_the_warning(self):
        morning, before = at("2026-12-24", 10), bank("2026-12-23", "2026-12-23")
        self.run_ok(morning, before)
        for args in (("sum", "--json"), ("estimate", "--json")):
            with self.subTest(args[0]):
                self.said(*self.tjs(morning, before, *args), refused=False)
        for args in (("form-export", "--form", "schedule3", "--json"), ("amt", "--json"),
                     ("close-year", "--yes")):
            with self.subTest(args[0]):
                self.said(*self.tjs(morning, before, *args), refused=True)

    def test_said_whole_to_a_person(self):
        # On a terminal the banner is a headline and a count; late rows
        # alone are said whole, the run's line and the cure.
        import contextlib
        import io
        from taxjson.cli import books_checks as BC
        from taxjson.lib.run_problems import RunProblem
        late = RunProblem("rates-not-published", TestARowOfTheNextDay.LATE)
        other = RunProblem("inputs-changed", "the inputs changed since the last full run")
        for probs, whole in (([late], True), ([late, other], False)):
            with self.subTest(whole=whole), mock.patch.object(BC, "_brief", return_value=True):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    BC._say_problems([(self.root, {"settings": {"year": 2026}}, probs)],
                                     True, ".")
                said = " ".join(err.getvalue().split())
                self.assertEqual(TestARowOfTheNextDay.LATE in said, whole, said)
                self.assertEqual("a `tjs run` online converts them at it." in said, whole, said)

    def test_refused_once_the_year_has_ended(self):
        # The Bank's rates still end on 2026-12-23 on Monday 2027-01-04 (the
        # rates of the run on December 24, the books as it left them).
        before = bank("2026-12-23", "2026-12-23")
        self.run_ok(at("2026-12-24", 10), before)
        for args in (("sum", "--json"), ("estimate", "--json")):
            with self.subTest(args[0]):
                code, out, err = self.tjs(at("2027-01-04", 10), before, *args)
                self.said(code, out, err, refused=True)
                self.assertEqual(out, "")          # a refusal prints no document


class TestWhatIsShorter(unittest.TestCase):
    """stages `_rates_shorter`: an answer whose rows, or whose rates of the
    source's own, end before taxjson's file."""
    FILE = ("2026-12-22 12:00:00 USD CAD 1.3500 boc\n"
            "2026-12-23 12:00:00 USD CAD 1.4000 boc\n")

    def test_the_same_last_day_filled(self):
        from taxjson.lib import records
        from taxjson.pipeline.stages import _rates_shorter
        with tempfile.TemporaryDirectory() as td:
            rates = Path(td) / "to_base.csv"
            rates.write_text(self.FILE)
            records.write_record(rates, {"out": records.sha256_file(rates), "inputs": {},
                                         "config": None, "code": "t"})
            filled = self.FILE.replace("1.4000 boc", "1.3500 boc 2026-12-22").encode()
            self.assertEqual(_rates_shorter(rates, ["USD"], [filled]),
                             "its USD rates end on 2026-12-23, published to 2026-12-22; the "
                             "file's on 2026-12-23, published to 2026-12-23")
            later = self.FILE + "2026-12-24 12:00:00 USD CAD 1.4000 boc 2026-12-23\n"
            self.assertEqual(_rates_shorter(rates, ["USD"], [later.encode()]), "")
            # A file no record holds is no file to keep: moved aside instead.
            rates.write_text(self.FILE + "# mine\n")
            self.assertEqual(_rates_shorter(rates, ["USD"], [filled]), "")


if __name__ == "__main__":
    unittest.main()
