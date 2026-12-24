"""Two splits of one security a day apart, which only one account of the
pool reports, are two events in every account's walk (backlog TJ-6100;
CA-CORP-12: one event is the same ratio within a week). Two taxable
accounts each buy 10 ZZQ.TO at 10; only aaa reports a 1-for-2 reverse
split on Feb 3 and a 2-for-1 split on Feb 4; a [[distributions]] row of
1.00 a share on Jun 30. The engine applies both to the pool (20 shares);
the walk of bbb's books took the second for a copy of the first, so the
record-date count (the distributions applier) sized bbb's ADJUST on 5
shares (5.00 where 10.00) and the split of the books per account gave
aaa 10 at 107.50 and bbb 5 at 53.75 where each holds 10 at 110.00.

One split two accounts report at two ratios stays one event: a broker
derives the ratio from the whole shares it delivered (a 3-for-2 of 25
shares delivers 12, 1.48; of 10, 5, 1.5), and each account's own split
covers the other's. Read as two events, each account's walk applied
both: the ADJUSTs 37.00 and 15.00 became 55.50 and 22.20 and the run's
warning that the pool (which applies both, backlog TJ-6145) holds more
than the accounts went.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

BUY = "BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
SPLITS = ("SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 0.5\n"
          "SPLIT 2025-02-04 00:00:00 ZZQ.TO ZZQ.TO 2\n")
DIST = '[[distributions]]\nsymbol = "ZZQ.TO"\nrecord_date = 2025-06-30\nper_share = 1.0\n'


QT_HEAD = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,"
           "Gross Amount,Commission,Net Amount,Currency,Account #,Activity Type,Account Type\n")


def _qt(number, day, held, delivered):
    """A Questrade export: a buy of `held` ZZQ.TO at 10 and a 3-for-2
    split on Feb 3 delivering `delivered` whole shares."""
    return (QT_HEAD
            + f"{day} 12:00:00 AM,{day} 12:00:00 AM,Buy,ZZQ.TO,ZZQ CORP WE ACTED AS AGENT,{held},10,"
              f"-{held * 10},0,-{held * 10},CAD,{number},Trades,Individual margin\n"
            + f"2025-02-03 12:00:00 AM,2025-02-03 12:00:00 AM,DIS,ZZQ.TO,ZZQ CORP STK SPLIT ON "
              f"{held} SHS,{delivered},0,0,0,0,CAD,{number},Dividends,Individual margin\n")


def _split(acct, day, ratio, new=""):
    return {"action": "SPLIT", "account": acct, "date": day, "symbol": "ZZQ.TO",
            "symbol_new": new, "quantity": ratio}


class TestPoolSplitsKeepsTheRatio(unittest.TestCase):
    """lib/positions_check `pool_splits`, the walks' copies of the splits
    another account of the pool reports."""

    @rule(R.CA_CORP_12)
    def test_a_second_split_that_week_is_its_own_event(self):
        from taxjson.lib.positions_check import pool_splits
        pool = [_split("aaa", "2025-02-03", 0.5), _split("aaa", "2025-02-04", 2.0)]
        self.assertEqual([(r["account"], r["date"], r["quantity"], r["pool_split_of"])
                          for r in pool_splits(pool, "bbb")],
                         [("bbb", "2025-02-03", 0.5, "aaa"), ("bbb", "2025-02-04", 2.0, "aaa")])

    @rule(R.CA_CORP_12)
    def test_the_account_s_own_copy_hides_only_its_own_event(self):
        """bbb reports the reverse split itself, a day later: the forward
        split, at another ratio, is still added."""
        from taxjson.lib.positions_check import pool_splits
        pool = [_split("aaa", "2025-02-03", 0.5), _split("aaa", "2025-02-04", 2.0),
                _split("bbb", "2025-02-05", 0.5)]
        self.assertEqual([(r["date"], r["quantity"]) for r in pool_splits(pool, "bbb")],
                         [("2025-02-04", 2.0)])

    @rule(R.CA_CORP_12)
    def test_copies_of_one_split_are_added_once(self):
        """Two other accounts' copies of one split, one with its ratio
        rounded, within the week: one event, the earliest copy."""
        from taxjson.lib.positions_check import pool_splits
        pool = [_split("ccc", "2025-02-06", 2.333333), _split("aaa", "2025-02-03", 2.333333333)]
        self.assertEqual([(r["date"], r["quantity"], r["pool_split_of"])
                          for r in pool_splits(pool, "bbb")],
                         [("2025-02-03", 2.333333333, "aaa")])

    @rule(R.CA_CORP_13)
    def test_a_merger_s_per_account_ratio_is_the_account_s_own_row(self):
        """A rename keeps the account's own row whatever its ratio: a
        merger's ratio is each account's (CA-CORP-13)."""
        from taxjson.lib.positions_check import pool_splits
        pool = [_split("aaa", "2025-02-03", 1.05, "ZZR.TO"), _split("bbb", "2025-02-04", 1.0, "ZZR.TO")]
        self.assertEqual(pool_splits(pool, "bbb"), [])


class TestOneSplitAtTwoRatiosIsOneEvent(unittest.TestCase):
    """Each split an account reports covers one other account's split
    of the security within the week: the same ratio first, then the
    nearest; only one no split covers is added."""

    def _added(self, pool, acct):
        from taxjson.lib.positions_check import pool_splits
        return [(r["pool_split_of"], r["date"], r["quantity"]) for r in pool_splits(pool, acct)]

    @rule(R.CA_CORP_12)
    def test_each_account_s_split_covers_the_other_s(self):
        for a, b in ((1.48, 1.5), (0.08, 0.1), (1.3333, 1.333333333)):
            pool = [_split("aaa", "2025-02-03", a), _split("bbb", "2025-02-03", b)]
            with self.subTest(ratios=(a, b)):
                self.assertEqual((self._added(pool, "aaa"), self._added(pool, "bbb")), ([], []))

    @rule(R.CA_CORP_12)
    def test_an_account_with_no_copy_takes_one(self):
        pool = [_split("aaa", "2025-02-03", 1.48), _split("bbb", "2025-02-03", 1.5)]
        self.assertEqual(self._added(pool, "ccc"), [("aaa", "2025-02-03", 1.48)])

    @rule(R.CA_CORP_12)
    def test_the_nearest_ratio_is_the_copy(self):
        """aaa reports a reverse split and a forward split; bbb a
        forward one at 1.98: it covers the 2, and bbb takes the 0.5."""
        pool = [_split("aaa", "2025-02-03", 0.5), _split("aaa", "2025-02-04", 2.0),
                _split("bbb", "2025-02-05", 1.98)]
        self.assertEqual((self._added(pool, "bbb"), self._added(pool, "aaa")),
                         ([("aaa", "2025-02-03", 0.5)], []))

    @rule(R.CA_CORP_12)
    def test_the_same_ratio_covers_first(self):
        pool = [_split("aaa", "2025-02-03", 0.5), _split("aaa", "2025-02-04", 2.0),
                _split("bbb", "2025-02-05", 2.0)]
        self.assertEqual(self._added(pool, "bbb"), [("aaa", "2025-02-03", 0.5)])

    def _run(self, files):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(td, accounts={"aaa": "taxable", "bbb": "taxable"},
                                          files=files, settings=DIST)
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            adjust = {a: [round(t["net_amount"], 3)
                          for t in json.loads(Path(root, "work", f"{a}_base.json").read_text())
                          ["transactions"] if t["action"] == "ADJUST"] for a in ("aaa", "bbb")}
            return adjust, " ".join((out + err).split())

    @rule(R.CA_CORP_12)
    def test_questrade_s_delivered_shares(self):
        """aaa's 25 shares become 37 (1.48), bbb's 10 become 15 (1.5)."""
        adjust, said = self._run({"aaa/questrade_a.csv": _qt("99900099", "2025-01-07", 25, 12),
                                  "bbb/questrade_b.csv": _qt("99900999", "2025-01-09", 10, 5)})
        self.assertEqual(adjust, {"aaa": [37.0], "bbb": [15.0]})
        self.assertIn("blended ZZQ.TO holds 77.7 but the per-account split accounts for only "
                      "52 — 25.7 short", said)

    @rule(R.CA_CORP_12)
    def test_a_reverse_split_with_cash_in_lieu(self):
        """1-for-10: aaa's 25 become 2 (0.08, the half share paid in
        cash), bbb's 100 become 10 (0.1)."""
        adjust, said = self._run({
            "aaa/a.tt": BUY.replace(" 10 CAD 10 -100 ", " 25 CAD 10 -250 ")
            + "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 0.08\n",
            "bbb/b.tt": BUY.replace("01-07", "01-09").replace(" 10 CAD 10 -100 ", " 100 CAD 10 -1000 ")
            + "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 0.1\n"})
        self.assertEqual(adjust, {"aaa": [2.0], "bbb": [10.0]})
        self.assertIn("blended ZZQ.TO holds 1 but the per-account split accounts for 12 — 11 MORE",
                      said)

    @rule(R.CA_CORP_12)
    def test_a_hand_typed_ratio(self):
        """A 4-for-3: aaa's `.tt` line 1.3333 beside bbb's 1.333333333."""
        adjust, said = self._run({
            "aaa/a.tt": BUY.replace(" 10 CAD 10 -100 ", " 30 CAD 10 -300 ")
            + "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 1.3333\n",
            "bbb/b.tt": BUY.replace("01-07", "01-09").replace(" 10 CAD 10 -100 ", " 30 CAD 10 -300 ")
            + "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 1.333333333\n"})
        self.assertEqual(adjust, {"aaa": [39.999], "bbb": [40.0]})
        self.assertIn("— 26.665 short", said)


