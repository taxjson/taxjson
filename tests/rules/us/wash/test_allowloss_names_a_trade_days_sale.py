"""US: an ALLOWLOSS line names a trade day's sell-down as one sale,
whatever day each fill settles (the owner's decision on backlog TJ-6045,
option (1): as before TJ-5995). The US engine passes its own grouping to
the plan (engine/us/prepare.py `_us_override_sales`).

Since TJ-5995 such fills were separate sales for naming a line in a US
project too, and fills of one trade day settling 2025-02-07, 2025-02-10
and 2025-02-07, in that clock order, were a dead end: the two 02-07 fills
are not adjacent, so they were two sales with the same dates and units,
and no line named either; the line written before, the trade date with
the whole sale's units, was unmatched.

A line's `settled=` (TJ-6063) only narrows what it names in the US: the
line's date is the trade date only, and a sale whose fills settle on
different days is not named by any `settled=`.

A line is read by its trade day's sell-down only: one written for v5.0.0,
dated a fill's settlement date or giving one fill's units, names the sale
its date and units name now (another sale, or none). A line that names no
sale but touches one gives that sale's own line, never another day's, and
lists only disposals with a loss, never a purchase; a fill under the
walk's units neither splits a sale nor joins one.

Made-up rows only: XYZ.US in account margin, invented prices.
"""
import contextlib
import io
import json
import tempfile
import unittest

from tax_rules import rule
from tax_rules.dual import cli, projects_both, tx
from taxjson.lib import loss_overrides as LO
from taxjson.rules import ids as R

WHERE = "inputs/margin/x.tt:1"
_US_SALE = ("in the US a sale is the account's sell-down of one trade day, whatever "
            "day each fill settles: tax-logic US-WASH-25")


def _dead_end():
    """150 XYZ.US bought in 2024 at 10.00; 50 sold at 8.00, 7.00 and 6.00
    on 2025-02-06 (09:30, 10:00, 11:00) settling 02-07, 02-10 and 02-07;
    150 bought back on 02-20 at 5.00, inside every window: the losses of
    100.00, 150.00 and 200.00 are each disallowed in full."""
    return [tx("BUYSELL", "2024-10-01", "XYZ.US", 150, -1500),
            tx("BUYSELL", "2025-02-06", "XYZ.US", -50, 400, settle="2025-02-07",
               time="09:30:00"),
            tx("BUYSELL", "2025-02-06", "XYZ.US", -50, 350, settle="2025-02-10",
               time="10:00:00"),
            tx("BUYSELL", "2025-02-06", "XYZ.US", -50, 300, settle="2025-02-07",
               time="11:00:00"),
            tx("BUYSELL", "2025-02-20", "XYZ.US", 150, -750)]


def _run(book, day, qty=None, settled=None, symbol="XYZ.US"):
    """(the run's item for the line, the gain rows)."""
    from taxjson.lib.pipeline import GainsRequest, run_gains
    line = f"ALLOWLOSS {day} {symbol}" + (f" {qty:g}" if qty else "") + (
        f" settled={settled}" if settled else "") + ' reason="r"'
    ov = {"account": "margin", "date": day, "symbol": symbol, "qty": qty,
          "settled": settled, "reason": "r", "where": WHERE, "line": line}
    with contextlib.redirect_stderr(io.StringIO()):
        res = run_gains(book, (), (), req=GainsRequest(
            country="usa", taxable=True, loss_overrides=(ov,)), unconverged="caller")
    (it,) = res["loss_overrides"]
    return it, [g for g in res["transactions"] if "gain" in g and "qty" in g]


