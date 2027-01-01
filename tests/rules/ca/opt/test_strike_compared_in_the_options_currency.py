"""An assignment's delivery and the strike of an option in another currency than
the books' (CA-OPT-08; lib/strike_price; TJ-6417): the books' prices are
converted, and the strike, parsed from the option's symbol, is not. A US$5.00
delivery reads 7.00 CAD at 1.40 and is not at its strike of 5; a later US$4.00
purchase reads 5.00 at 1.25 and is.

The books keep their pairing (a mark, the quantity, the day, the strike against
the converted price). A trade at the strike is no proof of a delivery: another
trade can stand there, and the delivery be in no row of the account. So where
the strike in its own currency gives another figure it is said, never booked:
the check of assignments reads it, and the converted price beside it.

Each right figure is worked out from the events, the delivery known by
construction. Synthetic rows and rates."""
import contextlib
import io
import random
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from _planted_rates import plant
from _qa_project import gains, project, tj
from _support.engine_option_assignment import _held_cost, _run, _tx
from tax_rules import rule
from taxjson.bin.taxjson_convert_currency import process_transactions
from taxjson.engine.ca import assign_reading as AR
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.engine.readers import make_assign_underlying_resolver, pair_assign_legs
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib import strike_price as SP
from taxjson.lib import trade_stats as TS
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R

PUT, PUT4, CALL, STK = ("ZYQ250620P00005000.US", "ZYQ250620P00004000.US",
                        "ZYQ250620C00005000.US", "ZYQ.US")


def converted(rows, to="CAD", rates="1.40", country="canada"):
    """`rows` in the books' currency, at one rate or {date: rate}."""
    days = rates if isinstance(rates, dict) else {t.date: rates for t in rows}
    hist = {"USD" if to == "CAD" else "CAD": {d: Decimal(r) for d, r in days.items()}}
    return process_transactions([TaxTransaction(**t.to_dict()) for t in rows], to, hist, None,
                                country)


def named(rows):
    for n, t in enumerate(rows):
        t.id = f"r{n}"
    return rows


def pairs(rows, canada=True, reading=None):
    """{option row: [[leg, shares]]} of a book in its own order."""
    with contextlib.redirect_stderr(io.StringIO()):
        und = make_assign_underlying_resolver(rows, lambda t: t.date, quiet=True)
        got = (reading or pair_assign_legs)(rows, lambda _t: True, und, **(
            {} if reading else {"tie_pro_rata": canada}))
    return {o: sorted([leg, round(got.qty[(o, leg)], 4)] for leg in legs)
            for o, legs in got.items()}


def written(opt=PUT, premium=100, day="2025-05-05", cts=1):
    return _tx("BUYSELL", day, opt, -cts, premium / 100 / cts, premium)


def assigned(opt=PUT, day="2025-06-23", cts=1, time="16:00:00"):
    return _tx("ASSIGN", day, opt, cts, 0, 0, time=time)


def bought(qty, px, day, time="10:00:00", sym=STK, cur=None):
    return _tx("BUYSELL", day, sym, qty, px, abs(qty) * px, time=time, cur=cur)


def sold(qty, px, day, time="15:00:00", **kw):
    return bought(-qty, px, day, time, **kw)


def marked(row):
    row.action = "ASSIGN"
    return row


def books(rows, rates="1.40"):
    """(the gain of the shares sold, the check's lines) of a Canadian book."""
    rows = converted(sorted(rows, key=lambda t: (t.date, t.time)), rates=rates)
    rules = CanadaTaxRules()
    with contextlib.redirect_stderr(io.StringIO()):
        res = rules.compute_gains(rows)
        said = rules.assignment_reading_lines(rows, res, {}, "settle")
    return (round(sum(g["gain"] for g in res["transactions"]
                      if g["symbol"] in (STK, "ZYQ.TO") and g.get("gain") is not None), 2),
            " ".join(said))


