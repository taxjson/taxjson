"""The walks that read an account's own rows after the gains run date a
split as the engine applied it (backlog TJ-6029; CA-CORP-12): the
event's earliest copy, another account's, a registered account's. The
wash radar's TAXABLE count, `tjs t1135`'s share of a pool held with a
custodian outside Canada and `tjs splits`'s holdings. Margin buys 20
more between the two copies' dates: walked on its own copy, it split
those 20 too.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

MARGIN = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
          "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
          "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n"
          "BUYSELL 2025-05-01 09:30:00 ZZQ.TO -50 CAD 6 300 0\n")
# margin and its RRSP, whose copy of the split is dated 2025-02-03
WITH_RRSP = ({"margin/a.tt": MARGIN,
              "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                           "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"},
             {"margin": "taxable", "rrsp": "sheltered"})
# margin, held with a custodian in the US, and a second taxable account
# whose copy is dated 2025-02-03
WITH_CASH = ({"margin/a.tt": MARGIN,
              "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                           "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"},
             {"margin": "taxable", "cash": "taxable"})


def _run(files, accounts, custody=None):
    """`tjs run --no-input` on a made-up project: its TemporaryDirectory."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, accounts=accounts, files=files)
    if custody:
        toml = Path(td.name, "taxjson.toml")
        acct, country = custody
        head = f'[accounts.{acct}]\ntype = "taxable"\n'
        toml.write_text(toml.read_text().replace(
            head, f'{head}custodian_country = "{country}"\n'))
    code, out, err = inproc(td.name, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    return td


def _radar(root, name):
    """The ZZQ.TO line of reports/wash_radar_<name>.rpt: (TAXABLE,
    SHELTERED)."""
    text = Path(root, "reports", f"wash_radar_{name}.rpt").read_text()
    m = re.search(r"^ +ZZQ\.TO +(\S+) +(\S+)", text, re.M)
    assert m, text
    return float(m.group(1)), float(m.group(2))


def _cmd(root, *args):
    from _support.cli_inproc import inproc
    code, out, err = inproc(root, *args)
    assert code == 0, (out + err)[-2000:]
    return json.loads(out)


class TestTheWalksAfterTheRunTakeTheEnginesDate(unittest.TestCase):
    """The engine applies the split on 2025-02-03 and holds margin's 40
    as 80, then 100 from 02-04, 50 after the sale (`tjs list`). Walked on
    margin's own copy (02-05) margin held 60, then 120, then 70."""

    @classmethod
    def setUpClass(cls):
        cls.rrsp = _run(*WITH_RRSP)
        cls.cash = _run(*WITH_CASH, custody=("margin", "USA"))

    @classmethod
    def tearDownClass(cls):
        cls.rrsp.cleanup()
        cls.cash.cleanup()

    @rule(R.CA_CORP_12)
    def test_the_radar_counts_the_pools_units(self):
        # (it said TAXABLE 70, and 90 over both taxable accounts)
        self.assertEqual(_radar(self.rrsp.name, "margin"), (50.0, 24.0))
        for name in ("margin", "cash", "COMBINED"):
            with self.subTest(report=name):
                self.assertEqual(_radar(self.cash.name, name)[0], 70.0)
        listed = {(r["account"], r["symbol"]): r["qty"]
                  for r in _cmd(self.cash.name, "list", "--json")["rows"]}
        self.assertEqual(listed, {("margin", "ZZQ.TO"): 50.0, ("cash", "ZZQ.TO"): 20.0})

    @rule(R.CA_CORP_12)
    @rule(R.CA_RPT_18)
    def test_t1135_takes_the_custodians_units_on_the_engines_date(self):
        # The pool: 120 units at 600.00 from 02-04, 70 at 350.00 at the
        # year's end. Margin's share: 100 of 120, then 50 of 70 (it said
        # 120 of 120 from 02-05 and 70 of 70, the whole pool: 600.00 and
        # 350.00).
        doc = _cmd(self.cash.name, "t1135", "--json")
        row = next(p for p in doc["properties"]
                   if (p["symbol"], p.get("custody_account")) == ("ZZQ.TO", "margin"))
        self.assertEqual((row["max_cost"], row["year_end_cost"]), (500.0, 250.0))
        wash = json.loads(Path(self.cash.name, "work", "margin_gains_wash.json").read_text())
        self.assertEqual([round(r["total_cost"], 2) for r in wash["inventory"]], [250.0])

    @rule(R.CA_CORP_12)
    def test_the_splits_view_holds_on_the_date_applied(self):
        for td in (self.rrsp, self.cash):
            with self.subTest(project=sorted(p.name for p in Path(td.name, "inputs").iterdir())):
                items = _cmd(td.name, "splits", "--json")["splits"]
                row = next(i for i in items if i["account"] == "margin")
                # the row keeps its own date; held is the engine's day's
                self.assertEqual((row["date"], row["held_before"], row["held_after"]),
                                 ("2025-02-05", 40.0, 80.0))
                self.assertIn("applied on 2025-02-03, another account's copy of the event: "
                              "held is that day's", row["why"])


class TestAStatementDatedBetweenTheCopies(unittest.TestCase):
    """`tjs sanity` with margin's statement of 2025-02-04, between the
    RRSP's copy (02-03, the date the engine applied) and margin's own
    (02-05), or of a later day up to the books' end (05-01). The compare
    stays on margin's own copy, the broker's paper (60 that day, 120 from
    02-05); a statement of 100, the engine's figure, is not shares bought
    before the data."""

    @classmethod
    def setUpClass(cls):
        cls.td = _run(*WITH_RRSP)

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def _sanity(self, qty, *flags, as_of="2025-02-04"):
        from _support.cli_inproc import inproc
        hold = Path(self.td.name, "holdings")
        hold.mkdir(exist_ok=True)
        (hold / "margin_holdings.toml").write_text(
            f'[meta]\naccount = "margin"\nas_of = {as_of}\n\n'
            '[[holding]]\nsymbol = "ZZQ.TO"\naccount = "margin"\nasset_type = "equity"\n'
            f'quantity = {qty}\ncurrency = "CAD"\n')
        try:
            code, out, err = inproc(self.td.name, "sanity", *flags)
        finally:
            (hold / "margin_holdings.toml").unlink()
        return code, out, " ".join(err.split())

    @rule(R.CA_CORP_12)
    def test_the_engines_figure_is_said_not_sent_to_tjs_opening(self):
        code, out, err = self._sanity(100)
        self.assertEqual(code, 1, out + err)
        self.assertIn("margin ZZQ.TO QTY_MISMATCH 60 100 -40", " ".join(out.split()))
        self.assertIn("margin: margin_holdings.toml is dated 2025-02-04, between the two copies of a "
                      "split of ZZQ.TO: 2025-02-03 (rrsp) and 2025-02-05 (margin). Walked on the "
                      "account's own copy, as compared here, the books hold 60 that day; walked as "
                      "the run applied the split, on 2025-02-03, 100, as the file says. Not shares "
                      "bought before your data: `tjs splits` lists the copies.", err)
        self.assertIn(self.SAID, out)
        self.assertNotIn("bought before your data, step 5b", out)
        code, out, err = self._sanity(100, "--details")
        self.assertEqual(code, 1, out + err)
        self.assertIn("between the two copies of a split of ZZQ.TO", err)
        self.assertNotIn("missing history", out)

    SAID = ("! 1 held as the run applied a split (ZZQ.TO): not missing history (note above)"
            " — tjs splits margin")

    @rule(R.CA_CORP_12)
    def test_dated_on_or_after_the_own_copy(self):
        # The two walks differ up to the books' end: margin's own copy
        # holds 120 from 02-05 (it said the `tjs audit` advice, "1 more
        # in the books").
        for day in ("2025-02-05", "2025-02-10"):
            with self.subTest(as_of=day):
                code, out, err = self._sanity(100, as_of=day)
                self.assertEqual(code, 1, out + err)
                self.assertIn("margin ZZQ.TO QTY_MISMATCH 120 100 +20", " ".join(out.split()))
                self.assertIn(f"margin: margin_holdings.toml is dated {day}, on or after the date the "
                              "run applied a split of ZZQ.TO, 2025-02-03 (rrsp); the account's own "
                              "copy is dated 2025-02-05 (margin). Walked on the account's own copy, as "
                              "compared here, the books hold 120 that day; walked as the run applied "
                              "the split, on 2025-02-03, 100, as the file says.", err)
                self.assertIn(self.SAID, out)
                self.assertNotIn("1 more in the books", out)
        code, out, err = self._sanity(120, as_of="2025-02-10")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("a split of ZZQ.TO", err)

    @rule(R.CA_CORP_12)
    def test_dated_on_the_date_applied(self):
        # (it said "between the two copies" of a statement of that day)
        code, out, err = self._sanity(80, as_of="2025-02-03")
        self.assertEqual(code, 1, out + err)
        self.assertIn("margin: margin_holdings.toml is dated 2025-02-03, on or after the date the run "
                      "applied a split of ZZQ.TO, 2025-02-03 (rrsp); the account's own copy is dated "
                      "2025-02-05 (margin). Walked on the account's own copy, as compared here, the "
                      "books hold 40 that day; walked as the run applied the split, on 2025-02-03, 80",
                      err)
        self.assertIn(self.SAID, out)

    @rule(R.CA_CORP_12)
    def test_the_own_copys_figure_matches(self):
        code, out, err = self._sanity(60)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("between the two copies", err)

    @rule(R.CA_CORP_12)
    def test_neither_walks_figure_keeps_the_advice(self):
        code, out, err = self._sanity(70)
        self.assertEqual(code, 1, out + err)
        self.assertIn("bought before your data, step 5b", out)
        self.assertNotIn("between the two copies", err)
        code, out, err = self._sanity(70, "--details")
        self.assertIn("usually means missing history", " ".join(out.split()))


class TestACopyStampedInTheEvening(unittest.TestCase):
    """Canada takes a split at the day's open whatever its clock time
    (CA-DATE-14): margin's copy stamped 20:25 two days after the RRSP's,
    and a purchase on the RRSP's day, walk as before."""

    @rule(R.CA_CORP_12)
    def test_the_walks_split_at_the_open(self):
        files = dict(WITH_RRSP[0], **{"margin/a.tt": MARGIN.replace(
            "2025-02-04 09:30:00", "2025-02-03 09:30:00").replace(
            "SPLIT 2025-02-05 00:00:00", "SPLIT 2025-02-05 20:25:00")})
        td = _run(files, WITH_RRSP[1])
        with td:
            self.assertEqual(_radar(td.name, "margin"), (50.0, 24.0))
            row = next(i for i in _cmd(td.name, "splits", "--json")["splits"]
                       if i["account"] == "margin")
            self.assertEqual((row["held_before"], row["held_after"]), (40.0, 80.0))

    @rule(R.CA_CORP_12)
    @rule(R.CA_DATE_14)
    def test_copies_of_one_date_stamped_apart_need_no_key(self):
        # Two taxable accounts' copies of 2025-02-03, cash's at 00:00,
        # margin's at 20:25 after its 09:30 buy: the engine takes cash's
        # at the open, as margin's own walk takes its own, so the books
        # record no other moment (`split_dates`; a US project's would).
        files = {"cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
                 "margin/a.tt": MARGIN.replace("2025-02-04 09:30:00", "2025-02-03 09:30:00").replace(
                     "SPLIT 2025-02-05 00:00:00", "SPLIT 2025-02-03 20:25:00")}
        with _run(files, {"margin": "taxable", "cash": "taxable"}) as root:
            doc = json.loads(Path(root, "work", ".blend_gains_wash.json").read_text())
            self.assertNotIn("split_dates", doc)
            self.assertEqual(_radar(root, "margin")[0], 70.0)
            row = next(i for i in _cmd(root, "splits", "--json")["splits"]
                       if i["account"] == "margin")
            self.assertEqual((row["held_before"], row["held_after"]), (40.0, 80.0))


class TestSplitDatesOf(unittest.TestCase):
    """lib/positions_check `split_dates_of`: the gains file's own key, else
    the blended pass's (the equity blend's or the crypto blend's) for an
    account's filing books split from it; {} for anything else."""

    MOMENT = {"date": "2025-02-03", "time": "00:00:00"}

    def _of(self, wash, blends=None):
        from taxjson.lib.positions_check import split_dates_of
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, "margin_gains_wash.json")
            p.write_text(wash if isinstance(wash, str) else json.dumps(wash))
            for name, doc in (blends or {}).items():
                Path(td, name).write_text(json.dumps(doc))
            return split_dates_of(p)

    def test_the_files_own_key(self):
        self.assertEqual(self._of({"split_dates": {"m1": self.MOMENT}}), {"m1": self.MOMENT})

    def test_the_blended_passes_keys(self):
        split = {"metadata": {"split_from": "blended taxable pass"}}
        for name in (".blend_gains_wash.json", ".cryptoblend_gains_wash.json"):
            with self.subTest(blend=name):
                self.assertEqual(self._of(split, {name: {"split_dates": {"m1": self.MOMENT}}}),
                                 {"m1": self.MOMENT})

    def test_nothing_else(self):
        split = {"metadata": {"split_from": "blended taxable pass"}}
        cases = {
            "no blend": (split, {}),
            "a blend without the key": (split, {".blend_gains_wash.json": {"transactions": []}}),
            "a key that is not a mapping": (split, {".blend_gains_wash.json": {"split_dates": ["m1"]}}),
            "a bare date": ({"split_dates": {"m1": "2025-02-03"}}, {}),
            "a value without a date": ({"split_dates": {"m1": {"time": "00:00:00"}}}, {}),
            "not split from a blend": ({"transactions": []},
                                       {".blend_gains_wash.json": {"split_dates": {"m1": self.MOMENT}}}),
            "not JSON": ("{", {}),
            "not an object": ("[]", {}),
        }
        for what, (wash, blends) in cases.items():
            with self.subTest(what):
                self.assertEqual(self._of(wash, blends), {})
        # a time that is not a clock time: the date, at 00:00:00
        self.assertEqual(self._of({"split_dates": {"m1": {"date": "2025-02-03", "time": 7}}}),
                         {"m1": self.MOMENT})


