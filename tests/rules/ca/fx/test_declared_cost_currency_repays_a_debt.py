"""Currency held outside the books and brought in with `cost=` to an account
that owes that currency repays the debt with currency you held (CA-FX-07): it
is disposed of at the day's value, a currency gain or loss against its
declared cost (inside the $200 exemption of s.39(1.1)), and the debt is
settled at that value, a gain or loss of its own that counts in full
(s.39(2)). The declared cost stood in for the day's value: one gain on the
debt (TJ-6524). The control, the same money moved from a second book of the
project, is the oracle. Synthetic amounts."""
import random
import unittest

from _support.fx_cash_build import build, tt
from tax_rules import rule
from taxjson.rules import ids as R

B, CLOSE0 = "b/manual", "CASHBAL 2025-12-31 USD 0"


def split(doc, cur="USD"):
    s = doc["per_currency"][cur]
    return s["gain"], s["debt_gain"]


def reportable(doc, country="canada"):
    from taxjson.bin.taxjson_fx_cash import v2_verdict
    return v2_verdict(doc, country)["reportable"]


class TestADeclaredCostRepaysADebt(unittest.TestCase):

    @rule(R.CA_FX_07)
    def test_two_realisations(self):
        # 200 owed at 260, repaid at 1.50 with 200 that cost 240: 60 on the
        # currency (nil within the 200), 40 lost on the debt. It was 20 on
        # the debt, reported in full.
        doc = build([tt("CASHOPEN 2025-01-01 USD -200 260"),
                     tt("CASHMOVE 2025-03-03 USD 200 cost=240"), tt(CLOSE0)], rate=1.5)
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual(split(doc), (60.0, -40.0))
        self.assertEqual((doc["net_gain"], reportable(doc)), (20.0, -40.0))
        self.assertEqual(doc["pools_year_end"], {})
        self.assertEqual([(e["rate"], e["gain"]) for e in doc["events"]], [(1.5, 60.0)])

    def test_the_us_net_is_the_same(self):
        # A US project reports the net, which no split between the two moves.
        us = build([tt("CASHOPEN 2025-01-01 USD -200 260"),
                    tt("CASHMOVE 2025-03-03 USD 200 cost=240"), tt(CLOSE0)], rate=1.5,
                   country="usa")
        self.assertEqual(reportable(us, "usa"), 20.0)

    @rule(R.CA_FX_07)
    def test_more_than_the_debt(self):
        # 300 at 360 against 200 owed: 200 repay it, 100 stay at 120.
        doc = build([tt("CASHOPEN 2025-01-01 USD -200 260"),
                     tt("CASHMOVE 2025-03-03 USD 300 cost=360"),
                     tt("CASHBAL 2025-12-31 USD 100")], rate=1.5)
        self.assertEqual(split(doc), (60.0, -40.0))
        self.assertEqual(doc["pools_year_end"]["USD"]["acb"], 120.0)

    @rule(R.CA_FX_07)
    def test_less_than_the_debt(self):
        # 50 at 60 against 200 owed at 1.30: 15 and -10, 150 still owed.
        doc = build([tt("CASHOPEN 2025-01-01 USD -200 260"),
                     tt("CASHMOVE 2025-03-03 USD 50 cost=60"),
                     tt("CASHBAL 2025-12-31 USD -150")], rate=1.5)
        self.assertEqual(split(doc), (15.0, -10.0))

    @rule(R.CA_FX_07)
    def test_with_no_debt_the_declared_cost_alone(self):
        # Nothing disposed of: no rate asked for.
        doc = build([tt("CASHOPEN 2025-01-01 USD 0 0"),
                     tt("CASHMOVE 2025-03-03 USD 200 cost=240"),
                     tt("CASHBAL 2025-12-31 USD 200")], rate=lambda c, d: None)
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual((split(doc), doc["events"]), ((0.0, 0.0), []))
        self.assertEqual(doc["pools_year_end"]["USD"]["acb"], 240.0)

    @rule(R.CA_FX_07)
    def test_a_day_with_no_rate_is_said_and_no_figure_given(self):
        # The declared cost never stands in for the value of the day.
        doc = build([tt("CASHOPEN 2025-01-01 USD -200 260"),
                     tt("CASHMOVE 2025-03-03 USD 200 cost=240"), tt(CLOSE0)],
                    rate=lambda c, d: None)
        self.assertNotEqual(doc["status"], "computed")
        self.assertEqual([(p["kind"], p["date"]) for p in doc["problems"]],
                         [("rate", "2025-03-03")])
        self.assertIn("no USD rate on file for 2025-03-03", doc["problems"][0]["text"])

    @rule(R.CA_FX_07)
    def test_a_proceeds_or_spot_declaration_is_as_it_was(self):
        # `spot`: the units cost the day's value, so the debt's is the only gain.
        doc = build([tt("CASHOPEN 2025-01-01 USD -200 260"),
                     tt("CASHMOVE 2025-03-03 USD 200 spot"), tt(CLOSE0)], rate=1.5)
        self.assertEqual(split(doc), (0.0, -40.0))


class TestTheSameMoneyFromASecondBook(unittest.TestCase):
    """The control: the units held in another book of the project at the
    declared cost and moved in, `own`, on that day."""

    @rule(R.CA_FX_07)
    def test_random_books_agree_with_the_control(self):
        rng = random.Random(6524)
        for n in range(150):
            owe, cost_owed = rng.randint(1, 400), rng.randint(1, 600)
            here, cost_here = rng.choice([(0, 0), (rng.randint(1, 300), rng.randint(1, 400))])
            units, cost = rng.randint(1, 500), rng.randint(0, 700)
            r = rng.choice([1.1, 1.25, 1.4, 1.5])
            left = units - owe
            end = [tt(f"CASHBAL 2025-12-31 USD {left}"),
                   tt(f"CASHOPEN 2025-01-01 USD -{owe} {cost_owed}")]
            other = "a/questrade:cccc"
            held = [tt(f"CASHOPEN 2025-01-01 USD {here} {cost_here}", other),
                    tt(f"CASHBAL 2025-12-31 USD {here}", other)] if here else []
            got = build(end + held + [tt(f"CASHMOVE 2025-03-03 USD {units} cost={cost}")], rate=r)
            want = build(end + held + [
                tt("CASHMOVE 2025-03-03 USD %d own" % units),
                tt(f"CASHOPEN 2025-01-01 USD {units} {cost}", B),
                tt(f"CASHMOVE 2025-03-03 USD -{units} own", B),
                tt("CASHBAL 2025-12-31 USD 0", B)], rate=r)
            with self.subTest(n=n, owe=owe, units=units, here=here):
                self.assertEqual(got["status"], "computed", got["problems"])
                self.assertEqual(want["status"], "computed", want["problems"])
                self.assertEqual(split(got), split(want))
                self.assertEqual(got["pools_year_end"], want["pools_year_end"])
                # By hand: one pool of the units held and brought in.
                rep, pooled = min(units, owe), (cost_here + cost) / (here + units)
                self.assertAlmostEqual(split(got)[0], rep * (r - pooled), delta=0.006)
                self.assertAlmostEqual(split(got)[1], rep * (cost_owed / owe - r), delta=0.006)


if __name__ == "__main__":
    unittest.main()