class TestTheOtherAccountWalksBothSplits(unittest.TestCase):
    """The run: the record-date count (taxjson-apply-distributions
    `splits_lacked`) and the split of the pooled books per account
    (taxjson-split-gains `account_book`) both read `pool_splits`."""

    @classmethod
    def setUpClass(cls):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        cls._td = tempfile.TemporaryDirectory()
        cls.root = accounts_files_project(
            cls._td.name, accounts={"aaa": "taxable", "bbb": "taxable"},
            files={"aaa/a.tt": BUY + SPLITS, "bbb/b.tt": BUY.replace("01-07", "01-09")},
            settings=DIST)
        code, out, err = inproc(cls.root, "run", "--no-input")
        assert code == 0, (out + err)[-2000:]

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _doc(self, name):
        return json.loads(Path(self.root, "work", name).read_text())

    @rule(R.CA_CORP_12)
    def test_the_record_date_count_holds_both_splits(self):
        """bbb's ADJUST is sized on its 10 shares (10.00; it was 5.00)."""
        got = {a: [round(t["net_amount"], 2) for t in self._doc(f"{a}_base.json")["transactions"]
                   if t["action"] == "ADJUST"] for a in ("aaa", "bbb")}
        self.assertEqual(got, {"aaa": [10.0], "bbb": [10.0]})

    @rule(R.CA_CORP_12)
    def test_each_account_holds_its_share_of_the_pool(self):
        """10 at 110.00 each (aaa had 10 at 107.50, bbb 5 at 53.75)."""
        got = {a: [(t["qty"], round(t["total_cost"], 2))
                   for t in self._doc(f"{a}_gains_wash.json")["inventory"]]
               for a in ("aaa", "bbb")}
        self.assertEqual(got, {"aaa": [(10, 110.0)], "bbb": [(10, 110.0)]})

    @rule(R.CA_CORP_12)
    def test_the_dated_list_and_the_books_agree(self):
        from _support.cli_inproc import inproc
        for when in ((), ("--date", "2025-07-02")):
            code, out, err = inproc(self.root, "list", "bbb", *when, "--json")
            self.assertEqual(code, 0, err[-1500:])
            doc = json.loads(out)
            self.assertEqual([(r["qty"], r["cost"]) for r in doc["rows"]], [(10, 110.0)], when)
            self.assertTrue(doc["books_state"]["clean"], doc["books_state"])


if __name__ == "__main__":
    unittest.main()
