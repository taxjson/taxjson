"""A denied loss's addition on a ticker used twice (backlog TJ-6410). The purchase
that takes the addition was made under an old ticker, so the addition goes to the
pool the rename moved it to. A ticker can be given to another company and renamed
again: only the last rename of each ticker was kept, so the addition stayed under
the old ticker and joined the next company's shares, whose cost and gain it moved.
Each rename is now read in its turn: the first one after the purchase, then the
first one after that.

Every book holds the same first company: 100 at 15 on 2024-11-20 and 100 at 15 on
2025-01-13, 100 sold at 10 on 01-31 (a loss of 500, denied: 100 are held at day 30)
and the last 100 at 18 on 05-05: 1800 less 1500 and the 500, a loss of 200.

Made-up tickers, accounts and amounts.
"""
import contextlib
import io
import unittest

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _row(day, sym, qty, price=0.0, *, account="A", action="BUYSELL", time="10:00:00", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day, time=time, symbol=sym, account=account,
                          currency="CAD", quantity=qty, price=price, net_amount=abs(qty) * price, **kw)


def _rename(day, old, new, *accounts):
    return [_row(day, old, 1.0, action="SPLIT", symbol_new=new, account=a, time="00:00:01")
            for a in accounts or ("A",)]


def _figures(rows, shel=()):
    """({(date, symbol): (gain, denied, denied for good)}, {symbol: cost held})."""
    with contextlib.redirect_stderr(io.StringIO()):
        r = CanadaTaxRules().compute_gains(rows, sheltered_transactions=list(shel))
    return ({(g["date"], g["symbol"]): tuple(round(float(g[k]), 2) for k in
                                             ("gain", "disallowed_amount", "permanently_disallowed"))
             for g in r["transactions"]},
            {i["symbol"]: round(float(i["total_cost"]), 2) for i in r["inventory"]})


def _first(names, seller="A", buyer="A", bought="2025-01-13"):
    """The first company, under the ticker `names` gives for each of its dates."""
    old, loss, last = names
    return [_row("2024-11-20", old, 100.0, 15.0, account=seller), _row(bought, old, 100.0, 15.0, account=buyer),
            _row("2025-01-31", loss, -100.0, 10.0, account=seller),
            _row("2025-05-05", last, -100.0, 18.0, account=buyer)]


def _expected(loss="ZYX.TO", last="ZYX.TO"):
    return {("2025-01-31", loss): (0.0, 500.0, 0.0), ("2025-05-05", last): (-200.0, 0.0, 0.0)}


class TestAdditionOnAReusedTicker(unittest.TestCase):
    def _check(self, rows, held, expected=None, shel=()):
        gains, inv = _figures(rows, shel)
        self.assertEqual(gains, expected or _expected())
        self.assertEqual(inv, held)

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_the_ticker_is_another_companys_and_renamed_again(self):
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZYX.TO")), *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO"),
                     _row("2025-07-07", "ZYQ.TO", 100.0, 4.0), *_rename("2025-08-05", "ZYQ.TO", "ZVQ.TO")],
                    {"ZVQ.TO": 400.0})

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_chain_of_renames_and_the_ticker_reused_twice(self):
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZWQ.TO")), *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO"),
                     *_rename("2025-02-20", "ZYX.TO", "ZWQ.TO"),
                     _row("2025-07-07", "ZYQ.TO", 100.0, 4.0), *_rename("2025-08-05", "ZYQ.TO", "ZVQ.TO"),
                     _row("2025-09-08", "ZYQ.TO", 100.0, 2.0), *_rename("2025-10-06", "ZYQ.TO", "ZTQ.TO")],
                    {"ZVQ.TO": 400.0, "ZTQ.TO": 200.0}, _expected(last="ZWQ.TO"))

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_two_renames_before_the_loss(self):
        self._check([*_first(("ZYQ.TO", "ZWQ.TO", "ZWQ.TO")), *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO"),
                     *_rename("2025-01-20", "ZYX.TO", "ZWQ.TO"),
                     _row("2025-07-07", "ZYX.TO", 100.0, 4.0), *_rename("2025-08-05", "ZYX.TO", "ZVQ.TO")],
                    {"ZVQ.TO": 400.0}, _expected("ZWQ.TO", "ZWQ.TO"))

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_the_rename_on_the_day_of_the_addition(self):
        # A rename comes before its day's trades: the shares have moved when the loss is made.
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZYX.TO")), *_rename("2025-01-31", "ZYQ.TO", "ZYX.TO"),
                     _row("2025-07-07", "ZYQ.TO", 100.0, 4.0), *_rename("2025-08-05", "ZYQ.TO", "ZVQ.TO")],
                    {"ZVQ.TO": 400.0})

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_the_ticker_reused_and_renamed_before_the_loss(self):
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZYX.TO")), *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO"),
                     _row("2025-01-20", "ZYQ.TO", 100.0, 4.0), *_rename("2025-01-27", "ZYQ.TO", "ZVQ.TO")],
                    {"ZVQ.TO": 400.0})

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_the_new_ticker_was_another_companys_before(self):
        # ZYX.TO left its first company on 01-10, after the purchase of 01-08 and
        # before ZYQ.TO became ZYX.TO: that rename moved none of these shares.
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZYX.TO"), bought="2025-01-08"),
                     _row("2024-12-02", "ZYX.TO", 100.0, 7.0), *_rename("2025-01-10", "ZYX.TO", "ZTQ.TO"),
                     *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO")],
                    {"ZTQ.TO": 700.0})

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_ticker_that_comes_back(self):
        # ZYQ.TO is ZYX.TO from 01-15 to 04-01, then ZYQ.TO again.
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZYQ.TO")), *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO"),
                     *_rename("2025-04-01", "ZYX.TO", "ZYQ.TO")], {}, _expected(last="ZYQ.TO"))

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_the_purchase_in_another_account(self):
        self._check([*_first(("ZYQ.TO", "ZYX.TO", "ZYX.TO"), buyer="B"),
                     *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO", "A", "B"),
                     _row("2025-07-07", "ZYQ.TO", 100.0, 4.0, account="B"),
                     *_rename("2025-08-05", "ZYQ.TO", "ZVQ.TO", "B")], {"ZVQ.TO": 400.0})

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_registered_purchase(self):
        # An RRSP holds it at day 30: the 500 is lost for good; sold on 02-10, before
        # day 30, the loss stands. The next company's 100 cost 400 either way.
        taxable = [_row("2024-11-20", "ZYQ.TO", 100.0, 15.0), *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO"),
                   _row("2025-01-31", "ZYX.TO", -100.0, 10.0), _row("2025-02-03", "ZYQ.TO", 100.0, 4.0),
                   *_rename("2025-08-05", "ZYQ.TO", "ZVQ.TO")]
        rrsp = [_row("2025-01-13", "ZYQ.TO", 100.0, 15.0, account="RRSP"),
                *_rename("2025-01-15", "ZYQ.TO", "ZYX.TO", "RRSP")]
        out = [_row("2025-02-10", "ZYX.TO", -100.0, 11.0, account="RRSP")]
        for shel, figures in ((rrsp, (0.0, 500.0, 500.0)), (rrsp + out, (-500.0, 0.0, 0.0))):
            with self.subTest(rows=len(shel)):
                self._check(taxable, {"ZVQ.TO": 400.0}, {("2025-01-31", "ZYX.TO"): figures}, shel)


if __name__ == "__main__":
    unittest.main()