class TestThePairingIsTheBooks(unittest.TestCase):

    @rule(R.CA_OPT_08)
    def test_a_delivery_dated_before_the_option_row(self):
        # 500 at 1.40 = 700; 560 with the 140 premium, where the purchase is
        # the delivery. Both are said, and the premium that is in no gain.
        rows = converted([written(), bought(100, 5, "2025-06-20"), assigned()])
        res, said = _run(CanadaTaxRules, rows)
        self.assertEqual(_held_cost(res, STK), 700.0)
        self.assertIn("1 unconsumed option-assignment adjustment(s)", said)
        lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertIn("700.00 booked, 560.00 the other way", " ".join(lines))

    @rule(R.CA_OPT_08)
    def test_a_lone_row_at_the_strike_is_no_delivery(self):
        # No other trade within weeks, and still an ordinary one: the shares
        # can be past the export's end, in another account or renamed.
        for why, day, time in (("the day itself", "2025-06-23", "09:30:00"),
                               ("the day before", "2025-06-20", "10:00:00")):
            rows = named([written(), bought(100, 5, day, time), assigned()])
            with self.subTest(why):
                self.assertEqual(pairs(converted(rows)), {})
        rows = named([bought(100, 3, "2025-05-01"), written(CALL),
                      sold(100, 5, "2025-06-20", "10:00:00"), assigned(CALL, day="2025-06-20")])
        self.assertEqual(pairs(converted(rows)), {})

    @rule(R.US_OPT_05)
    def test_the_us_engine_is_as_it_was(self):
        # A US-dollar book by the strike; a Canadian-dollar option in a US
        # project, which no check reads, by the mark, the quantity and the day.
        book = [written(), bought(100, 5, "2025-06-20"), assigned()]
        res, _said = _run(USATaxRules, converted(book, to="USD", country="usa"))
        self.assertEqual(_held_cost(res, STK), 400.0)
        opt, stk = PUT.replace(".US", ".TO"), "ZYQ.TO"
        book = named([written(opt), bought(100, 5, "2025-06-20", sym=stk), assigned(opt)])
        got = converted(book, to="USD", rates="0.70", country="usa")
        self.assertEqual(pairs(got, canada=False), {})

    @rule(R.CA_OPT_08)
    def test_the_statistics_pair_as_the_books(self):
        rows = named([written(), bought(100, 5, "2025-06-20"), assigned(),
                      sold(50, 6, "2025-07-10")])
        self.assertEqual(credited(converted(rows)), [])