class TestATradeDaysSellDownIsOneSale(unittest.TestCase):

    def _assert_whole_sale(self, it, rows):
        self.assertEqual(it["status"], LO.STATUS_APPLIED)
        (sale,) = it["sales"]
        sold = [g for g in rows if g["date"] == "2025-02-06"]
        self.assertEqual(sorted(sale["ids"]), sorted(g["id"] for g in sold))
        self.assertEqual((sale["date"], sale["qty"]), ("2025-02-06", 150.0))
        self.assertAlmostEqual(float(sale["loss"]), 450.0)
        self.assertAlmostEqual(float(sale["would_disallow"]), 450.0)
        # The loss is claimed on every fill: nothing disallowed.
        self.assertEqual(sorted(round(g["gain"], 2) for g in sold), [-200.0, -150.0, -100.0])
        self.assertFalse(any(g.get("disallowed_amount") for g in sold))
        self.assertTrue(all(g.get("loss_override") for g in sold))

    @rule(R.US_WASH_25)
    def test_the_trade_date_and_the_sales_units_name_it(self):
        # The line written before TJ-5995 applies again (it was told the
        # fills were 3 sales settling apart, listing 02-07 twice).
        self._assert_whole_sale(*_run(_dead_end(), "2025-02-06", 150.0))

    @rule(R.US_WASH_25)
    def test_the_trade_date_without_units_names_the_whole_sale(self):
        self._assert_whole_sale(*_run(_dead_end(), "2025-02-06"))

    @rule(R.US_WASH_25)
    def test_a_fills_settlement_date_names_no_part_of_it(self):
        it, rows = _run(_dead_end(), "2025-02-07")
        self.assertEqual((it["status"], it["some_fills"]), (LO.STATUS_UNMATCHED, ["2025-02-06"]))
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-07 XYZ.US reason=\"r\"' — "
                              "2025-02-07 is the settlement date of only some fills of the "
                              "150-unit sale of XYZ.US traded 2025-02-06 in account margin, "
                              "settling 2025-02-07 and 2025-02-10 (450.00 denied): write "
                              "`ALLOWLOSS 2025-02-06 XYZ.US 150 ...` (a line names a whole "
                              "sale; " + _US_SALE + ")")
        # The rule's disallowance stands on every fill.
        self.assertEqual(sorted(round(g.get("disallowed_amount") or 0, 2) for g in rows
                                if g["date"] == "2025-02-06"), [100.0, 150.0, 200.0])

    @rule(R.US_WASH_25)
    def test_one_fills_units_name_no_sale(self):
        # The sale is the trade day's sell-down, settling on two days: the
        # message says the US reading, never Canada's "settles on one day".
        it, _rows = _run(_dead_end(), "2025-02-06", 50.0)
        self.assertEqual(it["status"], LO.STATUS_UNMATCHED)
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-06 XYZ.US 50 reason=\"r\"' — "
                              "50 units is one fill of the 150-unit sale of XYZ.US traded "
                              "2025-02-06 in account margin, settling 2025-02-07 and "
                              "2025-02-10 (450.00 denied): write `ALLOWLOSS 2025-02-06 "
                              "XYZ.US 150 ...` (a line names a whole sale; " + _US_SALE + ")")
        self.assertNotIn("settles on one day", msg)

    @rule(R.US_WASH_25)
    def test_a_purchase_between_makes_two_sales(self):
        # Sell 50 (settling 02-07), buy 10, sell 50 (settling 02-10): two
        # sales of the trade day, each named by its units.
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 150, -1500),
                tx("BUYSELL", "2025-02-06", "XYZ.US", -60, 480, settle="2025-02-07",
                   time="09:30:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", 10, -80, settle="2025-02-07",
                   time="10:00:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", -40, 280, settle="2025-02-10",
                   time="11:00:00"),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 150, -750)]
        for qty, settle in ((60.0, "2025-02-07"), (40.0, "2025-02-10")):
            it, _rows = _run(book, "2025-02-06", qty)
            self.assertEqual((it["status"], [s["date_settle"] for s in it["sales"]]),
                             (LO.STATUS_APPLIED, [settle]), qty)
        it, _rows = _run(book, "2025-02-06")
        self.assertEqual((it["status"], len(it["sales"])), (LO.STATUS_AMBIGUOUS, 2))


