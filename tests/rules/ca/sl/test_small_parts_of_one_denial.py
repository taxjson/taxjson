"""A superficial-loss denial is the same however the sale is split into
fills: the pool's zero is tested once, on the sale's denied units, and each
fill of the sale denies its share (backlog TJ-6101). Every replacement takes
its part of the denial however small, refused only as the float noise of what
bounds it: after a split, small replacement fills take it as one fill of
their units would, holders that each keep a part at or under the zero take
their own parts, and small fills beside a large replacement take theirs
(TJ-6102). Made-up rows."""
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


def _row(d, q, p, *, sym="ZZQ.TO", acct="margin", t="09:30:00"):
    return TaxTransaction(action="BUYSELL", date=d, date_settle=d, time=t,
                          symbol=sym, account=acct, currency="CAD",
                          quantity=q, price=p,
                          net_amount=round(abs(q) * p, 10) * (1 if q < 0 else -1))


def _split(d, ratio, *, sym="ZZQ.TO", acct="margin"):
    return TaxTransaction(action="SPLIT", date=d, date_settle=d, time="00:00:00",
                          symbol=sym, account=acct, currency="CAD",
                          quantity=ratio, price=0.0, net_amount=0.0)


def _gains(rows, sheltered=()):
    with contextlib.redirect_stderr(io.StringIO()):
        return CanadaTaxRules().compute_gains(list(rows), list(sheltered))


def _figures(res):
    """(denied, the holding's cost, lost for good), to the cent."""
    (inv,) = res["inventory"]
    sales = [e for e in res["transactions"] if "proceeds" in e]
    return (round(res["summary"]["total_disallowed"], 2),
            round(inv["total_cost"], 2),
            round(sum(e.get("permanently_disallowed") or 0 for e in sales), 2))


class TestTheFillsOfASaleShareOneZero(unittest.TestCase):
    """2 ZZQ.TO bought at 100000 and sold at 50000, 0.000002 bought back
    the next day: 0.000002 of the units sold are denied (0.10), over the
    share pool's zero of a millionth. Sold as two fills of 1 (one sale,
    CA-SL-08), each fill's share was 0.000001, at the zero, and the sale
    denied nothing (the holding's cost 0.10 where 0.20)."""

    HEAD = [_row("2024-10-01", 2, 100000.0)]

    def _sale(self, fills, rebuy=0.000002, later=()):
        sells = [_row("2025-02-03", -q, 50000.0, t=f"1{i}:00:00")
                 for i, q in enumerate(fills)]
        return _gains(self.HEAD + sells + [_row("2025-02-04", rebuy, 50000.0)]
                      + list(later))

    @rule(R.CA_SL_08, R.CA_SL_09)
    def test_one_row_or_fills_deny_the_same(self):
        self.assertEqual(_figures(self._sale([2])), (0.1, 0.2, 0))
        for fills in ([1, 1], [0.5] * 4, [1.5, 0.5]):
            with self.subTest(fills=fills):
                res = self._sale(fills)
                self.assertEqual(_figures(res), (0.1, 0.2, 0))
                # Each fill denies its units' share of the sale's denial.
                self.assertEqual([round(e["disallowed_amount"], 4)
                                  for e in res["transactions"] if "proceeds" in e],
                                 [round(0.05 * q, 4) for q in fills])

    @rule(R.CA_SL_08)
    def test_a_sale_whose_denied_units_are_at_the_zero_denies_nothing(self):
        # 0.000001 bought back, at the zero: no purchase counts; 0.000002
        # bought back and 0.0000015 sold again by day 30: 0.0000005 held,
        # the sale's denied units under the zero. In one row or in fills.
        down = [_row("2025-02-10", -0.0000015, 50000.0)]
        for fills in ([2], [1, 1]):
            with self.subTest(fills=fills):
                self.assertEqual(_figures(self._sale(fills, rebuy=0.000001)),
                                 (0, 0.05, 0))
                self.assertEqual(_figures(self._sale(fills, later=down)),
                                 (0, 0.03, 0))

    @rule(R.CA_SL_08, R.CA_SL_13)
    def test_a_coin_sale_in_fills_denies_as_one_row(self):
        # A coin's zero is relative to the units sold (1e-8 for 1000): the
        # fills of 500 deny their shares of 1.5e-8 as the one row does.
        def coins(fills):
            rows = [_row("2025-01-06", 1000, 10.0, sym="ZZC", acct="wallet")]
            rows += [_row("2025-04-01", -q, 5.0, sym="ZZC", acct="wallet",
                          t=f"1{i}:00:00") for i, q in enumerate(fills)]
            rows += [_row("2025-04-02", 1.5e-8, 5.0, sym="ZZC", acct="wallet")]
            res = _gains(rows)
            return res["summary"]["total_disallowed"], res["inventory"][0]["total_cost"]
        one = coins([1000])
        self.assertAlmostEqual(one[0], 7.5e-8, places=15)
        for got, want in zip(coins([500, 500]), one):
            self.assertAlmostEqual(got, want, places=15)


