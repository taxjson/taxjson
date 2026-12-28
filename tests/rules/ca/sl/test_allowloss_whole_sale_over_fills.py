"""Batch D (options / crypto sends / ALLOWLOSS): `tjs option-yield`
(lib/option_yield.py), the fair value of a crypto send
(lib/crypto_sends.py) and the sales an ALLOWLOSS line names
(lib/loss_overrides.py).

2026-10 bug review findings 37, 47, 81 and 88. Synthetic rows only.

Formerly: test_fix_batch_d_options"""
import unittest
from types import SimpleNamespace

from tax_rules import rule
from taxjson.lib import loss_overrides as LO
from taxjson.rules import ids as RID


class AllowLossWholeSaleTest(unittest.TestCase):
    """#88: a line names a whole sale or none, its units over every
    fill of the sale. Since TJ-5995 (the owner's ruling) the fills of
    one trade day are one sale only when they also settle on one day:
    fills settling apart are separate sales, each named on its own.

    Formerly: test_fix_batch_d_options.AllowLossWholeSaleTest"""

    ROWS = [SimpleNamespace(id=str(i), account="margin", symbol="SAMP.US",
                            action="BUYSELL", date="2024-12-30",
                            date_settle=s, quantity=-1)
            for i, s in enumerate(["2024-12-31", "2025-01-02"])]

    def plan(self, day, qty, rows=None):
        ov = dict(account="margin", symbol="SAMP.US", date=day, qty=qty)
        return LO.plan([ov], self.ROWS if rows is None else rows)

    @rule(RID.CA_SL_08)
    def test_one_fill_settle_date_names_that_fill(self):
        # Settling apart, each fill is a sale of its own (TJ-5995).
        for qty in (1.0, None):
            p = self.plan("2024-12-31", qty)
            self.assertEqual([[t.id for t in s] for s in p.groups[0]],
                             [["0"]], qty)
            self.assertEqual(p.fill_of.get(0, []), [])
            # (a line matching only some fills of a sale cannot happen
            # since TJ-5995: no such hint, backlog TJ-6044)
            self.assertFalse(hasattr(p, "split_settle"))
            self.assertEqual(p.row_of, {"0": 0})

    @rule(RID.CA_SL_08)
    def test_both_fills_units_name_no_sale(self):
        for day in ("2024-12-30", "2024-12-31"):
            p = self.plan(day, 2.0)
            self.assertEqual(p.groups[0], [], day)
            self.assertEqual(p.fill_of[0], [], day)

    @rule(RID.CA_SL_08)
    def test_trade_date_without_units_names_both_sales(self):
        # Two sales on that trade date: the line is ambiguous (the run
        # refuses it; of equal units, "date the line with the settlement
        # date of the sale it names").
        p = self.plan("2024-12-30", None)
        self.assertEqual([[t.id for t in s] for s in p.groups[0]],
                         [["0"], ["1"]])
        self.assertFalse(hasattr(p, "split_settle"))

    @rule(RID.CA_SL_08)
    def test_units_of_sales_settling_apart_say_so(self):
        # The trade date and the sell-down's total units named one sale
        # before TJ-5995. Its fills settling apart are two sales, so the
        # line names none: the message names each by its settlement date,
        # the date a line for it takes, and says which are denied.
        from taxjson.model import money as M
        p = self.plan("2024-12-30", 2.0)
        self.assertEqual(p.groups[0], [])
        self.assertEqual(p.settle_apart[0], [("2024-12-31", 1.0, ["0"]),
                                             ("2025-01-02", 1.0, ["1"])])
        would = {"1": {"disallowed": M.of(0.5), "permanent": M.of(0.0),
                       "replacements": []}}
        (msg,) = LO.problems(LO.summarize(p, would, country="canada"))
        self.assertIn("'' — the 2 units of SAMP.US sold 2024-12-30 in account "
                      "margin are 2 sales that settle on different days: one "
                      "line per denied sale, dated its settlement date "
                      "(2024-12-31: 1 units, no denied loss; 2025-01-02: 1 "
                      "units, 0.50 denied)", msg)
        # Neither denied: no denied loss matches, as before.
        (msg,) = LO.problems(LO.summarize(p, {}, country="canada"))
        self.assertIn("no denied loss matches SAMP.US sold 2024-12-30 (2 units)", msg)
        # Units that are not their sum, or one sale's date: no such hint.
        for day, qty in (("2024-12-30", 3.0), ("2024-12-31", 2.0)):
            self.assertEqual(self.plan(day, qty).settle_apart.get(0, []), [], (day, qty))
        rows = [SimpleNamespace(**dict(vars(r), date_settle="2024-12-31"))
                for r in self.ROWS]
        self.assertEqual(self.plan("2024-12-30", 2.0, rows).settle_apart.get(0, []), [])

    @staticmethod
    def _engine(line_date, qty=None, rebuy=True, rebuy_on="2025-03-12"):
        """The run's item for `ALLOWLOSS <line_date> XYZ.TO [qty]` over
        100 bought in 2024, 50 sold at 8.00 and 50 at 7.00 on 2025-02-06
        settling 02-07 and 02-10, and (`rebuy`) 100 bought on `rebuy_on`
        (03-12: inside the second fill's window only)."""
        from tax_rules.dual import tx
        book = [tx("BUYSELL", "2024-10-01", "XYZ.TO", 100, -1000, currency="CAD"),
                tx("BUYSELL", "2025-02-06", "XYZ.TO", -50, 400, currency="CAD",
                   settle="2025-02-07", time="09:30:00"),
                tx("BUYSELL", "2025-02-06", "XYZ.TO", -50, 350, currency="CAD",
                   settle="2025-02-10", time="11:00:00")]
        if rebuy:
            book.append(tx("BUYSELL", rebuy_on, "XYZ.TO", 100, -500, currency="CAD"))
        return AllowLossWholeSaleTest._item(book, line_date, qty)

    @staticmethod
    def _item(book, line_date, qty=None, settled=None):
        """The run's item for `ALLOWLOSS <line_date> XYZ.TO [qty]
        [settled=<settled>]` over BOOK (account margin)."""
        import contextlib
        import io
        from taxjson.lib.pipeline import GainsRequest, run_gains
        ov = {"account": "margin", "date": line_date, "symbol": "XYZ.TO", "qty": qty,
              "settled": settled, "reason": "r", "where": "inputs/margin/x.tt:1",
              "line": f"ALLOWLOSS {line_date} XYZ.TO"}
        with contextlib.redirect_stderr(io.StringIO()):
            res = run_gains(book, (), (), req=GainsRequest(
                country="canada", taxable=True, loss_overrides=(ov,)),
                unconverged="caller")
        (it,) = res["loss_overrides"]
        return it

    @rule(RID.CA_SL_08)
    def test_one_fill_denied(self):
        # Only the 02-10 fill is denied (150.00). The trade date with the
        # total units names neither sale: the message says which is denied.
        it = self._engine("2025-02-06", 100.0)
        (msg,) = LO.problems([it])
        self.assertIn("are 2 sales that settle on different days: one line per "
                      "denied sale, dated its settlement date (2025-02-07: 50 "
                      "units, no denied loss; 2025-02-10: 50 units, 150.00 "
                      "denied)", msg)
        self.assertNotIn("split_settle", it)
        # The trade date without units names the one denied sale.
        it = self._engine("2025-02-06")
        self.assertEqual((it["status"], [(s["date_settle"], s["qty"], float(s["would_disallow"]))
                                         for s in it["sales"]]),
                         (LO.STATUS_APPLIED, [("2025-02-10", 50.0, 150.0)]))
        # The 02-07 fill's own date: no denied loss there, and the hint
        # names the denied fill by its settlement date, not the trade date
        # (which names the day's other sale too).
        (msg,) = LO.problems([self._engine("2025-02-07")])
        self.assertIn("no denied loss matches XYZ.TO sold 2025-02-07", msg)
        self.assertIn("the books have a sale of XYZ.TO traded 2025-02-06, settled "
                      "2025-02-10 — write `ALLOWLOSS 2025-02-10 XYZ.TO ...`", msg)

    @rule(RID.CA_SL_08)
    def test_the_hint_gives_the_sale_its_own_units(self):
        # Both fills denied (a rebuy on 02-20). A line dated one fill's
        # settlement date with the day's 100 units names no sale; the
        # hint names the other fill with its own 50 units, and that line
        # applies (with the line's 100, the two hints pointed at each
        # other).
        for day, other in (("2025-02-07", "2025-02-10"), ("2025-02-10", "2025-02-07")):
            (msg,) = LO.problems([self._engine(day, 100.0, rebuy_on="2025-02-20")])
            self.assertIn(f"write `ALLOWLOSS {other} XYZ.TO 50 ...`", msg)
            it = self._engine(other, 50.0, rebuy_on="2025-02-20")
            self.assertEqual(it["status"], LO.STATUS_APPLIED, other)
        # The line's units, when they are the sale's, are kept; none stay none.
        (msg,) = LO.problems([self._engine("2025-02-07", 50.0, rebuy_on="2025-03-12")])
        self.assertIn("write `ALLOWLOSS 2025-02-10 XYZ.TO 50 ...`", msg)
        (msg,) = LO.problems([self._engine("2025-02-07", rebuy_on="2025-03-12")])
        self.assertIn("write `ALLOWLOSS 2025-02-10 XYZ.TO ...`", msg)

    @rule(RID.CA_SL_08)
    def test_no_fill_denied(self):
        (msg,) = LO.problems([self._engine("2025-02-06", 100.0, rebuy=False)])
        self.assertIn("no denied loss matches XYZ.TO sold 2025-02-06 (100 units)", msg)
        self.assertNotIn("settle on different days", msg)

    def test_fills_settling_together_are_one_sale(self):
        rows = [SimpleNamespace(**dict(vars(r), date_settle="2024-12-31"))
                for r in self.ROWS]
        p = self.plan("2024-12-31", 1.0, rows)
        self.assertEqual(p.groups[0], [])
        self.assertEqual(p.fill_of[0], [2.0])
        self.assertEqual(p.row_of, {})
        p = self.plan("2024-12-31", 2.0, rows)
        self.assertEqual([[t.id for t in s] for s in p.groups[0]],
                         [["0", "1"]])
        p = self.plan("2024-12-30", None, rows)
        self.assertEqual([[t.id for t in s] for s in p.groups[0]],
                         [["0", "1"]])

    def _named(self, book, day, qty, settled=None):
        """The sales a line names, as (trade date, settlement date), and
        its status."""
        it = self._item(book, day, qty, settled)
        return it["status"], [(s["date"], s["date_settle"]) for s in it["sales"]]

    def _each(self, book, day, qty):
        """An ambiguous line's message, and per sale (trade date,
        settlement date, the date of the line that names it alone, with
        its ` settled=` when the line gives one: TJ-6063)."""
        it = self._item(book, day, qty)
        self.assertEqual(it["status"], LO.STATUS_AMBIGUOUS, (day, qty))
        (msg,) = LO.problems([it])
        return msg, [(s["date"], s["date_settle"],
                      s["alone"] and s["alone"] + (f" settled={s['alone_settled']}"
                                                   if s["alone_settled"] else ""))
                     for s in it["sales"]]

    def _assert_alone(self, book, each):
        # Each advised line, with the sale's 50 units, names that sale.
        for day, settle, alone in each:
            if alone:
                line_day, _, settled = alone.partition(" settled=")
                self.assertEqual(self._named(book, line_day, 50.0, settled or None),
                                 (LO.STATUS_APPLIED, [(day, settle)]), alone)

    @staticmethod
    def _book(*sales, between=None):
        """300 bought in 2024, SALES (trade date, settlement date, units),
        each at a loss, 300 bought back on 02-20 (inside every window);
        `between`: a purchase of 10 after the first sale, on its dates."""
        from tax_rules.dual import tx
        book = [tx("BUYSELL", "2024-10-01", "XYZ.TO", 300, -3000, currency="CAD")]
        for n, (day, settle, q) in enumerate(sales):
            book.append(tx("BUYSELL", day, "XYZ.TO", -q, q * 8.0, currency="CAD",
                           settle=settle, time=f"1{n}:00:00"))
            if between and n == 0:
                book.append(tx("BUYSELL", day, "XYZ.TO", 10, -80, currency="CAD",
                               settle=settle, time="10:30:00"))
        book.append(tx("BUYSELL", "2025-02-20", "XYZ.TO", 300, -1500, currency="CAD"))
        return book

    @rule(RID.CA_SL_08)
    def test_two_denied_sales_of_equal_units(self):
        # Both fills denied (a rebuy on 02-20): the trade date names two
        # sales of 50 units, with or without the units. Units cannot tell
        # them apart: the message gives each its own line, its trade date
        # with `settled=` (it said "add the units sold to the line to name
        # one", the line's units included, backlog TJ-6046; then the
        # settlement date alone, TJ-6063), and a line by its settlement
        # date still names it.
        for qty in (50.0, None):
            it = self._engine("2025-02-06", qty, rebuy_on="2025-02-20")
            self.assertEqual(it["status"], LO.STATUS_AMBIGUOUS, qty)
            (msg,) = LO.problems([it])
            self.assertIn("names 2 denied sales of XYZ.TO sold 2025-02-06", msg)
            self.assertIn("; the line that names each alone: 2025-02-06 settling "
                          "2025-02-07 (50 units, 100.00 denied): `ALLOWLOSS 2025-02-06 "
                          "XYZ.TO 50 settled=2025-02-07 ...`; 2025-02-06 settling "
                          "2025-02-10 (50 units, 150.00 denied): `ALLOWLOSS 2025-02-06 "
                          "XYZ.TO 50 settled=2025-02-10 ...`", msg)
            self.assertNotIn("add the units sold", msg)
        for day in ("2025-02-07", "2025-02-10"):
            for qty in (50.0, None):
                it = self._engine(day, qty, rebuy_on="2025-02-20")
                self.assertEqual((it["status"], [s["date_settle"] for s in it["sales"]]),
                                 (LO.STATUS_APPLIED, [day]), (day, qty))

    @rule(RID.CA_SL_08)
    def test_units_inside_the_tolerance_are_the_same_units(self):
        # 50 and 50.00002 units: one figure to the plan (_QTY_TOL), so the
        # units name neither; the trade date with each one's settled= does.
        book = self._book(("2025-02-06", "2025-02-07", 50),
                          ("2025-02-06", "2025-02-10", 50.00002))
        for qty in (None, 50.0, 50.00002):
            _msg, each = self._each(book, "2025-02-06", qty)
            self.assertEqual(each, [("2025-02-06", "2025-02-07",
                                     "2025-02-06 settled=2025-02-07"),
                                    ("2025-02-06", "2025-02-10",
                                     "2025-02-06 settled=2025-02-10")], qty)
        self._assert_alone(book, each)

    @rule(RID.CA_SL_08)
    def test_units_that_differ_name_each_sale(self):
        # 60 and 40 of one day: the line without units is given each
        # sale's units (what "add the units sold" said).
        book = self._book(("2025-02-06", "2025-02-07", 60),
                          ("2025-02-06", "2025-02-10", 40))
        msg, each = self._each(book, "2025-02-06", None)
        self.assertIn("(60 units, 120.00 denied): `ALLOWLOSS 2025-02-06 XYZ.TO 60 ...`", msg)
        self.assertIn("(40 units, 80.00 denied): `ALLOWLOSS 2025-02-06 XYZ.TO 40 ...`", msg)
        for q, settle in ((60.0, "2025-02-07"), (40.0, "2025-02-10")):
            self.assertEqual(self._named(book, "2025-02-06", q),
                             (LO.STATUS_APPLIED, [("2025-02-06", settle)]))

    @rule(RID.CA_SL_08)
    def test_two_days_in_a_row(self):
        # 50 sold on 02-03 settling 02-04 and 50 on 02-04 settling 02-05:
        # a line dated 02-04 names both. The first is named by its trade
        # date, the second by its trade date with settled= (TJ-6063).
        book = self._book(("2025-02-03", "2025-02-04", 50),
                          ("2025-02-04", "2025-02-05", 50))
        for qty in (50.0, None):
            msg, each = self._each(book, "2025-02-04", qty)
            self.assertEqual(each, [("2025-02-03", "2025-02-04", "2025-02-03"),
                                    ("2025-02-04", "2025-02-05",
                                     "2025-02-04 settled=2025-02-05")])
            self.assertIn("2025-02-03 settling 2025-02-04 (50 units, 100.00 denied): "
                          "`ALLOWLOSS 2025-02-03 XYZ.TO 50 ...`", msg)
        self._assert_alone(book, each)

    @rule(RID.CA_SL_08)
    def test_shape_1_three_days_in_a_row(self):
        # Sold 02-03, 02-04 and 02-05, each settling the next day: the
        # middle sale shares its trade date with the first one's
        # settlement and its settlement with the third one's trade date.
        # Its trade date with settled= names it alone (TJ-6063; the
        # message said none did, and before that sent the reader from one
        # of those dates to the other).
        book = self._book(("2025-02-03", "2025-02-04", 50),
                          ("2025-02-04", "2025-02-05", 50),
                          ("2025-02-05", "2025-02-06", 50))
        msg, each = self._each(book, "2025-02-04", 50.0)
        self.assertEqual(each, [("2025-02-03", "2025-02-04", "2025-02-03"),
                                ("2025-02-04", "2025-02-05",
                                 "2025-02-04 settled=2025-02-05")])
        self.assertIn("2025-02-04 settling 2025-02-05 (50 units, 100.00 denied): "
                      "`ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-05 ...`", msg)
        self.assertNotIn("none", msg)
        self._assert_alone(book, each)
        _msg, each = self._each(book, "2025-02-05", 50.0)
        self.assertEqual(each, [("2025-02-04", "2025-02-05",
                                 "2025-02-04 settled=2025-02-05"),
                                ("2025-02-05", "2025-02-06",
                                 "2025-02-05 settled=2025-02-06")])
        self._assert_alone(book, each)

    @rule(RID.CA_SL_08)
    def test_shape_2_a_sell_down_split_by_a_purchase(self):
        # Sell 50, buy 10, sell 50 on one day settling one day: two sales
        # with every date and their units alike. No line names either
        # ("add the units sold" was said to a line that had them).
        book = self._book(("2025-02-06", "2025-02-07", 50),
                          ("2025-02-06", "2025-02-07", 50), between=True)
        for day in ("2025-02-06", "2025-02-07"):
            for qty in (50.0, None):
                msg, each = self._each(book, day, qty)
                self.assertEqual([a for _d, _s, a in each], [None, None])
                self.assertNotIn("add the units sold", msg)
                self.assertEqual(msg.count("none, a denied sale of the same units "
                                           "shares each of its dates"), 2)

    @rule(RID.CA_SL_08)
    def test_shape_3_a_sale_settling_its_trade_day(self):
        # One sale traded and settled 02-04 beside one traded 02-03
        # settling 02-04: the second is named by its trade date; the first
        # has one date, and it is the second's too: settled= tells them
        # apart (TJ-6063; the message said none did).
        book = self._book(("2025-02-03", "2025-02-04", 50),
                          ("2025-02-04", "2025-02-04", 50))
        msg, each = self._each(book, "2025-02-04", 50.0)
        self.assertEqual(each, [("2025-02-03", "2025-02-04", "2025-02-03"),
                                ("2025-02-04", "2025-02-04",
                                 "2025-02-04 settled=2025-02-04")])
        self.assertIn("2025-02-04 settling 2025-02-04 (50 units, 100.00 denied): "
                      "`ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-04 ...`", msg)
        self._assert_alone(book, each)

    @rule(RID.CA_SL_08)
    def test_shape_4_three_sales_on_three_dates(self):
        # Two sales of 02-06 settling 02-07 and 02-10, one of 02-07
        # settling 02-10: each date names two of them, so no date alone
        # names any one (each message pointed at another of the three
        # dates, then said none did); each one's trade date with settled=
        # does (TJ-6063).
        book = self._book(("2025-02-06", "2025-02-07", 50),
                          ("2025-02-06", "2025-02-10", 50),
                          ("2025-02-07", "2025-02-10", 50))
        line = {("2025-02-06", "2025-02-07"): "2025-02-06 settled=2025-02-07",
                ("2025-02-06", "2025-02-10"): "2025-02-06 settled=2025-02-10",
                ("2025-02-07", "2025-02-10"): "2025-02-07 settled=2025-02-10"}
        for day in ("2025-02-06", "2025-02-07", "2025-02-10"):
            msg, each = self._each(book, day, 50.0)
            self.assertEqual([a for _d, _s, a in each],
                             [line[(d, st)] for d, st, _a in each], day)
            self.assertNotIn("none", msg)
            self._assert_alone(book, each)

    @rule(RID.CA_SL_08)
    def test_the_total_of_sales_settling_apart_gives_each_line(self):
        # A line with the trade date and two sales' total units names
        # neither (TJ-5995). Each denied one's settlement date names it
        # alone unless another denied sale of the same units shares that
        # date: shape 4, where both dates of each name two (it said "dated
        # its settlement date" for both, then "none": backlog TJ-6046),
        # takes its trade date with settled= (TJ-6063); a third sale of
        # 50 traded on the first one's settlement date leaves the trade
        # date with its units naming the first alone.
        book = self._book(("2025-02-06", "2025-02-07", 50),
                          ("2025-02-06", "2025-02-10", 50),
                          ("2025-02-07", "2025-02-10", 50))
        (msg,) = LO.problems([self._item(book, "2025-02-06", 100.0)])
        self.assertIn("are 2 sales that settle on different days: one line per "
                      "denied sale (2025-02-07: 50 units, 100.00 denied: `ALLOWLOSS "
                      "2025-02-06 XYZ.TO 50 settled=2025-02-07 ...`; 2025-02-10: 50 "
                      "units, 100.00 denied: `ALLOWLOSS 2025-02-06 XYZ.TO 50 "
                      "settled=2025-02-10 ...`)", msg)
        self.assertNotIn("dated its settlement date", msg)
        book = self._book(("2025-02-06", "2025-02-07", 50),
                          ("2025-02-06", "2025-02-10", 30),
                          ("2025-02-07", "2025-02-08", 50))
        (msg,) = LO.problems([self._item(book, "2025-02-06", 80.0)])
        self.assertIn("one line per denied sale (2025-02-07: 50 units, 100.00 "
                      "denied: `ALLOWLOSS 2025-02-06 XYZ.TO 50 ...`; 2025-02-10: 30 "
                      "units, 60.00 denied: `ALLOWLOSS 2025-02-10 XYZ.TO 30 ...`)", msg)
        self.assertEqual(self._named(book, "2025-02-06", 50.0),
                         (LO.STATUS_APPLIED, [("2025-02-06", "2025-02-07")]))
        self.assertEqual(self._named(book, "2025-02-10", 30.0),
                         (LO.STATUS_APPLIED, [("2025-02-06", "2025-02-10")]))

    @rule(RID.CA_SL_08)
    def test_an_older_builds_item_claims_no_line(self):
        # A gains file an older taxjson wrote has no line worked out for
        # each sale: the message lists them and names the run that works
        # them out, where it said "none" for each (backlog TJ-6046).
        book = self._book(("2025-02-06", "2025-02-07", 50),
                          ("2025-02-06", "2025-02-10", 50))
        it = self._item(book, "2025-02-06", 50.0)
        for sale in it["sales"]:
            del sale["alone"]
        (msg,) = LO.problems([it])
        self.assertIn("names 2 denied sales of XYZ.TO sold 2025-02-06 (50 units): "
                      "2025-02-06 settling 2025-02-07 (50 units, 100.00 denied); "
                      "2025-02-06 settling 2025-02-10 (50 units, 100.00 denied); "
                      "re-run `tjs run` for the line that names each alone", msg)
        self.assertNotIn("none", msg)
        # The same for TJ-5995's sales settling apart (four fields each).
        it = self._item(book, "2025-02-06", 100.0)
        it["settle_apart"] = [x[:4] for x in it["settle_apart"]]
        (msg,) = LO.problems([it])
        self.assertIn("are 2 sales that settle on different days: one line per "
                      "denied sale (2025-02-07: 50 units, 100.00 denied; 2025-02-10: "
                      "50 units, 100.00 denied); re-run `tjs run` for the line that "
                      "names each alone", msg)
        self.assertNotIn("dated its settlement date", msg)


if __name__ == "__main__":
    unittest.main()
