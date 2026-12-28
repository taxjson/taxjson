"""The other reading of an option assignment's delivery, said beside the
books (CA-OPT-08; TJ-3223, TJ-6296, TJ-6297, TJ-6299): the books pair each
assignment with its own stock rows and keep their figures; the check walks
the same rows again under the reading that takes every trade of the account
at the strike from 3 days before to 7 days after (a marked one first, shared
by shares) and, where a figure of a sale or a holding differs, one line an
underlying says both, the rows each reading takes and what to check on the
broker's statement, no line to write offered (provisional: owner question, TJ-6347: the other reading is the held rule as
built, and any figure of a sale or a holding is said). Synthetic books
only (SYQ, ZZQ, ABCDEFGH; account m)."""
import contextlib
import copy
import io
import unittest
from unittest import mock

from tax_rules import rule
from taxjson.rules import ids as RID
from _support.engine_years import _by_year, _tt

from taxjson.engine.ca import assign_check as AC
from taxjson.engine.ca import assign_reading as AR
from taxjson.engine.ca.taxrules import CanadaTaxRules, _AssignReplay

PA, PB = "SYQ260116P00012000.TO", "SYQ260220P00012000.TO"
P20 = ("SYQ251219P00020000.TO", "SYQ260116P00020000.TO", "SYQ260220P00020000.TO")
ZP = "ZZQ251219P00012000.TO"
CALL = "SYQ260619C00012000.TO"


def _book_3223(times):
    """TJ-3223's book: 100 held at 10; puts at 12 of 2 and 1 contracts
    written for 200 and 300; on 12-12 a purchase of 150 at 12 at 10:00, a
    sale of 150 for 1,900 at 11:00, a purchase of 150 at 12 at 12:00, the
    two option rows at TIMES; 250 sold in 2026."""
    a, b = times
    return f"""
        BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000
        BUYSELL 2025-11-03 10:00:00 {PA} -2 CAD 1 200
        BUYSELL 2025-11-03 10:00:00 {PB} -1 CAD 3 300
        BUYSELL 2025-12-12 10:00:00 SYQ.TO 150 CAD 12 1800
        BUYSELL 2025-12-12 11:00:00 SYQ.TO -150 CAD 12.666666666666666 1900
        BUYSELL 2025-12-12 12:00:00 SYQ.TO 150 CAD 12 1800
        ASSIGN 2025-12-12 {a} {PA} 2 CAD 0 0
        ASSIGN 2025-12-12 {b} {PB} 1 CAD 0 0
        BUYSELL 2026-02-02 10:00:00 SYQ.TO -250 CAD 14 3500
    """


BETWEEN = _book_3223(("10:30:00", "10:30:01"))
LAST = _book_3223(("16:00:00", "16:00:01"))
# TJ-6297: puts of 1, 3 and 2 contracts at 20; one purchase of 600 at 20 the day before.
BOOK_6297 = f"""
    BUYSELL 2025-11-03 10:00:00 {P20[0]} -1 CAD 1 100
    BUYSELL 2025-11-03 10:00:00 {P20[1]} -3 CAD 1.5 450
    BUYSELL 2025-11-03 10:00:00 {P20[2]} -2 CAD 2 400
    BUYSELL 2025-12-11 10:00:00 SYQ.TO 600 CAD 20 12000
    ASSIGN 2025-12-12 16:00:00 {P20[0]} 1 CAD 0 0
    ASSIGN 2025-12-12 16:00:01 {P20[1]} 3 CAD 0 0
    ASSIGN 2025-12-12 16:00:02 {P20[2]} 2 CAD 0 0
    BUYSELL 2025-12-16 10:00:00 SYQ.TO -200 CAD 22 4400
    BUYSELL 2026-02-02 10:00:00 SYQ.TO -400 CAD 22 8800
"""
# A marked delivery of 200 on 12-11; one more put written on 12-12 before its option row.
BOOK_SERIES = f"""
    BUYSELL 2025-01-06 10:00:00 SYQ.TO 500 CAD 10 5000
    BUYSELL 2025-11-03 10:00:00 {PA} -2 CAD 1.2 240
    ASSIGN 2025-12-11 00:00:00 SYQ.TO 200 CAD 12 2400
    BUYSELL 2025-12-12 10:00:00 {PA} -1 CAD 0.6 60
    ASSIGN 2025-12-12 16:00:00 {PA} 2 CAD 0 0
    BUYSELL 2025-12-18 10:00:00 SYQ.TO -700 CAD 15 10500
"""
# The same, the shares delivered on the option row's day: the series' sale that
# day is a question the statement answers.
BOOK_SERIES_SAME_DAY = BOOK_SERIES.replace("ASSIGN 2025-12-11 00:00:00 SYQ.TO 200",
                                           "ASSIGN 2025-12-12 09:00:00 SYQ.TO 200")
