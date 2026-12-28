"""A registered account that held the shares of a merger whose accounts'
rows give different ratios, with no row of its own: what it received is
unknown, and the run counted its units at the event's holdings-weighted
ratio, silently (CA-CORP-13; backlog TJ-6030). The run walks such an
account again with a row of its own at the lowest and the highest ratio the
rows give (1 and 1.05 here) and stops, naming the `.tt` line to add, only
where the two walks file a figure differently (a disposition's gain or
denied amount, a loss's denied units or the part lost for good): a
purchase in the window (12.48 units counted), a sale between the merger and
the window's purchase (4.88), units leaving by a transfer (3.48), a later
elected merger's receipt built on the unknown units (12.48) and a purchase
of the new shares in an old-share loss's window (4.83871). Where no figure
depends on it, it computes as it did: a purchase and sale six months before
the loss's window, a loss on the old shares with the account's purchase in
its window and no later trade (its day-30 balance converts back: 12 units
at any ratio), a loss of fewer units than the account's count at either
ratio (5 denied whatever it received). An account that held none of the
old shares received none: its purchase of the new ones reads as before.
The owner's decision of 2026-12-22 (option b).

Made-up tickers and accounts; amounts under 1,000.
"""
import io
import tempfile
import unittest
from contextlib import redirect_stderr

from tax_rules import rule
from taxjson.rules import ids as R

LINE = "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO RATIO"


def _row(day, qty, price=0.0, *, account="margin", sym="ZZQ.TO", action="BUYSELL", **kw):
    from taxjson.model.transaction import TaxTransaction
    return TaxTransaction(action=action, date=day, date_settle=day, time="09:30:00",
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=abs(qty) * price, **kw)


def _merger(ratio, account, election="", day="2025-02-04", old="ZZQ.TO", new="ZZR.TO"):
    """The account's own row of the merger `old` -> `new`."""
    return _row(day, ratio, account=account, action="SPLIT", sym=old, symbol_new=new,
                corp_election=election, corp_event_id="m-" + account + old)


def _pool(margin=40, cash=10):
    """margin's ZZQ.TO became ZZR.TO at 1.05, cash's at 1 (rows naming no
    election): one pool at the holdings-weighted ratio."""
    return [_row("2024-10-01", margin, 10), _merger(1.05, "margin"),
            _row("2024-10-01", cash, 10, account="cash"), _merger(1.0, "cash")]


def _gains(taxable, rrsp):
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.lib import once
    with once.own_process(), redirect_stderr(io.StringIO()):
        return CanadaTaxRules().compute_gains(taxable, sheltered_transactions=rrsp)


def _figures(r):
    """(units denied, total denied, total gain)."""
    return (round(sum(w["disallowed_qty"] for w in r["wash_sales"]), 6),
            round(r["summary"]["total_disallowed"] or 0, 2), round(r["summary"]["total_gain"], 2))


