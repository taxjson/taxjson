"""A ticker.map `WITHHOLD SYMBOL PERCENT [since=YYYY-MM-DD]` line gives the
payer's withholding rate on an RBC Direct dividend whose export gives only
the net (NON-RES TAX WITHHELD; backlog TJ-6176).

Without one, the parser books the gross at an assumed 15% and marks both
rows `withholding_basis = "assumed"` (TJ-5548): net 80 withheld at 20%
was booked as gross 94.12 and tax 14.12. Now:

- the line in force on the payment's day gives its rate: net 80 at 20%
  is gross 100.00 and tax 20.00, both rows marked "stated" with the rate
  in `withholding_rate` (0.2), present only where a line applied; a
  `since=` line takes over from its date; 15 books today's figures as
  stated (nothing says they are assumed), 0 books the gross as the net
  and a TAX row of 0.00;
- a stated payment is not assumed: no warning, no `! ` line; `tjs run
  --details` and `tjs slip-audit --details` name it with its line; a
  line that matched no payment is said by `tjs run --details` only;
- only a net-only row reads the line: an export's own dividend and TAX
  rows keep their figures;
- the line names the payment as `tjs divs` shows it: read after the
  listing fix (a listing-fixed payment's line on its .TO listing books
  the rate, Schedule 3 unchanged; a line on the export's name switches
  no listing fix off), after the EXTRACT lines and through the map's
  GLOBAL lines; a line on the
  symbol a GLOBAL renames is refused, and one naming the listing the
  base-currency books convert it into stops the run naming the symbol
  the warning gives; a bad line (its number, a percent under 1 or not
  plain, its symbol, a token, its date, two lines of one symbol in force
  from one date) stops the run naming it;
- the run checks the lines against the books it built only (an
  `--account` run, a skipped account);
- the rows record the line; slip-audit prints it, not the map's now;
- a reversal takes the rate of the payment it reverses (of its own
  action: a payment in lieu clawed back reverses no dividend), and the
  two are no assumed payment of the year: one answer in every view,
  wherever the two rows came from (two exports, one day);
- the assumed warning names the line to add (15 confirms it);
- the US engine reads the same rows.

All data synthetic: made-up tickers ZZQX, ZZQN, ZZQY and the listing
helpers' QZAX, broker ids of 9s and 0s.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

from _support.rbc_assumed_withholding import (BROKER_IDS, buy, build, div, export,
                                              listing_fixed, plain, slips, t5, taxrow, tjs)
from taxjson.lib import ticker_map_format as F
from taxjson.lib.map_file import parse_map_file


def _project(cls, name, rows, map_text, **kw):
    """A project of `rows` with ticker.map `map_text`, run once."""
    root = build(cls._tmp.name, name, {"margin/rbc.csv": export(*rows),
                                       "slips/slips.toml": slips(t5())}, **kw)
    (root / "ticker.map").write_text(map_text, encoding="utf-8")
    cls.runs[name] = tjs(root, "run", check=False)
    return root


def _rows(root, book="margin_rbc_direct.json"):
    """The book's dividend and TAX rows: (action, date, gross, net, basis,
    rate), `rate` "-" where the row has no such key."""
    doc = json.loads((root / "work" / book).read_text())
    return [(t["action"], t["date"], t.get("gross_amount"), t["net_amount"],
             t.get("withholding_basis"), t.get("withholding_rate", "-"))
            for t in doc["transactions"] if t["action"] in ("DIVIDEND", "TAX")]


def _setup(cls):
    cls._tmp = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls._tmp.cleanup)
    cls.runs = {}


class TestThePayersRate(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _setup(cls)
        rows = (buy(), div("March 14, 2024", "80.00"),
                plain("April 15, 2024", "40.00"), taxrow("April 15, 2024", "6.00"))
        cls.ca = _project(cls, "ca", rows, "WITHHOLD ZZQX.US 20\nWITHHOLD ZZQY.US 12.5%\n")
        cls.us = _project(cls, "us", rows, "WITHHOLD ZZQX.US 20\n", country="usa")

    def test_net_80_at_20_is_100_and_20_stated(self):
        self.assertEqual(self.runs["ca"][0], 0, self.runs["ca"])
        self.assertEqual(_rows(self.ca), [
            ("TAX", "2024-03-14", 0.0, 20.0, "stated", 0.2),
            ("DIVIDEND", "2024-03-14", 100.0, 80.0, "stated", 0.2),
            # The export's own dividend and TAX rows: untouched.
            ("DIVIDEND", "2024-04-15", 40.0, 40.0, None, "-"),
            ("TAX", "2024-04-15", 0.0, -6.0, None, "-")])
        doc = json.loads(tjs(self.ca, "divs", "--json")[1])
        self.assertEqual([(r["gross_amount"], r.get("withholding_basis"),
                           r.get("withholding_rate")) for r in doc["rows"]],
                         [(100.0, "stated", 0.2), (40.0, None, None)])

    def test_nothing_says_it_by_default(self):
        _rc, out, err = self.runs["ca"]
        for said in ("15%", "WITHHOLD", "your rate"):
            self.assertNotIn(said, out + err)
        self.assertEqual(json.loads(tjs(self.ca, "divs-sum", "--json")[1])
                         ["assumed_withholding"], [])
        _rc, text, err = tjs(self.ca, "events", check=False)
        self.assertNotIn("withholding=", text)
        self.assertNotIn("15%", err)
        _rc, text, _err = tjs(self.ca, "slip-audit", check=False)
        self.assertNotIn("WITHHOLD", text)
        self.assertNotIn("15%", text)

    def test_the_details_name_the_payment_and_the_line(self):
        _rc, out, err = tjs(self.ca, "run", "--details")
        said = " ".join((out + err).split())
        self.assertIn("Info: 1 payment of 2024 at the payer's rate a ticker.map WITHHOLD "
                      "line gives, not the assumed 15%: margin: 2024-03-14 ZZQX.US (rbc.csv): "
                      "net 80.00, gross 100.00, foreign tax 20.00 USD at your rate of 20% "
                      "(ticker.map:1: WITHHOLD ZZQX.US 20)", said)
        self.assertIn("Info: 1 ticker.map WITHHOLD line matched no payment this run booked "
                      "(only a dividend whose export gives just the net reads one): "
                      "ticker.map:2: WITHHOLD ZZQY.US 12.5%", said)
        self.assertNotIn("Assumed 15%", said)

    def test_the_slip_audit_details_name_it(self):
        doc = json.loads(tjs(self.ca, "slip-audit", "--json", check=False)[1])
        self.assertEqual(doc["assumed_withholding"], [])
        self.assertEqual(doc["stated_withholding"], [
            {"account": "margin", "action": "DIVIDEND", "category": "foreign",
             "currency": "USD", "date": "2024-03-14", "gross": 100.0,
             "income_date": "2024-03-14", "line": "ticker.map:1: WITHHOLD ZZQX.US 20",
             "net": 80.0, "rate": 0.2, "source": "rbc.csv", "symbol": "ZZQX.US",
             "tax": 20.0, "tax_date": "2024-03-14"}])
        _rc, text, _err = tjs(self.ca, "slip-audit", "--details", check=False)
        self.assertIn("- margin ZZQX.US 2024-03-14 (rbc.csv): net 80.00, gross 100.00, "
                      "foreign tax 20.00 USD at your rate of 20% (ticker.map:1: WITHHOLD "
                      "ZZQX.US 20); in foreign income (T5 15, T3 24/25)",
                      " ".join(text.split()).replace(" - ", "\n- "))

    def test_the_us_engine_reads_the_same_rows(self):
        self.assertEqual(self.runs["us"][0], 0, self.runs["us"])
        self.assertEqual(_rows(self.us)[:2], [
            ("TAX", "2024-03-14", 0.0, 20.0, "stated", 0.2),
            ("DIVIDEND", "2024-03-14", 100.0, 80.0, "stated", 0.2)])
        _rc, out, err = tjs(self.us, "run", "--details")
        self.assertNotIn("assumed 15% withholding", out + err)
        doc = json.loads(tjs(self.us, "divs-sum", "--json")[1])
        self.assertEqual(doc["assumed_withholding"], [])


class TestDatedAndEdgeRates(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _setup(cls)
        cls.dated = _project(cls, "dated", (
            buy(), div("March 14, 2024", "80.00"), div("June 14, 2024", "80.00"),
            div("September 16, 2024", "87.50")),
            "WITHHOLD ZZQX.US 20 since=2024-06-01\n"
            "WITHHOLD ZZQX.US 12.5 since=2024-09-01\n")
        cls.confirms = _project(cls, "confirms", (buy(), div("March 14, 2024", "80.00")),
                                "WITHHOLD ZZQX.US 15\n")
        cls.zero = _project(cls, "zero", (buy(), div("March 14, 2024", "80.00")),
                            "WITHHOLD ZZQX.US 0\n")

    def test_a_since_line_takes_over_from_its_date(self):
        self.assertEqual([r for r in _rows(self.dated) if r[0] == "DIVIDEND"], [
            ("DIVIDEND", "2024-03-14", 94.12, 80.0, "assumed", "-"),
            ("DIVIDEND", "2024-06-14", 100.0, 80.0, "stated", 0.2),
            ("DIVIDEND", "2024-09-16", 100.0, 87.5, "stated", 0.125)])
        _rc, out, err = self.runs["dated"]
        self.assertIn("Warning: Assumed 15% withholding: margin: 1 dividend "
                      "(ZZQX.US 2024-03-14)", out + err)

    def test_15_confirms_the_figures(self):
        self.assertEqual(_rows(self.confirms), [
            ("TAX", "2024-03-14", 0.0, 14.12, "stated", 0.15),
            ("DIVIDEND", "2024-03-14", 94.12, 80.0, "stated", 0.15)])
        _rc, out, err = self.runs["confirms"]
        self.assertNotIn("15%", out + err)

    def test_0_books_the_net_as_the_gross(self):
        self.assertEqual(_rows(self.zero), [
            ("TAX", "2024-03-14", 0.0, 0.0, "stated", 0.0),
            ("DIVIDEND", "2024-03-14", 80.0, 80.0, "stated", 0.0)])
        doc = json.loads(tjs(self.zero, "divs", "--json")[1])
        self.assertEqual([(r["gross_amount"], r["withholding_rate"]) for r in doc["rows"]],
                         [(80.0, 0.0)])


class TestTheSymbolTheBooksShow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _setup(cls)
        rows = (buy(), div("March 14, 2024", "80.00"))
        cls.renamed = _project(cls, "renamed", rows,
                               "GLOBAL ZZQX.US ZZQN.US\nWITHHOLD ZZQN.US 20\n")
        cls.old_name = _project(cls, "old_name", rows,
                                "GLOBAL ZZQX.US ZZQN.US\nWITHHOLD ZZQX.US 20\n")
        cls.base = _project(cls, "base", rows,
                            "TOBASE ZZQX.US ZZQX.TO\nWITHHOLD ZZQX.TO 20\n")
        cls.tobase = _project(cls, "tobase", rows, "TOBASE ZZQX.US ZZQX.TO\n")
        cls.extract = _project(cls, "extract", rows,
                               "EXTRACT ZZQX HOLDINGS | USD | ZZQE.US\nWITHHOLD ZZQE.US 20\n")
        cls.tobase_line = _project(cls, "tobase_line", rows,
                                   "TOBASE ZZQX.US ZZQX.TO\nWITHHOLD ZZQX.US 20\n")

    def test_a_line_on_the_renamed_symbol_applies(self):
        self.assertEqual(self.runs["renamed"][0], 0, self.runs["renamed"])
        self.assertEqual(_rows(self.renamed, "margin_raw.json"), [
            ("TAX", "2024-03-14", 0.0, 20.0, "stated", 0.2),
            ("DIVIDEND", "2024-03-14", 100.0, 80.0, "stated", 0.2)])
        doc = json.loads(tjs(self.renamed, "divs", "--json")[1])
        self.assertEqual([(r["symbol"], r["gross_amount"]) for r in doc["rows"]],
                         [("ZZQN.US", 100.0)])

    def test_a_line_on_the_symbol_an_extract_line_gives_applies(self):
        self.assertEqual(self.runs["extract"][0], 0, self.runs["extract"])
        doc = json.loads(tjs(self.extract, "divs", "--json")[1])
        self.assertEqual([(r["symbol"], r["gross_amount"], r["withholding_basis"],
                           r["withholding_symbol"]) for r in doc["rows"]],
                         [("ZZQE.US", 100.0, "stated", "ZZQE.US")])

    def test_a_line_on_the_name_a_global_renames_is_refused(self):
        rc, out, err = self.runs["old_name"]
        self.assertNotEqual(rc, 0)
        said = " ".join((out + err).split())
        self.assertIn("ticker.map:2: WITHHOLD ZZQX.US: the rename at ticker.map:1 "
                      "('GLOBAL ZZQX.US ZZQN.US') books ZZQX.US's payments as ZZQN.US, "
                      "which `tjs divs` shows: write the line for ZZQN.US", said)

    def test_a_line_on_the_base_listing_stops_the_run(self):
        rc, out, err = self.runs["base"]
        self.assertNotEqual(rc, 0, out + err)
        said = " ".join((out + err).split())
        self.assertIn("ticker.map WITHHOLD line(s) do not reach a payment they name", said)
        self.assertIn("margin: 2024-03-14 ZZQX.US (rbc.csv): ticker.map:2 ('WITHHOLD "
                      "ZZQX.TO 20') names it as ZZQX.TO, but a WITHHOLD line is read under "
                      "ZZQX.US, the symbol the export gives it (through the listing fix and "
                      "the GLOBAL lines): ZZQX.TO is the listing the base-currency books "
                      "convert it into, so its gross is at the assumed 15%. Write the line "
                      "for ZZQX.US", said)

    def test_the_warning_names_the_line_the_run_takes(self):
        # One symbol for the payment: the warning's line is the one the
        # run reads, never the base listing it refuses (TJ-6176).
        _rc, out, err = tjs(self.tobase, "run", "--details")
        said = " ".join((out + err).split())
        self.assertIn("margin: 1 dividend (ZZQX.US 2024-03-14)", said)
        self.assertIn("`WITHHOLD ZZQX.US <rate>` in ticker.map gives the payer's rate", said)
        self.assertNotIn("WITHHOLD ZZQX.TO", said)
        self.assertEqual(self.runs["tobase_line"][0], 0, self.runs["tobase_line"])
        self.assertEqual(_rows(self.tobase_line), [
            ("TAX", "2024-03-14", 0.0, 20.0, "stated", 0.2),
            ("DIVIDEND", "2024-03-14", 100.0, 80.0, "stated", 0.2)])


class TestABadLineIsRefused(unittest.TestCase):
    """Each named: the map is refused before anything is read."""

    def _problems(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ticker.map"
            p.write_text(text, encoding="utf-8")
            return parse_map_file(p)[1]

    def test_each_bad_line(self):
        for text, said in (
                ("WITHHOLD ZZQX.US 100\n", "WITHHOLD percent '100' must be a number from 0 "
                                           "up to (not including) 100"),
                ("WITHHOLD ZZQX.US -1\n", "WITHHOLD percent '-1'"),
                ("WITHHOLD ZZQX.US abc\n", "WITHHOLD percent 'abc'"),
                # A plain decimal only, and a percent: 0.2 is never 0.2%.
                ("WITHHOLD ZZQX.US +20\n", "WITHHOLD percent '+20' must be a number"),
                ("WITHHOLD ZZQX.US 1e1\n", "WITHHOLD percent '1e1' must be a number"),
                ("WITHHOLD ZZQX.US .15\n", "WITHHOLD percent '.15' must be a number"),
                ("WITHHOLD ZZQX.US 0.2\n", "WITHHOLD percent '0.2' is under 1: write the "
                                           "percent (20 for 20%)"),
                ("WITHHOLD ZZQX.US 0.5%\n", "WITHHOLD percent '0.5%' is under 1"),
                ("WITHHOLD 20\n", "WITHHOLD needs `WITHHOLD SYMBOL PERCENT "
                                  "[since=YYYY-MM-DD]`"),
                ("WITHHOLD ZZQX 20\n", "WITHHOLD symbol 'ZZQX' must be a share listing "
                                       "with its suffix"),
                ("WITHHOLD ZZQX.US 20 from=2024-01-01\n", "WITHHOLD takes "
                                                          "`since=YYYY-MM-DD` after the "
                                                          "percent, not 'from=2024-01-01'"),
                ("WITHHOLD ZZQX.US 20 since=2024-13-01\n", "WITHHOLD since='2024-13-01' is "
                                                          "not a date"),
                ("WITHHOLD ZZQX.US 20\nWITHHOLD ZZQX.US 20\n",
                 "ticker.map:2: WITHHOLD ZZQX.US is in force from the start (no since=) on "
                 "two lines, ticker.map:1 ('WITHHOLD ZZQX.US 20') and this one"),
                ("WITHHOLD ZZQX.US 20 since=2024-06-01\nWITHHOLD ZZQX.US 25 since=2024-06-01\n",
                 "ticker.map:2: WITHHOLD ZZQX.US is in force from since=2024-06-01 on two "
                 "lines, ticker.map:1 ('WITHHOLD ZZQX.US 20 since=2024-06-01')")):
            with self.subTest(text=text):
                problems = self._problems(text)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(said, problems[0])
                self.assertIn(f"ticker.map:{text.count(chr(10))}", problems[0])

    def test_the_run_stops_on_two_lines_of_one_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "two", {"margin/rbc.csv": export(buy(),
                                                               div("March 14, 2024", "80.00"))})
            (root / "ticker.map").write_text("WITHHOLD ZZQX.US 20\nWITHHOLD ZZQX.US 25\n")
            rc, out, err = tjs(root, "run", check=False)
            self.assertNotEqual(rc, 0)
            self.assertIn("WITHHOLD ZZQX.US is in force from the start (no since=) on two "
                          "lines", " ".join((out + err).split()))
            self.assertFalse((root / "work" / "margin_rbc_direct.json").exists())

    def test_format_map_keeps_the_lines_under_lookups(self):
        text = "WITHHOLD ZZQX.US 12.5% since=2024-06-01\nGLOBAL ZZQA.US ZZQB.US\n"
        r = F.format_map(text)
        self.assertEqual(F.meaning(r.text), F.meaning(text))
        self.assertIn("WITHHOLD ZZQX.US 12.5% since=2024-06-01", r.text)
        self.assertLess(r.text.index("WITHHOLD SYMBOL PERCENT"), r.text.index("WITHHOLD ZZQX.US"))
        self.assertNotEqual(F.meaning(text), F.meaning(text.replace("12.5%", "12")))


def _book(root, book):
    """The book's dividend and TAX rows: (action, symbol, gross, net,
    basis, rate, the symbol a WITHHOLD line is read under)."""
    doc = json.loads((root / "work" / book).read_text())
    return [(t["action"], t["symbol"], t.get("gross_amount"), t["net_amount"],
             t.get("withholding_basis"), t.get("withholding_rate", "-"),
             t.get("withholding_symbol"))
            for t in doc["transactions"] if t["action"] in ("DIVIDEND", "TAX")]


class TestAListingFixedPayment(unittest.TestCase):
    """A WITHHOLD line states a rate and nothing else: it is read after
    the listing fix, under the symbol `tjs divs` shows, and switches off
    no rule a symbol ticker.map names switches (TJ-6176)."""

    @classmethod
    def setUpClass(cls):
        _setup(cls)
        for name, line in (("fixed", "WITHHOLD QZAX.TO 20\n"),
                           ("export_name", "WITHHOLD QZAX.US 20\n")):
            root = listing_fixed(cls._tmp.name, name, line)
            setattr(cls, name, root)
            cls.runs[name] = tjs(root, "run", "--no-input", check=False)

    def _schedule3(self, root):
        _rc, text, _err = tjs(root, "sum")
        return " ".join(text.split())

    def test_the_line_on_the_listing_divs_shows_books_the_rate(self):
        self.assertEqual(self.runs["fixed"][0], 0, self.runs["fixed"])
        self.assertEqual(_book(self.fixed, "qt_rbc_direct.json"), [
            ("TAX", "QZAX.TO", 0.0, 2.0, "stated", 0.2, "QZAX.TO"),
            ("DIVIDEND", "QZAX.TO", 10.0, 8.0, "stated", 0.2, "QZAX.TO")])
        self.assertIn("Line 4 shares & fund units (13199/13200) 388.80 240.00 0.00 "
                      "240.00 148.80", self._schedule3(self.fixed))

    def test_a_line_on_the_exports_name_keeps_the_listing_fix(self):
        rc, out, err = self.runs["export_name"]
        self.assertEqual(rc, 0, (out + err)[-3000:])
        said = " ".join((out + err).split())
        self.assertIn("qt: QZAX.US read as QZAX.TO", said)
        self.assertEqual(_book(self.export_name, "qt_rbc_direct.json"), [
            ("TAX", "QZAX.TO", 0.0, 1.41, "assumed", "-", "QZAX.TO"),
            ("DIVIDEND", "QZAX.TO", 9.41, 8.0, "assumed", "-", "QZAX.TO")])
        self.assertIn("Line 4 shares & fund units (13199/13200) 388.80 240.00 0.00 "
                      "240.00 148.80", self._schedule3(self.export_name))
        _rc, out, err = tjs(self.export_name, "run", "--no-input", "--details")
        said = " ".join((out + err).split())
        self.assertIn("`WITHHOLD QZAX.TO <rate>` in ticker.map gives the payer's rate", said)
        self.assertIn("matched no payment this run booked (only a dividend whose export "
                      "gives just the net reads one): ticker.map:1: WITHHOLD QZAX.US 20", said)


class TestOnlyTheBooksThisRunBuilt(unittest.TestCase):
    """The run checks the WITHHOLD lines against the accounts it built:
    an `--account` run, its account's; an account skipped for empty
    inputs, never (TJ-6176)."""

    def test_an_account_run_and_a_skipped_account(self):
        a, b = BROKER_IDS[0], BROKER_IDS[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "two", {
                "margin/rbc.csv": export(buy(acct=a), div("March 14, 2024", "80.00", acct=a)),
                "second/rbc2.csv": export(buy(acct=b), div("March 14, 2024", "40.00", acct=b))},
                accounts=("margin", "second"))
            tjs(root, "run")
            (root / "ticker.map").write_text("WITHHOLD ZZQX.US 20\n", encoding="utf-8")
            rc, out, err = tjs(root, "run", "--account", "margin", check=False)
            self.assertEqual(rc, 0, (out + err)[-3000:])
            self.assertEqual(_rows(root)[1], ("DIVIDEND", "2024-03-14", 100.0, 80.0,
                                              "stated", 0.2))
            (root / "inputs" / "second" / "rbc2.csv").unlink()
            rc, out, err = tjs(root, "run", check=False)
            self.assertEqual(rc, 0, (out + err)[-3000:])
            self.assertIn("skipping account 'second'", out + err)


class TestTheBooksRecordTheLine(unittest.TestCase):
    """A stated payment's rows record the line it was booked at; the
    reports print that, never the map's line now (TJ-6176)."""

    def test_slip_audit_prints_the_line_the_run_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", {"margin/rbc.csv": export(buy(), div("March 14, 2024",
                                                                       "80.00")),
                                    "slips/slips.toml": slips(t5())})
            (root / "ticker.map").write_text("WITHHOLD ZZQX.US 20\n", encoding="utf-8")
            tjs(root, "run")
            doc = json.loads(tjs(root, "divs", "--json")[1])
            self.assertEqual([r.get("withholding_line") for r in doc["rows"]],
                             ["ticker.map:1: WITHHOLD ZZQX.US 20"])
            (root / "ticker.map").write_text("# edited, not run\nWITHHOLD ZZQX.US 25\n",
                                             encoding="utf-8")
            doc = json.loads(tjs(root, "slip-audit", "--json", check=False)[1])
            self.assertEqual([(e["rate"], e["line"]) for e in doc["stated_withholding"]],
                             [(0.2, "ticker.map:1: WITHHOLD ZZQX.US 20")])
            _rc, text, _err = tjs(root, "slip-audit", "--details", check=False)
            self.assertIn("at your rate of 20% (ticker.map:1: WITHHOLD ZZQX.US 20)",
                          " ".join(text.split()))
            self.assertNotIn("WITHHOLD ZZQX.US 25", text)