class TestSettledOnlyNarrows(unittest.TestCase):

    @rule(R.US_WASH_25)
    def test_no_settled_names_a_sale_whose_fills_settle_apart(self):
        for settled in ("2025-02-07", "2025-02-10"):
            it, rows = _run(_dead_end(), "2025-02-06", 150.0, settled)
            self.assertEqual((it["status"], it["sales"]), (LO.STATUS_UNMATCHED, []), settled)
            (msg,) = LO.problems([it])
            self.assertIn(f"{settled} is the settlement date of only some fills of the "
                          f"150-unit sale of XYZ.US traded 2025-02-06 in account margin, "
                          f"settling 2025-02-07 and 2025-02-10 (450.00 denied): write "
                          f"`ALLOWLOSS 2025-02-06 XYZ.US 150 ...`", msg)
            self.assertFalse(any(g.get("loss_override") for g in rows))

    @rule(R.US_WASH_25)
    def test_the_line_names_by_its_trade_date_only(self):
        # 50 sold 02-03 settling 02-04 and 50 sold 02-04 settling 02-05:
        # a line dated 02-04 names both; with settled=02-05 the second
        # alone, and the message gives that line.
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 100, -1000),
                tx("BUYSELL", "2025-02-03", "XYZ.US", -50, 400, settle="2025-02-04"),
                tx("BUYSELL", "2025-02-04", "XYZ.US", -50, 400, settle="2025-02-05"),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 100, -500)]
        it, _rows = _run(book, "2025-02-04", 50.0)
        self.assertEqual(it["status"], LO.STATUS_AMBIGUOUS)
        (msg,) = LO.problems([it])
        self.assertIn("2025-02-03 settling 2025-02-04 (50 units, 100.00 denied): "
                      "`ALLOWLOSS 2025-02-03 XYZ.US 50 ...`; 2025-02-04 settling 2025-02-05 "
                      "(50 units, 100.00 denied): `ALLOWLOSS 2025-02-04 XYZ.US 50 "
                      "settled=2025-02-05 ...`", msg)
        it, _rows = _run(book, "2025-02-04", 50.0, "2025-02-05")
        self.assertEqual((it["status"], [(s["date"], s["date_settle"]) for s in it["sales"]]),
                         (LO.STATUS_APPLIED, [("2025-02-04", "2025-02-05")]))
        # A settled= no sale of that trade date has names none.
        it, _rows = _run(book, "2025-02-04", 50.0, "2025-02-04")
        self.assertEqual((it["status"], it["sales"]), (LO.STATUS_UNMATCHED, []))

    @rule(R.US_WASH_25)
    def test_no_settled_line_is_given_for_a_sale_settling_apart(self):
        # 50 sold 02-05 settling 02-06, and 25 + 25 sold 02-06 settling
        # 02-07 and 02-10: the trade date 02-06 with 50 units names both.
        # The first takes its trade date; the second has no line (no
        # settled= names a sale whose fills settle apart), and the message
        # says none, never a settled= line that names nothing.
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 100, -1000),
                tx("BUYSELL", "2025-02-05", "XYZ.US", -50, 400, settle="2025-02-06"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", -25, 200, settle="2025-02-07",
                   time="09:30:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", -25, 200, settle="2025-02-10",
                   time="10:00:00"),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 100, -500)]
        it, _rows = _run(book, "2025-02-06", 50.0)
        self.assertEqual(it["status"], LO.STATUS_AMBIGUOUS)
        self.assertEqual([(s["date"], s["alone"], s["alone_settled"]) for s in it["sales"]],
                         [("2025-02-05", "2025-02-05", None), ("2025-02-06", None, None)])
        (msg,) = LO.problems([it])
        self.assertNotIn("settled=2025", msg)
        self.assertIn("2025-02-06 settling 2025-02-07 and 2025-02-10 (50 units, 100.00 "
                      "denied): none, a denied sale of the same units shares its trade "
                      "date, and its fills settle on different days (no `settled=` names "
                      "it)", msg)