# Both readings agree: 2 contracts, 100 at the strike, a market purchase after.
BOOK_AGREE = f"""
    BUYSELL 2025-11-03 10:00:00 {PA} -2 CAD 1.2 240
    ASSIGN 2025-12-12 09:00:00 {PA} 2 CAD 0 0
    BUYSELL 2025-12-12 10:00:00 SYQ.TO 100 CAD 12 1200
    BUYSELL 2025-12-15 10:00:00 SYQ.TO 100 CAD 13.5 1350
    BUYSELL 2025-12-18 10:00:00 SYQ.TO -100 CAD 15 1500
    BUYSELL 2026-02-02 10:00:00 SYQ.TO -100 CAD 15 1500
"""
# 100 of the 200 shares at the strike, the day before the assignment.
BOOK_SHORT = f"""
    BUYSELL 2025-01-06 09:30:00 ZZQ.TO 500 CAD 10 5000
    BUYSELL 2025-11-03 10:00:00 {ZP} -2 CAD 1.5 300
    BUYSELL 2025-12-11 11:00:00 ZZQ.TO 100 CAD 12 1200
    ASSIGN 2025-12-12 09:00:00 {ZP} 2 CAD 0 0
    BUYSELL 2025-12-15 11:00:00 ZZQ.TO -300 CAD 15 4500
    BUYSELL 2026-01-15 11:00:00 ZZQ.TO -300 CAD 15 4500
"""
# A written call assigned; no sale at its strike, two off it the next day.
BOOK_NEAREST = f"""
    BUYSELL 2025-01-06 09:30:00 SYQ.TO 500 CAD 10 5000
    BUYSELL 2025-11-03 10:00:00 {CALL} -2 CAD 1.5 300
    ASSIGN 2025-12-15 16:00:00 {CALL} 2 CAD 0 0
    BUYSELL 2025-12-16 10:00:00 SYQ.TO -70 CAD 12.4 868
    BUYSELL 2025-12-16 11:00:00 SYQ.TO -30 CAD 12.6 378
    BUYSELL 2026-01-20 10:00:00 SYQ.TO -400 CAD 13 5200
"""
# TJ-3223's book with a loss sold and bought back within 30 days.
BOOK_SL = BETWEEN.replace(
    "        BUYSELL 2026-02-02 10:00:00 SYQ.TO -250 CAD 14 3500\n",
    "        BUYSELL 2025-12-22 10:00:00 SYQ.TO -100 CAD 9 900\n"
    "        BUYSELL 2026-01-05 10:00:00 SYQ.TO 100 CAD 9.5 950\n"
    "        BUYSELL 2026-02-02 10:00:00 SYQ.TO -350 CAD 14 4900\n")
HEAD = AC.LINE_HEAD


def _stated_warrant_rows():
    """50 warrants exercised, x1 (sized), their 50 shares an ASSIGN line 45
    seconds after; a put of the strike the same day, 50 bought later."""
    from taxjson.model.transaction import TaxTransaction
    rows = _tt("""
        BUYSELL 2025-01-06 10:00:00 SYQ.TO 500 CAD 10 5000
        BUYSELL 2025-06-03 10:00:00 SYQ.WT.TO 50 CAD 1.5 75
        BUYSELL 2025-11-03 10:00:00 SYQ260515P00016000.TO -1 CAD 1.2 120
        ASSIGN 2025-12-10 11:43:45 SYQ.TO 50 CAD 16 800
        ASSIGN 2025-12-10 16:20:00 SYQ.TO 100 CAD 16 1600
        ASSIGN 2025-12-10 16:30:00 SYQ260515P00016000.TO 1 CAD 0 0
        BUYSELL 2025-12-11 10:00:00 SYQ.TO -100 CAD 19 1900
        BUYSELL 2025-12-12 10:14:00 SYQ.TO 50 CAD 13.37 668.50
        BUYSELL 2025-12-15 11:24:00 SYQ.TO -100 CAD 19 1900
    """, account="m")
    w = TaxTransaction(action="ASSIGN", date="2025-12-10", time="11:43:00", symbol="SYQ.WT.TO",
                       quantity=-50.0, currency="CAD", price=0.0, net_amount=0.0, account="m")
    w.exercise_of = "SYQ.TO"
    w.multiplier = 1.0
    rows.insert(3, w)
    return rows


def _warrant_rows():
    """100 warrants exercised (no size), 50 shares bought at the exercise, 100 sold, 100 bought later."""
    from taxjson.model.transaction import TaxTransaction
    rows = _tt("""
        BUYSELL 2025-01-06 09:30:00 SYQ.TO 500 CAD 10 5000
        BUYSELL 2025-06-03 10:00:00 SYQW.TO 100 CAD 1.5 150
        BUYSELL 2025-12-12 10:00:00 SYQ.TO 50 CAD 11 550
        BUYSELL 2025-12-15 10:00:00 SYQ.TO -100 CAD 15 1500
        BUYSELL 2025-12-16 10:00:00 SYQ.TO 100 CAD 13 1300
    """, account="m")
    w = TaxTransaction(action="ASSIGN", date="2025-12-12", time="10:00:00", symbol="SYQW.TO",
                       quantity=-100.0, currency="CAD", price=0.0, net_amount=0.0, account="m")
    w.exercise_of = "SYQ.TO"
    rows.insert(2, w)
    return rows


