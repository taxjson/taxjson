"""A listed call on a merger's old shares, held through a merger whose
accounts received different ratios, counted in a later loss on the new
shares: no row states the contract's adjusted deliverable (each broker
rounds its own whole shares), so the call keeps the pool's ratio (the
event's holdings-weighted 1.04 here, CA-CORP-13), and a Warning names the
call, the ratios the rows give and where to check it (the owner's decision
of 2026-12-22 on backlog TJ-6144, option a). Margin's 400 ZZQ.TO became
420 ZZR.TO, cash's 100 became 100, the RRSP's 50 became 50; the RRSP's
call bought 2025-01-30 is 104 units a contract in margin's loss of
2025-02-10 (100 at 1, 105 at 1.05). A call sold before the loss, or before
the window's day 30, backs no part of it: nothing is said.

Made-up tickers and accounts; amounts under 1,000.
"""
import io
import unittest
from contextlib import redirect_stderr

from tax_rules import rule
from taxjson.rules import ids as R

CALL = "ZZQ250620C00010000.TO"


def _row(day, qty, price=0.0, *, account="margin", sym="ZZQ.TO", action="BUYSELL", **kw):
    from taxjson.model.transaction import TaxTransaction
    return TaxTransaction(action=action, date=day, date_settle=day, time="09:30:00",
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=abs(qty) * price, **kw)


def _merger(ratio, account):
    return _row("2025-02-04", ratio, account=account, action="SPLIT", symbol_new="ZZR.TO",
                corp_event_id="m-" + account)


def _books(ratios=(1.05, 1.0, 1.0), call=CALL, bought="2025-01-30", sold=None):
    """margin's, cash's and the RRSP's rows at `ratios`; the RRSP's `call`
    bought `bought` (and sold `sold`, where given); margin sells the pool's
    ZZR.TO on 02-10 at 9 (bought at 10)."""
    m, c, r = ratios
    taxable = [_row("2024-10-01", 400, 10), _merger(m, "margin"),
               _row("2024-10-01", 100, 10, account="cash"), _merger(c, "cash"),
               _row("2025-02-10", -(400 * m + 100 * c), 9, sym="ZZR.TO")]
    rrsp = [_row("2024-10-01", 50, 10, account="rrsp"), _merger(r, "rrsp"),
            _row(bought, 1, 2, account="rrsp", sym=call)]
    if sold:
        rrsp.append(_row(sold, -1, 2, account="rrsp", sym=call))
    return taxable, rrsp


def _gains(taxable, rrsp):
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.lib import once
    err = io.StringIO()
    with once.own_process(), redirect_stderr(err):
        r = CanadaTaxRules().compute_gains(taxable, sheltered_transactions=rrsp)
    return r, err.getvalue()


def _figures(r):
    """(units denied, total denied, the part lost for good)."""
    loss = next(t for t in r["transactions"] if t["gain"] < 0)
    return (round(sum(w["disallowed_qty"] for w in r["wash_sales"]), 6),
            round(r["summary"]["total_disallowed"], 2), round(loss["permanently_disallowed"], 2))


class TestTheCallKeepsThePoolsRatio(unittest.TestCase):
    @rule(R.CA_SL_05, R.CA_SL_08, R.CA_CORP_13)
    def test_said_with_the_figure_unchanged(self):
        r, console = _gains(*_books())
        self.assertEqual(_figures(r), (104.0, 64.0, 64.0))
        self.assertIn(
            "warning: ATTENTION: merger: ZZQ.TO to ZZR.TO on 2025-02-04: the call " + CALL
            + " (rrsp, bought 2025-01-30) is counted at the pool's ratio 1.04, 104 units a "
            "contract, in the superficial loss of ZZR.TO on 2025-02-10, where the accounts' rows "
            "give 1 to 1.05\n  No row states the contract's adjusted deliverable (each broker "
            "rounds its own whole shares): check it against the option's adjustment notice; "
            "`tjs wash-sales --explain` shows the denial's units.", console)
        self.assertEqual(console.count("the call " + CALL), 1, console)

    @rule(R.CA_SL_05, R.CA_CORP_13)
    def test_nothing_said_where_no_ratio_differs(self):
        # Every row at 1.05: one ratio, nothing to choose.
        r, console = _gains(*_books(ratios=(1.05, 1.05, 1.05)))
        self.assertNotIn("the call " + CALL, console)
        self.assertEqual(_figures(r)[0], 105.0)

    @rule(R.CA_SL_05, R.CA_CORP_13)
    def test_nothing_said_for_a_call_on_the_new_shares(self):
        # A call on ZZR.TO bought after the merger: no ratio reads it.
        r, console = _gains(*_books(call="ZZR250620C00010000.TO", bought="2025-02-06"))
        self.assertNotIn("the call ZZR", console)
        self.assertEqual(_figures(r)[0], 100.0)


class TestOnlyACallThatBacksTheLoss(unittest.TestCase):
    @rule(R.CA_SL_05, R.CA_CORP_13)
    def test_nothing_said_for_a_call_sold_before_day_30(self):
        # Sold 02-06 (before the loss) or 02-20 (before the window's day
        # 30, 03-12): no contract is open at day 30, so no ratio chosen for
        # it backs the loss (the line was said, naming the call "counted" in
        # the loss). The figures are not this test's: the purchase's units
        # at 104 a contract less the sale's at 100 still leave 4 units, on
        # the base too (backlog, a closed call's units across a merger).
        for sold in ("2025-02-06", "2025-02-20"):
            with self.subTest(sold=sold):
                _r, console = _gains(*_books(sold=sold))
                self.assertNotIn("the call " + CALL, console)


if __name__ == "__main__":
    unittest.main()
