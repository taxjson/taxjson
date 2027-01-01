"""A Coinbase Convert with a stablecoin side is read one way by the sale (or
purchase), the peg test and the cash event (backlog TJ-6461).

The row prints a Subtotal, a fee and their Total. In one export the
stablecoins received are the Subtotal, in another the Subtotal less the fee
(spent: the Total, or the Subtotal). The sale held to one reading, the peg
test to the other: proceeds a fee short of the dollars the cash ledger got,
and a fee over 2% said as a de-peg. The stablecoin quantity in the Notes is
what changed hands and tells which amount it is, where the row's own price
does not say the other; where the row cannot tell, the figure stays and the
parse says so once. Figures by hand: 97.5 USDC
received is 97.50 of proceeds, 100 USDC spent a cost of 100.00. All data
synthetic.
"""
import unittest

from _support.cb_exports import NEW, OLD, cb_row, export, parse_exports
from tax_rules import rule
from taxjson.rules import ids as R

NO_FEE = tuple(c for c in OLD if c != "fee")
UNCLEAR = "do not show whether the stablecoins in the Notes are before or after the fee"


def _conv(asset, qty, sub, fee, total, notes, cur="USD", price=None):
    return cb_row("aa-1", "2025-06-02 15:00:00", "Convert", asset, qty, sub, fee, total,
                  "Converted " + notes, cur, price)