def _books(rows):
    with contextlib.redirect_stderr(io.StringIO()):
        return CanadaTaxRules().compute_gains(rows)


def _lines(text_or_rows):
    """(the books' result, the check's lines) of a book."""
    rows = _tt(text_or_rows, account="m") if isinstance(text_or_rows, str) else text_or_rows
    res = _books(rows)
    with contextlib.redirect_stderr(io.StringIO()):
        lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
    return res, lines


def _other(text):
    """The other reading's own result (engine/ca/assign_reading `swept`)."""
    with contextlib.redirect_stderr(io.StringIO()):
        return _AssignReplay(AR.swept).compute_gains(_tt(text, account="m"))


@rule(RID.CA_OPT_08)
class TestTheBooksKeepTheirFigures(unittest.TestCase):
    """The books' figures are the pairing's own (engine/assign), the check
    beside them or not; the check reads them and changes nothing."""

    def test_the_books_figures_are_the_pairings(self):
        for text, want in ((BETWEEN, {"2025": 220.0, "2026": 1080.0}),
                           (LAST, {"2025": 220.0, "2026": 580.0}),
                           (BOOK_6297, {"2025": 800.0, "2026": 800.0}),
                           (BOOK_SERIES, {"2025": 3340.0}),
                           (BOOK_AGREE, {"2025": 345.0, "2026": 345.0}),
                           (BOOK_SL, {"2025": 220.0, "2026": 1030.0})):
            with self.subTest(text=text.split()[3:5]):
                res, _ = _lines(text)
                self.assertEqual(_by_year(res), want)

    def test_the_check_changes_nothing_it_reads(self):
        rows = _tt(BETWEEN, account="m")
        res = _books(rows)
        before, rows_before = copy.deepcopy(res), copy.deepcopy([vars(t) for t in rows])
        with contextlib.redirect_stderr(io.StringIO()):
            lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertEqual(len(lines), 1)
        self.assertEqual(res, before)
        self.assertEqual([vars(t) for t in rows], rows_before)

    def test_the_other_reading_is_the_held_rules(self):
        """The other reading's figures (pinned from the held rule's own
        runs), a superficial loss included."""
        for text, want, denied in ((BETWEEN, {"2025": 370.0, "2026": 930.0}, 0.0),
                                   (BOOK_6297, {"2025": 716.67, "2026": 1433.33}, 0.0),
                                   (BOOK_SERIES, {"2025": 3300.0}, 0.0),
                                   (BOOK_AGREE, {"2025": 345.0, "2026": 345.0}, 0.0),
                                   (BOOK_SL, {"2025": 370.0, "2026": 880.0}, 128.0)):
            with self.subTest(text=text.split()[3:5]):
                res = _other(text)
                self.assertEqual(_by_year(res), want)
                self.assertEqual(round(sum(r.get("disallowed_amount") or 0
                                           for r in res["transactions"]), 2), denied)


