"""`tjs t1135`: an account held with a custodian outside Canada and a
split of its Canadian share on a day the share is traded (CA-RPT-18,
CA-DATE-14, CA-CORP-12). The account's part of the pool at each of the
engine's steps that day: before the split's step (that of the copy the
engine walked, whichever taxable account's), its units of the day before
and its rows walked since; after it, the day's end less the rows walked
later. The day's end alone stood for every step of the day. A later
copy of the split, which the account's walk drops (TWO-SOURCES), is no
split of its day. The maximum moves either way.

`TestASplitAndAPurchaseOnOneDay`'s pool: 50 units at 500.00 before the
day (margin 40, cash 10), 100 at 500.00 after the split, 120 at 520.00
after margin's purchase of 20 at 1.00. Margin's part: 80 of 100
(400.00), then 100 of 120 (433.33), not 100 of 100 (500.00).
Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R


def _custody_row(files, custody="margin", alone=False):
    """`tjs t1135 --json` after `tjs run` on a project of a taxable
    account `custody`, held with a custodian in the US, and a taxable
    cash account unless `alone` (`files`: {"custody/a.tt" or "cash/c.tt":
    rows}): the custody row's (max_cost, year_end_cost) and the year's
    (total, date)."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    accounts = {custody: "taxable"} if alone else {custody: "taxable", "cash": "taxable"}
    with tempfile.TemporaryDirectory() as td:
        accounts_files_project(td, accounts=accounts, files={
            k.replace("custody/", f"{custody}/"): v for k, v in files.items()})
        toml = Path(td, "taxjson.toml")
        head = f'[accounts.{custody}]\ntype = "taxable"\n'
        toml.write_text(toml.read_text().replace(head, f'{head}custodian_country = "USA"\n'))
        code, out, err = inproc(td, "run", "--no-input")
        assert code == 0, (out + err)[-2000:]
        code, out, err = inproc(td, "t1135", "--json")
        assert code == 0, (out + err)[-2000:]
    doc = json.loads(out)
    row = next(p for p in doc["properties"]
               if (p["symbol"], p.get("custody_account")) == ("ZZQ.TO", custody))
    return ((row["max_cost"], row["year_end_cost"]),
            (doc["max_total_cost"], doc["max_total_date"]))