_ROWS = ("BUYSELL 2024-10-01 10:00:00 XYZ.US 150 USD 10.00 1500.00 0.00\n"
         "BUYSELL 2025-02-06 09:30:00 XYZ.US -50 USD 8.00 400.00 0.00 settled=2025-02-07\n"
         "BUYSELL 2025-02-06 10:00:00 XYZ.US -50 USD 7.00 350.00 0.00 settled=2025-02-10\n"
         "BUYSELL 2025-02-06 11:00:00 XYZ.US -50 USD 6.00 300.00 0.00 settled=2025-02-07\n"
         "BUYSELL 2025-02-20 10:00:00 XYZ.US 150 USD 5.00 750.00 0.00\n")


class TestTheRun(unittest.TestCase):

    @rule(R.US_WASH_25)
    def test_the_line_written_before_runs_and_files_the_whole_sale(self):
        with tempfile.TemporaryDirectory() as td:
            root = projects_both(td, files={"inputs/margin/m.tt": _ROWS + (
                'ALLOWLOSS 2025-02-06 XYZ.US 150 reason="r"\n')})["usa"]
            r = cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            doc = json.loads(cli(root, "sum", "--json").stdout)
        (fp,) = doc["filing_positions"]
        self.assertEqual((fp["date"], fp["qty"]), ("2025-02-06", 150.0))
        self.assertAlmostEqual(fp["loss"], 450.0)
        self.assertAlmostEqual(fp["would_disallow"], 450.0)


def _sell(day, settle, q, time, px=8.0, symbol="XYZ.US"):
    return tx("BUYSELL", day, symbol, -q, q * px, settle=settle, time=time)


def _two_days():
    """300 bought in 2024 at 10.00; 2025-02-03: 50 + 50 at 8.00 settling
    02-04 and 02-05; 2025-02-04: 25 + 25 at 7.00 settling 02-05 and
    02-06; 300 bought back on 02-20 at 5.00: every loss disallowed (200.00
    on 02-03's sale, 150.00 on 02-04's). v5.0.0 told a user to date a line
    for the first fill with its settlement date: `ALLOWLOSS 2025-02-04
    XYZ.US 50` applied to it, 100.00."""
    return [tx("BUYSELL", "2024-10-01", "XYZ.US", 300, -3000),
            _sell("2025-02-03", "2025-02-04", 50, "09:30:00"),
            _sell("2025-02-03", "2025-02-05", 50, "09:31:00"),
            _sell("2025-02-04", "2025-02-05", 25, "09:30:00", px=7.0),
            _sell("2025-02-04", "2025-02-06", 25, "09:31:00", px=7.0),
            tx("BUYSELL", "2025-02-20", "XYZ.US", 300, -1500)]


def _applied(test, book, day, qty, want_day, want_denied):
    it, _rows = _run(book, day, qty)
    test.assertEqual(it["status"], LO.STATUS_APPLIED, LO.problems([it]))
    (sale,) = it["sales"]
    test.assertEqual(sale["date"], want_day)
    test.assertAlmostEqual(float(sale["would_disallow"]), want_denied)