@rule(RID.CA_OPT_08)
class TestTheLines(unittest.TestCase):
    """One line an underlying where a figure differs, each shape's words."""

    def test_a_both_find_shares_on_other_rows(self):
        _, lines = _lines(BETWEEN)
        self.assertEqual(lines, [
            f"{HEAD}SYQ.TO in m: 2025 gains 220.00 booked, 370.00 the other way. Also 2026 gains "
            "1,080.00 or 930.00. ASSIGN SYQ260116P00012000.TO "
            "and SYQ260220P00012000.TO of 2025-12-12: booked, their premium is on the purchase of 150 "
            "on 2025-12-12 12:00:00; the other way, which takes every row at its strike from 3 days "
            "before to 7 days after, on the purchases of 150 on 2025-12-12 10:00:00 and of 150 on "
            "2025-12-12 12:00:00, by shares. Check on the broker's statement which trades "
            "delivered the shares; no line is offered for it. "
            "`tjs audit SYQ.TO` shows the rows (CA-OPT-08)."])

    def test_b_the_books_find_no_delivery(self):
        _, lines = _lines(LAST)
        self.assertEqual(len(lines), 1)
        self.assertIn("SYQ.TO in m: 2025 gains 220.00 booked, 370.00 the other way. Also 2026 "
                      "gains 580.00 or 930.00", lines[0])
        self.assertIn("booked, no row is their delivery by a mark, its strike or its quantity, "
                      "and their premium goes to the next trade or into no gain; the other way, "
                      "which takes every row at its strike from 3 days before to 7 days after, "
                      "it is on ", lines[0])
        # The base's own line on the premium it could not place is never quoted.
        self.assertNotIn("unconsumed", lines[0])

    def test_b_tj6297s_one_purchase_the_day_before(self):
        _, lines = _lines(BOOK_6297)
        self.assertEqual(len(lines), 1)
        self.assertIn("SYQ.TO in m: 2025 gains 800.00 booked, 716.67 the other way. Also 2026 "
                      "gains 800.00 or 1,433.33", lines[0])
        self.assertIn("it is on the purchase of 600 on 2025-12-11", lines[0])

    def test_c_fewer_shares_found_than_it_delivers(self):
        _, lines = _lines(BOOK_SHORT)
        self.assertEqual(len(lines), 1)
        self.assertIn("ZZQ.TO in m: 2025 gains 1,700.00 booked, 1,550.00 the other way.", lines[0])
        self.assertIn("it is on the purchase of 100 on 2025-12-11, the whole premium on the 100 "
                      "of its 200 shares found.", lines[0])
        # No line to write (a contract size, an export): the statement.
        self.assertIn("of its 200 shares found. Check on the broker's statement which trades "
                      "delivered the shares; no line is offered for it.", lines[0])
        self.assertNotIn("MULT", lines[0])
        self.assertNotIn("ticker.map", lines[0])

    def test_d_the_nearest_trade(self):
        """Rows no strike names: the nearest trades, the whole premium on
        what they hold; never a contract size read off them."""
        _, lines = _lines(BOOK_NEAREST)
        self.assertEqual(len(lines), 1)
        self.assertIn("SYQ.TO in m: a sale's gain 273.00 booked, 378.00 the other way. It is the "
                      "sale of 70 SYQ.TO on 2025-12-16; the years' totals and the cost held are "
                      "the same both ways.", lines[0])
        self.assertIn("the sale of 70 on 2025-12-16, the nearest trade", lines[0])
        self.assertIn("the whole premium on the 100 of its 200 shares found.", lines[0])
        self.assertNotIn("MULT", lines[0])
        # (a call assigned: the shares go out)
        self.assertIn("Check on the broker's statement which trades took the shares; no line "
                      "is offered for it.", lines[0])

    def test_e_a_row_of_the_series_read_after_the_assignment(self):
        _, lines = _lines(BOOK_SERIES)
        self.assertEqual(len(lines), 1)
        self.assertIn("SYQ.TO in m: 2025 gains 3,340.00 booked, 3,300.00 the other way.", lines[0])
        self.assertIn("options open -60.00 or -100.00", lines[0])
        # The shares were delivered the day before (the ASSIGN line of 2025-12-11):
        # the sale's date answers it, as booked, so nothing to check.
        self.assertIn(f"ASSIGN {PA} of 2025-12-12: booked, the sale of 1 {PA} on 2025-12-12 is "
                      "read after the assignment; the other way, before it, though dated after "
                      "2025-12-11, the day its shares were delivered.", lines[0])
        self.assertNotIn("Check on the broker's statement", lines[0])

    def test_e_a_row_of_the_series_on_the_delivery_day(self):
        _, lines = _lines(BOOK_SERIES_SAME_DAY)
        self.assertEqual(len(lines), 1)
        self.assertIn(f"ASSIGN {PA} of 2025-12-12: booked, the sale of 1 {PA} on 2025-12-12 is "
                      "read after the assignment; the other way, before it.", lines[0])
        self.assertIn("Check on the broker's statement whether that sale came before the "
                      "assignment, whose shares were delivered on 2025-12-12; no line is offered "
                      "for it.", lines[0])

    def test_f_a_warrants_exercise(self):
        _, lines = _lines(_warrant_rows())
        self.assertEqual(len(lines), 1)
        self.assertIn("SYQ.TO in m: 2025 gains 463.64 booked, 490.91 the other way.", lines[0])
        self.assertIn("The exercise of 100 SYQW.TO on 2025-12-12: booked, no row is its delivery "
                      "by a mark, its strike or its quantity, and its cost goes to the next "
                      "trade", lines[0])
        # No size or ASSIGN line to write: the statement.
        self.assertIn("it is on the purchase of 100 on 2025-12-16. Check on the broker's "
                      "statement which trades delivered the shares; no line is offered for it.",
                      lines[0])
        self.assertNotIn("x<shares", lines[0])

    def test_f_a_sized_exercise_whose_share_row_is_marked(self):
        """Sized, its share row an ASSIGN line the books take: said like any
        other group (an ASSIGN line the books give it can be another
        assignment's)."""
        rows = _stated_warrant_rows()
        with contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(copy.deepcopy(rows))
            lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertEqual(len(lines), 1)
        self.assertIn("The exercise of 50 SYQ.WT.TO on 2025-12-10: booked, its cost is on the "
                      "purchase of 50 on 2025-12-10; the other way, which takes every row at its "
                      "strike from 3 days before to 7 days after, on the purchase of 50 on "
                      "2025-12-12, by shares. Check on the broker's statement which trades "
                      "delivered the shares; no line is offered for it.", lines[0])
        self.assertNotIn("no line settles", lines[0])
        self.assertNotIn("could not name", lines[0])

    def test_no_line_where_both_readings_agree(self):
        for text in (BOOK_AGREE, "BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000\n"
                                 "BUYSELL 2025-03-06 10:00:00 SYQ.TO -100 CAD 12 1200\n"):
            with self.subTest(text=text.split()[3:5]):
                self.assertEqual(_lines(text)[1], [])

    def test_g_no_row_to_name(self):
        """The books' replay not reproducing them: the line says so and
        sends to the statement."""
        rows = _tt(BETWEEN, account="m")
        res = _books(rows)
        real = AC._walk

        def walk(walker, reading, transactions, kw):
            got = real(walker, reading, transactions, kw)
            if reading is None:
                return ({"transactions": []},) + got[1:]
            return got
        with mock.patch.object(AC, "_walk", walk), contextlib.redirect_stderr(io.StringIO()):
            lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertEqual(len(lines), 1)
        self.assertIn("SYQ.TO in m: 2025 gains 220.00 booked, 370.00 the other way.", lines[0])
        self.assertIn("The check could not name the rows that differ. Check on the broker's "
                      "statement which trades delivered the shares of the assignments of "
                      "2025-12-12 (300 shares at 12); no line is offered for it.", lines[0])

    def test_h_the_other_reading_cannot_be_walked(self):
        rows = _tt(BETWEEN, account="m")
        res = _books(rows)
        real = AC._walk

        def walk(walker, reading, transactions, kw):
            if reading is not None:
                raise ValueError("a refusal of the walk. Its detail")
            return real(walker, reading, transactions, kw)
        with mock.patch.object(AC, "_walk", walk), contextlib.redirect_stderr(io.StringIO()):
            lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertEqual(lines, [
            f"{HEAD}read the other way the books cannot be built, so the figures are not "
            "compared. A refusal of the walk. The figures are as booked (CA-OPT-08)."])