class TestSmallFillsAfterASplitTakeTheDenial(unittest.TestCase):
    """2 ZZQ.TO sold at a loss of 50000 each on 02-03, a 10-for-1 split on
    02-04, 0.00002 bought back on 02-05: 0.000002 of the units sold denied
    (0.10). In one fill the replacement took it; in ten fills of 0.000002
    each took 0.0000002 of the units sold, under the sale's zero, and the
    run stopped ("denies 0.10 but its replacements take 0.00")."""

    BOOK = [_row("2024-10-01", 2, 100000.0), _row("2025-02-03", -2, 50000.0),
            _split("2025-02-04", 10)]

    @staticmethod
    def _fills(n, units, acct="margin", hour=10):
        return [_row("2025-02-05", units / n, 5000.0, acct=acct,
                     t=f"{hour}:0{i}:00") for i in range(n)]

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_one_fill_or_ten_take_the_same_denial(self):
        for n in (1, 10):
            with self.subTest(fills=n):
                self.assertEqual(_figures(_gains(self.BOOK + self._fills(n, 0.00002))),
                                 (0.1, 0.2, 0))

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_a_registered_accounts_fills_take_their_part_for_good(self):
        # 0.000014 bought in the taxable account, then 0.000006 in an RRSP
        # (which books the split too): 0.07 is added to the taxable units,
        # 0.03 lost for good, in one fill each or in five each. The taxable
        # fills leave the RRSP's 0.0000006 of the units sold, under the
        # sale's zero: it is the RRSP's fills', not a rest for the last
        # taxable one.
        for n in (1, 5):
            with self.subTest(fills=n):
                res = _gains(self.BOOK + self._fills(n, 0.000014),
                             [_split("2025-02-04", 10, acct="rrsp")]
                             + self._fills(n, 0.000006, acct="rrsp", hour=11))
                self.assertEqual(_figures(res), (0.1, 0.14, 0.03))

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_after_a_reverse_split_a_replacement_takes_a_rest(self):
        # 2.000005 sold at a loss of 50000 each, 2 bought back before a
        # 1-for-10 split and 1 after it: the second takes the 0.000005
        # left, 0.0000005 of its own units (under their zero) but over the
        # zero of the units sold (100000.25 denied, all of it added).
        res = _gains([_row("2024-10-01", 2.000005, 100000.0),
                      _row("2025-02-03", -2.000005, 50000.0),
                      _row("2025-02-04", 2, 50000.0), _split("2025-02-05", 0.1),
                      _row("2025-02-06", 1, 500000.0)])
        self.assertEqual(_figures(res), (100000.25, 700000.25, 0))

    @rule(R.CA_SL_09, R.CA_SL_13)
    def test_a_coins_fills_after_a_split_take_the_denial(self):
        # 1000 coins sold at a loss of 5.00 each (the sale's zero 1e-8), a
        # 10-for-1 split, 1.5e-7 bought back: 7.5e-8 denied. Ten fills of
        # 1.5e-8 took 1.5e-9 of the units sold each, under the zero, and
        # the holding's cost kept none of the denial.
        def holding(n):
            rows = [_row("2025-01-06", 1000, 10.0, sym="ZZC", acct="wallet"),
                    _row("2025-04-01", -1000, 5.0, sym="ZZC", acct="wallet"),
                    _split("2025-04-02", 10, sym="ZZC", acct="wallet")]
            rows += [_row("2025-04-03", 1.5e-7 / n, 0.5, sym="ZZC", acct="wallet",
                          t=f"10:0{i}:00") for i in range(n)]
            res = _gains(rows)
            return res["summary"]["total_disallowed"], res["inventory"][0]["total_cost"]
        one = holding(1)
        self.assertAlmostEqual(one[1], 1.5e-7, places=15)
        for got, want in zip(holding(10), one):
            self.assertAlmostEqual(got, want, places=15)

    @rule(R.CA_SL_09, R.CA_SL_13)
    def test_a_coins_fills_of_a_few_quadrillionths_take_the_denial(self):
        # 0.0000358023 coins sold at a loss of 5e13 each (the zero the
        # floor of 1e-15 units), a 10-for-1 split, 1.4e-14 bought back:
        # 1.4e-15 of the units sold denied (0.07). Each of three fills
        # takes 4.7e-16 of the units sold, under the floor and far above
        # float noise.
        def figures(n):
            rows = [_row("2024-10-04", 0.0000358023, 1e14, sym="ZZC", acct="wallet"),
                    _row("2025-03-03", -0.0000358023, 5e13, sym="ZZC", acct="wallet"),
                    _split("2025-03-04", 10, sym="ZZC", acct="wallet")]
            rows += [_row("2025-03-05", 1.4e-14 / n, 5e12, sym="ZZC", acct="wallet",
                          t=f"10:0{i}:00") for i in range(n)]
            return _figures(_gains(rows))
        for n in (1, 3):
            with self.subTest(fills=n):
                self.assertEqual(figures(n), (0.07, 0.14, 0))