class TestSaidNotBooked(unittest.TestCase):
    """The pairing is the books' own (a delivery is told by its mark, its
    quantity, its day); where the strike in its own currency gives another
    figure, the check gives both."""

    def check(self, rows, booked, other, **kw):
        gain, said = books(rows, **kw)
        self.assertEqual(gain, booked)
        if other is None:
            self.assertEqual(said, "")
        else:
            self.assertIn(f"{booked:,.2f} booked, {other:,.2f} the other way", said)
        return said

    @rule(R.CA_OPT_08)
    def test_two_assignments_of_one_strike_days_apart(self):
        # Two contracts (300) delivered in 100s on 06-19, sold on 06-20: 200 x
        # 6 - (1000 - 300) = 500 x 1.40. The third (50), of 06-20, is
        # delivered on 06-23, whole or in parts, after the sale.
        early = PUT.replace("0620", "0618")
        for parts in ((100,), (60, 40)):
            rows = [written(early, 300, cts=2), written(PUT, 50),
                    assigned(early, "2025-06-18", cts=2),
                    bought(100, 5, "2025-06-19", "09:30:00"),
                    bought(100, 5, "2025-06-19", "09:30:01"),
                    sold(200, 6, "2025-06-20", "11:00:00"), assigned(day="2025-06-20"),
                    *(bought(q, 5, "2025-06-20" if len(parts) > 1 else "2025-06-23",
                             f"16:00:0{n + 1}") for n, q in enumerate(parts))]
            with self.subTest(parts=parts):
                self.assertEqual(books(rows)[0], 700.0)
                self.assertIn("700.00 booked, 560.00 the other way", books(rows)[1])

    @rule(R.CA_OPT_08)
    def test_a_charge_in_the_price_of_the_delivery(self):
        # Delivered at 5.43 (a charge of 43), sold at 6, then 100 bought at the
        # strike: (600 - 543 + 100) x 1.40. In parts at 5.0995, then 50 bought:
        # (600 - 509.95 + 100) x 1.40.
        for parts, px, after, want in (((100,), 5.43, 100, 219.80), ((60, 40), 5.0995, 50, 266.07)):
            rows = [written(), assigned(day="2025-06-20"),
                    *(bought(q, px, "2025-06-20", f"16:00:0{n + 1}") for n, q in enumerate(parts)),
                    sold(100, 6, "2025-06-23"), bought(after, 5, "2025-06-24")]
            with self.subTest(parts=parts):
                self.check(rows, want, round(want - 140, 2))
        # A mark keeps it too.
        rows[2:4] = [marked(bought(100, 5.43, "2025-06-20", "16:00:01"))]
        self.check(rows, 219.80, 149.80)

    @rule(R.CA_OPT_08)
    def test_a_charge_in_a_delivery_before_the_option_row(self):
        # Held 100 at 4; a call bought for 40 and exercised: 50 + 50 at 5.0995
        # the day before, the 200 sold at 8 (1600 - 400 - 509.95 - 40); then
        # 100 bought at the strike and 50 of them sold at 8 (400 - 250).
        self.check([bought(100, 4, "2025-03-03"), _tx("BUYSELL", "2025-05-05", CALL, 1, 0.4, 40),
                    bought(50, 5.0995, "2025-06-19", "09:30:00"),
                    bought(50, 5.0995, "2025-06-19", "09:30:01"), sold(200, 8, "2025-06-19"),
                    bought(100, 5, "2025-06-20", "15:30:00"),
                    assigned(CALL, "2025-06-20", cts=-1), sold(50, 8, "2025-06-23")],
                   1120.07, 1148.07)

    @rule(R.CA_OPT_08)
    def test_what_the_converted_price_says_beside_another_strike(self):
        # 3 puts at 4.75 delivered in two marked 150s on 06-19; the put at 5 of
        # 06-20 delivered on 06-23, after the sale; 100 ordinary at 5 on 06-19.
        # 1.40 x (100 x 8 - (4.75 x 300 + 500 - 300) / 4) = 551.25: the reading
        # by the converted price, the one the check always had, gives it.
        other = "ZYQ250618P00004750.US"
        rows = [written(PUT, 200), written(other, 300, cts=3),
                assigned(other, "2025-06-18", cts=3), bought(100, 5, "2025-06-19"),
                marked(bought(150, 4.75, "2025-06-19", "16:00:00")),
                marked(bought(150, 4.75, "2025-06-19", "16:00:01")),
                sold(100, 8, "2025-06-20", "11:00:00"), assigned(day="2025-06-20"),
                bought(100, 5, "2025-06-23", "09:30:00")]
        gain, said = books(rows)
        self.assertNotEqual(gain, 551.25)
        self.assertIn(f"{gain:,.2f} booked, 551.25 the other way", said)

    @rule(R.CA_OPT_08)
    def test_a_round_trip_at_the_strike_before_a_later_delivery(self):
        # Bought at US$5.00 on Thursday, sold at 5.30; assigned Friday,
        # delivered on Monday: (530 - 500) x 1.40 = 42.
        self.check([written(), bought(100, 5, "2025-06-19"), sold(100, 5.3, "2025-06-19"),
                    assigned(day="2025-06-20"), bought(100, 5, "2025-06-23")], 42.0, 182.0)

    @rule(R.CA_OPT_08)
    def test_a_delivery_settled_in_canadian_dollars(self):
        # C$700 (US$5.00 at 1.40): 6 x 100 x 1.40 = 840 less 700 - 140. A
        # purchase at US$5.00 follows the sale. Marked, there is nothing to ask.
        rows = [written(), assigned(), bought(100, 7, "2025-06-23", "16:00:01", cur="CAD"),
                sold(100, 6, "2025-06-25"), bought(100, 5, "2025-06-26")]
        self.check(rows, 280.0, 140.0)
        marked(rows[2])
        self.check(rows, 280.0, None)

    @rule(R.CA_OPT_08)
    def test_parts_before_the_option_row(self):
        # 60 and 40 the day before, 100 at 5.25 after, the 200 sold, 100 bought
        # at the strike: 1540 - (500 + 525 - 100) x 1.40 = 245.
        parts = [bought(60, 5, "2025-06-19"), bought(40, 5, "2025-06-19", "10:00:01")]
        self.check([written(), *parts, assigned(day="2025-06-20"), bought(100, 5.25, "2025-06-23"),
                    sold(200, 5.5, "2025-06-24"), bought(100, 5, "2025-06-26")], 245.0, 105.0)
        # Beside 100 bought that day at US$3.5714 (C$5.00), which has the
        # premium: the same shares' cost. (600 - (357.14 + 500 - 100) / 2) x 1.40.
        self.check([written(), bought(100, 3.5714, "2025-06-19"), *parts,
                    assigned(day="2025-06-20"), sold(100, 6, "2025-06-24")], 310.0, None)

    @rule(R.CA_OPT_08)
    def test_a_later_purchase_that_converts_to_the_strike(self):
        # Assigned at US$5.00, delivered in two parts at 1.40, sold at 6;
        # US$4.00 at 1.25 reads 5.00 and has the premium: 140 booked, and
        # 840 - (700 - 140) = 280 is said.
        rates = {"2025-05-05": "1.40", "2025-06-20": "1.40", "2025-06-23": "1.40",
                 "2025-06-24": "1.25"}
        self.check([written(), assigned(day="2025-06-20"), bought(50, 5, "2025-06-23"),
                    bought(50, 5, "2025-06-23", "10:00:01"), sold(100, 6, "2025-06-23"),
                    bought(100, 4, "2025-06-24")], 140.0, 280.0, rates=rates)

    @rule(R.CA_OPT_08)
    def test_where_each_reading_gives_a_figure_of_its_own(self):
        # Delivered in two 50s before the option row, 50 sold at 6 after it. By
        # the strike 420 - (700 - 140) / 2 = 140; the books put the whole
        # premium in the sale, 210; by the converted price it is in no gain, 70.
        rows = [written(), bought(50, 5, "2025-06-20"), bought(50, 5, "2025-06-20", "10:00:01"),
                assigned(), sold(50, 6, "2025-06-24")]
        said = self.check(rows, 210.0, 140.0)
        first, third = said.split("Read a third way, by the price in the books' currency: ")
        self.assertIn("at its strike, in the option's own currency, from 3 days", first)
        self.assertIn("210.00 booked, 70.00 the other way", third)
        self.assertEqual(said.count("tjs audit"), 1)

    @rule(R.CA_OPT_08)
    def test_an_option_in_the_books_currency_is_read_as_before(self):
        # C$: the strike and the price are the books'. One reading, its words.
        opt, stk = PUT.replace(".US", ".TO"), "ZYQ.TO"
        rows = [written(opt), bought(100, 5, "2025-06-19", sym=stk),
                sold(100, 5.3, "2025-06-19", sym=stk), assigned(opt, day="2025-06-20"),
                bought(100, 5, "2025-06-23", sym=stk)]
        gain, said = books(rows)
        self.assertEqual((gain, said), (130.0, ""))
        rows[4] = bought(60, 5, "2025-06-20", "16:00:01", sym=stk)
        self.assertNotIn("own currency", books(rows)[1])