@rule(RID.CA_OPT_08)
class TestWhenTheCheckSpeaks(unittest.TestCase):
    """The check's conditions: no walk without an assignment; nothing where
    the books' own solver did not converge (the run stops on that); text (h)
    where the other reading's does not; a holding's quantity or cost alone
    differing is a difference."""

    def test_no_walk_without_an_assignment(self):
        book = ("BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000\n"
                f"BUYSELL 2025-11-03 10:00:00 {PA} -2 CAD 1 200\n"
                "BUYSELL 2025-12-12 11:00:00 SYQ.TO -100 CAD 12 1200\n")
        with mock.patch.object(AC, "_walk", side_effect=AssertionError("walked")):
            self.assertEqual(_lines(book)[1], [])

    def test_books_not_converged_say_nothing(self):
        rows = _tt(BETWEEN, account="m")
        res = _books(rows)
        res.setdefault("summary", {})["wash_solver_converged"] = False
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle"), [])

    def test_the_other_reading_not_converged(self):
        rows = _tt(BETWEEN, account="m")
        res = _books(rows)
        real = AC._walk

        def walk(walker, reading, transactions, kw):
            got = real(walker, reading, transactions, kw)
            if reading is not None:
                got[0].setdefault("summary", {})["wash_solver_converged"] = False
            return got
        with mock.patch.object(AC, "_walk", walk), contextlib.redirect_stderr(io.StringIO()):
            lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertEqual(lines, [AC.cannot_walk_line(
            "Read so, the superficial-loss solver does not converge")])

    def test_a_holding_alone_differs(self):
        class Run:
            all_txs = ()

        def doc(qty, cost):
            return {"transactions": [{"id": "r1", "symbol": "SYQ.TO", "gain": 5.0}],
                    "inventory": [{"symbol": "SYQ.TO", "account": "m", "qty": qty,
                                   "total_cost": cost}]}
        self.assertEqual(AC._Differences(doc(100, 900.0), doc(100, 900.0), "settle",
                                         Run()).by_underlying, {})
        for other in (doc(100, 910.0), doc(110, 900.0)):
            with self.subTest(other=other["inventory"]):
                found = AC._Differences(doc(100, 900.0), other, "settle", Run())
                self.assertEqual([k for k, _ in found.by_underlying["SYQ.TO"]], ["inventory"])

    def test_a_sale_booked_alike_under_another_row(self):
        """Two writes of a series, the other reading closing the other one
        first: the same gain in the same year on another row is one figure."""
        class Run:
            all_txs = ()

        def doc(rid, day, gain):
            return {"transactions": [{"id": rid, "symbol": PA, "date": day, "date_settle": day,
                                      "qty": 1.0, "gain": gain, "cost": -gain, "proceeds": 0.0}]}
        self.assertEqual(AC._Differences(doc("L1", "2025-11-10", 40.0), doc("L0", "2025-11-03", 40.0),
                                         "settle", Run()).by_underlying, {})
        for other in (doc("L0", "2025-11-03", 45.0), doc("L0", "2026-01-05", 40.0)):
            with self.subTest(other=other["transactions"]):
                found = AC._Differences(doc("L1", "2025-11-10", 40.0), other, "settle", Run())
                self.assertEqual([k for k, _ in found.by_underlying["SYQ.TO"]], ["row", "row"])

    def test_another_year_is_not_quoted(self):
        """The project's year (`year_end`'s) alone: a sale of a later year is
        in none of its reports, an earlier year's is that year's project's, so
        no difference; their totals not quoted."""
        class Run:
            all_txs = ()

        def doc(day, gain):
            return {"transactions": [{"id": "S1", "symbol": "SYQ.TO", "date": day, "date_settle": day,
                                      "qty": -100.0, "gain": gain, "cost": 1000.0,
                                      "proceeds": 1000.0 + gain}]}
        later = AC._Differences(doc("2026-02-02", 50.0), doc("2026-02-02", 80.0), "settle", Run(),
                                "2025")
        self.assertEqual(later.by_underlying, {})
        self.assertEqual(AC._figures("SYQ.TO", later), [])
        every = AC._Differences(doc("2026-02-02", 50.0), doc("2026-02-02", 80.0), "settle", Run())
        self.assertEqual(AC._figures("SYQ.TO", every), [("2026 gains", "50.00", "80.00")])
        same = AC._Differences(doc("2025-12-02", 50.0), doc("2025-12-02", 80.0), "settle", Run(),
                               "2025")
        self.assertEqual(AC._figures("SYQ.TO", same), [("2025 gains", "50.00", "80.00")])
        earlier = AC._Differences(doc("2024-12-02", 50.0), doc("2024-12-02", 80.0), "settle",
                                  Run(), "2025")
        self.assertEqual(earlier.by_underlying, {})
        self.assertEqual(AC._figures("SYQ.TO", earlier), [])

    def test_a_sale_one_reading_books_on_other_rows(self):
        """Form 3 (the years' totals the same): a sale both readings book
        first; one only one books says the other books it on other rows."""
        class Found:
            date_key, project_year = "date_settle", None

            def __init__(self, rows):
                self.books = self.other = {"transactions": [], "inventory": [],
                                           "inventory_year_end": []}
                self.by_underlying = {"SYQ.TO": [("row", r) for r in rows]}

            def underlying(self, sym):
                return "SYQ.TO"

            def year(self, r):
                return AC._Differences.year(self, r)

            def outside(self, r):
                return AC._Differences.outside(self, r)
        write = {"symbol": PA, "qty": -1.0, "date": "2025-11-03", "gain": 150.0, "proceeds": 150.0,
                 "cost": 0.0}
        share = {"symbol": "SYQ.TO", "qty": -100.0, "date": "2025-12-16", "gain": 5349.02,
                 "proceeds": 6000.0, "cost": 650.98}
        self.assertEqual(AC._headline_in("SYQ.TO", " in m", Found([(None, write)])),
                         "SYQ.TO in m: a sale's gain booked on other rows, 150.00 the other way. It "
                         f"is the sale of 1 {PA} on 2025-11-03; the years' totals and the cost held "
                         "are the same both ways.")
        self.assertTrue(AC._headline_in("SYQ.TO", " in m", Found([(write, None)])).startswith(
            "SYQ.TO in m: a sale's gain 150.00 booked, on other rows the other way. "))
        both = Found([(None, write), (share, dict(share, gain=5259.02))])
        self.assertTrue(AC._headline_in("SYQ.TO", " in m", both).startswith(
            "SYQ.TO in m: a sale's gain 5,349.02 booked, 5,259.02 the other way. It is the sale of "
            "100 SYQ.TO on 2025-12-16;"))

    def test_quantities_as_the_reports_write_them(self):
        """Thousands separators, never an exponent."""
        from taxjson.model.transaction import TaxTransaction
        rows = [TaxTransaction(action="BUYSELL", date="2025-12-12", symbol=PA, quantity=-1500000.0,
                               currency="CAD", price=0.1, net_amount=150000.0, account="m"),
                TaxTransaction(action="BUYSELL", date="2025-12-13", symbol=PA, quantity=1234567.0,
                               currency="CAD", price=0.1, net_amount=123456.7, account="m")]
        self.assertEqual(AC._series_rows(rows), f"the sale of 1,500,000 {PA} on 2025-12-12 and the "
                                                f"purchase of 1,234,567 {PA} on 2025-12-13")
        w = rows[0]
        self.assertEqual(AC._subject([w], "2025-12-12", True),
                         f"The exercise of 1,500,000 {PA} on 2025-12-12")

    def test_a_group_with_two_questions_asks_both(self):
        """A row of the series in another order and other delivery rows: one
        sentence asks the order and the trades; none offers a line."""
        from taxjson.model.transaction import TaxTransaction

        def row(day, sym, qty):
            t = TaxTransaction(action="BUYSELL", date=day, symbol=sym, quantity=qty,
                               currency="CAD", price=1.0, net_amount=abs(qty), account="m")
            t.id = f"{sym}-{day}"
            return t
        put = TaxTransaction(action="ASSIGN", date="2025-12-12", symbol=PA, quantity=1.0,
                             currency="CAD", price=0.0, net_amount=0.0, account="m")
        share, series = row("2025-12-12", "SYQ.TO", 100.0), row("2025-12-12", PA, -1.0)

        class Words:
            rows = {share.id: share}

            def carried(self, o):
                return [series]
        words = Words()
        ask = AC._settle([put], words, False, {share.id: 100.0}, "2025-12-12", order=True, rows=True)
        self.assertEqual(ask, "Check on the broker's statement whether that sale came before the "
                              "assignment, whose shares were delivered on 2025-12-12, and which "
                              "trades delivered the shares; no line is offered for it.")
        self.assertEqual(AC._settle([put], words, False, {share.id: 100.0}, "2025-12-12",
                                    order=True, rows=False),
                         "Check on the broker's statement whether that sale came before the "
                         "assignment, whose shares were delivered on 2025-12-12; no line is "
                         "offered for it.")
        call = TaxTransaction(action="ASSIGN", date="2025-12-12", symbol=CALL, quantity=1.0,
                              currency="CAD", price=0.0, net_amount=0.0, account="m")
        warrant = TaxTransaction(action="ASSIGN", date="2025-12-12", symbol="SYQW.TO",
                                 quantity=-50.0, currency="CAD", price=0.0, net_amount=0.0,
                                 account="m", exercise_of="SYQ.TO")
        # Where the check could not name the rows: an exercise's shares come in.
        self.assertEqual(AC._statement_sentence([warrant], words),
                         "Check on the broker's statement which trades delivered the shares; no "
                         "line is offered for it.")
        self.assertEqual(AC._moved([put]), "delivered")
        self.assertEqual(AC._moved([call]), "took")
        self.assertEqual(AC._moved([put, call]), "delivered (or took)")

    def test_the_ticker_map_suggester_takes_no_line(self):
        """Every form's text in a pass's .diag (each shape, form 3, the rows
        unnamed, the walk refused, a fault): `tjs ticker-map --suggest` reads
        none of it as a line to add (lib/ticker_map_suggest `from_diag`), so
        `tjs checklist --run` asks nothing of it and `--write` writes none."""
        import tempfile
        from pathlib import Path
        from taxjson.lib import ticker_map_suggest as TMS
        from taxjson.lib.pipeline import assignment_check_fault_line
        texts = []
        for book in (BETWEEN, LAST, BOOK_6297, BOOK_SHORT, BOOK_NEAREST, BOOK_SERIES,
                     BOOK_SERIES_SAME_DAY, _warrant_rows(), _stated_warrant_rows()):
            texts += _lines(book)[1]
        rows = _tt(BETWEEN, account="m")
        res, real = _books(rows), AC._walk

        def unnamed(walker, reading, transactions, kw):
            got = real(walker, reading, transactions, kw)
            return ({"transactions": []},) + got[1:] if reading is None else got
        with mock.patch.object(AC, "_walk", unnamed), contextlib.redirect_stderr(io.StringIO()):
            texts += CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        texts.append(AC.cannot_walk_line("A refusal of the walk"))
        try:
            raise TypeError("a fault")
        except TypeError as e:
            texts.append(assignment_check_fault_line(e))
        self.assertEqual(len(texts), 12)
        self.assertTrue(any("could not name" in t for t in texts))
        with tempfile.TemporaryDirectory() as d:
            diag = Path(d) / "m_blend.diag"
            diag.write_text("\n".join(texts) + "\n")
            self.assertEqual(TMS.from_diag(diag, "work/m_blend.diag"), [])
            # (the reader does take a line a message offers)
            diag.write_text(texts[0] + " Add `RENAME 2025-12-01 SYQ.TO SYQN.TO`.\n")
            self.assertEqual(len(TMS.from_diag(diag, "work/m_blend.diag")), 1)

    def test_groups_where_neither_finds_a_delivery_come_last(self):
        keys = [("z", "2025-12-01"), ("a", "2025-12-09"), ("b", "2025-12-05"), ("z", "2025-11-01")]
        self.assertEqual([k[0] for k in sorted(keys, key=AC._group_order)], ["b", "a", "z", "z"])

    def test_what_the_check_says_is_not_marked_said(self):
        """A once-said mark the check's own words make (an assignment's
        contract size asked) is the run's still after it."""
        from taxjson.lib import once
        said = once.said_set()
        sizes = AC._assign_delivery_shares

        def sized(o):
            said.add(("size", o.symbol))
            return sizes(o)
        rows = _tt(BETWEEN, account="m")
        with contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(copy.deepcopy(rows))
            with mock.patch.object(AC, "_assign_delivery_shares", sized):
                lines = CanadaTaxRules().assignment_reading_lines(rows, res, {}, "settle")
        self.assertEqual(len(lines), 1)
        self.assertEqual(said, set())


