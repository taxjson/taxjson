"""A merger whose accounts received different ratios is folded into one
event at the taxable holdings' weighted ratio (CA-CORP-13). The holdings
are read on the moment the engine applies each earlier split, the earliest
copy's (CA-CORP-12), not on each taxable row's own date (backlog TJ-6087:
a registered account's copy of a 2-for-1 split dated 02-03, the taxable
copy 02-05 and a purchase on 02-04 weighed 120/80 where the pool held
100/80, and the pool kept 0.4 shares no account received). Where the pool
still receives other shares than the accounts' positions give, each at its
own ratio, the run says so on the console, with the cause where it sees one.

Made-up tickers, accounts and amounts.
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


def _row(day, qty, price=0.0, *, account, sym="ZZQ.TO", action="BUYSELL", settle="", **kw):
    return TaxTransaction(action=action, date=day, date_settle=settle or day, time="09:30:00",
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=abs(qty) * price, **kw)


def _split(day, ratio, account, new="", sym="ZZQ.TO"):
    return _row(day, ratio, account=account, sym=sym, action="SPLIT", symbol_new=new,
                corp_event_id=f"{sym}-{new or 'split'}-{account}")


def _gains(taxable, rrsp=()):
    """(the result, stderr)."""
    err = io.StringIO()
    with redirect_stderr(err):
        r = CanadaTaxRules().compute_gains(taxable, sheltered_transactions=list(rrsp))
    return r, err.getvalue()


def _left(r):
    return [(i["symbol"], round(i["qty"], 6)) for i in r["inventory"]]


def _split_then_merger(taxable_split_day):
    """Cash_a and cash_b hold 40 ZZQ.TO each; the RRSP's copy of a 2-for-1
    split is dated 02-03, cash_a's `taxable_split_day`; cash_a buys 20 on
    02-04 (after the split: 100 and 80). The merger to ZZR.TO on 03-10
    delivers 1.05 to cash_a, 1 to cash_b: 105 and 80, all sold at 12."""
    taxable = [_row("2024-10-01", 40, 10, account="cash_a"),
               _row("2024-10-01", 40, 10, account="cash_b"),
               _split(taxable_split_day, 2, "cash_a"),
               _row("2025-02-04", 20, 5, account="cash_a"),
               _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
               _split("2025-03-10", 1.0, "cash_b", "ZZR.TO"),
               _row("2025-03-20", -105, 12, account="cash_a", sym="ZZR.TO"),
               _row("2025-03-20", -80, 12, account="cash_b", sym="ZZR.TO")]
    rrsp = [_row("2024-10-01", 5, 10, account="rrsp"), _split("2025-02-03", 2, "rrsp")]
    return taxable, rrsp


DELIVERY = "warning: ATTENTION: merger: ZZQ.TO to ZZR.TO on 2025-03-10: the pool receives"


class TestTheWeightsReadTheAppliedSplits(unittest.TestCase):
    """The holdings a merger's ratio weighs follow the engine's history."""

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_a_split_another_account_reports_earlier(self):
        # Dated 02-05, the taxable copy weighed cash_a's 02-04 purchase
        # as split (120/80, 1.03): 1321.94 and 0.4 ZZR.TO left.
        for day in ("2025-02-03", "2025-02-05"):
            with self.subTest(taxable_copy=day):
                r, err = _gains(*_split_then_merger(day))
                self.assertIn("holdings-weighted ratio 1.02778.", err)
                self.assertEqual((round(r["summary"]["total_gain"], 2), _left(r)), (1320.0, []))
                self.assertNotIn(DELIVERY, err)

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_an_earlier_merger_folded_on_another_rows_date(self):
        # ZZQ.TO -> ZZR.TO: cash_b's row on 03-10, cash_a's on 03-12, one
        # event folded on 03-10 (42 and 40). Then ZZR.TO -> ZZS.TO x2 for
        # cash_a, x1 for cash_b: 84 and 40. Cash_a's row was replayed on
        # its own date, after cash_b's had renamed its shares at 1: 40/40
        # at 1.5, 676.00 and 1 ZZS.TO short.
        for a_day in ("2025-03-12", "2025-03-10"):
            with self.subTest(cash_a_row=a_day):
                taxable = [_row("2024-10-01", 40, 10, account="cash_a"),
                           _row("2024-10-01", 40, 10, account="cash_b"),
                           _split(a_day, 1.05, "cash_a", "ZZR.TO"),
                           _split("2025-03-10", 1.0, "cash_b", "ZZR.TO"),
                           _split("2025-04-10", 2, "cash_a", "ZZS.TO", sym="ZZR.TO"),
                           _split("2025-04-10", 1, "cash_b", "ZZS.TO", sym="ZZR.TO"),
                           _row("2025-04-20", -84, 12, account="cash_a", sym="ZZS.TO"),
                           _row("2025-04-20", -40, 12, account="cash_b", sym="ZZS.TO")]
                r, err = _gains(taxable)
                self.assertIn("holdings-weighted ratio 1.5122.", err)
                self.assertEqual((round(r["summary"]["total_gain"], 2), _left(r)), (688.0, []))

    def _aaa_bbb_merger(self, *before, rrsp=(), new="ZZR.TO"):
        """Aaa's rows `before`, bbb's 6 or 12; the merger on 02-03 turns
        aaa's into 1.05 each and bbb's into 1; all sold at 20 on 05-01."""
        return _gains(list(before) + [
            _split("2025-02-03", 1, "bbb", new), _split("2025-02-03", 1.05, "aaa", new),
            _row("2025-05-01", -42, 20, account="aaa", sym=new),
            _row("2025-05-01", -12, 20, account="bbb", sym=new)], rrsp)

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_a_trade_settling_across_a_split(self):
        # Aaa's 20 bought on 01-06 settle on 01-08, after the 01-07 x2
        # split: 40 post-split shares, as the engine books them. They
        # weighed 20 (552.50 and 0.375 ZZR.TO short).
        r, _err = self._aaa_bbb_merger(
            _row("2025-01-06", 20, 20, account="aaa", settle="2025-01-08"),
            _row("2024-10-01", 6, 20, account="bbb"),
            _split("2025-01-07", 2, "aaa"), _split("2025-01-07", 2, "bbb"))
        self.assertEqual((round(r["summary"]["total_gain"], 2), _left(r)), (560.0, []))

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_a_purchase_between_the_registered_copy_and_the_taxable_one(self):
        # Aaa's 10 and bbb's 6 are split on 01-07 (the RRSP's copy; aaa's
        # is 01-09); aaa's 20 bought on 01-08 are post-split: 40 and 12.
        # They weighed 60 and 12 (561.60, 0.166667 ZZR.TO left).
        r, _err = self._aaa_bbb_merger(
            _row("2024-10-01", 10, 20, account="aaa"), _row("2024-10-01", 6, 20, account="bbb"),
            _row("2025-01-08", 20, 10, account="aaa"), _split("2025-01-09", 2, "aaa"),
            rrsp=[_row("2024-10-01", 2, 20, account="rrsp"), _split("2025-01-07", 2, "rrsp")])
        self.assertEqual((round(r["summary"]["total_gain"], 2), _left(r)), (560.0, []))

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_a_second_merger_after_one_dated_by_two_rows(self):
        # 40 and 12 become 42 and 12 (bbb's row 02-03, aaa's 02-04), then
        # 44 and 12; all 56 sold at 20. Aaa's first row was replayed on its
        # own date (599.56, 0.021978 ZZS.TO short).
        r, _err = _gains([
            _row("2024-10-01", 40, 10, account="aaa"), _row("2024-10-01", 12, 10, account="bbb"),
            _split("2025-02-03", 1, "bbb", "ZZR.TO"), _split("2025-02-04", 1.05, "aaa", "ZZR.TO"),
            _split("2025-03-03", 44 / 42, "aaa", "ZZS.TO", sym="ZZR.TO"),
            _split("2025-03-03", 1, "bbb", "ZZS.TO", sym="ZZR.TO"),
            _row("2025-05-01", -44, 20, account="aaa", sym="ZZS.TO"),
            _row("2025-05-01", -12, 20, account="bbb", sym="ZZS.TO")])
        self.assertEqual((round(r["summary"]["total_gain"], 2), _left(r)), (600.0, []))


class TestThePoolsDeliveryIsChecked(unittest.TestCase):
    """The pool's delivery, as the walk reaches the merger, against the
    taxable accounts' positions as the walk holds them (a marked short
    apart), each at its own ratio: other shares are said."""

    @rule(R.CA_CORP_13)
    def test_a_pool_short_of_the_accounts_rows_is_said(self):
        # A transfer in of 10 shares the walk does not book (no cost: the
        # shares are missing history) still weighs: the pool's 80 receive
        # 82.2222 where the accounts' 40 and 40 give 82.
        taxable = [_row("2024-10-01", 40, 10, account="cash_a"),
                   _row("2024-10-01", 40, 10, account="cash_b"),
                   _row("2025-01-15", 10, account="cash_a", action="TRANSFER",
                        description="Transfer in"),
                   _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
                   _split("2025-03-10", 1.0, "cash_b", "ZZR.TO"),
                   _row("2025-03-20", -42, 12, account="cash_a", sym="ZZR.TO"),
                   _row("2025-03-20", -40, 12, account="cash_b", sym="ZZR.TO")]
        r, err = _gains(taxable)
        self.assertIn(
            DELIVERY + " 82.2222 ZZR.TO (80 ZZQ.TO at the weighted ratio 1.02778) where the "
            "taxable accounts' positions give 82 (cash_a 40 at 1.05, cash_b 40 at 1): the "
            "ratio's weights count other units than these positions. The books' ZZR.TO after "
            "it are off by 0.222222, and the gains of its sales with them: check each "
            "account's ZZQ.TO rows before the merger against its statement (a transfer in with "
            "no cost weighs in the ratio and is not booked); where they agree, `tjs sanity` "
            "shows the holdings against the broker's: report those sales by hand.", err)
        self.assertEqual(err.count(DELIVERY), 1)
        self.assertEqual(_left(r), [("ZZR.TO", 0.222222)])

    @rule(R.CA_CORP_13)
    def test_a_short_that_does_not_explain_it_is_not_named(self):
        # The transfer in beside a marked short of 5 in cash_b: the longs net
        # of the short weigh 77 / 75, not the row's ratio; the short is not
        # the cause, and the line does not name it.
        taxable = [_row("2024-10-01", 40, 10, account="cash_a"),
                   _row("2024-10-01", 40, 10, account="cash_b"),
                   _row("2024-11-01", -5, 12, account="cash_b", open_close="O"),
                   _row("2025-01-15", 10, account="cash_a", action="TRANSFER",
                        description="Transfer in"),
                   _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
                   _split("2025-03-10", 1.0, "cash_b", "ZZR.TO")]
        _r, err = _gains(taxable)
        said = [ln for ln in err.splitlines() if ln.startswith(DELIVERY)]
        self.assertEqual(len(said), 1, err)
        self.assertIn("the ratio's weights count other units than these positions", said[0])
        self.assertNotIn("was short", said[0])

    @rule(R.CA_CORP_13)
    def test_not_said_where_the_taxable_accounts_hold_none(self):
        # Sold out before the merger: its ratio weighs the RRSP's 12, and
        # the taxable pool, empty, is no holder of them.
        taxable = [_row("2024-10-01", 40, 10, account="cash_a"),
                   _row("2025-01-10", -40, 12, account="cash_a"),
                   _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
                   _split("2025-03-10", 1.0, "cash_b", "ZZR.TO")]
        rrsp = [_row("2024-10-01", 12, 10, account="rrsp"), _split("2025-03-10", 1.0, "rrsp", "ZZR.TO")]
        r, err = _gains(taxable, rrsp)
        self.assertIn("holdings-weighted ratio 1.", err)
        self.assertNotIn(DELIVERY, err)
        self.assertEqual(round(r["summary"]["total_gain"], 2), 80.0)

    @rule(R.CA_CORP_13)
    def test_a_short_the_weights_net_is_said_as_the_cause(self):
        # Cash_b holds 12 and is short 10 (open_close O): the weights net
        # them to 2, the pool's 52 at (42 + 2) / 42 receive 54.4762 where
        # the accounts' positions give 54.
        r, err = _gains(_box())
        self.assertIn(
            DELIVERY + " 54.4762 ZZR.TO (52 ZZQ.TO at the weighted ratio 1.04762) where the "
            "taxable accounts' positions give 54 (cash_a 40 at 1.05, cash_b 12 at 1): cash_b "
            "was short 10 ZZQ.TO, and the ratio's weights count each account's long net of "
            "its short. The books' ZZR.TO after it are off by 0.47619, and the gains of its "
            "sales with them: `tjs sanity` shows the holdings against the broker's; report "
            "those sales by hand.", err)
        self.assertEqual(err.count(DELIVERY), 1)

    @rule(R.CA_CORP_13)
    def test_not_said_where_the_pool_is_right(self):
        # A long and a marked short in one account, the RRSP's row at
        # another ratio (the pool at the account's own 1); a long in one
        # account and an unmarked short in another, both at 1 (2 held, 2
        # delivered); a 2-for-1 split and the merger at one moment (the
        # positions 40 and 12 after the split, 54 delivered).
        books = {
            "a marked short beside a long": (
                [_row("2024-10-01", 12, 10, account="cash_a"),
                 _row("2024-11-01", -10, 12, account="cash_a", open_close="O"),
                 _split("2025-03-10", 1.0, "cash_a", "ZZR.TO"),
                 _row("2025-05-01", 10, 8, account="cash_a", sym="ZZR.TO", open_close="C"),
                 _row("2025-05-02", -12, 20, account="cash_a", sym="ZZR.TO", open_close="C")],
                [_row("2024-10-01", 40, 10, account="rrsp"),
                 _split("2025-03-10", 1.05, "rrsp", "ZZR.TO")], 160.0),
            "an unmarked short in another account": (
                [_row("2024-10-01", 12, 10, account="cash_a"),
                 _row("2024-11-01", -10, 12, account="cash_b"),
                 _split("2025-03-10", 1.0, "cash_a", "ZZR.TO"),
                 _split("2025-03-10", 1.0, "cash_b", "ZZR.TO"),
                 _row("2025-05-01", 10, 8, account="cash_b", sym="ZZR.TO"),
                 _row("2025-05-02", -12, 20, account="cash_a", sym="ZZR.TO")],
                [_row("2024-10-01", 40, 10, account="rrsp"),
                 _split("2025-03-10", 1.05, "rrsp", "ZZR.TO")], 160.0),
            "a split at the merger's moment": (
                [_row("2024-10-01", 20, 20, account="cash_a"),
                 _row("2024-10-01", 6, 20, account="cash_b"),
                 _split("2025-03-10", 2, "cash_a"), _split("2025-03-10", 2, "cash_b"),
                 _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
                 _split("2025-03-10", 1.0, "cash_b", "ZZR.TO"),
                 _row("2025-05-01", -42, 20, account="cash_a", sym="ZZR.TO"),
                 _row("2025-05-01", -12, 20, account="cash_b", sym="ZZR.TO")], [], 560.0),
        }
        for name, (taxable, rrsp, gain) in books.items():
            with self.subTest(name):
                r, err = _gains(taxable, rrsp)
                self.assertNotIn("ATTENTION: merger", err)
                self.assertEqual((round(r["summary"]["total_gain"], 2), _left(r)), (gain, []))

    @rule(R.CA_CORP_13)
    def test_not_said_where_an_account_has_no_row_of_its_own(self):
        # Cash_c holds 10 and has no row of the merger: what it received is
        # unknown (the weights take the first row's ratio; backlog TJ-6110),
        # so the pool's delivery is not judged.
        taxable = [_row("2024-10-01", 40, 10, account="cash_a"),
                   _row("2024-10-01", 40, 10, account="cash_b"),
                   _row("2024-10-01", 10, 10, account="cash_c"),
                   _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
                   _split("2025-03-10", 1.0, "cash_b", "ZZR.TO"),
                   _row("2025-03-20", -42, 12, account="cash_a", sym="ZZR.TO"),
                   _row("2025-03-20", -40, 12, account="cash_b", sym="ZZR.TO")]
        _r, err = _gains(taxable)
        self.assertIn("holdings-weighted ratio 1.02778", err)
        self.assertNotIn("ATTENTION: merger", err)


def _box():
    """Cash_a 40 ZZQ.TO at 10, cash_b 12 and short 10 (marked O) at 12;
    the merger delivers 1.05 to cash_a, 1 to cash_b; each sells or covers
    all of it, marked C."""
    rows = [_row("2024-10-01", 40, 10, account="cash_a"),
            _row("2024-10-01", 12, 10, account="cash_b"),
            _row("2024-11-01", -10, 12, account="cash_b", open_close="O"),
            _split("2025-03-10", 1.05, "cash_a", "ZZR.TO"),
            _split("2025-03-10", 1.0, "cash_b", "ZZR.TO")]
    return rows + [_row("2025-05-01", -42, 20, account="cash_a", sym="ZZR.TO", open_close="C"),
                   _row("2025-05-01", 10, 8, account="cash_b", sym="ZZR.TO", open_close="C"),
                   _row("2025-05-02", -12, 20, account="cash_b", sym="ZZR.TO", open_close="C")]


class TestThroughTheRun(unittest.TestCase):
    """`tjs run` over .tt books: the RRSP's copy of the split dated before
    cash_a's, the merger's lines at each account's ratio."""

    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_the_gains_files_sell_what_each_account_received(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, accounts={"cash_a": "taxable", "cash_b": "taxable",
                                                "rrsp": "sheltered"}, files={
                "cash_a/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                               "SPLIT 2025-02-05 09:30:00 ZZQ.TO ZZQ.TO 2\n"
                               "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
                               "SPLIT 2025-03-10 09:30:00 ZZQ.TO ZZR.TO 1.05\n"
                               "BUYSELL 2025-03-20 09:30:00 ZZR.TO -105 CAD 12 1260 0\n",
                "cash_b/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                               "SPLIT 2025-03-10 09:30:00 ZZQ.TO ZZR.TO 1\n"
                               "BUYSELL 2025-03-20 09:30:00 ZZR.TO -80 CAD 12 960 0\n",
                "rrsp/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n"
                             "SPLIT 2025-02-03 09:30:00 ZZQ.TO ZZQ.TO 2\n"})
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            gains = 0.0
            for acct in ("cash_a", "cash_b"):
                doc = json.loads(Path(d, "work", f"{acct}_gains_wash.json").read_text())
                gains += sum(t["gain"] for t in doc["transactions"])
            # (it said 1321.94)
            self.assertEqual(round(gains, 2), 1320.0)
            self.assertNotIn("ATTENTION: merger", out + err)

    @rule(R.CA_CORP_13)
    def test_the_run_says_the_delivery_on_the_console(self):
        # The pass that folds the merger is the one across the accounts:
        # its line is shown once.
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        merger = "SPLIT 2025-03-10 09:30:00 ZZQ.TO ZZR.TO {} corp=m-{} election=rollover_s_85_1_5\n"
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, accounts={"cash_a": "taxable", "cash_b": "taxable"}, files={
                "cash_a/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                               + merger.format("1.05", "a")
                               + "BUYSELL 2025-05-01 09:30:00 ZZR.TO -42 CAD 20 840 0 open_close=C\n",
                "cash_b/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                               "BUYSELL 2024-11-01 09:30:00 ZZQ.TO -10 CAD 12 120 0 open_close=O\n"
                               + merger.format("1", "b")
                               + "BUYSELL 2025-05-01 09:30:00 ZZR.TO 10 CAD 8 -80 0 open_close=C\n"
                               "BUYSELL 2025-05-02 09:30:00 ZZR.TO -12 CAD 20 240 0 open_close=C\n"})
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            said = [ln for ln in (out + err).splitlines() if "ATTENTION: merger: " in ln]
            self.assertEqual(len(said), 1, out + err)
            self.assertIn("cash_b was short 10 ZZQ.TO", said[0])


if __name__ == "__main__":
    unittest.main()
