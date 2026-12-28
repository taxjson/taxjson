"""A superficial loss's addition placed where the pool is short: a short is an
obligation, not property held at day 30 (CA-SL-07), so the addition waits on
the pool, as on a flat one, and joins the first row that leaves it long
(CA-SL-19, the owner's ruling on TJ-4258); it no longer lowers the short's
entry proceeds, which gave the denied loss to the short's cover (backlog
TJ-4411, the walk's `a2-1596-wash-short-pool-sign` branch).

The branch is reached only where the pool is brought long by a row that is not
one of its purchases and sales: an account's own view of a move in from
another of your taxable accounts (its pool's cost unknown there), or, in the
engine, a balance-only transfer in. Filed books never reach it: a sale past
the holding is covered by a purchase, which the addition lands after
(`_sl_landing_row`, TJ-2711).

The book: 100 bought at 20, 50 bought 02-25 (the replacement) at 10, 250
sold on 03-03 at 10 (the 150 held at a loss of 1000, 100 sold short), 200
moved in 03-20 (held at day 30: 100); 50 of the 150 denied, 333.33.

Made-up tickers, accounts and amounts.
"""
import contextlib
import io
import unittest

import _engine
from _tripwire import Tripwire
from tax_rules import rule
from taxjson.rules import ids as R

SYM = "XXQ.TO"
MARK = "a2-1596-wash-short-pool-sign"


def _tx(d, q, net, action="BUYSELL", **kw):
    from taxjson.model.transaction import TaxTransaction
    return TaxTransaction(action=action, date=d, date_settle=d, time="10:00:00", symbol=SYM,
                          quantity=float(q), price=abs(net / q), net_amount=float(net),
                          currency="CAD", account="margin", **kw)


def _book(move_in):
    return [_tx("2025-01-02", 100, 2000), _tx("2025-02-25", 50, 500),
            _tx("2025-03-03", -250, 2500), move_in]


def _run(book):
    """(result, the marked branch ran?)."""
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.lib import once
    tw = Tripwire(_engine.file_with(MARK), MARK)
    with tw, once.own_process(), contextlib.redirect_stderr(io.StringIO()):
        res = CanadaTaxRules().compute_gains(book)
    return res, tw.ran(MARK)


def _sales(res):
    """(date, gain, denied) of each record; the 2026 sale's cost."""
    return [(e["date"], round(e["gain"], 2), round(e.get("disallowed_amount") or 0.0, 2))
            + ((round(e["cost"], 2),) if e["date"] == "2026-01-15" else ())
            for e in res["transactions"] if "gain" in e]


class TestTheAdditionWaitsForTheLongPosition(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_SL_19)
    def test_the_cover_keeps_its_own_gain(self):
        # Moved in as a balance-only transfer (the walk moves no units), the
        # short covered by the 06-10 purchase of 200, the 100 it leaves long
        # sold in 2026. Before: the short's proceeds 666.67, the cover a
        # loss of 333.33 denied again (onto the 100 it opened), 666.67
        # denied in all.
        res, ran = _run(_book(_tx("2025-03-20", 200, 2000, action="TRANSFER"))
                        + [_tx("2025-06-10", 200, 2000), _tx("2026-01-15", -100, 1500)])
        self.assertTrue(ran, "the addition did not reach a short pool")
        self.assertEqual(_sales(res), [("2025-03-03", -666.67, 333.33),
                                       ("2025-06-10", 0.0, 0.0),
                                       ("2026-01-15", 166.67, 0.0, 1333.33)])
        self.assertAlmostEqual(res["summary"]["total_disallowed"], 333.33, places=2)

    @rule(R.CA_SL_07, R.CA_SL_19, R.CA_ACB_OWN_MOVE)
    def test_an_own_move_in_takes_it(self):
        # margin's own view of 200 moved in from cash: the pool long by 100 at
        # the short's proceeds and the addition (1333.33; before, the
        # proceeds less the addition, 666.67), its sale of unknown cost here.
        from taxjson.model.transaction import TaxTransaction
        move = TaxTransaction(action="TRANSFER", type="lot_move", date="2025-03-20",
                              date_settle="2025-03-20", time="10:00:00", symbol=SYM,
                              quantity=200.0, price=0.0, net_amount=0.0, currency="CAD",
                              account="margin", description="own-account move #1: cash -> margin")
        res, ran = _run(_book(move) + [_tx("2026-01-15", -100, 1500)])
        self.assertTrue(ran, "the addition did not reach a short pool")
        sale = [e for e in res["transactions"] if e["date"] == "2026-01-15"]
        self.assertEqual([(round(e["cost"], 2), e.get("tainted")) for e in sale], [(1333.33, True)])


if __name__ == "__main__":
    unittest.main()