BOOKS = {
    # margin sells 52 ZZR.TO on 02-10; the RRSP bought 12 ZZQ.TO on 01-30
    "a purchase in the window": (
        _pool() + [_row("2025-02-10", -52, 9, sym="ZZR.TO")],
        [_row("2025-01-30", 12, 10, account="rrsp")],
        "the superficial loss of ZZR.TO sold 2025-02-10 (margin) is denied 7.38 at 1 and 7.75 at "
        "1.05 (rrsp's 12 units and 12.6)"),
    # it held 12 since 2023, sells 12.6 new on 04-01 (its broker's 1.05),
    # buys 5 on 06-01, inside the window of margin's loss of 06-10
    "a sale between the merger and the purchase": (
        _pool() + [_row("2025-06-10", -52, 9, sym="ZZR.TO")],
        [_row("2023-05-01", 12, 10, account="rrsp"),
         _row("2025-04-01", -12.6, 10, account="rrsp", sym="ZZR.TO"),
         _row("2025-06-01", 5, 9, account="rrsp", sym="ZZR.TO")],
        "the superficial loss of ZZR.TO sold 2025-06-10 (margin) is denied 2.71 at 1 and 3.08 at "
        "1.05 (rrsp's 4.4 units and 5)"),
    # 9 of the 12 bought on 01-30 leave on 02-20, before day 30
    "a transfer out": (
        _pool() + [_row("2025-02-10", -52, 9, sym="ZZR.TO")],
        [_row("2025-01-30", 12, 10, account="rrsp"),
         _row("2025-02-20", -9, account="rrsp", sym="ZZR.TO", action="TRANSFER")],
        "the superficial loss of ZZR.TO sold 2025-02-10 (margin) is denied 1.85 at 1 and 2.22 at "
        "1.05 (rrsp's 3 units and 3.6)"),
    # the taxable accounts sell out on 04-01; ZZR.TO merges into ZZS.TO on
    # 06-02, the RRSP's own row electing it: its receipt, inside the window
    # of cash's loss on ZZS.TO of 06-10, is what it received on 02-04
    "a later elected merger's receipt": (
        _pool() + [_row("2025-04-01", -42, 11, sym="ZZR.TO"),
                   _row("2025-04-01", -10, 11, account="cash", sym="ZZR.TO"),
                   _row("2025-03-01", 30, 10, account="cash", sym="ZZS.TO"),
                   _row("2025-06-10", -30, 8, account="cash", sym="ZZS.TO")],
        [_row("2023-05-01", 12, 10, account="rrsp"),
         _merger(1.0, "rrsp", "sheltered_default", day="2025-06-02", old="ZZR.TO", new="ZZS.TO")],
        "the superficial loss of ZZS.TO sold 2025-06-10 (cash) is denied 24.00 at 1 and 25.20 at "
        "1.05 (rrsp's 12 units and 12.6)"),
    # margin sells 20 old shares on 01-25; the RRSP, holding 12 old shares,
    # buys 5 new on 02-10: 5 at 1, 4.7619 old shares at 1.05
    "new shares in an old-share loss's window": (
        [_row("2024-10-01", 60, 10), _row("2025-01-25", -20, 8)] + _pool(margin=0, cash=20)[1:],
        [_row("2023-05-01", 12, 10, account="rrsp"),
         _row("2025-02-10", 5, 9, account="rrsp", sym="ZZR.TO")],
        "the superficial loss of ZZQ.TO sold 2025-01-25 (margin) is denied 10.00 at 1 and 9.52 at "
        "1.05 (rrsp's 5 units and 4.7619)"),
}


def _r(account, day, clock, settle, qty, price, sym="ZZQ.TO"):
    """A trade of `account` with its own clock and settle date."""
    from taxjson.model.transaction import TaxTransaction
    return TaxTransaction(action="BUYSELL", date=day, date_settle=settle, time=clock, symbol=sym,
                          account=account, currency="CAD", quantity=qty, price=price,
                          net_amount=-qty * price)


# Two books of a differential fuzz of mergers at two ratios (seeds 122 and
# 126), rows as it drew them.
FUZZ_122 = (
    [_r("cash", "2024-10-01", "11:00:00", "2024-10-01", 40, 10),
     _r("cash", "2024-10-02", "15:00:00", "2024-10-02", 10, 10, "ZZR.TO"),
     _r("cash", "2025-01-19", "09:30:00", "2025-01-21", 2, 6),
     _r("cash", "2025-01-21", "09:30:00", "2025-01-23", 5, 8),
     _r("cash", "2025-01-23", "15:00:00", "2025-01-24", 5, 11),
     _r("cash", "2025-02-06", "11:00:00", "2025-02-08", -10, 8),
     _merger(1.05, "cash", day="2025-03-03"),
     _r("cash", "2025-03-12", "11:00:00", "2025-03-12", -20, 4, "ZZR.TO"),
     _r("joint", "2024-10-01", "15:00:00", "2024-10-01", 40, 10),
     _r("joint", "2024-10-02", "15:00:00", "2024-10-02", 10, 10, "ZZR.TO"),
     _r("joint", "2025-02-08", "15:00:00", "2025-02-08", -20, 4),
     _merger(1.0, "joint", day="2025-03-03")],
    [_r("rrsp", "2024-10-01", "11:00:00", "2024-10-01", 10, 10),
     _r("rrsp", "2025-01-23", "11:00:00", "2025-01-25", 2, 9),
     _r("rrsp", "2025-02-20", "09:30:00", "2025-02-22", 5, 6)])