def _t1135(margin_split_day):
    """`_custody_row` of margin, whose copy of the split is dated
    `margin_split_day` and which buys 20 at 1.00 on 2025-02-03; cash's
    copy is dated 2025-02-03."""
    return _custody_row({
        "custody/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                        "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 20 CAD 1 -20 0\n"
                        f"SPLIT {margin_split_day} 00:00:00 ZZQ.TO ZZQ.TO 2\n",
        "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                     "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"})


class TestASplitAndAPurchaseOnOneDay(unittest.TestCase):

    @rule(R.CA_RPT_18)
    @rule(R.CA_DATE_14)
    def test_the_split_comes_first_in_the_day(self):
        # (it said a maximum of 500.00: 100 of 100 units after the split)
        self.assertEqual(_t1135("2025-02-03"), ((433.33, 433.33), (433.33, "2025-02-03")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_on_the_day_the_engine_applied_another_accounts_copy(self):
        # Margin's own copy two days later: walked on the date the engine
        # applied cash's copy (backlog TJ-6029), then as above (it said a
        # maximum of 500.00; the year's end was already 433.33).
        self.assertEqual(_t1135("2025-02-05"), ((433.33, 433.33), (433.33, "2025-02-03")))


# Cash's purchase of 2025-01-31 settles on the split's day: the engine
# walks it first (CA-DATE-14), then the split, then the custody
# account's row of the day. Both accounts carry a copy of the split
# dated 2025-02-03; the engine walks the first account's by name, cash's
# or amargin's (CA-CORP-12).
CASH = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
        "BUYSELL 2025-01-31 10:00:00 ZZQ.TO 10 CAD 10 -100 0 settled=2025-02-03\n"
        "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n")


class TestAStepBeforeTheSplit(unittest.TestCase):
    """The pool: 50 units at 500.00 before the day, 60 at 600.00 after
    cash's purchase, 120 at 600.00 after the split. The custody account's
    part at cash's purchase is its 40 units of the day before, whichever
    account's copy of the split the engine walked."""

    def _both(self, custody_rows):
        return {name: _custody_row({"custody/a.tt": custody_rows, "cash/c.tt": CASH}, name)
                for name in ("margin", "amargin")}

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_a_sale_after_the_split(self):
        # It sells 60 of its 80: 40 of 60 (400.00), 80 of 120 (400.00),
        # 20 of 60 at 300.00 (100.00). Under margin, whose copy the engine
        # does not walk, it said 80 of 60 at cash's purchase, capped to
        # the whole pool: 600.00.
        got = self._both("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                         "BUYSELL 2025-02-03 09:30:00 ZZQ.TO -60 CAD 6 360 0\n"
                         "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n")
        for name, row in got.items():
            with self.subTest(custody=name):
                self.assertEqual(row, ((400.0, 100.0), (400.0, "2025-01-01")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_a_purchase_after_the_split(self):
        # It buys 20 at 1.00: 40 of 60, 80 of 120, then 100 of 140 at
        # 620.00 (442.86). Under margin it said 100 of 60 at cash's
        # purchase: 600.00.
        got = self._both("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                         "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 20 CAD 1 -20 0\n"
                         "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n")
        for name, row in got.items():
            with self.subTest(custody=name):
                self.assertEqual(row, ((442.86, 442.86), (442.86, "2025-02-03")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_DATE_14)
    def test_its_own_purchase_settling_on_the_split_day(self):
        # The custody account's own purchase of 20 at 1.00 traded
        # 2025-01-31 settles on the split's day, before the split: 60 of
        # 70 at 520.00 (445.71), then 120 of 140. It said the day's end,
        # 120 units, at its purchase: the whole pool, 520.00.
        got = _custody_row({
            "custody/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                            "BUYSELL 2025-01-31 10:00:00 ZZQ.TO 20 CAD 1 -20 0 settled=2025-02-03\n"
                            "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
            "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                         "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"})
        self.assertEqual(got, ((445.71, 445.71), (445.71, "2025-02-03")))


# Margin's 40 split 2-for-1; on 2025-02-05 it buys 30 at 2.00 at 09:30
# and sells 100 at 11:00.
OWN = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
       "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n")
TRADES = ("BUYSELL 2025-02-05 09:30:00 ZZQ.TO 30 CAD 2 -60 0\n"
          "BUYSELL 2025-02-05 11:00:00 ZZQ.TO -100 CAD 6 600 0\n")
LATER = "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n"
CASH_OWN = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
            "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n")


class TestALaterCopyOfTheSplit(unittest.TestCase):
    """A second source books the split two days later, on a day the
    custody account trades (TWO-SOURCES): the engine applies the event
    once, on 2025-02-03, and the account's own walk drops the later
    copy. It is no split of that day: the day's steps are placed as on a
    day without one. It said the day's end at each step (10 units), the
    year's maximum the pool's 400.00 on 2025-01-01."""

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_beside_another_account(self):
        # 110 of 130 units at 560.00 after its purchase
        got = _custody_row({"custody/a.tt": OWN + TRADES, "custody/z.tt": LATER,
                            "cash/c.tt": CASH_OWN})
        self.assertEqual(got, ((473.85, 43.08), (473.85, "2025-02-05")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_alone(self):
        # 110 of 110 units at 460.00
        got = _custody_row({"custody/a.tt": OWN + TRADES, "custody/z.tt": LATER}, alone=True)
        self.assertEqual(got, ((460.0, 41.82), (460.0, "2025-02-05")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_the_other_accounts_copies(self):
        # Margin carries no copy: its book takes cash's two.
        got = _custody_row({
            "custody/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n" + TRADES,
            "cash/c.tt": CASH_OWN, "cash/z.tt": LATER})
        self.assertEqual(got, ((473.85, 43.08), (473.85, "2025-02-05")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_another_accounts_purchase_first(self):
        # Cash buys 10 at 09:00, margin 30 at 2.00 at 10:00: 80 of 110
        # at 600.00, then 110 of 140 at 660.00 (518.57). It said 110 of
        # 110 at cash's purchase, the whole pool: 600.00.
        got = _custody_row({
            "custody/a.tt": OWN + "BUYSELL 2025-02-05 10:00:00 ZZQ.TO 30 CAD 2 -60 0\n",
            "custody/z.tt": LATER,
            "cash/c.tt": CASH_OWN + "BUYSELL 2025-02-05 09:00:00 ZZQ.TO 10 CAD 10 -100 0\n"})
        self.assertEqual(got, ((518.57, 518.57), (518.57, "2025-02-05")))


class TestAMaximumThatRises(unittest.TestCase):
    """The day's steps can raise the maximum as well as lower it: a
    purchase and a sale after the split on its day hold the units bought
    between them, which the day's end (after the sale) left out."""

    @rule(R.CA_RPT_18)
    @rule(R.CA_DATE_14)
    def test_a_purchase_and_a_sale_after_the_split(self):
        # 40 split to 80, 30 bought at 2.00, 100 sold: 110 units at
        # 460.00. It said 10 at that step, the year's maximum 400.00 on
        # 2025-01-01.
        got = _custody_row({"custody/a.tt":
                            "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                            "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 30 CAD 2 -60 0\n"
                            "BUYSELL 2025-02-03 11:00:00 ZZQ.TO -100 CAD 6 600 0\n"
                            "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"}, alone=True)
        self.assertEqual(got, ((460.0, 41.82), (460.0, "2025-02-03")))

    @rule(R.CA_RPT_18)
    @rule(R.CA_DATE_14)
    def test_purchases_settling_on_the_split_day(self):
        # Margin's 20 at 1.00 and cash's 10 traded 2025-01-31 settle on
        # the split's day, before it; then margin buys 30 at 2.00 and
        # sells 100: 150 of 190 units at 680.00 (536.84). It said 500.00.
        got = _custody_row({
            "custody/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                            "BUYSELL 2025-01-31 10:00:00 ZZQ.TO 20 CAD 1 -20 0 settled=2025-02-03\n"
                            "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 30 CAD 2 -60 0\n"
                            "BUYSELL 2025-02-03 11:00:00 ZZQ.TO -100 CAD 6 600 0\n"
                            "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
            "cash/c.tt": CASH})
        self.assertEqual(got, ((536.84, 178.95), (536.84, "2025-02-03")))


class TestTheStepsOfASplitDay(unittest.TestCase):
    """`Custody.units_at` on margin's day: 40 held, split 2-for-1, 60
    sold (20 at the day's end). Each engine step's units, and the day's
    end where the split's step or a row of the day cannot be placed."""

    ROWS = [{"id": "m1", "account": "margin", "action": "BUYSELL", "date": "2024-10-01",
             "date_settle": "2024-10-01", "symbol": "ZZQ.TO", "quantity": 40},
            {"id": "m2", "account": "margin", "action": "SPLIT", "date": "2025-02-03",
             "date_settle": "2025-02-03", "symbol": "ZZQ.TO", "symbol_new": "ZZQ.TO", "quantity": 2},
            {"id": "m3", "account": "margin", "action": "BUYSELL", "date": "2025-02-03",
             "date_settle": "2025-02-03", "symbol": "ZZQ.TO", "quantity": -60}]

    def _at(self, seq, seq_of):
        from taxjson.bin.taxjson_t1135 import Custody
        return Custody({"margin": "USA"}, {}, self.ROWS).units_at(
            "margin", "ZZQ.TO", "2025-02-03", "settle", seq, seq_of)

    @rule(R.CA_RPT_18)
    @rule(R.CA_DATE_14)
    def test_each_step(self):
        seq_of = {"m1": 0, "m2": 3, "m3": 5}
        self.assertEqual([self._at(s, seq_of) for s in (2, 3, 4, 5)], [40.0, 80.0, 80.0, 20.0])

    @rule(R.CA_RPT_18)
    @rule(R.CA_CORP_12)
    def test_a_later_copy_is_no_split_of_its_day(self):
        # A second source's copy of 2025-02-05 (m4), the engine's on
        # 2025-02-03; on 2025-02-05 margin buys 30 (m5) and sells 100
        # (m6): 20 at the day's start, 50 after the purchase, none after
        # the sale. It said the day's end, none, at each step.
        rows = self.ROWS + [
            {"id": "m4", "account": "margin", "action": "SPLIT", "date": "2025-02-05",
             "date_settle": "2025-02-05", "symbol": "ZZQ.TO", "symbol_new": "ZZQ.TO", "quantity": 2},
            {"id": "m5", "account": "margin", "action": "BUYSELL", "date": "2025-02-05",
             "date_settle": "2025-02-05", "symbol": "ZZQ.TO", "quantity": 30},
            {"id": "m6", "account": "margin", "action": "BUYSELL", "date": "2025-02-05",
             "date_settle": "2025-02-05", "symbol": "ZZQ.TO", "quantity": -50}]
        from taxjson.bin.taxjson_t1135 import Custody
        c = Custody({"margin": "USA"}, {}, rows)
        seq_of = {"m1": 0, "m2": 3, "m3": 5, "m5": 8, "m6": 9}
        self.assertEqual([c.units_at("margin", "ZZQ.TO", "2025-02-05", "settle", s, seq_of)
                          for s in (7, 8, 9)], [20.0, 50.0, 0.0])

    @rule(R.CA_RPT_18)
    def test_the_days_end_where_it_cannot_be_placed(self):
        # no copy of the split among the engine's steps (it said 80 at
        # step 4, the day's end less the sale), and the sale walked
        # before the split (it said 40)
        self.assertEqual(self._at(4, {"m1": 0, "m3": 5}), 20.0)
        self.assertEqual(self._at(2, {"m1": 0, "m2": 3, "m3": 2}), 20.0)


if __name__ == "__main__":
    unittest.main()