class TestListingsPooledUnderOneLine(unittest.TestCase):
    """A ticker.map TOBASE line books both listings, and their options, under
    one symbol: the strike's currency is the contract's own trades', never the
    symbol's market."""

    @rule(R.CA_OPT_08)
    def test_a_canadian_option_under_the_us_line(self):
        # The strike is C$5; delivered in parts of 70 and 30. A later purchase
        # at US$5.00 (C$7.00) is not at it.
        rows = [written(), assigned(), bought(70, 5, "2025-06-23", "16:00:01"),
                bought(30, 5, "2025-06-23", "16:00:02")]
        for t in rows:
            t.currency = "CAD"
        rows += [bought(-100, 6, "2025-06-24", cur="CAD"), bought(100, 5, "2025-06-25", cur="USD")]
        for reading in (None, AR._swept_pairs):
            self.assertEqual(pairs(converted(named(rows)), reading=reading),
                             {"r1": [["r2", 70.0], ["r3", 30.0]]})

    @rule(R.CA_OPT_08)
    def test_a_us_option_under_the_canadian_line(self):
        # The strike is US$5: C$5.00 is not at it, though the books, which read
        # the number, take it. The check says the other.
        opt, stk = PUT.replace(".US", ".TO"), "ZYQ.TO"
        rows = named([written(opt), bought(100, 5, "2025-06-19", sym=stk, cur="CAD"),
                      assigned(opt, day="2025-06-20"),
                      bought(100, 5, "2025-06-23", sym=stk, cur="USD")])
        for t in (rows[0], rows[2]):
            t.currency = "USD"
        self.assertEqual(pairs(converted(rows), reading=AR._swept_pairs), {"r2": [["r3", 100.0]]})
        rows.insert(2, sold(100, 5.3, "2025-06-19", sym=stk, cur="CAD"))
        gain, said = books(rows)
        self.assertIn(f"{gain:,.2f} booked, 30.00 the other way", said)

    def test_the_strikes_currency(self):
        opening = written()
        opening.type, opening.currency = "opening", "CAD"
        row = assigned()
        row.currency = "GBP"
        for trades, want in (([written()], "USD"), ([opening], "GBP"), ([], "GBP"),
                             ([converted([written()])[0], opening], "USD")):
            self.assertEqual(SP.StrikeCurrencies(trades).of(row), want)
        cad = written()
        cad.currency = "CAD"
        self.assertEqual(SP.StrikeCurrencies([written(), cad]).of(row), "GBP")


