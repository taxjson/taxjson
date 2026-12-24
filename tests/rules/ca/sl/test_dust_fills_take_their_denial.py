"""A superficial-loss denial is placed on every replacement that backs it,
down to the holding's own zero: coin fills of a billionth of a unit or
less, and a share rest of a millionth (backlog TJ-5997)."""
import contextlib
import io
import os
import unittest
from unittest import mock

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def setUpModule():
    # Crypto UTC stamps need a named zone: the parsers outside a project
    # read TAXJSON_LOCAL_TZ.
    os.environ["TAXJSON_LOCAL_TZ"] = "America/Toronto"


def _coin(d, t, q, net, account="wallet"):
    return TaxTransaction(action="BUYSELL", date=d, date_settle=d, time=t,
                          symbol="ZZC", account=account, currency="CAD",
                          quantity=q, price=net / abs(q), net_amount=net)


class TestDustFillsTakeTheirDenial(unittest.TestCase):
    """TJ-5997 (the owner's ruling): the denial's units are allocated with
    the pool's own zero (pool_qty_eps), as the denial counts them. A coin
    bought back in two fills of 1e-9 units, the least a parser books, was
    counted by the denial (0.10 of a 50.00 loss) and taken by no
    allocation, whose zero was a fixed 1e-9: the later sale's gain kept
    the 0.10, so the split book read -49.80 and the one-fill book -49.90.
    Every denied amount now lands on a replacement, or the run stops."""

    HEAD = [("2025-01-06", "10:00:00", 0.000001, 100.00),
            ("2025-04-01", "10:00:00", -0.000001, 50.00)]
    TAIL = [("2025-07-10", "10:00:00", -0.000000002, 0.20)]

    def _gains(self, rebuy):
        rows = [_coin(*r) for r in self.HEAD + rebuy + self.TAIL]
        with contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(rows, [])
        return (round(res["summary"]["total_gain"], 2),
                round(res["summary"]["total_disallowed"], 2))

    @rule(R.CA_SL_13, R.CA_SL_09)
    def test_one_fill_or_dust_fills_one_gain(self):
        one = self._gains([("2025-04-02", "10:00:00", 0.000000002, 0.10)])
        self.assertEqual(one, (-49.9, 0.1))
        for n in (2, 4):
            fills = [("2025-04-02", f"10:00:0{i}", 0.000000002 / n, 0.10 / n)
                     for i in range(n)]
            self.assertEqual(self._gains(fills), one, n)

    @rule(R.CA_SL_09)
    def test_a_denial_on_no_replacement_stops_the_run(self):
        from taxjson.engine.ca import denial
        rebuy = [("2025-04-02", "10:00:00", 0.000000002, 0.10)]
        with mock.patch.object(denial, "_sl_sale_alloc", return_value=[]):
            with self.assertRaises(ValueError) as cm:
                self._gains(rebuy)
        self.assertIn("ZZC: the superficial loss of the 2025-04-01 sale "
                      "settling 2025-04-01 (wallet) denies 0.10 but its "
                      "replacements take 0.00", str(cm.exception))
        self.assertIn("This is a bug in taxjson", str(cm.exception))

    @rule(R.CA_SL_09)
    def test_a_rest_under_the_zero_goes_to_the_last_replacement(self):
        # 1.000001 shares sold at a loss of 10000.015, all of it denied:
        # the first rebuy takes 1 unit and the millionth left is at the
        # share pool's zero (1e-6). It was placed on none, and the run
        # stopped on the check; it goes to the last replacement taken
        # (2 units held, cost 180000.02, gain 0). A coin's zero is far
        # under the millionth: the second rebuy takes it (the control).
        for sym, acct in (("ZZS.TO", "margin"), ("ZZC", "wallet")):
            rows = [TaxTransaction(action="BUYSELL", date=d, date_settle=d,
                                   time="10:00:00", symbol=sym, account=acct,
                                   currency="CAD", quantity=q, price=p,
                                   net_amount=round(abs(q) * p, 2))
                    for d, q, p in (("2024-06-03", 1.000001, 100000.0),
                                    ("2025-03-25", 1.0, 80000.0),
                                    ("2025-04-01", -1.000001, 80000.0),
                                    ("2025-04-10", 1.0, 80000.0))]
            with self.subTest(symbol=sym), \
                    contextlib.redirect_stderr(io.StringIO()):
                res = CanadaTaxRules().compute_gains(rows, [])
                (inv,) = res["inventory"]
                self.assertEqual((round(inv["qty"], 6), round(inv["total_cost"], 2),
                                  round(res["summary"]["total_gain"], 2),
                                  round(res["summary"]["total_disallowed"], 2)),
                                 (2.0, 180000.02, 0.0, 10000.02))

    @staticmethod
    def _rest_book():
        """(taxable rows, RRSP rows): 1.0000005 shares sold at a loss of
        20000 a share, all denied. The taxable 0.6 of 04-05 and the RRSP's
        0.4 of 04-10 take 1 unit and leave half a millionth (0.01 of the
        denial), under the share pool's zero; the taxable 1 unit of 04-15
        comes next in CA-SL-10's order."""
        def row(d, q, acct):
            p = 100000.0 if d < "2025" else 80000.0
            return TaxTransaction(action="BUYSELL", date=d, date_settle=d,
                                  time="10:00:00", symbol="ZZS.TO", account=acct,
                                  currency="CAD", quantity=q, price=p,
                                  net_amount=round(abs(q) * p, 2))
        return ([row("2024-06-03", 1.0000005, "margin"),
                 row("2025-04-01", -1.0000005, "margin"),
                 row("2025-04-05", 0.6, "margin"), row("2025-04-15", 1.0, "margin")],
                [row("2025-04-10", 0.4, "rrsp")])

    def _rest_figures(self, res):
        (inv,) = res["inventory"]
        (sale,) = [e for e in res["transactions"] if "proceeds" in e]
        return (round(inv["qty"], 6), round(inv["total_cost"], 2),
                round(sale["disallowed_amount"], 2),
                round(sale["permanently_disallowed"], 2))

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_the_rest_goes_to_the_next_replacement_in_order(self):
        # The taxable 1 unit of 04-15 takes the rest, as it did with a
        # zero of 1e-9: its ACB gets the 0.01 (12000 + 0.01 added to the
        # taxable units), and the RRSP's 8000 alone is lost for good.
        with contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(*self._rest_book())
        self.assertEqual(self._rest_figures(res), (1.6, 140000.01, 20000.01, 8000.0))

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_with_no_later_replacement_the_last_one_taken_has_the_rest(self):
        # The 04-15 buy can take nothing (made so here): the RRSP's 0.4,
        # taken last, has the rest, and 8000.01 is lost for good.
        from taxjson.engine.ca import denial
        real = denial._sl_avail_native
        with mock.patch.object(denial, "_sl_avail_native",
                               lambda t, **k: 0.0 if t.date == "2025-04-15"
                               else real(t, **k)), \
                contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(*self._rest_book())
        self.assertEqual(self._rest_figures(res), (1.6, 140000.0, 20000.01, 8000.01))

    @rule(R.CA_SL_09)
    def test_a_rest_over_the_zero_still_stops_the_run(self):
        # Only a rest at or under the zero is given to the last
        # replacement: replacements that cannot take more are a bug the
        # check names, never a denial moved onto one of them.
        from taxjson.engine.ca import denial
        real = denial._sl_avail_native
        with mock.patch.object(denial, "_sl_avail_native",
                               lambda *a, **k: min(real(*a, **k), 0.25)):
            with self.assertRaises(ValueError) as cm, \
                    contextlib.redirect_stderr(io.StringIO()):
                CanadaTaxRules().compute_gains(*self._rest_book())
        self.assertIn("This is a bug in taxjson", str(cm.exception))