def _t1135(rows):
    """build_report over one base file per account, margin held with a
    custodian in the US (no gains files: the income columns are not
    this test's)."""
    import contextlib
    import io
    from taxjson.bin.taxjson_t1135 import build_report
    with tempfile.TemporaryDirectory() as td:
        bases = []
        for acct in sorted({r["account"] for r in rows}):
            p = Path(td, f"{acct}_base.json")
            p.write_text(json.dumps({"transactions": [r for r in rows if r["account"] == acct]}))
            bases.append(p)
        with contextlib.redirect_stderr(io.StringIO()):
            return build_report(bases, [], 2025, {}, "CAD", today="2026-06-01",
                                custody={"margin": "USA"})


class TestT1135BoundsTakeTheEnginesDate(unittest.TestCase):
    """The bounds of a test whose answer is open (a holding two of the
    year's rows give two countries for, in the cash account) walk the
    custodian's units as the report's own figure does."""

    @rule(R.CA_CORP_12)
    @rule(R.CA_RPT_18)
    def test_the_bounds_count_the_custodians_share_on_the_engines_date(self):
        from _support.ca_t1135_walk import _r

        def row(action, day, symbol, qty, net, account, **kw):
            return _r(action, day, symbol, qty, net, account=account,
                      id=f"{account}-{action}-{day}-{symbol}", **kw)
        rows = [row("BUYSELL", "2024-10-01", "ZZQ.TO", 40, -400.0, "margin"),
                row("BUYSELL", "2025-02-04", "ZZQ.TO", 20, -100.0, "margin"),
                row("SPLIT", "2025-02-05", "ZZQ.TO", 2, 0.0, "margin"),
                row("BUYSELL", "2025-05-01", "ZZQ.TO", -50, 300.0, "margin"),
                row("BUYSELL", "2024-10-01", "ZZQ.TO", 10, -100.0, "cash"),
                row("SPLIT", "2025-02-03", "ZZQ.TO", 2, 0.0, "cash"),
                # FGN.TO: an Australian ISIN, then a Canadian one
                row("BUYSELL", "2025-02-03", "FGN.TO", 100, -900.0, "cash"),
                row("DIVIDEND", "2025-06-17", "FGN.TO", 0, 20.0, "cash",
                    type="dividend", issuer_country="AU"),
                row("DIVIDEND", "2025-09-17", "FGN.TO", 0, 20.0, "cash",
                    type="dividend", issuer_country="CA")]
        rep = _t1135(rows)
        # margin's share: 100 of the pool's 120 units at 600.00, and
        # FGN.TO's 900.00 counted as foreign (`??`) or not (it said 120
        # of 120: 600.00 in each figure)
        self.assertEqual((rep["max_total_cost"], rep["max_total_cost_low"],
                          rep["max_total_cost_high"]), (1400.0, 500.0, 1400.0))


if __name__ == "__main__":
    unittest.main()
