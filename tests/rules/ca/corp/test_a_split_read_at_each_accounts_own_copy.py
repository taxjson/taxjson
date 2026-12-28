"""One split booked by two taxable accounts on one day at two clock times:
each account's trades read the settle-lag test at its own copy's time
(CA-CORP-12, the settle lag CA-DATE-14; the owner's decision on backlog
TJ-6082). cash's copy is stamped 00:00 and margin's 20:25; margin's 6
bought at 09:30 that day settle two days later. The engine kept cash's
copy, the first taxable account's by name, and its time for every trade:
margin's 6 were post-split shares, the pool held 54, and with the accounts
named so that margin's copy is kept, 60. Now margin's 6 came before its
own broker's split (12 post-split shares) whatever the names: 60. An
account with no copy that day reads the kept copy's time in every view (the
walks after the run are lent that copy, whatever the order of the
accounts' tables), and the run says so, naming the trade and the line that
decides it. An account with two copies of the day reads its earliest
stamp. A registered or affiliated account's trade reads its own copy too.

Made-up tickers and accounts; amounts under 1,000.
"""
import contextlib
import io
import unittest

from tax_rules import rule
from taxjson.rules import ids as R


def _row(day, qty, price=0.0, *, account="margin", action="BUYSELL", time="09:30:00", settle=None,
         sym="ZZQ.TO", **kw):
    from taxjson.model.transaction import TaxTransaction
    return TaxTransaction(action=action, date=day, date_settle=settle or day, time=time,
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=-qty * price if action == "BUYSELL" else 0.0,
                          **kw)


def _split(account, time, rid):
    return _row("2025-02-03", 2, account=account, action="SPLIT", time=time,
                symbol_new="ZZQ.TO", id=rid)


def _books(kept="cash", lagged=("margin",), extra=()):
    """`kept`'s copy at 00:00, margin's at 20:25; each account of `lagged`
    buys 6 at 09:30 on the split's day, settling two days later; every
    account holds 12 from 2024."""
    accounts = sorted({kept, "margin", *lagged, *extra})
    rows = [_row("2024-10-01", 12, 10, account=a) for a in accounts]
    rows += [_row("2025-02-03", 6, 6, account=a, settle="2025-02-05") for a in lagged]
    rows += [_split(kept, "00:00:00", "c1"), _split("margin", "20:25:00", "m1")]
    return rows


def _gains(rows):
    """The Canadian gains run on `rows` (one taxable book): its result and
    the console."""
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.lib import once
    err = io.StringIO()
    with once.own_process(), contextlib.redirect_stderr(err):
        result = CanadaTaxRules().compute_gains(rows)
    return result, err.getvalue()


def _units(result):
    (inv,) = [r for r in result["inventory"] if r["symbol"] == "ZZQ.TO"]
    return inv["qty"]