FUZZ_126 = (
    [_r("cash", "2024-10-02", "11:00:00", "2024-10-02", 10, 10, "ZZR.TO"),
     _r("cash", "2025-02-03", "09:30:00", "2025-02-03", 3, 9),
     _r("cash", "2025-03-12", "11:00:00", "2025-03-12", -5, 4, "ZZR.TO"),
     _r("zeta", "2024-10-01", "11:00:00", "2024-10-01", 40, 10),
     _r("zeta", "2024-10-02", "11:00:00", "2024-10-02", 10, 10, "ZZR.TO"),
     _r("zeta", "2025-02-12", "15:00:00", "2025-02-14", -20, 4),
     _r("zeta", "2025-02-20", "15:00:00", "2025-02-20", -4, 8),
     _r("zeta", "2025-02-20", "15:00:00", "2025-02-20", 5, 6),
     _r("zeta", "2025-02-21", "11:00:00", "2025-02-21", 2, 8),
     _merger(1.0, "zeta", "rollover_s_85_1_5", day="2025-03-03"),
     _r("margin", "2024-10-01", "15:00:00", "2024-10-01", 40, 10),
     _r("margin", "2025-02-23", "15:00:00", "2025-02-23", -20, 4),
     _merger(1.05, "margin", "rollover_s_85_1_5", day="2025-03-03")],
    [_r("tfsa", "2024-10-01", "15:00:00", "2024-10-01", 40, 10),
     _r("tfsa", "2024-10-02", "09:30:00", "2024-10-02", 10, 10, "ZZR.TO"),
     _r("tfsa", "2025-02-01", "09:30:00", "2025-02-01", 5, 8)])