class TestWhatTheBooksRecord(unittest.TestCase):

    def test_the_rate_on_a_converted_share_trade(self):
        out = converted([bought(100, 5, "2025-06-20"), written(),
                         bought(100, 5, "2025-06-20", sym="ZYQ.TO")])
        self.assertEqual([t.to_dict().get("trade_rate") for t in out], [1.4, None, None])
        self.assertEqual(out[0].id, bought(100, 5, "2025-06-20").id)

    def test_a_row_converted_twice(self):
        # GBP to USD at 1.25, then USD to CAD at 1.40: C$8.75 is 5.00 again.
        t = bought(100, 5, "2025-06-20", sym="ZYQ.L", cur="GBP")
        day = {t.date: Decimal("1.25")}
        (usd,) = process_transactions([t], "USD", {"GBP": day}, None, "usa")
        (cad,) = converted([usd])
        self.assertEqual((cad.price, cad.trade_currency, cad.trade_rate), (8.75, "GBP", 1.75))
        self.assertEqual(SP.strike_price(cad.price, SP.made(cad), "GBP"), 5.0)

    def test_a_row_with_no_rate_recorded_is_read_as_it_stands(self):
        leg = SP.Made("CAD", "USD", 0.0)
        self.assertEqual(SP.strike_price(7.0, leg, "USD"), 7.0)
        self.assertEqual(SP.strike_price(7.0, SP.Made("", "", 0.0), "USD"), 7.0)

    @rule(R.CA_OPT_08)
    def test_a_split_inside_the_settlement_lag(self):
        # US$5.00 re-denominated through a 2-for-1: 2.50, the rate the row's.
        # The adjusted series' strike is 2.50: said, 700 less 140.
        opt = "ZYQ250620P00002500.US"
        rows = [written(opt), bought(100, 5, "2025-06-20"),
                _tx("SPLIT", "2025-06-21", STK, 2, 0, 0, time="00:00:00"),
                assigned(opt, cts=2)]
        rows[1].date_settle = "2025-06-23"
        rows[0].quantity = -2.0
        rows = converted(rows)
        res, _said = _run(CanadaTaxRules, rows)
        self.assertEqual(_held_cost(res, STK), 700.0)
        lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertIn("700.00 booked, 560.00 the other way", " ".join(lines))