class TestAReversalTakesItsPaymentsRate(unittest.TestCase):
    """A reversal (a negative net) takes the rate of the payment it
    reverses (the latest one of the symbol, currency and action, that day
    or before, whose net is its opposite), with none, the line in force
    on its own date; the two are left out of the assumed lists together
    (TJ-6176)."""

    @classmethod
    def setUpClass(cls):
        _setup(cls)
        line = "WITHHOLD ZZQX.US 20 since=2024-06-01\n"
        cls.rev = _project(cls, "rev", (buy(), div("May 20, 2024", "80.00"),
                                        div("June 10, 2024", "-80.00"),
                                        div("June 10, 2024", "80.00")), line)
        cls.lone = _project(cls, "lone", (buy(), div("June 10, 2024", "-80.00")), line)
        cls.pil = _project(cls, "pil", (
            buy(), div("March 14, 2024", "80.00"),
            div("April 2, 2024", "-80.00", words="PAYMENT IN LIEU OF DIVIDEND")),
            "WITHHOLD ZZQX.US 20 since=2024-04-01\n")

    def test_the_may_payment_reversed_in_june(self):
        self.assertEqual(self.runs["rev"][0], 0, self.runs["rev"])
        doc = json.loads((self.rev / "work" / "margin_raw.json").read_text())
        divs = [(t["date"], t["gross_amount"], t["withholding_basis"],
                 t.get("withholding_reverses")) for t in doc["transactions"]
                if t["action"] == "DIVIDEND"]
        self.assertEqual(sorted(divs), [("2024-05-20", 94.12, "assumed", None),
                                        ("2024-06-10", -94.12, "assumed", "2024-05-20"),
                                        ("2024-06-10", 100.0, "stated", None)])
        self.assertEqual(round(sum(t["net_amount"] for t in doc["transactions"]
                                   if t["action"] == "TAX"), 2), 20.0)
        doc = json.loads(tjs(self.rev, "divs-sum", "--json")[1])
        self.assertEqual((doc["totals"], doc["assumed_withholding"]), ({"USD": 100.0}, []))
        self.assertEqual(json.loads(tjs(self.rev, "slip-audit", "--json", check=False)[1])
                         ["assumed_withholding"], [])
        _rc, out, err = self.runs["rev"]
        self.assertNotIn("Assumed 15%", out + err)

    def test_a_reversal_alone_takes_the_line_of_its_date(self):
        self.assertEqual(_rows(self.lone), [
            ("TAX", "2024-06-10", 0.0, -20.0, "stated", 0.2),
            ("DIVIDEND", "2024-06-10", -100.0, -80.0, "stated", 0.2)])

    def test_a_payment_in_lieu_reverses_no_dividend(self):
        # Clawed back for the net of an earlier dividend: not its reversal,
        # so the line in force on its own date gives its rate.
        self.assertEqual(self.runs["pil"][0], 0, self.runs["pil"])
        doc = json.loads((self.pil / "work" / "margin_rbc_direct.json").read_text())
        self.assertEqual(
            [(t["action"], t["gross_amount"], t["net_amount"], t["withholding_basis"],
              t.get("withholding_reverses")) for t in doc["transactions"]
             if t["date"].startswith("2024-04-02")],
            [("TAX", 0.0, -20.0, "stated", None),
             ("DIVIDEND_IN_LIEU", -100.0, -80.0, "stated", None)])


