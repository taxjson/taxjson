"""A basis increase that posts while nothing is held waits for the next
purchase (CA-ACB-13), as a denied loss's addition does (CA-SL-19): a short
sold meanwhile takes none of it. It joined the short's proceeds, and the
cover booked the amount as a gain (backlog TJ-6414). The short's books, by
hand: 10 bought at 10 and sold at 12 is 20.00; 10 sold short at 20 and
covered at 18 is 20.00, whatever amount waits; the purchase that takes the
50.00 has it in its cost, once.

Made-up tickers; amounts under 1,000."""
import io
import unittest
from contextlib import redirect_stderr
from decimal import Decimal

from taxjson.engine.by_country import get_tax_rules
from taxjson.engine.ca.pool import AcbPool
from taxjson.model.transaction import TaxTransaction
from tax_rules import rule
from taxjson.rules import ids as R

Z = "ZYQ.TO"


def _t(day, qty, price, symbol=Z, account="margin", **kw):
    return TaxTransaction(action="BUYSELL", date=day, time="10:00:00", date_settle=day, symbol=symbol,
                          quantity=qty, net_amount=(-1 if qty > 0 else 1) * abs(qty) * price,
                          currency="CAD", account=account, **kw)


def _adj(day, amount, symbol=Z, account="margin"):
    return TaxTransaction(action="ADJUST", date=day, time="10:00:00", date_settle=day, symbol=symbol,
                          quantity=0.0, net_amount=amount, currency="CAD", account=account)


def _split(day, new, ratio=1.0, symbol=Z):
    return TaxTransaction(action="SPLIT", date=day, time="09:00:00", date_settle=day, symbol=symbol,
                          symbol_new=new, quantity=ratio, net_amount=0.0, currency="CAD",
                          account="margin")


def _ca(book):
    """(the gains by day, the inventory, what the engine says)."""
    err = io.StringIO()
    with redirect_stderr(err):
        r = get_tax_rules("canada").compute_gains(book)
    gains = [(g["date"], round(float(g["gain"]), 2)) for g in r["transactions"] if "gain" in g]
    held = [(i["symbol"], i["qty"], round(float(i["total_cost"]), 2)) for i in r["inventory"]]
    return gains, held, err.getvalue()


def _sold_then(*later, amount=50.0):
    return [_t("2025-01-06", 10, 10), _t("2025-02-06", -10, 12), _adj("2025-03-03", amount), *later]


SHORT = _t("2025-04-01", -10, 20)
SOLD = ("2025-02-06", 20.0)