class TestALineIsReadByItsTradeDay(unittest.TestCase):
    """A line written for v5.0.0, which read a fill settling on another
    day as a sale of its own, names what its date and units name by the
    trade day's sell-down, and nothing else."""

    @rule(R.US_WASH_25)
    def test_a_fills_settlement_date_names_that_days_sale(self):
        # v5.0.0 applied the line to 02-03's first fill (100.00): 02-04 is
        # now a trade date only, of the 25 + 25 sale (150.00); 02-03's
        # disallowance stands.
        it, rows = _run(_two_days(), "2025-02-04", 50.0)
        self.assertEqual(it["status"], LO.STATUS_APPLIED, LO.problems([it]))
        (sale,) = it["sales"]
        self.assertEqual((sale["date"], sale["qty"]), ("2025-02-04", 50.0))
        self.assertAlmostEqual(float(sale["would_disallow"]), 150.0)
        self.assertNotIn("before", it)
        self.assertEqual(sorted(round(g.get("disallowed_amount") or 0, 2) for g in rows
                                if g["date"] == "2025-02-03"), [100.0, 100.0])
        _applied(self, _two_days(), "2025-02-03", 100.0, "2025-02-03", 200.0)

    @rule(R.US_WASH_25)
    def test_one_trade_day_split_by_a_purchase(self):
        # Sell 50 (02-07) + 30 (02-10), buy 10, sell 25 (02-07) + 25
        # (02-10): the 50 units name the 25 + 25 sale (150.00), never the
        # 50-unit fill v5.0.0 read.
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 300, -3000),
                _sell("2025-02-06", "2025-02-07", 50, "09:30:00"),
                _sell("2025-02-06", "2025-02-10", 30, "09:31:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", 10, -80, settle="2025-02-07",
                   time="09:40:00"),
                _sell("2025-02-06", "2025-02-07", 25, "09:50:00", px=7.0),
                _sell("2025-02-06", "2025-02-10", 25, "09:51:00", px=7.0),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 300, -1500)]
        _applied(self, book, "2025-02-06", 50.0, "2025-02-06", 150.0)
        _applied(self, book, "2025-02-06", 80.0, "2025-02-06", 160.0)

    @rule(R.US_WASH_25)
    def test_the_run_files_the_sale_the_line_names(self):
        rows = ("BUYSELL 2024-10-01 10:00:00 XYZ.US 300 USD 10.00 3000.00 0.00\n"
                "BUYSELL 2025-02-03 09:30:00 XYZ.US -50 USD 8.00 400.00 0.00 settled=2025-02-04\n"
                "BUYSELL 2025-02-03 09:31:00 XYZ.US -50 USD 8.00 400.00 0.00 settled=2025-02-05\n"
                "BUYSELL 2025-02-04 09:30:00 XYZ.US -25 USD 7.00 175.00 0.00 settled=2025-02-05\n"
                "BUYSELL 2025-02-04 09:31:00 XYZ.US -25 USD 7.00 175.00 0.00 settled=2025-02-06\n"
                "BUYSELL 2025-02-20 10:00:00 XYZ.US 300 USD 5.00 1500.00 0.00\n")
        with tempfile.TemporaryDirectory() as td:
            root = projects_both(td, files={"inputs/margin/m.tt": rows + (
                'ALLOWLOSS 2025-02-04 XYZ.US 50 reason="r"\n')})["usa"]
            r = cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            doc = json.loads(cli(root, "sum", "--json").stdout)
        (fp,) = doc["filing_positions"]
        self.assertEqual((fp["date"], fp["qty"]), ("2025-02-04", 50.0))
        self.assertAlmostEqual(fp["loss"], 150.0)
        self.assertAlmostEqual(fp["would_disallow"], 150.0)


class TestThePartMessageListsOnlySales(unittest.TestCase):
    """The sales a line touches without naming any: disposals with a
    loss only, never a purchase of that day nor a fill the walk books
    nothing for."""

    @rule(R.US_WASH_25)
    def test_a_purchase_that_day_is_no_sale(self):
        # 50 sold and 10 bought on 2025-02-06; the line says 60 units.
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 300, -3000),
                _sell("2025-02-06", "2025-02-07", 50, "09:30:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", 10, -80, settle="2025-02-07",
                   time="09:40:00"),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 300, -1500)]
        it, _rows = _run(book, "2025-02-06", 60.0)
        self.assertEqual([(p["qty"], p["how"]) for p in it["part"]], [(50.0, "units")])
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-06 XYZ.US 60 reason=\"r\"' — "
                              "60 units are not the 50-unit sale of XYZ.US traded 2025-02-06 "
                              "in account margin, settling 2025-02-07 (100.00 denied): write "
                              "`ALLOWLOSS 2025-02-06 XYZ.US 50 ...` (a line names a whole "
                              "sale; " + _US_SALE + ")")

    @rule(R.US_WASH_25)
    def test_a_fill_under_the_walks_units_is_no_sale(self):
        # 0.5, 0.000000005 and 0.5 sold one morning; the line says 2 units.
        book = [tx("BUYSELL", "2024-10-01", "QZE.US", 3, -3000),
                _sell("2025-02-06", "2025-02-07", 0.5, "09:30:00", px=800.0, symbol="QZE.US"),
                tx("BUYSELL", "2025-02-06", "QZE.US", -5e-9, 0.0, settle="2025-02-07",
                   time="09:31:00", price=800.0),
                _sell("2025-02-06", "2025-02-07", 0.5, "09:32:00", px=800.0, symbol="QZE.US"),
                tx("BUYSELL", "2025-02-20", "QZE.US", 3, -1500)]
        it, _rows = _run(book, "2025-02-06", 2.0, symbol="QZE.US")
        self.assertEqual([(p["qty"], p["how"]) for p in it["part"]], [(1.0, "units")])
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-06 QZE.US 2 reason=\"r\"' — "
                              "2 units are not the 1-unit sale of QZE.US traded 2025-02-06 "
                              "in account margin, settling 2025-02-07 (200.00 denied): write "
                              "`ALLOWLOSS 2025-02-06 QZE.US 1 ...` (a line names a whole "
                              "sale; " + _US_SALE + ")")