class TestEachAccountReadsItsOwnCopy(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_the_pool_whatever_the_accounts_names(self):
        # 12 x 2 + 6 x 2 and 12 x 2: 60, the kept copy cash's or zcash's
        # (it was 54 with cash's kept, 60 with zcash's)
        for kept in ("cash", "zcash"):
            with self.subTest(kept=kept):
                result, console = _gains(_books(kept))
                self.assertEqual(_units(result), 60.0)
                # nothing is read otherwise: no block, no copy placed for
                # margin's own walk (it placed margin's at cash's 00:00)
                self.assertNotIn("is booked on 2025-02-03", console)
                self.assertFalse(result.get("split_dates"), result.get("split_dates"))

    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_the_record_date_count_reads_it_too(self):
        # A record-date count on the merged books (lib/unit_balance, its
        # settle-lag factors): the pool's 60 (it was 54), and margin's own
        # rows its 36.
        from taxjson.lib.unit_balance import balance_on
        rows = [r.to_dict() for r in _books()]
        self.assertEqual(balance_on(rows, "ZZQ.TO", "2025-06-30"), 60.0)
        self.assertEqual(balance_on([r for r in rows if r["account"] == "margin"], "ZZQ.TO",
                                    "2025-06-30"), 36.0)


class TestAnAccountWithNoCopyReadsTheKeptOne(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_said_with_the_line_that_decides_it(self):
        # joint, with no copy, buys 6 at 09:30 too: read at cash's 00:00
        # (after it, 6 units), margin's at its own 20:25 (12): 24 + 36 + 30
        # (it was 24 + 30 + 30).
        result, console = _gains(_books(lagged=("margin", "joint")))
        self.assertEqual(_units(result), 90.0)
        self.assertIn("warning: ATTENTION: split: ZZQ.TO x2 is booked on 2025-02-03 at 00:00:00 "
                      "(cash, the copy kept) and at 20:25:00 (margin): applied ONCE, each trade of "
                      "the day settling later read at its own account's copy's time", console)
        self.assertIn("joint's trade of 6 executed 2025-02-03 09:30:00, settling 2025-02-05, read "
                      "at the kept copy's time: it has none: after it at 00:00:00 (6 units), "
                      "before it at 20:25:00 (12 units)", console)
        self.assertIn("Where a statement reads joint's purchase of 09:30:00 as 12 units, the books "
                      "do not: a copy of the split in joint's books, at its broker's time (a .tt "
                      "SPLIT line), decides its trades.", console)
        self.assertNotIn("margin's trade", console)

    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_its_own_copy_decides_it(self):
        # The line the block gives, added: joint's own copy at 20:25 reads
        # its 6 before the split, and nothing is said.
        rows = _books(lagged=("margin", "joint")) + [_split("joint", "20:25:00", "j1")]
        result, console = _gains(rows)
        self.assertEqual(_units(result), 96.0)
        self.assertNotIn("is booked on 2025-02-03", console)


class TestAnAccountWithTwoCopies(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_reads_its_earliest_and_says_the_other(self):
        # margin's books hold the split at 20:25 and at 00:00 (two files),
        # in either order: its trade reads the earliest stamp (00:00, its 6
        # after the split: 54), and the block names the copy to keep. (It
        # read the first in the rows' order: 60 with 20:25 first.)
        for name, rows in (("20:25 first", _books(kept="cash") + [_split("margin", "00:00:00",
                                                                          "m2")]),
                           ("00:00 first", [_split("margin", "00:00:00", "m2")]
                            + _books(kept="cash"))):
            with self.subTest(name):
                result, console = _gains(rows)
                self.assertEqual(_units(result), 54.0)
                self.assertIn("margin's trade of 6 executed 2025-02-03 09:30:00, settling "
                              "2025-02-05, read at its earliest copy's time: after it at 00:00:00 "
                              "(6 units), before it at 20:25:00 (12 units)", console)
                self.assertIn("keep the one copy of margin's books its broker's statement gives",
                              console)
                # the record-date count reads that copy too
                from taxjson.lib.unit_balance import balance_on
                self.assertEqual(balance_on([r.to_dict() for r in rows], "ZZQ.TO", "2025-06-30"),
                                 54.0)

    @rule(R.CA_CORP_12, R.CA_CORP_13, R.CA_DATE_14)
    def test_a_mergers_weights_read_it_too(self):
        # aaa's books hold the 01-07 split at 20:25 and, listed after, at
        # 00:00; its 20 bought at 09:30 that day settle 01-09: 20 units
        # (after its earliest copy), so aaa holds 40, bbb 12; the merger of
        # 02-03 delivers 1.05 to aaa, 1 to bbb: 42 and 12, all sold. (Read at
        # 20:25 the pool held 72 and kept 20.769231 ZZR.TO, a gain of
        # 704.44.)
        def row(day, qty, price, account, sym="ZZQ.TO", **kw):
            return _row(day, qty, price, account=account, sym=sym, **kw)

        def merger(ratio, account):
            return _row("2025-02-03", ratio, account=account, action="SPLIT",
                        symbol_new="ZZR.TO", corp_event_id="m-" + account)
        rows = [row("2024-10-01", 10, 20, "aaa"),
                _row("2025-01-07", 2, account="aaa", action="SPLIT", time="20:25:00",
                     symbol_new="ZZQ.TO", id="a1"),
                row("2025-01-07", 20, 10, "aaa", settle="2025-01-09"),
                _row("2025-01-07", 2, account="aaa", action="SPLIT", time="00:00:00",
                     symbol_new="ZZQ.TO", id="a2"),
                row("2024-10-01", 6, 20, "bbb"),
                _row("2025-01-07", 2, account="bbb", action="SPLIT", time="00:00:00",
                     symbol_new="ZZQ.TO", id="b1"),
                merger(1.0, "bbb"), merger(1.05, "aaa"),
                row("2025-05-01", -42, 20, "aaa", "ZZR.TO"),
                row("2025-05-01", -12, 20, "bbb", "ZZR.TO")]
        result, console = _gains(rows)
        self.assertEqual((round(result["summary"]["total_gain"], 2), result["inventory"]),
                         (560.0, []))
        self.assertNotIn("the pool receives", console)


class TestARegisteredAccountsOwnCopy(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_DATE_14, R.CA_SL_07)
    def test_its_purchase_reads_its_own_copy(self):
        # margin's copy at 20:25 is kept; it sells 40 of its 200 on 02-10 at
        # a loss of 40.00. The RRSP's (or an affiliated account's) copy is
        # stamped 00:00 and it buys 3 at 09:30 that day, settling 02-05:
        # after its own broker's split, 3 units, 3.00 denied (read at the
        # kept 20:25: 6 units, 6.00).
        def row(day, qty, price, account, **kw):
            return _row(day, qty, price, account=account, **kw)
        taxable = [row("2024-10-01", 100, 10, "margin"), _split("margin", "20:25:00", "m1"),
                   row("2025-02-10", -40, 4, "margin")]
        other = [row("2024-10-01", 10, 10, "rrsp"), _split("rrsp", "00:00:00", "r1"),
                 row("2025-02-03", 3, 9, "rrsp", settle="2025-02-05")]
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        from taxjson.lib import once
        for scope in ("sheltered", "affiliated"):
            with self.subTest(scope=scope):
                with once.own_process(), contextlib.redirect_stderr(io.StringIO()):
                    r = CanadaTaxRules().compute_gains(taxable,
                                                       **{f"{scope}_transactions": other})
                self.assertEqual((round(sum(w["disallowed_qty"] for w in r["wash_sales"]), 6),
                                  round(r["summary"]["total_disallowed"], 2),
                                  round(r["summary"]["total_gain"], 2)), (3.0, 3.0, -37.0))


_FILES = {"cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                       "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
          "joint/j.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                        "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n",
          "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                         "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n"
                         "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n"}
_DIST = ('\n[[distributions]]\nsymbol = "ZZQ.TO"\nrecord_date = 2025-06-30\n'
         'per_share = 0.10\n')


class TestTheViewsOfAnAccountWithNoCopy(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_one_answer_whatever_the_order_of_the_tables(self):
        # joint has no copy: the engine reads its 6 at cash's 00:00, 30
        # shares. Its record-date count, `tjs list --date` and its share of
        # the pool read that copy too, in either order of the accounts'
        # tables (listed margin first, they read margin's 20:25: "36 sh",
        # 3.60, the pool's cost 441.60, and "holds 90 but the per-account
        # split accounts for 96 — 6 MORE than the pool").
        import json
        import re
        import tempfile
        from pathlib import Path
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        for order in (("margin", "cash", "joint"), ("cash", "margin", "joint")):
            with self.subTest(order=order), tempfile.TemporaryDirectory() as td:
                accounts_files_project(td, accounts={a: "taxable" for a in order},
                                       files=_FILES, settings=_DIST)
                code, out, err = inproc(td, "run", "--no-input")
                self.assertEqual(code, 0, (out + err)[-2000:])
                self.assertNotIn("MORE than the pool", out + err)
                blend = json.loads(Path(td, "work", ".blend_gains_wash.json").read_text())
                (inv,) = blend["inventory"]
                self.assertEqual((inv["qty"], round(inv["total_cost"], 2)), (90.0, 441.0))
                base = Path(td, "work", "joint_base.json").read_text()
                self.assertIn("30 sh x 0.1/sh per [[distributions]]", base)
                code, out, err = inproc(td, "list", "--date", "2025-06-30")
                self.assertEqual(code, 0, (out + err)[-2000:])
                self.assertRegex(out, re.compile(r"^joint\s+ZZQ\.TO\s+30\s", re.M))
                self.assertIn("total book cost 441.00 CAD", out)

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_a_merger_at_two_ratios_lends_the_kept_rows(self):
        # margin's row of the merger gives 1.05, cash's 1; joint holds 12
        # and has no row: the pool takes its 12 at cash's row, the one kept,
        # 64 in all (620.00). Its view, `tjs list --date` and its share of
        # the pool read that row in either order of the tables (listed
        # margin first, they read margin's: 12.6 sh, 122.06, and "0.6 MORE
        # than the pool").
        import json
        import re
        import tempfile
        from pathlib import Path
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                                "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1.05\n",
                 "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1\n",
                 "joint/j.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"}
        for order in (("margin", "cash", "joint"), ("cash", "margin", "joint")):
            with self.subTest(order=order), tempfile.TemporaryDirectory() as td:
                accounts_files_project(td, accounts={a: "taxable" for a in order}, files=files)
                code, out, err = inproc(td, "run", "--no-input")
                self.assertEqual(code, 0, (out + err)[-2000:])
                self.assertNotIn("MORE than the pool", out + err)
                joint = json.loads(Path(td, "work", "joint_gains_wash.json").read_text())
                (inv,) = joint["inventory"]
                self.assertEqual((inv["qty"], round(inv["total_cost"], 2)), (12.0, 116.25))
                code, out, err = inproc(td, "list", "--date", "2025-06-30")
                self.assertEqual(code, 0, (out + err)[-2000:])
                self.assertRegex(out, re.compile(r"^joint\s+ZZR\.TO\s+12\s", re.M))
                self.assertIn("total book cost 620.00 CAD", out)


if __name__ == "__main__":
    unittest.main()