class TestAProject(unittest.TestCase):

    def ran(self, book, rc=0):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = project(Path(tmp.name), "p", {"margin/a.tt": book}, year=2025)
        plant(root / "work" / "to_base.csv", "".join(
            f"{(date(2024, 10, 1) + timedelta(days=n)).isoformat()} 12:00:00 USD CAD 1.40 boc\n"
            for n in range(520)), cleanup=self.addCleanup)
        r = tj(root, "run", "--no-input", check=False)
        self.assertEqual(r.returncode, rc, (r.stdout + r.stderr)[-2500:])
        return root, r.stdout + r.stderr

    def check(self, root, said, booked, other):
        """The stock's gain, and every place that says the premium is in none."""
        sold = [g["gain"] for g in gains(root) if g.get("symbol") == STK and g.get("qty")]
        self.assertEqual([round(float(g), 2) for g in sold], [booked])
        flat = " ".join(said.split())
        self.assertIn(f"2025 gains {booked:,.2f} booked, {other:,.2f} the other way", flat)
        summed = tj(root, "sum", check=False).stdout
        self.assertIn("option-assignment premium in no gain", " ".join(summed.split()))
        steps = tj(root, "checklist", "--run", "--all", check=False).stdout
        self.assertIn("add the delivery rows", " ".join(steps.split()))

    @rule(R.CA_OPT_08)
    def test_an_ordinary_trade_at_the_strike_and_the_delivery_in_no_row(self):
        # The put is assigned on the last day of the year's export and its
        # shares post in January's. (21 - 20) x 100 x 1.40 = 140 on the day's
        # own round trip, or on one of the days before: the 280 premium is the
        # January shares'.
        opt = "ZYQ251231P00020000.US"
        for bought_on, sold_on in (("2025-12-31", "2025-12-31"), ("2025-12-29", "2025-12-30")):
            with self.subTest(bought=bought_on):
                root, said = self.ran(
                    f"BUYSELL 2025-11-03 10:00:00 {opt} -1 USD 2 200 0\n"
                    f"BUYSELL {bought_on} 10:00:00 {STK} 100 USD 20 2000 0\n"
                    f"BUYSELL {sold_on} 15:00:00 {STK} -100 USD 21 2100 0\n"
                    f"ASSIGN 2025-12-31 16:00:00 {opt} 1 USD 0 0 0\n")
                self.check(root, said, 140.0, 420.0)

    @rule(R.CA_OPT_08)
    def test_an_ordinary_sale_at_the_strike_and_the_call_delivered_later(self):
        # 200 held at US$10; 100 sold at 20 that morning: 1,000 x 1.40. The
        # call's 280 is the January delivery's.
        opt = "ZYQ251231C00020000.US"
        root, said = self.ran(
            f"BUYSELL 2025-02-03 10:00:00 {STK} 200 USD 10 2000 0\n"
            f"BUYSELL 2025-11-03 10:00:00 {opt} -1 USD 2 200 0\n"
            f"BUYSELL 2025-12-31 10:00:00 {STK} -100 USD 20 2000 0\n"
            f"ASSIGN 2025-12-31 16:00:00 {opt} 1 USD 0 0 0\n")
        self.check(root, said, 1400.0, 1680.0)

    @rule(R.CA_OPT_08)
    def test_both_readings_said_where_the_strike_does_not_tell(self):
        root, said = self.ran(
            f"BUYSELL 2025-05-05 10:00:00 {PUT} -1 USD 1 100 0\n"
            f"BUYSELL 2025-06-19 10:00:00 {STK} 100 USD 5 500 0\n"
            f"BUYSELL 2025-06-19 15:00:00 {STK} -100 USD 5.30 530 0\n"
            f"ASSIGN 2025-06-20 16:00:00 {PUT} 1 USD 0 0 0\n"
            f"BUYSELL 2025-06-23 10:00:00 {STK} 100 USD 5 500 0\n")
        sold = [g["gain"] for g in gains(root) if g.get("symbol") == STK and g.get("qty")]
        self.assertEqual([round(float(g), 2) for g in sold], [42.0])
        self.assertIn("2025 gains 42.00 booked, 182.00 the other way", " ".join(said.split()))