@rule(R.CA_CRYPTO_02)
class TestOneReading(unittest.TestCase):

    def check(self, row, net, cash, *, peg="", unclear=False, rate=None, cols=NEW):
        got = parse_exports({"cb.csv": export([row], cols)}, rate=rate)
        self.assertEqual(got.code, 0, got.err)
        (leg,), (ev,) = got.rows, got.cash
        self.assertAlmostEqual(leg["net_amount"], net, 6)
        self.assertEqual(ev["amount"], cash)
        gross = leg["net_amount"] + (leg["fee"] if leg["quantity"] < 0 else -leg["fee"])
        self.assertAlmostEqual(leg["gross_amount"], gross, 6)
        self.assertAlmostEqual(leg["price"] * abs(leg["quantity"]), gross, 6)
        self.assertEqual("traded at" in got.err, bool(peg), got.err)
        self.assertIn(peg, got.err)
        self.assertEqual(got.err.count(UNCLEAR), int(unclear), got.err)

    def test_received_the_subtotal(self):
        self.check(_conv("ZYQ", "1", "97.50", "2.50", "100.00", "1 ZYQ to 97.5 USDC",
                         price="100.00"), 97.50, 97.5)

    def test_received_the_subtotal_less_the_fee(self):
        self.check(_conv("ZYQ", "-0.1", "300", "9", "309", "0.1 ZYQ to 291 USDC"), 291.0, 291.0)

    def test_spent_the_total(self):
        self.check(_conv("USDC", "100", "97.50", "2.50", "100.00", "100 USDC to 0.975 ZYQ",
                         price="1.00"), 100.0, -100.0)

    def test_spent_the_subtotal(self):
        self.check(_conv("USDC", "-200", "200", "5", "205", "200 USDC to 0.08 ZYQ"), 200.0, -200.0)

    def test_the_asset_column_may_name_either_side(self):
        self.check(_conv("USDC", "97.5", "97.50", "2.50", "100.00", "1 ZYQ to 97.5 USDC",
                         price="1.00"), 97.50, 97.5)
        self.check(_conv("ZYQ", "0.975", "97.50", "2.50", "100.00", "100 USDC to 0.975 ZYQ",
                         price="100.00"), 100.0, -100.0)

    def test_in_canadian_dollars_with_the_days_rate_and_without(self):
        # 97.5 USDC at 1.35 is 131.625; the coin given was worth 135.00.
        total = _conv("ZYQ", "1", "131.625", "3.375", "135.00", "1 ZYQ to 97.5 USDC", "CAD", "135.00")
        subtotal = _conv("ZYQ", "1", "135.00", "3.375", "138.375", "1 ZYQ to 97.5 USDC", "CAD",
                         "135.00")
        for rate in (1.35, 1.352):
            self.check(total, 131.625, 97.5, rate=rate)
            self.check(subtotal, 131.625, 97.5, rate=rate)
        # Without a rate the price alone would tell, and the second row
        # reads the same had its Notes given 100 USDC.
        self.check(total, 128.25, 97.5, unclear=True)
        self.check(subtotal, 131.625, 97.5, unclear=True)

    def test_a_price_that_makes_the_subtotal_never_overrules_the_notes(self):
        # The Notes give the Subtotal itself. The row's price says the
        # Subtotal less the fee: today's figure (the Subtotal where the
        # export has no fee column), said.
        coin = ("ZYQ", "-0.1", "4050.00", "40.50", "4090.50")
        cad = _conv(*coin, "0.1 ZYQ to 3000 USDC", "CAD", "40500")
        self.check(cad, 4050.0, 3000.0, unclear=True, rate=1.35, cols=NO_FEE)
        self.check(cad, 4009.5, 3000.0, unclear=True, rate=1.35)
        # The same row, its Notes less the fee: both say one amount.
        self.check(_conv(*coin, "0.1 ZYQ to 2970 USDC", "CAD", "40500"), 4009.5, 2970.0, rate=1.35)
        self.check(_conv("ZYQ", "0.10354044", "447.00", "0.45", "447.45",
                         "0.10354044 ZYQ to 447 USDC", price="4317.15"),
                   447.0, 447.0, unclear=True, cols=NO_FEE)
        self.check(_conv("ZYQ", "1", "5000.00", "5.00", "5005.00",
                         "1 ZYQ to 5000 USDC", price="5000.00"), 4995.0, 5000.0, unclear=True)
        self.check(_conv("ZYQ", "-0.1", "300.00", "3.00", "303.00", "0.1 ZYQ to 300 USDC",
                         price="3000"), 297.0, 300.0, unclear=True)
        self.check(_conv("ZYQ", "1", "97.50", "2.50", "100.00", "1 ZYQ to 97.5 USDC",
                         price="97.50"), 95.0, 97.5, unclear=True)

    def test_a_fee_inside_the_rates_doubt_is_not_told_by_the_price(self):
        # 429.10 USDC at 1.35 is 579.29; the day's true rate, 1.3515, makes
        # them the Subtotal. A fee of 0.60 is less than a rate is sure of.
        self.check(_conv("ZYQ", "0.1", "579.93", "0.60", "580.53", "0.1 ZYQ to 429.1 USDC", "CAD",
                         "5799.30"), 579.93, 429.1, unclear=True, rate=1.35, cols=NO_FEE)

    def test_a_stablecoin_a_little_off_its_peg(self):
        self.check(_conv("ZYQ", "0.63915171", "39.18", "0.19", "39.37",
                         "0.63915171 ZYQ to 39.018635 USDT", price="61.28774"), 38.99, 39.018635)

    def test_a_small_fee_told_by_the_cent_and_one_that_is_not(self):
        self.check(_conv("ZYQ", "1", "99.75", "0.25", "100.00", "1 ZYQ to 99.75 USDC",
                         price="100.00"), 99.75, 99.75)
        # 99.77 units between 99.60 and 99.85, and no price of the coin.
        self.check(_conv("ZYQ", "1", "99.85", "0.25", "100.10", "1 ZYQ to 99.77 USDC", price=""),
                   99.60, 99.77, unclear=True)

    def test_a_canadian_row_that_tells_nothing_keeps_its_figure(self):
        self.check(_conv("ZYQ", "1", "131.60", "0.70", "132.30", "1 ZYQ to 97.2 USDC", "CAD", ""),
                   130.90, 97.2, unclear=True, rate=1.35)

    def test_the_days_rate_against_the_rows_own_price_tells_nothing(self):
        # The row's price says one amount and a US dollar a unit the other: a
        # rate, or a peg, off by about the fee. The figure stays, and is said.
        self.check(_conv("ZYQ", "0.00252872", "249.75", "1.00", "250.75",
                         "0.00252872 ZYQ to 250 USDT", price="98765.38"),
                   248.75, 250.0, unclear=True)
        self.check(_conv("USDC", "250", "332.07", "4.95", "337.02",
                         "250 USDC to 0.00244363 ZYQ", "CAD", "1.33"),
                   337.02, -250.0, unclear=True, rate=1.35)
        # An export with no fee column: the coin's price makes the Total.
        row = _conv("ZYQ", "0.02349469", "137.73", "2.08", "139.81",
                    "0.02349469 ZYQ to 100 USDT", "CAD", "5950.71")
        self.check(row, 137.73, 100.0, unclear=True, rate=1.35, cols=NO_FEE)

    def test_a_price_printed_to_the_cent(self):
        # 100 x 1.34 is nearer to the Subtotal, 100 x 1.35 to the Total.
        for price, unclear in (("1.34", True), ("1.35", False)):
            self.check(_conv("USDC", "100", "132.90", "2.40", "135.30", "100 USDC to 1 ZYQ", "CAD",
                             price), 135.30, -100.0, unclear=unclear, rate=1.35)
        self.check(_conv("USDC", "100", "134.73", "2.02", "136.75", "100 USDC to 1 ZYQ", "CAD",
                         "1.35"), 134.73, -100.0, rate=1.35)

    def test_a_real_de_peg_is_said_and_so_is_the_doubt(self):
        # Off the peg the units fit neither amount: today's figure, said.
        for price in ("97.50", ""):
            self.check(_conv("ZYQ", "1", "95.00", "2.50", "97.50", "1 ZYQ to 100 USDC",
                             price=price), 92.5, 100.0, peg="USDC traded at 0.9500", unclear=True)
        self.check(_conv("USDC", "100", "88.00", "2.00", "90.00", "100 USDC to 1 ZYQ",
                         price="0.88"), 90.0, -100.0, peg="USDC traded at 0.9000", unclear=True)

    def test_said_once_a_file(self):
        rows = [dict(_conv("ZYQ", "1", "131.60", "0.70", "132.30", "1 ZYQ to 97.2 USDC", "CAD",
                           ""), id=f"aa-{n}") for n in range(3)]
        got = parse_exports({"cb.csv": export(rows)}, rate=1.35)
        self.assertEqual(got.err.count(UNCLEAR), 1)
        self.assertIn("3 Convert row(s) with a stablecoin (line 2, 3, 4)", got.err)
        self.assertIn("(2.10 CAD in all)", got.err)

    def test_one_stablecoin_into_another(self):
        got = parse_exports({"cb.csv": export([_conv(
            "USDC", "100", "97.50", "2.50", "100.00", "100 USDC to 97.5 USDT", price="1.00")])})
        self.assertEqual((got.rows, got.cash), ([], []))
        self.assertNotIn("ATTENTION", got.err)


@rule(R.US_CRYPTO_02)
class TestPropertyModeIsUnchanged(unittest.TestCase):

    def test_both_legs_at_the_subtotal(self):
        got = parse_exports({"cb.csv": export([_conv(
            "ZYQ", "1", "97.50", "2.50", "100.00", "1 ZYQ to 97.5 USDC", price="100.00")])},
            country="usa")
        self.assertEqual(sorted((t["symbol"], t["gross_amount"]) for t in got.rows),
                         [("USDC", 97.5), ("ZYQ", 97.5)])


if __name__ == "__main__":
    unittest.main()