class TestHoldersAtTheZeroTakeTheirParts(unittest.TestCase):
    """2 ZZQ.TO bought at 100000 and sold at 50000 on 02-03. The taxable
    account and an RRSP each buy 0.000002 back the next day and sell
    0.0000012 on 02-10, keeping 0.0000008 each: 0.0000016 of the units sold
    are denied (0.08), over the zero, each holder's part under it. 0.04 is
    added to the taxable units, 0.04 is lost for good. The allocation took a
    part above the zero only: the sale in one row or two fills stopped the
    run ("denies 0.08 but its replacements take 0.00"), and in twenty fills
    it denied 0.08 placed on neither."""

    HEAD = [_row("2024-10-01", 2, 100000.0)]

    @staticmethod
    def _sale(n):
        return [_row("2025-02-03", -2 / n, 50000.0, t=f"10:00:{i:02d}")
                for i in range(n)]

    @staticmethod
    def _kept(acct, hour):
        return [_row("2025-02-04", 0.000002, 50000.0, acct=acct, t=f"{hour}:00:00"),
                _row("2025-02-10", -0.0000012, 50000.0, acct=acct, t=f"{hour}:00:00")]

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_each_holder_takes_its_part_in_one_row_or_fills(self):
        for n in (1, 2, 8, 20):
            with self.subTest(fills=n):
                res = _gains(self.HEAD + self._sale(n) + self._kept("margin", 10),
                             self._kept("rrsp", 11))
                self.assertEqual(_figures(res), (0.08, 0.08, 0.04))

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_two_registered_parts_beside_a_taxable_replacement(self):
        # 0.000014 bought back in the taxable account, an RRSP and a TFSA
        # keep 0.0000008 each: 0.78 denied, 0.70 added, 0.08 lost for good.
        # Their 0.08 was placed on neither: the run stopped, and in forty
        # fills it was said nowhere.
        for n in (1, 2, 4, 40):
            with self.subTest(fills=n):
                res = _gains(self.HEAD + self._sale(n)
                             + [_row("2025-02-04", 0.000014, 50000.0, t="10:00:00")],
                             self._kept("rrsp", 11) + self._kept("tfsa", 12))
                self.assertEqual(_figures(res), (0.78, 1.4, 0.08))

    @rule(R.CA_SL_09, R.CA_SL_13)
    def test_a_coins_holders_each_under_the_zero(self):
        # 1000 coins sold at a loss of 5.00 each (the sale's zero 1e-8
        # units); the taxable account and an RRSP each buy 1.5e-8 back and
        # sell 7e-9, keeping 8e-9: 8e-8 denied, 4e-8 added to the taxable
        # units. It was placed on none (backlog TJ-6064).
        def kept(acct, hour):
            return [_row("2025-04-02", 1.5e-8, 5.0, sym="ZZC", acct=acct, t=f"{hour}:00:00"),
                    _row("2025-04-10", -7e-9, 5.0, sym="ZZC", acct=acct, t=f"{hour}:00:00")]
        res = _gains([_row("2025-01-06", 1000, 10.0, sym="ZZC", acct="wallet"),
                      _row("2025-04-01", -1000, 5.0, sym="ZZC", acct="wallet")]
                     + kept("wallet", 10), kept("rrsp", 11))
        (wash,) = res["wash_sales"]
        self.assertAlmostEqual(wash["disallowed_amount"], 8e-8, places=15)
        self.assertAlmostEqual(sum(a["amount"] for a in wash["adjusts"]), 4e-8, places=15)
        self.assertAlmostEqual(res["inventory"][0]["total_cost"], 8e-8, places=15)

    @rule(R.CA_SL_09, R.CA_SL_10, R.CA_SL_13)
    def test_small_fills_beside_a_large_replacement_take_their_part(self):
        # 50 coins bought, ten fills of 5e-11 twelve days before the sale,
        # a 1-for-10 consolidation, 2.5 sold at a loss of 2000 each and
        # 1.25 bought two days after, all kept: 1.25 and 5e-11 of the units
        # sold denied. Each small fill is 5e-12 of the units sold, under the
        # float noise of the units denied (1.25e-11), not of its own: the
        # fills took none of the 0.0000001 they backed (backlog TJ-6102;
        # with 250000 sold at a loss of 20000 each, the run stopped).
        rows = ([_row("2024-10-04", 50, 400.0, sym="ZZC", acct="wallet")]
                + [_row("2025-02-19", 5e-11, 200.0, sym="ZZC", acct="wallet",
                        t=f"10:00:{i:02d}") for i in range(10)]
                + [_split("2025-03-02", 0.1, sym="ZZC", acct="wallet"),
                   _row("2025-03-03", -2.5, 2000.0, sym="ZZC", acct="wallet"),
                   _row("2025-03-05", 1.25, 2000.0, sym="ZZC", acct="wallet")])
        (wash,) = _gains(rows)["wash_sales"]
        adds = {}
        for a in wash["adjusts"]:
            adds[a["date"]] = adds.get(a["date"], 0.0) + a["amount"]
        # The small fills' part is added on the sale's day (CA-SL-08).
        self.assertAlmostEqual(adds.get("2025-03-03", 0.0), 1e-7, places=12)
        self.assertAlmostEqual(sum(adds.values()), wash["disallowed_amount"], places=9)
        self.assertAlmostEqual(wash["disallowed_amount"], 2500.0000001, places=7)

    @rule(R.CA_SL_09, R.CA_SL_10)
    def test_a_holders_rest_under_the_noise_of_its_units_is_taken(self):
        # 1e6 shares sold at a loss of `loss` each; the taxable account buys
        # back 5e5 less 0.000005, then 0.000005, and sells 0.0000001 again;
        # an RRSP buys 1 share. The taxable holder's 5e5 less 0.0000001
        # shares take their part of the denial, the RRSP's share is lost for
        # good. The second replacement's 0.0000049 shares, a rest under
        # 1e-11 of its holder's units, were refused as their noise: placed
        # on none (0.0049 at a loss of 1000 a share), and at 2000 a share
        # the run stopped (backlog TJ-6102).
        for loss in (1000.0, 2000.0):
            with self.subTest(loss=loss):
                rows = [_row("2024-10-01", 1e6, 2 * loss),
                        _row("2025-02-03", -1e6, loss),
                        _row("2025-02-04", 5e5 - 5e-6, loss, t="10:00:00"),
                        _row("2025-02-05", 5e-6, loss, t="10:00:00"),
                        _row("2025-02-12", -1e-7, loss, t="10:00:00")]
                res = _gains(rows, [_row("2025-02-06", 1, loss, acct="rrsp", t="09:00:00")])
                (wash,) = res["wash_sales"]
                added = sum(a["amount"] for a in wash["adjusts"])
                lost = sum(e.get("permanently_disallowed") or 0
                           for e in res["transactions"] if "proceeds" in e)
                self.assertAlmostEqual(lost, loss, places=4)
                self.assertAlmostEqual(added, (5e5 - 1e-7) * loss, delta=1e-4)
                self.assertAlmostEqual(wash["disallowed_amount"], added + lost, delta=1e-4)

    @rule(R.CA_SL_09)
    def test_a_part_each_fill_leaves_on_none_stops_the_run(self):
        # Made so: the allocation places half of the denial. Each of the
        # twenty fills of 0.1 leaves 0.0025 on none, under half a cent; the
        # sale leaves 0.05, and the run stops.
        from taxjson.engine.ca import denial
        real = denial._sl_sale_alloc
        rows = (self.HEAD + self._sale(20)
                + [_row("2025-02-04", 0.000002, 50000.0, t="10:00:00")])
        with mock.patch.object(denial, "_sl_sale_alloc",
                               lambda **k: [(t, u / 2) for t, u in real(**k)]):
            with self.assertRaises(ValueError) as cm:
                _gains(rows)
        self.assertIn("This is a bug in taxjson", str(cm.exception))


if __name__ == '__main__':
    unittest.main()