class TestTheAmountIsNotTheShorts(unittest.TestCase):
    @rule(R.CA_ACB_13)
    def test_the_cover_books_the_shorts_own_gain(self):
        gains, held, said = _ca(_sold_then(SHORT, _t("2025-05-01", 10, 18)))
        self.assertEqual(gains, [SOLD, ("2025-05-01", 20.0)])
        self.assertEqual(held, [])
        # Still in no cost: said, as before the short.
        self.assertIn(f"warning: conservation: {Z} pool is EMPTY but carries 50.00 of stranded", said)

    @rule(R.CA_ACB_13)
    def test_the_next_purchase_takes_it(self):
        for later, want in (
                # 15 bought: 10 cover, 5 open at 90 + 50, sold for 150
                ([_t("2025-05-01", 15, 18), _t("2025-07-01", -5, 30)],
                 [("2025-05-01", 20.0), ("2025-07-01", 10.0)]),
                # covered flat, then 10 bought at 150 + 50, sold for 250
                ([_t("2025-05-01", 10, 18), _t("2025-06-02", 10, 15), _t("2025-09-02", -10, 25)],
                 [("2025-05-01", 20.0), ("2025-09-02", 50.0)]),
                # a second amount while flat again: 100 + 70, sold for 200
                ([_t("2025-05-01", 10, 18), _adj("2025-05-05", 20.0), _t("2025-06-02", -10, 20),
                  _t("2025-06-10", 10, 18), _t("2025-08-01", 10, 10), _t("2025-09-15", -10, 20)],
                 [("2025-05-01", 20.0), ("2025-06-10", 20.0), ("2025-09-15", 30.0)]),
                # the short followed through a rename
                ([_split("2025-04-10", "ZYR.TO"), _t("2025-05-01", 15, 18, "ZYR.TO"),
                  _t("2025-07-01", -5, 30, "ZYR.TO")],
                 [("2025-05-01", 20.0), ("2025-07-01", 10.0)])):
            with self.subTest(later=len(later)):
                gains, held, said = _ca(_sold_then(SHORT, *later))
                self.assertEqual(gains, [SOLD] + want)
                self.assertEqual(held, [])
                self.assertNotIn("conservation", said)

    @rule(R.CA_ACB_13)
    def test_across_the_year_end(self):
        gains, held, _said = _ca([
            _t("2024-01-08", 10, 10), _t("2024-02-06", -10, 12), _adj("2024-03-04", 50.0),
            _t("2024-04-01", -10, 20), _t("2025-05-01", 10, 18), _t("2026-06-02", 10, 15)])
        self.assertEqual(gains, [("2024-02-06", 20.0), ("2025-05-01", 20.0)])
        self.assertEqual(held, [(Z, 10.0, 200.0)])

    @rule(R.CA_ACB_13)
    def test_a_short_still_open_holds_its_proceeds_and_the_amount_is_said(self):
        gains, held, said = _ca(_sold_then(SHORT))
        self.assertEqual(gains, [SOLD])
        self.assertEqual(held, [(Z, -10.0, -200.0)])
        self.assertIn(f"warning: conservation: {Z} pool is SHORT and carries 50.00 of stranded "
                      f"basis", said)

    @rule(R.CA_ACB_13, R.CA_SL_19)
    def test_beside_a_denied_loss_that_waits(self):
        # 10 bought at 20, sold at 12: 80.00 denied (20 bought inside the
        # window, 10 held after it). The short at 11 is covered at 10: 10.00.
        # The 10 left cost 100 + 50 + 80 and sell for 300.
        gains, _held, _said = _ca([
            _t("2025-01-06", 10, 20), _t("2025-02-06", -10, 12), _adj("2025-02-10", 50.0),
            _t("2025-02-12", -10, 11), _t("2025-02-14", 20, 10), _t("2025-07-01", -10, 30)])
        self.assertEqual(gains[1:], [("2025-02-14", 10.0), ("2025-07-01", 70.0)])

    @rule(R.CA_ACB_14)
    def test_an_adjust_on_the_open_short_is_still_the_shorts(self):
        # The short seller's payment of 5.00: 200 - 5 - 180.
        gains, _held, _said = _ca([SHORT, _adj("2025-04-15", 5.0), _t("2025-05-01", 10, 18)])
        self.assertEqual(gains, [("2025-05-01", 15.0)])


class TestThePoolsOperations(unittest.TestCase):
    """Units leave a flat pool short by an own move or a journal too."""

    def _flat(self):
        pool = AcbPool.new("CAD")
        pool.add_cost(50)
        return pool

    def test_units_that_leave_it_short_leave_the_amount_aside(self):
        for how in (lambda p: p.move_in(-10.0, "2025-04-01"),
                    lambda p: p.move_beyond(-10.0, "2025-04-01", restart=True)):
            pool = self._flat()
            how(pool)
            self.assertEqual((pool.qty, pool.total_cost, pool.pending_cost), (-10.0, 0, Decimal(50)))
            pool.move_in(15.0, "2025-05-01")
            self.assertEqual((pool.qty, pool.total_cost, pool.pending_cost), (5.0, Decimal(50), 0))

    def test_units_that_join_it_long_take_it_at_once(self):
        pool = self._flat()
        pool.move_in(10.0, "2025-04-01")
        self.assertEqual((pool.total_cost, pool.pending_cost), (Decimal(50), 0))

    def test_a_rename_brings_a_short_onto_it(self):
        short, flat = AcbPool.new("CAD"), self._flat()
        short.open(-10.0, -200, date="2025-04-01", settle="2025-04-01")
        flat.merge(short, "ZYP.TO", Z)
        self.assertEqual((flat.qty, flat.total_cost, flat.pending_cost),
                         (-10.0, Decimal(-200), Decimal(50)))
        flat.move_in(10.0, "2025-05-01")
        flat.add_cost(200)
        flat.drain(1e-6)
        self.assertEqual((flat.qty, flat.total_cost, flat.pending_cost), (0.0, Decimal(50), 0))


if __name__ == "__main__":
    unittest.main()
