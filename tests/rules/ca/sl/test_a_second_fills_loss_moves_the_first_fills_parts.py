"""A sale in two fills whose second fill becomes a loss on a later pass (backlog
TJ-6409). An earlier loss's denied amount raises the cost of the shares sold, so a
fill sold at a small gain is a loss once it is in. The sale's denied units are then
shared over both fills, and with them each fill's part of every replacement: the
part a registered account took, denied for good, and the part added to the cost of
the shares held. The first fill's denied amount can come out as it was, and it was
then left with the parts of the pass before.

The oracle is the same sale with the cost paid at the start: 250 bought at 11 in
place of an earlier loss of 250 whose denial adds 1 to each of 250 bought at 10.

Made-up tickers, accounts and amounts.
"""
import contextlib
import io
import unittest

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _row(day, qty, price, account="A", time="10:00:00"):
    return TaxTransaction(action="BUYSELL", date=day, date_settle=day, time=time, symbol="ZYQ.TO", account=account,
                          currency="CAD", quantity=qty, price=price, net_amount=abs(qty) * price)


def _gains(rows, shel):
    with contextlib.redirect_stderr(io.StringIO()):
        return CanadaTaxRules().compute_gains(rows, sheltered_transactions=shel)


def _figures(r):
    """(each 01-31 fill's (units, gain, denied, denied for good), {symbol: cost held})."""
    return ([tuple(round(float(g[k]), 2) for k in ("qty", "gain", "disallowed_amount", "permanently_disallowed"))
             for g in r["transactions"] if g["date"] == "2025-01-31"],
            [(i["qty"], round(float(i["total_cost"]), 2)) for i in r["inventory"]])


def _both(fills, registered, later=()):
    """The book's result and the oracle's: `fills` of the 01-31 sale and `later`
    taxable purchases, `registered` [(day, units, account)]."""
    out = []
    for first in ([_row("2024-11-20", 50.0, 15.0), _row("2025-01-02", -50.0, 10.0), _row("2025-01-03", 250.0, 10.0)],
                  [_row("2025-01-03", 250.0, 11.0)]):
        rows = first + [_row("2025-01-31", -q, px, time=f"1{i}:00:00") for i, (q, px) in enumerate(fills)]
        rows += [_row(d, q, 10.0) for d, q in later]
        out.append(_gains(rows, [_row(d, q, 10.0, a) for d, q, a in registered]))
    return out


class TestPartsOfAFillFollowTheSale(unittest.TestCase):
    @rule(R.CA_SL_08, R.CA_SL_09, R.CA_SL_10)
    def test_the_registered_part_of_the_first_fill(self):
        # Cost 11. 200 sold, 150 held at day 30 (the RRSP's 100, bought after, then the
        # 50 left): 75 of each fill denied, 50 on the RRSP and 25 on the 50. First fill:
        # 4 a share, 300 denied, 200 for good; second: 0.50, 37.50 and 25. The 50 cost
        # 550 + 100 + 12.50.
        r, control = _both([(100.0, 7.0), (100.0, 10.5)], [("2025-02-03", 100.0, "RRSP")])
        want = ([(100.0, -100.0, 300.0, 200.0), (100.0, -12.5, 37.5, 25.0)], [(50.0, 662.5)])
        self.assertEqual(_figures(r), want)
        self.assertEqual(_figures(control), want)
        # The loss's window says the units denied as they ended, not the first pass's 100.
        self.assertEqual([w["disallowed_qty"] for w in r["wash_sales"]], [50.0, 75.0, 75.0])

    @rule(R.CA_SL_08, R.CA_SL_09, R.CA_SL_10)
    def test_every_split_of_the_sale_and_of_its_replacements(self):
        two, three = [(100.0, 7.0), (100.0, 10.5)], [(80.0, 7.0), (60.0, 10.5), (60.0, 10.8)]
        rrsp, tfsa = ("2025-02-03", 100.0, "RRSP"), ("2025-02-05", 40.0, "TFSA")
        for name, fills, registered, later in (
                ("no registered account", two, [], []),
                ("three fills", three, [rrsp], []),
                ("the gain first", two[::-1], [rrsp], []),
                ("two registered accounts", two, [("2025-02-03", 60.0, "RRSP"), tfsa], []),
                ("a registered purchase before the sale", two, [("2025-01-20", 100.0, "RRSP")], []),
                ("a registered purchase of a few", two, [("2025-02-03", 30.0, "RRSP")], []),
                ("more bought than sold", two, [rrsp, tfsa], [("2025-02-10", 200.0)]),
                ("a taxable purchase between them", three, [rrsp, tfsa], [("2025-02-04", 30.0)]),
                ("a fill that stays a gain", [(100.0, 7.0), (50.0, 10.5), (50.0, 14.0)], [rrsp], [])):
            with self.subTest(name):
                r, control = _both(fills, registered, later)
                self.assertEqual(_figures(r), _figures(control))
                self.assertTrue(r["summary"]["wash_solver_converged"])
                self.assertLess(r["summary"]["wash_solver_iterations"], 6)


if __name__ == "__main__":
    unittest.main()