class TestTheCountTakesTheAllocationsZero(unittest.TestCase):
    """A purchase counts toward a denial above both zeros: the one its
    units are allocated with, the pool's own for the units sold, and the
    pool's own for its own units (backlog TJ-6048). 1000 coins sold at a
    loss of 5.00 each: the sale's zero is 1e-8 units. A fill under it was
    counted, and taken by no allocation unless as a rest: fills under it
    adding to more than it were placed on none. No cent moves (it needs a
    loss of hundreds of millions)."""

    @staticmethod
    def _gains(rebuy):
        rows = [_coin("2025-01-06", "10:00:00", 1000, -10000.0),
                _coin("2025-04-01", "10:00:00", -1000, 5000.0)]
        rows += [_coin(*r) for r in rebuy]
        with contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(rows, [])
        return res["summary"]["total_gain"], res["summary"]["total_disallowed"]

    @rule(R.CA_SL_13, R.CA_SL_09)
    def test_fills_under_the_zero_deny_nothing(self):
        # Three fills of 8e-9 units, 2.4e-8 together: it read a denial of
        # 1.2e-7 on no replacement (a gain of -4999.99999988).
        fills = [("2025-04-02", f"10:00:0{i}", 8e-9, -4e-8) for i in range(3)]
        self.assertEqual(self._gains(fills), (-5000.0, 0))

    @rule(R.CA_SL_13, R.CA_SL_09)
    def test_beside_a_rebuy_the_fill_under_the_zero_is_not_counted(self):
        # One coin bought back and a fill of 5e-9: 5.00 denied (it read
        # 5.000000025: the fill counted, and took its part as the rest).
        rebuy = [("2025-04-02", "10:00:00", 1.0, -5.0),
                 ("2025-04-02", "10:00:01", 5e-9, -2.5e-8)]
        self.assertEqual(self._gains(rebuy), (-4995.0, 5.0))

    @rule(R.CA_SL_13)
    def test_a_fill_over_the_zero_counts(self):
        _gain, denied = self._gains([("2025-04-02", "10:00:00", 2e-8, -1e-7)])
        self.assertAlmostEqual(denied, 1e-7, places=12)

    @staticmethod
    def _spouse(rows, spouse):
        with contextlib.redirect_stderr(io.StringIO()):
            return CanadaTaxRules().compute_gains(
                rows, [], [_coin(*r, account="spouse") for r in spouse])

    @rule(R.CA_SL_07, R.CA_SL_13)
    def test_a_covers_float_noise_is_no_purchase_beside_a_small_sale(self):
        # A spouse's coin short of 10039.9 and 20039.8 covered by 30079.7:
        # the cover opens 3.6e-12 units of float arithmetic. Beside a sale
        # of 0.04 (its zero 4e-13) it counted as a purchase with the sale's
        # zero alone: 1.8e-10 denied, a DISALLOW row on the cover. Above
        # the cover's own zero too, it acquires nothing (CA-SL-07).
        a, b, c = 10039.9, 20039.8, 30079.7
        res = self._spouse(
            [_coin("2025-01-06", "10:00:00", 10, -1000.0),
             _coin("2025-04-01", "10:00:00", -0.04, 2.0)],
            [("2025-03-03", "10:00:00", -a, a * 60),
             ("2025-03-03", "10:00:01", -b, b * 60),
             ("2025-04-02", "10:00:00", c, -c * 50)])
        self.assertEqual((res["summary"]["total_gain"],
                          res["summary"]["total_disallowed"], res["wash_sales"]),
                         (-2.0, 0, []))

    @rule(R.CA_SL_07)
    def test_the_window_calls_a_cover_under_the_zero_a_cover(self):
        # A spouse's short of 0.5 coin covered by 0.500000005 inside the
        # window of 1000 sold (one coin rebought, 5.00 denied): the cover
        # opens 5e-9, under the sale's zero, so the count leaves it out
        # and the window says so ("cover", where it said "candidate").
        res = self._spouse(
            [_coin("2025-01-06", "10:00:00", 1000, -10000.0),
             _coin("2025-04-01", "10:00:00", -1000, 5000.0),
             _coin("2025-04-02", "10:00:00", 1.0, -5.0)],
            [("2025-03-03", "10:00:00", -0.5, 3.0),
             ("2025-04-02", "11:00:00", 0.5 + 5e-9, -(0.5 + 5e-9) * 5)])
        self.assertEqual(res["summary"]["total_disallowed"], 5.0)
        (window,) = [e["wash_window"] for e in res["transactions"]
                     if e.get("wash_window")]
        self.assertEqual([(r["account"], r["role"]) for r in window["transactions"]
                          if r["date"] == "2025-04-02"],
                         [("wallet", "trigger"), ("spouse", "cover")])


if __name__ == '__main__':
    unittest.main()
