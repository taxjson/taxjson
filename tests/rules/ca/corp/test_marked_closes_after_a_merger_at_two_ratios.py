"""A merger whose accounts received different ratios moves each account's
own position at the ratio it received, not at the pool's weighted one
(backlog TJ-6098): aaa's 40 became 42 and bbb's 12 stayed 12; each sells
its whole delivery with the broker's close mark (open_close C). Each
account's position was moved at the pool's 54/52, so aaa's 42 sold past
its 41.54 and bbb's 12 left 0.46 (564.29, 0.461538 ZZR.TO and 4.29 of cost
left); unmarked, the same sales gave 560.00 and nothing left. A marked
short moves at the row's ratio, as its pool does: a cover of the account's
own delivery past the pool's units is a close the books cannot back,
reported by hand (a short's own ratio is backlog TJ-6143).

Made-up tickers and accounts; amounts under 1,000.
"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _row(day, qty, price=0.0, *, account, sym="ZZQ.TO", action="BUYSELL", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day, time="09:30:00",
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=abs(qty) * price, **kw)


def _merger(rows, ratios):
    """`rows` and the elected merger on 02-03 at each account's ratio."""
    for acct, ratio in ratios:
        rows.append(_row("2025-02-03", ratio, account=acct, action="SPLIT", symbol_new="ZZR.TO",
                         corp_event_id="m-" + acct, corp_election="rollover_s_85_1_5"))
    return rows


def _figures(taxable, rrsp=()):
    """(the gain, what is left: symbol, units, cost)."""
    with redirect_stderr(io.StringIO()):
        r = CanadaTaxRules().compute_gains(taxable, sheltered_transactions=list(rrsp))
    return (round(r["summary"]["total_gain"], 6),
            [(i["symbol"], round(i["qty"], 6), round(i["total_cost"], 6)) for i in r["inventory"]])


def _sale(mark):
    """Aaa's 40 and bbb's 12 ZZQ.TO at 10; the elected merger on 02-03
    delivers 42 and 12 ZZR.TO; each sells them at 20 on 05-01 (`mark`:
    the broker's open_close code on the two sales)."""
    rows = _merger([_row("2024-10-01", 40, 10, account="aaa"),
                    _row("2024-10-01", 12, 10, account="bbb")], (("bbb", 1), ("aaa", 1.05)))
    rows += [_row("2025-05-01", -42, 20, account="aaa", sym="ZZR.TO", open_close=mark),
             _row("2025-05-01", -12, 20, account="bbb", sym="ZZR.TO", open_close=mark)]
    return _figures(rows)


class TestEachAccountsPositionAtItsOwnRatio(unittest.TestCase):
    """A marked close sells the account's own position: the units its
    broker delivered."""

    @rule(R.CA_DISP_04, R.CA_CORP_13)
    def test_a_marked_close_of_each_delivery(self):
        for mark in ("", "C"):
            with self.subTest(open_close=mark):
                self.assertEqual(_sale(mark), (560.0, []))

    @rule(R.CA_DISP_04, R.CA_CORP_13)
    def test_a_purchase_after_the_account_sold_its_delivery(self):
        # Bbb sells its 12, sells 5 short (open_close O), then buys 5 with
        # no mark: the purchase covers its short, aaa's 42 stay. Bbb's
        # position at the pool's 54/52 kept 0.46 after its sale, and the
        # purchase was a long of its own (124.44, 47 held and 5 short).
        rows = _merger([_row("2024-10-01", 40, 10, account="aaa"),
                        _row("2024-10-01", 12, 10, account="bbb")], (("bbb", 1), ("aaa", 1.05)))
        rows += [_row("2025-05-01", -12, 20, account="bbb", sym="ZZR.TO"),
                 _row("2025-05-02", -5, 20, account="bbb", sym="ZZR.TO", open_close="O"),
                 _row("2025-05-20", 5, 18, account="bbb", sym="ZZR.TO")]
        self.assertEqual(_figures(rows), (134.444444, [("ZZR.TO", 42.0, 404.444444)]))


class TestAMarkedShortThroughTheMerger(unittest.TestCase):
    """Aaa sold 40 ZZQ.TO short (open_close O); its broker delivers 42
    ZZR.TO short (1.05), another account's 12 at 1; aaa buys 42 to close
    (C). The short's pool moves at the row's ratio (1, the long holdings
    weigh it), the account's short with it: the 2 units past the pool's 40
    are a close the books cannot back, reported by hand. Moved at aaa's own
    1.05, they were booked on the pool and left 2 ZZR.TO at 16.00 no
    account held, with no hand-report item."""

    @staticmethod
    def _short(other):
        return _merger([_row("2024-10-01", -40, 10, account="aaa", open_close="O"),
                        _row("2024-10-01", 12, 10, account=other)],
                       ((other, 1), ("aaa", 1.05))) + [
            _row("2025-05-01", 42, 8, account="aaa", sym="ZZR.TO", open_close="C")]

    @rule(R.CA_DISP_04, R.CA_CORP_13)
    def test_beside_a_registered_account(self):
        # 400 - 336 = 64.00: 80.00 on the 40 the pool holds, the 2 more at -16.00.
        rows = self._short("rrsp")
        rrsp = [t for t in rows if t.account == "rrsp"]
        self.assertEqual(_figures([t for t in rows if t.account != "rrsp"], rrsp), (64.0, []))

    @rule(R.CA_DISP_04, R.CA_CORP_13)
    def test_beside_a_second_taxable_account(self):
        # Bbb sells its 12 at 20 (120.00); aaa then buys 10 more and sells
        # them at one price.
        rows = self._short("bbb") + [
            _row("2025-05-01", -12, 20, account="bbb", sym="ZZR.TO", open_close="C"),
            _row("2025-06-02", 10, 30, account="aaa", sym="ZZR.TO"),
            _row("2025-07-02", -10, 30, account="aaa", sym="ZZR.TO")]
        self.assertEqual(_figures(rows), (184.0, []))

    @rule(R.CA_DISP_04, R.CA_CORP_13)
    def test_through_the_run_the_cover_past_the_pool_is_reported_by_hand(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        el = "election=rollover_s_85_1_5"
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, accounts={"aaa": "taxable", "rrsp": "sheltered"}, files={
                "aaa/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO -40 CAD 10 400 0 open_close=O\n"
                            f"SPLIT 2025-02-03 09:30:00 ZZQ.TO ZZR.TO 1.05 corp=m-aaa {el}\n"
                            "BUYSELL 2025-05-01 09:30:00 ZZR.TO 42 CAD 8 -336 0 open_close=C\n",
                "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                             "SPLIT 2025-02-03 09:30:00 ZZQ.TO ZZR.TO 1 corp=m-rrsp "
                             "election=sheltered_default\n"})
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            doc = json.loads(Path(d, "work", "aaa_gains_wash.json").read_text())
            self.assertEqual(([round(t["gain"], 2) for t in doc["transactions"]],
                              doc.get("inventory")), ([80.0], []))
            self.assertEqual([(t["symbol"], t["qty"]) for t in doc["manual_reporting_required"]],
                             [("ZZR.TO", 2.0)])
            self.assertEqual([u["quantity"] for u in doc["unbacked_close_openings"]], [-2.0])
            self.assertIn("NOT in `tjs sum`: ZZR.TO (aaa) on 2025-05-01, 2 units", out + err)


if __name__ == "__main__":
    unittest.main()