_SAID = re.compile(r"(\d+) dividends? at an assumed 15% withholding")


class TestOneAnswerForAReversal(unittest.TestCase):
    """A reversal and the payment it reverses are left out by one matcher,
    the link the parse records (TJ-6176): every view gives one count,
    whether the payment is in an earlier export than its reversal, or
    the payment, its reversal and a re-post are all on one day; a
    reversal of a payment of the year before is listed in its year."""

    @classmethod
    def setUpClass(cls):
        _setup(cls)
        cls.roots = {
            "two exports": build(cls._tmp.name, "split", {
                "margin/rbc_a.csv": export(buy(), div("March 14, 2024", "80.00"),
                                           as_of="Mar 16, 2024"),
                "margin/rbc_b.csv": export(buy(), div("March 14, 2024", "80.00"),
                                           div("March 20, 2024", "-80.00"),
                                           div("March 20, 2024", "85.00"))}),
            "one day": build(cls._tmp.name, "same", {"margin/rbc.csv": export(
                buy(), div("March 14, 2024", "80.00"), div("March 14, 2024", "-80.00"),
                div("March 14, 2024", "85.00"))}),
            "the year before": build(cls._tmp.name, "prior", {"margin/rbc.csv": export(
                buy("January 10, 2023"), div("December 15, 2023", "80.00"),
                div("January 10, 2024", "-80.00"), div("January 10, 2024", "85.00"))})}
        cls.counts = {k: cls._counts(root) for k, root in cls.roots.items()}

    @staticmethod
    def _counts(root):
        """What each view says: the count of assumed payments of 2024."""
        def said(*args):
            out, err = tjs(root, *args, check=False)[1:]
            return [int(n) for n in _SAID.findall(" ".join((out + err).split()))]

        run = tjs(root, "run")
        out = {"run": [int(n) for n in re.findall(
            r"Assumed 15% withholding: margin: (\d+) dividends?", run[1] + run[2])],
            "sum": said("sum"), "estimate": said("estimate", "--province", "ON")}
        for view in ("divs-sum", "slip-audit"):
            out[view] = len(json.loads(tjs(root, view, "--json", check=False)[1])
                            ["assumed_withholding"])
        out["close-year"] = said("close-year", "--yes")
        lock = json.loads((root / "filed" / "2024.json").read_text())
        out["lock"] = len(lock["assumed_withholding"])
        return out

    def test_every_view_gives_one_count(self):
        for case, n in (("two exports", 1), ("one day", 1), ("the year before", 2)):
            with self.subTest(case=case):
                self.assertEqual(self.counts[case], {
                    "run": [n], "sum": [n], "estimate": [n], "divs-sum": n,
                    "slip-audit": n, "close-year": [n], "lock": n})

    def test_the_reversal_records_its_payment_and_the_figures_stand(self):
        for case, paid in (("two exports", "2024-03-14"), ("one day", "2024-03-14"),
                           ("the year before", "2023-12-15")):
            with self.subTest(case=case):
                rows = [r for r in _rows(self.roots[case], "margin_raw.json")
                        if r[0] == "DIVIDEND" and r[2] < 0]
                self.assertEqual(rows, [("DIVIDEND", rows[0][1], -94.12, -80.0, "assumed",
                                         "-")])
                doc = json.loads((self.roots[case] / "work" / "margin_raw.json").read_text())
                self.assertEqual([t.get("withholding_reverses") for t in doc["transactions"]
                                  if t["action"] == "DIVIDEND" and t["net_amount"] < 0],
                                 [paid])