class TestTheSpecSaysIt(unittest.TestCase):

    @rule(R.US_WASH_25)
    def test_the_rule_states_the_trade_day_reading_and_the_fill_under_the_units(self):
        from taxjson.lib import tax_logic
        text = " ".join(tax_logic.catalog("usa")[R.US_WASH_25].text.split())
        self.assertIn("a trade day's uninterrupted sell-down in the account whatever "
                      "day each fill settles (a fill under the walk's units neither "
                      "splits nor joins it), by its trade date", text)
        self.assertNotIn("v5.0.0", text)


class TestADustFillStaysInItsSale(unittest.TestCase):

    @rule(R.US_WASH_25)
    def test_a_fill_under_the_walks_units_splits_no_sale(self):
        # 0.5, 0.000000005 and 0.5 QZE.US sold one morning, all settling
        # 02-07: the walk books nothing for the middle row, so the sale is
        # the two halves, as v5.0.0 named it (200.00).
        book = [tx("BUYSELL", "2024-10-01", "QZE.US", 3, -3000),
                _sell("2025-02-06", "2025-02-07", 0.5, "09:30:00", px=800.0, symbol="QZE.US"),
                tx("BUYSELL", "2025-02-06", "QZE.US", -5e-9, 0.0, settle="2025-02-07",
                   time="09:31:00", price=800.0),
                _sell("2025-02-06", "2025-02-07", 0.5, "09:32:00", px=800.0, symbol="QZE.US"),
                tx("BUYSELL", "2025-02-20", "QZE.US", 3, -1500)]
        for qty in (None, 1.0):
            it, rows = _run(book, "2025-02-06", qty, symbol="QZE.US")
            self.assertEqual(it["status"], LO.STATUS_APPLIED, LO.problems([it]))
            (sale,) = it["sales"]
            self.assertAlmostEqual(float(sale["would_disallow"]), 200.0)
            self.assertEqual(len(sale["ids"]), 2)
            self.assertFalse(any(g.get("disallowed_amount") for g in rows
                                 if g["date"] == "2025-02-06"))