@rule(RID.CA_OPT_08)
class TestTheHeadlineFits(unittest.TestCase):
    """Each headline form, at an 8-letter ticker, a 6-letter account (or
    several) and six-figure amounts, fits 117 columns on the console
    (`Warning: Assignment delivery: <headline>`); a headline too wide for
    the accounts' names counts them, or names none, and the next sentence
    names them."""

    U, OPT = "ABCDEFGH.TO", "ABCDEFGH260116P00120000.TO"

    class _Found:
        date_key = "date_settle"
        project_year = None

        def __init__(self, books, other, rows=()):
            self.books, self.other = books, other
            self.by_underlying = {TestTheHeadlineFits.U: [("row", r) for r in rows]}

        def year(self, r):
            return AC._Differences.year(self, r)

        def outside(self, r):
            return AC._Differences.outside(self, r)

        def underlying(self, s):
            return TestTheHeadlineFits.U if s.startswith("ABCDEFGH") else s

    def _doc(self, gain=0.0, inv=(), ye=()):
        return {"transactions": [{"symbol": self.U, "date": "2025-12-12",
                                  "date_settle": "2025-12-12", "gain": gain}],
                "inventory": list(inv), "inventory_year_end": list(ye)}

    def _forms(self):
        big, big2 = -123456.78, -123455.77
        u, o = self.U, self.OPT
        yield self._doc(big), self._doc(big2), ()
        for key in ("inventory", "inventory_year_end"):
            for sym, q in ((u, 100), (o, -20)):
                one = {"symbol": sym, "qty": q, "total_cost": big}
                two = dict(one, total_cost=big2)
                yield (self._doc(**{"inv" if key == "inventory" else "ye": [one]}),
                       self._doc(**{"inv" if key == "inventory" else "ye": [two]}), ())
        for f in ("gain", "proceeds", "disallowed_amount"):
            sale = {"symbol": u, "qty": -123456, "date": "2025-12-12", "gain": 0,
                    "proceeds": 0, "cost": 0}
            yield self._doc(), self._doc(), [(dict(sale, **{f: big}), dict(sale, **{f: big2}))]
        # A sale one side alone books (the other on other rows of the year).
        sale = {"symbol": u, "qty": -123456, "date": "2025-12-12", "gain": big, "proceeds": 0,
                "cost": 0}
        yield self._doc(), self._doc(), [(None, sale)]
        yield self._doc(), self._doc(), [(sale, None)]

    def test_every_form_fits(self):
        n = 0
        for accounts in (["margin"], ["margin", "second"], ["marginA", "marginB", "marginC"],
                         ["a-very-long-account-name"]):
            for books, other, rows in self._forms():
                text = AC._headline(self.U, accounts, self._Found(books, other, rows))
                head = text.split(". ", 1)[0] + "."
                n += 1
                with self.subTest(accounts=accounts, head=head):
                    self.assertLessEqual(len("Warning: Assignment delivery: " + head), 117)
                    for a in accounts:
                        self.assertIn(a, text)
        self.assertEqual(n, 4 * 10)

    def test_one_account_named_in_the_headline(self):
        books, other, rows = next(self._forms())
        self.assertEqual(AC._headline(self.U, ["margin"], self._Found(books, other, rows)),
                         "ABCDEFGH.TO in margin: 2025 gains -123,456.78 booked, -123,455.77 "
                         "the other way.")

    def test_accounts_counted_where_their_names_do_not_fit(self):
        books, other, rows = next(self._forms())
        self.assertEqual(AC._headline(self.U, ["marginA", "marginB", "marginC"],
                                      self._Found(books, other, rows)),
                         "ABCDEFGH.TO in 3 accounts: 2025 gains -123,456.78 booked, -123,455.77 "
                         "the other way. The assignments are in marginA, marginB and marginC.")


@rule(RID.CA_OPT_08)
class TestTheReplaysTakeNoCallSeriesKeyword(unittest.TestCase):
    """The other reading's walks run without the books' call-series keyword
    (the pass across the accounts reads a call series another way, TJ-6246:
    the books' walk alone), the rest of the keywords as given."""

    def test_across_accounts_is_dropped(self):
        seen = {}

        class _Rules:
            kept = ("books", "run")

            def compute_gains(self, rows, **kw):
                seen.update(kw)
                return {"transactions": []}
        kw = {"across_accounts": True, "trace": True, "made_up": 1}
        AC._walk(lambda reading: _Rules(), None, [], kw)
        self.assertEqual(seen, {"trace": False, "made_up": 1})
        self.assertIn("across_accounts", kw, "the caller's keywords are left as they were")


if __name__ == "__main__":
    unittest.main()