def credited(rows):
    """The share rows the statistics' own pairing puts a premium in."""
    dicts = [t.to_dict() for t in rows]
    credits = TS.written_option_trades(dicts, date_of=lambda r: r["date"])["credits"]
    return sorted(TS.credits_by_sale(dicts, credits, fifo=False))


class TestRandomBooks(unittest.TestCase):
    """One to three puts or calls assigned about 06-20: delivered on the day,
    days before or after, in parts, in part or not at all, marked or plain,
    among trades of the week, one of which converts to a strike."""

    DAYS = [f"2025-06-{d:02d}" for d in (17, 18, 19, 20, 23, 24, 25, 26)]

    def book(self, rng):
        right = rng.choice("PC")
        sign = 1 if right == "P" else -1
        rates = {d: f"{rng.uniform(1.25, 1.45):.4f}" for d in self.DAYS + ["2025-05-05"]}
        rows = [bought(900, 3, "2025-05-05")]
        strikes = [rng.choice((4, 5, 6)) for _ in range(rng.randint(1, 3))]
        for n, k in enumerate(strikes):
            opt = f"ZYQ25{('0620', '0718', '0815')[n]}{right}{k * 1000:08d}.US"
            day = rng.randint(3, 5)
            rows += [written(opt, 100 + 10 * n), assigned(opt, self.DAYS[day])]
            for part in rng.choice(((100,), (100,), (40, 60), (50,), ())):
                leg = bought(sign * part, k, self.DAYS[day + rng.randint(-2, 2)],
                             rng.choice(("10:00:00", "16:00:00", "16:30:00")))
                leg.action = rng.choice(("BUYSELL", "BUYSELL", "BUYSELL", "ASSIGN"))
                rows.append(leg)
        for _ in range(rng.randint(0, 2)):
            day = rng.choice(self.DAYS)
            rows.append(bought(sign * rng.choice((40, 100)), round(
                rng.choice(strikes) / float(rates[day]), 4), day, "11:00:00"))
        return named(sorted(rows, key=lambda t: (t.date, t.time))), rates

    @rule(R.CA_OPT_08)
    def test_a_pairing_never_moves(self):
        # With no rate recorded the strike is compared as it always was.
        rng, apart = random.Random(6417), 0
        for n in range(300):
            native, rates = self.book(rng)
            cad = converted(native, rates=rates)
            bare = [TaxTransaction(**{**t.to_dict(), "trade_rate": 0.0}) for t in cad]
            for t, was in zip(bare, cad):
                t.id = was.id
            with self.subTest(book=n):
                for canada in (True, False):
                    self.assertEqual(pairs(cad, canada=canada), pairs(bare, canada=canada))
                # The check's two readings: by the strike, as the book in its
                # own currency reads; by the converted price, as it always did.
                self.assertEqual(pairs(cad, reading=AR._swept_pairs),
                                 pairs(native, reading=AR._swept_pairs))
                booked = pairs(cad, reading=lambda *a: AR._swept_pairs(*a, as_booked=True))
                self.assertEqual(booked, pairs(bare, reading=AR._swept_pairs))
                apart += booked != pairs(cad, reading=AR._swept_pairs)
        self.assertGreater(apart, 50)


if __name__ == "__main__":
    unittest.main()