class TestALineGivesTheWholeSalesLine(unittest.TestCase):
    """A line with the units of some fills of a sale, or a date only some
    fills settle on, names none: the message gives that sale's units and
    line, never another day's sale."""

    @staticmethod
    def _three():
        """50 + 50 sold 2025-02-06 settling 02-07, 50 settling 02-10."""
        return [tx("BUYSELL", "2024-10-01", "XYZ.US", 300, -3000),
                _sell("2025-02-06", "2025-02-07", 50, "09:30:00"),
                _sell("2025-02-06", "2025-02-07", 50, "09:31:00"),
                _sell("2025-02-06", "2025-02-10", 50, "09:32:00"),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 300, -1500)]

    @rule(R.US_WASH_25)
    def test_one_settlement_dates_fills(self):
        it, _rows = _run(self._three(), "2025-02-06", 100.0)
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-06 XYZ.US 100 reason=\"r\"' — "
                              "100 units are the fills settling 2025-02-07 of the 150-unit "
                              "sale of XYZ.US traded 2025-02-06 in account margin, settling "
                              "2025-02-07 and 2025-02-10 (300.00 denied): write `ALLOWLOSS "
                              "2025-02-06 XYZ.US 150 ...` (a line names a whole sale; "
                              + _US_SALE + ")")
        # The same units dated their settlement date get the same line.
        it, _rows = _run(self._three(), "2025-02-07", 100.0)
        (msg,) = LO.problems([it])
        self.assertIn("2025-02-07 is the settlement date of only some fills of the 150-unit "
                      "sale of XYZ.US traded 2025-02-06 in account margin, settling "
                      "2025-02-07 and 2025-02-10 (300.00 denied): write `ALLOWLOSS "
                      "2025-02-06 XYZ.US 150 ...`", msg)
        _applied(self, self._three(), "2025-02-06", 150.0, "2025-02-06", 300.0)

    @rule(R.US_WASH_25)
    def test_never_the_next_days_sale(self):
        # 25 + 50 sold 02-04 settling 02-05, 50 settling 02-06, and 50
        # sold 02-05 settling 02-06: the 75 units of 02-04's first fills
        # get 02-04's sale (it sent the line to 02-05's).
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 300, -3000),
                _sell("2025-02-04", "2025-02-05", 25, "09:13:00"),
                _sell("2025-02-04", "2025-02-05", 50, "09:35:00"),
                _sell("2025-02-04", "2025-02-06", 50, "10:05:00"),
                _sell("2025-02-05", "2025-02-06", 50, "09:30:00", px=7.0),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 300, -1500)]
        it, _rows = _run(book, "2025-02-04", 75.0)
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-04 XYZ.US 75 reason=\"r\"' — "
                              "75 units are the fills settling 2025-02-05 of the 125-unit "
                              "sale of XYZ.US traded 2025-02-04 in account margin, settling "
                              "2025-02-05 and 2025-02-06 (250.00 denied): write `ALLOWLOSS "
                              "2025-02-04 XYZ.US 125 ...` (a line names a whole sale; "
                              + _US_SALE + ")")
        _applied(self, book, "2025-02-04", 125.0, "2025-02-04", 250.0)
        # Other units of the day's sale: the same, never a hint a day off.
        it, _rows = _run(book, "2025-02-04", 60.0)
        (msg,) = LO.problems([it])
        self.assertIn("60 units are not the 125-unit sale of XYZ.US traded 2025-02-04",
                      msg)
        self.assertNotIn("2025-02-05 XYZ.US 50", msg)


class TestTwoSalesListedApart(unittest.TestCase):

    @rule(R.US_WASH_25)
    def test_each_sale_with_every_day_it_settles(self):
        # 50 (02-07) + 50 (02-10), buy 10, 100 (02-07), all sold 02-06:
        # `ALLOWLOSS 2025-02-06 XYZ.US 100` names both and stops, listing
        # each by its days.
        book = [tx("BUYSELL", "2024-10-01", "XYZ.US", 300, -3000),
                _sell("2025-02-06", "2025-02-07", 50, "09:30:00"),
                _sell("2025-02-06", "2025-02-10", 50, "09:31:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.US", 10, -80, settle="2025-02-07",
                   time="09:40:00"),
                _sell("2025-02-06", "2025-02-07", 100, "09:50:00", px=7.0),
                tx("BUYSELL", "2025-02-20", "XYZ.US", 300, -1500)]
        it, _rows = _run(book, "2025-02-06", 100.0)
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-06 XYZ.US 100 reason=\"r\"' — "
                              "names 2 denied sales of XYZ.US sold 2025-02-06 (100 units); "
                              "the line that names each alone: 2025-02-06 settling 2025-02-07 "
                              "and 2025-02-10 (100 units, 200.00 denied): none, a denied sale "
                              "of the same units shares its trade date, and its fills settle "
                              "on different days (no `settled=` names it); 2025-02-06 "
                              "settling 2025-02-07 (100 units, 300.00 denied): `ALLOWLOSS "
                              "2025-02-06 XYZ.US 100 settled=2025-02-07 ...`")


if __name__ == "__main__":
    unittest.main()
