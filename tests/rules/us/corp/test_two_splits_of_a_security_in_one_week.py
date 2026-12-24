"""US: a `[[distributions]]` record-date count holds both of two splits
of one security a day apart that only another taxable account reports
(backlog TJ-6100; US-CORP-13: one event is the same ratio within a
week). Two taxable accounts each buy 10 ZZQ at 10; only aaa reports a
1-for-2 reverse split on Feb 3 and a 2-for-1 split on Feb 4; 1.00 a
share on Jun 30. The engine applies both to every account's lots; the
count of bbb's shares took the second split for a copy of the first and
sized its ADJUST on 5 shares (5.00 where 10.00), so bbb's lots held
105.00 where 110.00. One split two accounts report at two ratios (a
broker's ratio from the whole shares it delivered: 1.48 for 25 shares,
1.5 for 10) stays one event in each count: 37.00 and 15.00, not 55.50
and 22.20.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

BUY = "BUYSELL 2025-01-07 10:00:00 ZZQ 10 USD 10 -100 0\n"
SPLITS = ("SPLIT 2025-02-03 00:00:00 ZZQ ZZQ 0.5\n"
          "SPLIT 2025-02-04 00:00:00 ZZQ ZZQ 2\n")
DIST = '[[distributions]]\nsymbol = "ZZQ"\nrecord_date = 2025-06-30\nper_share = 1.0\n'


class TestTheCountHoldsBothSplits(unittest.TestCase):

    @rule(R.US_CORP_13)
    def test_each_account_is_counted_through_both_splits(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(
                td, country="usa", accounts={"aaa": "taxable", "bbb": "taxable"},
                files={"aaa/a.tt": BUY + SPLITS, "bbb/b.tt": BUY.replace("01-07", "01-09")},
                settings=DIST)
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])

            def doc(name):
                return json.loads(Path(root, "work", name).read_text())
            got = {a: ([round(t["net_amount"], 2) for t in doc(f"{a}_base.json")["transactions"]
                        if t["action"] == "ADJUST"],
                       [(r["qty"], round(r["total_cost"], 2))
                        for r in doc(f"{a}_gains_wash.json")["inventory"]])
                   for a in ("aaa", "bbb")}
            self.assertEqual(got, {"aaa": ([10.0], [(10, 110.0)]),
                                   "bbb": ([10.0], [(10, 110.0)])})

    @rule(R.US_CORP_13)
    def test_one_split_at_two_ratios_is_counted_once(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(
                td, country="usa", accounts={"aaa": "taxable", "bbb": "taxable"},
                files={"aaa/a.tt": BUY.replace(" 10 USD 10 -100 ", " 25 USD 10 -250 ")
                       + "SPLIT 2025-02-03 00:00:00 ZZQ ZZQ 1.48\n",
                       "bbb/b.tt": BUY.replace("01-07", "01-09")
                       + "SPLIT 2025-02-03 00:00:00 ZZQ ZZQ 1.5\n"},
                settings=DIST)
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            got = {a: [round(t["net_amount"], 2) for t in json.loads(
                Path(root, "work", f"{a}_base.json").read_text())["transactions"]
                if t["action"] == "ADJUST"] for a in ("aaa", "bbb")}
            self.assertEqual(got, {"aaa": [37.0], "bbb": [15.0]})


if __name__ == "__main__":
    unittest.main()