class TestWhereTheDeliveryDecidesAFigure(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_the_run_stops_naming_the_line_to_add(self):
        from taxjson.engine.ca.share_exchange import UnknownDeliveryError
        for name, (taxable, rrsp, said) in BOOKS.items():
            with self.subTest(name):
                with self.assertRaises(UnknownDeliveryError) as cm:
                    _gains(taxable, rrsp)
                msg = str(cm.exception)
                self.assertIn("ZZQ.TO to ZZR.TO on 2025-02-04: the accounts' rows give 1 to 1.05 "
                              "new shares for one old, rrsp's books none", msg)
                self.assertIn(said, msg)
                self.assertIn("Add its row at the ratio its statement gives (new shares received "
                              "/ old shares held) to a .tt file of rrsp's books: " + LINE, msg)

    @rule(R.CA_SL_07, R.CA_CORP_13)
    def test_its_own_row_answers_it(self):
        # The line added at 1: the RRSP's own units (12, it said 12.48).
        taxable, rrsp, _ = BOOKS["a purchase in the window"]
        self.assertEqual(_figures(_gains(taxable, rrsp + [_merger(1.0, "rrsp")])),
                         (12.0, 7.38, -24.62))


class TestWhereNoLossReadsIt(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_the_books_compute_as_they_did(self):
        books = {
            # its purchase and sale six months before margin's loss's window
            "a trade outside the window": (
                _pool() + [_row("2025-09-10", -52, 9, sym="ZZR.TO")],
                [_row("2023-05-01", 12, 10, account="rrsp"),
                 _row("2025-02-10", 5, 10, account="rrsp", sym="ZZR.TO"),
                 _row("2025-02-12", -3, 10, account="rrsp", sym="ZZR.TO")], (0.0, 0.0, -32.0)),
            # a loss on 20 old shares on 01-25, the RRSP's 12 bought on 01-20
            # and no later trade: 12 at any ratio
            "a loss before the merger": (
                [_row("2024-10-01", 40, 10), _row("2025-01-25", -20, 8)] + _pool()[1:],
                [_row("2025-01-20", 12, 10, account="rrsp")], (12.0, 24.0, -16.0)),
            # a TFSA's 7 held since 2023 beside the RRSP's own row
            "a holding from before": (
                _pool() + [_row("2025-02-10", -52, 9, sym="ZZR.TO")],
                [_row("2025-01-30", 12, 10, account="rrsp"), _merger(1.0, "rrsp"),
                 _row("2023-05-01", 7, 10, account="tfsa")], (12.0, 7.38, -24.62)),
        }
        for name, (taxable, rrsp, want) in books.items():
            with self.subTest(name):
                self.assertEqual(_figures(_gains(taxable, rrsp)), want)


class TestOnlyWhereAFiledFigureDiffers(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_a_loss_of_fewer_units_than_either_count(self):
        # margin sells 5 ZZR.TO on 02-10; the RRSP's 12 bought on 01-30
        # count 12 at 1 and 12.6 at 1.05: 5 denied, 3.08, either way (it
        # stopped on the counts)
        taxable = _pool() + [_row("2025-02-10", -5, 9, sym="ZZR.TO")]
        rrsp = [_row("2025-01-30", 12, 10, account="rrsp")]
        self.assertEqual(_figures(_gains(taxable, rrsp)), (5.0, 3.08, 0.0))
        for ratio in (1.0, 1.05):
            with self.subTest(ratio=ratio):
                self.assertEqual(_figures(_gains(taxable, rrsp + [_merger(ratio, "rrsp")])),
                                 (5.0, 3.08, 0.0))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_two_fuzzed_books(self):
        # seed 126: the TFSA's units count alike at both ratios: computed as
        # it was; seed 122: the RRSP's 5 deny 32.71 at 1 and 34.35 at 1.05
        self.assertEqual(_figures(_gains(*FUZZ_126)), (5.0, 27.79, -239.21))
        from taxjson.engine.ca.share_exchange import UnknownDeliveryError
        with self.assertRaises(UnknownDeliveryError) as cm:
            _gains(*FUZZ_122)
        self.assertIn("ZZQ.TO to ZZR.TO on 2025-03-03: the accounts' rows give 1 to 1.05 new "
                      "shares for one old, rrsp's books none, and the superficial loss of ZZR.TO "
                      "sold 2025-03-12 (cash) is denied 32.71 at 1 and 34.35 at 1.05 (rrsp's 5 "
                      "units and 5.25)", str(cm.exception))


class TestAnAccountThatHeldNone(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_CORP_13)
    def test_its_purchase_of_the_new_shares_reads_as_before(self):
        # margin sells 20 old shares on 01-25 at a loss; the RRSP never held
        # ZZQ.TO, or sold its 12 in 2024, and buys 5 ZZR.TO on 02-10: it
        # received nothing, 4.83871 units, 9.68 denied, as before (it stopped,
        # asking for a row of a merger it was never part of)
        taxable = [_row("2024-10-01", 60, 10), _row("2025-01-25", -20, 8)] + _pool(0, 20)[1:]
        for name, rrsp in (("never held", []),
                           ("sold out in 2024", [_row("2023-05-01", 12, 10, account="rrsp"),
                                                 _row("2024-06-01", -12, 10, account="rrsp")])):
            with self.subTest(name):
                r = _gains(taxable, rrsp + [_row("2025-02-10", 5, 9, account="rrsp",
                                                 sym="ZZR.TO")])
                self.assertEqual(_figures(r), (4.83871, 9.68, -30.32))


class TestThroughTheRun(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_CORP_13)
    def test_an_error_until_the_line_is_in(self):
        from pathlib import Path
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                                "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1.05\n"
                                "BUYSELL 2025-02-10 09:30:00 ZZR.TO -42 CAD 9 378 0\n",
                 "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1\n",
                 "rrsp/b.tt": "BUYSELL 2025-01-30 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"}
        accounts = {"margin": "taxable", "cash": "taxable", "rrsp": "sheltered"}
        with tempfile.TemporaryDirectory() as td:
            accounts_files_project(td, accounts=accounts, files=files)
            code, out, err = inproc(td, "run", "--no-input")
            self.assertNotEqual(code, 0, (out + err)[-2000:])
            self.assertIn(LINE, out + err)
            rrsp = Path(td, "inputs", "rrsp", "b.tt")
            rrsp.write_text(rrsp.read_text() + "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1\n")
            code, out, err = inproc(td, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])


if __name__ == "__main__":
    unittest.main()
