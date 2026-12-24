"""The walks of an account's own rows after the gains run place a split
the engine applied on another account's copy at that copy's MOMENT, its
date and its clock time (backlog TJ-6029; US-CORP-13). The US engine
takes a day by the clock: the IRA's copy stamped 20:25 on 2025-02-03
splits margin's 09:30 purchase of that day, its copy stamped 00:00 does
not (margin's own copy dated 2025-02-05); and of two taxable accounts'
copies of one date, the one walked sets the time for the other.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

MARGIN = ("BUYSELL 2024-10-01 09:30:00 SYN 40 USD 10 -400 0\n"
          "BUYSELL 2025-02-03 09:30:00 SYN 20 USD 5 -100 0\n"
          "SPLIT 2025-02-05 20:25:00 SYN SYN 2\n"
          "BUYSELL 2025-05-01 09:30:00 SYN -50 USD 6 300 0\n")


def _project(ira_stamp):
    """A US project, margin taxable and its IRA, whose copy of the split
    is stamped 2025-02-03 `ira_stamp`; `tjs run` done. Its
    TemporaryDirectory."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, country="usa", accounts={"margin": "taxable", "ira": "sheltered"}, files={
        "margin/a.tt": MARGIN,
        "ira/b.tt": "BUYSELL 2024-10-01 09:30:00 SYN 12 USD 10 -120 0\n"
                    f"SPLIT 2025-02-03 {ira_stamp} SYN SYN 2\n"})
    code, out, err = inproc(td.name, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    return td


def _cmd(root, *args):
    from _support.cli_inproc import inproc
    code, out, err = inproc(root, *args)
    assert code == 0, (out + err)[-2000:]
    return json.loads(out)


class TestTheWalksPlaceTheSplitAtTheEnginesMoment(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.evening = _project("20:25:00")      # after the 09:30 buy
        cls.midnight = _project("00:00:00")     # before it

    @classmethod
    def tearDownClass(cls):
        cls.evening.cleanup()
        cls.midnight.cleanup()

    @rule(R.US_CORP_13)
    def test_the_key_records_the_moment(self):
        for td, stamp in ((self.evening, "20:25:00"), (self.midnight, "00:00:00")):
            with self.subTest(stamp=stamp):
                doc = json.loads(Path(td.name, "work", ".blend_gains_wash.json").read_text())
                self.assertEqual(list(doc["split_dates"].values()),
                                 [{"date": "2025-02-03", "time": stamp}])

    @rule(R.US_CORP_13)
    def test_the_splits_view_holds_what_the_engine_split(self):
        # The engine splits 40 + 20 at 20:25 (`tjs list --date`: 120 on
        # 04-01). The view took the applied day's split at the open: 40
        # -> 80.
        listed = _cmd(self.evening.name, "list", "--date", "2025-04-01", "--json")
        self.assertEqual([(r["account"], r["qty"]) for r in listed["rows"]
                          if r["account"] == "margin"], [("margin", 120.0)])
        items = _cmd(self.evening.name, "splits", "--json")["splits"]
        row = next(i for i in items if i["account"] == "margin")
        self.assertEqual((row["date"], row["held_before"], row["held_after"]),
                         ("2025-02-05", 60.0, 120.0))
        # stamped 00:00 the split comes before the buy: 40 -> 80
        items = _cmd(self.midnight.name, "splits", "--json")["splits"]
        row = next(i for i in items if i["account"] == "margin")
        self.assertEqual((row["held_before"], row["held_after"]), (40.0, 80.0))

    @rule(R.US_CORP_13)
    def test_the_radar_counts_the_engines_units(self):
        # Split before the buy: 80 + 20 - 50 = 50 (`tjs list`). The radar
        # kept the copy's own 20:25 on the applied day and split the 09:30
        # buy too: 70.
        text = Path(self.midnight.name, "reports", "wash_radar_margin.rpt").read_text()
        m = re.search(r"^ +SYN +(\S+) +(\S+)", text, re.M)
        self.assertTrue(m, text)
        self.assertEqual(float(m.group(1)), 50.0)
        listed = {(r["account"], r["symbol"]): r["qty"]
                  for r in _cmd(self.midnight.name, "list", "--json")["rows"]}
        self.assertEqual(listed[("margin", "SYN")], 50.0)
        text = Path(self.evening.name, "reports", "wash_radar_margin.rpt").read_text()
        m = re.search(r"^ +SYN +(\S+) +(\S+)", text, re.M)
        self.assertEqual(float(m.group(1)), 70.0)


def _two_taxable(cash_stamp, margin_stamp):
    """A US project of two taxable accounts with a copy each of the split
    on 2025-02-03, cash's stamped `cash_stamp`, margin's `margin_stamp`;
    margin buys 20 at 09:30 that day. `tjs run` done. Its
    TemporaryDirectory."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, country="usa", accounts={"cash": "taxable", "margin": "taxable"}, files={
        "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 SYN 10 USD 10 -100 0\n"
                     f"SPLIT 2025-02-03 {cash_stamp} SYN SYN 2\n",
        "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 SYN 40 USD 10 -400 0\n"
                       "BUYSELL 2025-02-03 09:30:00 SYN 20 USD 5 -100 0\n"
                       f"SPLIT 2025-02-03 {margin_stamp} SYN SYN 2\n"
                       "BUYSELL 2025-05-01 09:30:00 SYN -50 USD 6 300 0\n"})
    code, out, err = inproc(td.name, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    return td


class TestTwoTaxableCopiesOfOneDay(unittest.TestCase):
    """The engine walks the first taxable account's copy by name, cash's,
    at its own clock time, and drops margin's copy of the same date. The
    walks of margin's own rows place margin's copy at cash's moment: its
    time differs, its date does not."""

    @classmethod
    def setUpClass(cls):
        cls.midnight = _two_taxable("00:00:00", "20:25:00")
        cls.evening = _two_taxable("20:25:00", "00:00:00")

    @classmethod
    def tearDownClass(cls):
        cls.midnight.cleanup()
        cls.evening.cleanup()

    def _seen(self, root):
        """margin's units on 2025-04-01 (`tjs list --date`), `tjs splits`'
        held before and after for margin, and the radar's TAXABLE count;
        the moments the books record (`split_dates`)."""
        doc = json.loads(Path(root, "work", ".blend_gains_wash.json").read_text())
        on = _cmd(root, "list", "--date", "2025-04-01", "--json")
        row = next(i for i in _cmd(root, "splits", "--json")["splits"]
                   if i["account"] == "margin")
        text = Path(root, "reports", "wash_radar_margin.rpt").read_text()
        m = re.search(r"^ +SYN +(\S+) +(\S+)", text, re.M)
        self.assertTrue(m, text)
        for at in (doc.get("split_dates") or {}).values():
            self.assertIn(f"applied at {at['time']}, another account's copy of the event: held is "
                          "that moment's", row["why"])
        return ([r["qty"] for r in on["rows"] if r["account"] == "margin"],
                (row["held_before"], row["held_after"]), float(m.group(1)),
                list((doc.get("split_dates") or {}).values()))

    @rule(R.US_CORP_13)
    def test_cash_stamped_at_midnight(self):
        # the split before margin's 09:30 buy: 40 -> 80, then 100; 50 and
        # cash's 20 at the end (it said 60 -> 120 and the radar 90)
        self.assertEqual(self._seen(self.midnight.name), (
            [100.0], (40.0, 80.0), 70.0, [{"date": "2025-02-03", "time": "00:00:00"}]))

    @rule(R.US_CORP_13)
    def test_cash_stamped_in_the_evening(self):
        # the split after margin's 09:30 buy: 60 -> 120; 70 and cash's 20
        # at the end (it said 40 -> 80 and the radar 70)
        self.assertEqual(self._seen(self.evening.name), (
            [120.0], (60.0, 120.0), 90.0, [{"date": "2025-02-03", "time": "20:25:00"}]))

    @rule(R.US_CORP_13)
    def test_a_statement_with_the_engines_figure(self):
        # margin's statement of 2025-03-01 says 100, the engine's; its own
        # copy's walk 120 (it said "1 more in the books" and `tjs audit`)
        from _support.cli_inproc import inproc
        hold = Path(self.midnight.name, "holdings")
        hold.mkdir(exist_ok=True)
        (hold / "margin_holdings.toml").write_text(
            '[meta]\naccount = "margin"\nas_of = 2025-03-01\n\n'
            '[[holding]]\nsymbol = "SYN"\naccount = "margin"\nasset_type = "equity"\n'
            'quantity = 100\ncurrency = "USD"\n')
        try:
            code, out, err = inproc(self.midnight.name, "sanity")
        finally:
            (hold / "margin_holdings.toml").unlink()
        self.assertEqual(code, 1, out + err)
        self.assertIn("margin: margin_holdings.toml is dated 2025-03-01, on or after the date the run "
                      "applied a split of SYN, 2025-02-03 00:00:00 (cash); the account's own copy is "
                      "dated 2025-02-03 20:25:00 (margin). Walked on the account's own copy, as "
                      "compared here, the books hold 120 that day; walked as the run applied the "
                      "split, on 2025-02-03 00:00:00, 100, as the file says.", " ".join(err.split()))
        self.assertIn("! 1 held as the run applied a split (SYN): not missing history (note above)"
                      " — tjs splits margin", out)


if __name__ == "__main__":
    unittest.main()