class TestTheAssumedWarningNamesTheLine(unittest.TestCase):

    def test_the_details_give_the_line_to_add(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "p", {"margin/rbc.csv": export(buy(),
                                                             div("March 14, 2024", "80.00"))})
            rc, out, err = tjs(root, "run")
            self.assertIn("Warning: Assumed 15% withholding: margin: 1 dividend "
                          "(ZZQX.US 2024-03-14) — `tjs run --details`", out + err)
            _rc, out, err = tjs(root, "run", "--details")
            self.assertIn("`WITHHOLD ZZQX.US <rate>` in ticker.map gives the payer's rate "
                          "(15 confirms it).", " ".join((out + err).split()))
            _rc, _text, err = tjs(root, "divs")
            self.assertIn("DIVIDEND ZZQX.US 2024-03-14. `WITHHOLD ZZQX.US <rate>` in "
                          "ticker.map gives the payer's rate (15 confirms it).",
                          " ".join(err.split()))



class TestARowWrittenInFullIsRead(unittest.TestCase):
    """A row written with every field (`vars(row)`, `asdict(row)`) holds
    `withholding_rate: null` where no line applied: the loader reads it as
    no rate, its default, as it reads a null text field (the gate's
    rules.ca.date test wrote such rows and was refused). A stated row with
    no rate is still refused: its figures would have no source."""

    def _row(self, **kw):
        from taxjson.model.transaction import TaxTransaction
        t = TaxTransaction(action="DIVIDEND", date="2024-03-14", symbol="ZZQX.US",
                           quantity=100.0, currency="USD", net_amount=80.0,
                           gross_amount=80.0, id="d1", **kw)
        return json.loads(json.dumps(dict(vars(t))))

    def test_a_null_rate_is_no_rate(self):
        from taxjson.lib.tx_load import coerce_transaction_row
        row = self._row()
        self.assertIn("withholding_rate", row)
        self.assertIsNone(row["withholding_rate"])
        self.assertIsNone(coerce_transaction_row(row, 0, "in.json").withholding_rate)

    def test_a_stated_row_with_no_rate_is_refused(self):
        from taxjson.lib.tx_load import coerce_transaction_row
        with self.assertRaisesRegex(ValueError, r"withholding_rate=None on a 'stated' row"):
            coerce_transaction_row(self._row(withholding_basis="stated"), 0, "in.json")


if __name__ == "__main__":
    unittest.main()
