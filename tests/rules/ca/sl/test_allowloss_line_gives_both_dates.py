"""An ALLOWLOSS line may give both of a sale's dates: `ALLOWLOSS <trade
date> <symbol> [<qty>] settled=<date> reason="..."` (the owner's decision
on backlog TJ-6063: option (d), with (c) for the shape it cannot name).

With `settled=` the line's date is the trade date only, so a denied sale
whose every date another denied sale of the same units shares has a line
of its own: the entry's shapes 1, 3 and 4, each a test here. Shape 2 (one
day, one settlement date, the same units, split by a purchase) has none,
and the message says so. The message that lists each sale gives the line
to copy, with `settled=` where the trade date alone names another denied
sale. A line without `settled=` reads as before; a `settled=` that names no
denied sale, or a malformed one, stops the run naming the line.

Made-up rows only: XYZ.TO in account margin, invented prices.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from tax_rules.dual import cli, projects_both, tx
from taxjson.lib import loss_override_note as LON
from taxjson.lib import loss_overrides as LO
from taxjson.rules import ids as R

WHERE = "inputs/margin/x.tt:1"


def _book(*sales, between=False):
    """300 XYZ.TO bought in 2024 at 10.00, SALES (trade date, settlement
    date, units) each at 8.00 (a loss of 2.00 a unit), and 300 bought back
    on 2025-02-20 at 5.00, inside every sale's window: each sale's loss is
    denied in full. `between`: 10 bought after the first sale, on its
    dates (shape 2's purchase)."""
    book = [tx("BUYSELL", "2024-10-01", "XYZ.TO", 300, -3000, currency="CAD")]
    for n, (day, settle, q) in enumerate(sales):
        book.append(tx("BUYSELL", day, "XYZ.TO", -q, q * 8.0, currency="CAD",
                       settle=settle, time=f"1{n}:00:00"))
        if between and n == 0:
            book.append(tx("BUYSELL", day, "XYZ.TO", 10, -80, currency="CAD",
                           settle=settle, time="10:30:00"))
    book.append(tx("BUYSELL", "2025-02-20", "XYZ.TO", 300, -1500, currency="CAD"))
    return book


def _ov(day, qty=None, settled=None, where=WHERE, symbol="XYZ.TO"):
    line = f"ALLOWLOSS {day} {symbol}" + (f" {qty:g}" if qty else "") + (
        f" settled={settled}" if settled else "") + ' reason="r"'
    return {"account": "margin", "date": day, "symbol": symbol, "qty": qty,
            "settled": settled, "reason": "r", "where": where, "line": line}


def _items(book, *ovs):
    """The run's `loss_overrides` items for the lines OVS over BOOK."""
    from taxjson.lib.pipeline import GainsRequest, run_gains
    with contextlib.redirect_stderr(io.StringIO()):
        res = run_gains(book, (), (), req=GainsRequest(
            country="canada", taxable=True, loss_overrides=tuple(ovs)),
            unconverged="caller")
    return res["loss_overrides"]


def _named(book, day, qty=None, settled=None):
    """(status, [(trade date, settlement date, denied) of each sale the
    line names])."""
    (it,) = _items(book, _ov(day, qty, settled))
    return it["status"], [(s["date"], s["date_settle"], float(s["would_disallow"]))
                          for s in it["sales"]]


class TestTheLineReadsSettled(unittest.TestCase):

    def _parse(self, text):
        return LON.parse_line(text, "inputs/margin/x.tt:3")

    def test_settled_gives_the_sales_settlement_date(self):
        p = self._parse('ALLOWLOSS 2025-02-04 xyz.to 50 settled=2025-02-05 reason="r"')
        self.assertEqual((p["date"], p["symbol"], p["qty"], p["settled"], p["reason"]),
                         ("2025-02-04", "XYZ.TO", 50.0, "2025-02-05", "r"))
        # Without the units, and on the sale's trade day (a sale settled
        # the day it was traded).
        p = self._parse('ALLOWLOSS 2025-02-04 XYZ.TO settled=2025-02-04 reason="r"')
        self.assertEqual((p["qty"], p["settled"]), (None, "2025-02-04"))

    def test_a_line_without_it_reads_as_before(self):
        p = self._parse('ALLOWLOSS 2025-02-04 XYZ.TO 50 reason="r"')
        self.assertEqual((p["date"], p["qty"], p["settled"]), ("2025-02-04", 50.0, None))

    def test_a_malformed_settled_is_refused_naming_the_line(self):
        for tok, says in (("settled=2025-02-30", "is not a valid YYYY-MM-DD date"),
                          ("settled=", "is not a valid YYYY-MM-DD date"),
                          ('settled="2025-02-05"', "is not a valid YYYY-MM-DD date"),
                          ("settled=05/02/2025", "is not a valid YYYY-MM-DD date"),
                          ("settled=2025-02-05 settled=2025-02-06", "one settled=<date>"),
                          ("settled=2025-02-03", "is before the line's date 2025-02-04")):
            line = f'ALLOWLOSS 2025-02-04 XYZ.TO 50 {tok} reason="r"'
            with self.assertRaises(ValueError, msg=tok) as cm:
                self._parse(line)
            msg = str(cm.exception)
            self.assertIn(says, msg, tok)
            self.assertTrue(msg.startswith("inputs/margin/x.tt:3: "), msg)
            self.assertIn(repr(line), msg)
            self.assertIn("[settled=<date>]", msg)

    def test_a_row_line_with_settled_is_no_allowloss_line(self):
        self.assertIsNone(self._parse(
            "BUYSELL 2025-02-04 10:00:00 XYZ.TO -50 CAD 8.00 400.00 0.00 settled=2025-02-05"))

    def test_the_token_is_the_rows_spelling(self):
        from taxjson.lib import tt_format
        self.assertEqual(LON.SETTLED_KEY, tt_format.SETTLED_KEY)

    def test_the_state_file_checks_it(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "loss_overrides.json"
            entry = {"account": "margin", "date": "2025-02-04", "symbol": "XYZ.TO",
                     "qty": 50, "reason": "r"}
            for settled in ("2025-02-30", "2025-02-03", 20250205, ""):
                path.write_text(json.dumps([dict(entry, settled=settled)]))
                with self.assertRaises(ValueError, msg=settled) as cm:
                    LO.load_file(path)
                self.assertIn("entry 1: settled", str(cm.exception))
            for settled in ("2025-02-05", None):
                path.write_text(json.dumps([dict(entry, settled=settled)]))
                (got,) = LO.load_file(path)
                self.assertEqual(got["settled"], settled)
            path.write_text(json.dumps([entry]))
            self.assertIsNone(LO.load_file(path)[0]["settled"])

    def test_two_lines_of_one_date_differing_by_settled_are_two_sales(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "inputs" / "margin").mkdir(parents=True)
            accounts = {"margin": {"type": "taxable"}}
            two = ('ALLOWLOSS 2025-02-06 XYZ.TO 50 settled=2025-02-07 reason="r"\n'
                   'ALLOWLOSS 2025-02-06 XYZ.TO 50 settled=2025-02-10 reason="r"\n')
            (root / "inputs" / "margin" / "x.tt").write_text(two)
            got = LO.read_project(root, accounts)
            self.assertEqual([p["settled"] for p in got], ["2025-02-07", "2025-02-10"])
            (root / "inputs" / "margin" / "x.tt").write_text(
                two + 'ALLOWLOSS 2025-02-06 XYZ.TO 50 settled=2025-02-10 reason="s"\n')
            with self.assertRaises(LO.LossOverrideError) as cm:
                LO.read_project(root, accounts)
            self.assertIn("x.tt:3: the same sale is named twice", str(cm.exception))


class TestEachShapeHasItsLine(unittest.TestCase):
    """The entry's shapes: every sale of 50 units, each denied 100.00."""

    def _alone(self, book, day, qty=50.0):
        """An ambiguous line's message, and per sale (trade date,
        settlement date, the line's date and `settled=` that name it
        alone)."""
        (it,) = _items(book, _ov(day, qty))
        self.assertEqual(it["status"], LO.STATUS_AMBIGUOUS)
        (msg,) = LO.problems([it])
        return msg, [(s["date"], s["date_settle"], s["alone"], s["alone_settled"])
                     for s in it["sales"]]

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_shape_1_the_middle_of_three_days_in_a_row(self):
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-05", 50),
                     ("2025-02-05", "2025-02-06", 50))
        for qty in (50.0, None):
            self.assertEqual(_named(book, "2025-02-04", qty, "2025-02-05"),
                             (LO.STATUS_APPLIED, [("2025-02-04", "2025-02-05", 100.0)]), qty)
        msg, each = self._alone(book, "2025-02-04")
        self.assertIn(each[1], [("2025-02-04", "2025-02-05", "2025-02-04", "2025-02-05")])
        self.assertIn("2025-02-04 settling 2025-02-05 (50 units, 100.00 denied): "
                      "`ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-05 ...`", msg)
        # The first sale's trade date names it alone: no settled= for it.
        self.assertIn("2025-02-03 settling 2025-02-04 (50 units, 100.00 denied): "
                      "`ALLOWLOSS 2025-02-03 XYZ.TO 50 ...`", msg)

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_the_line_given_is_the_trade_date_then_settled(self):
        # Two days in a row: the second sale's settlement date alone
        # names it, and still works, but the line the message gives is
        # its trade date with settled= (the owner's form, TJ-6063).
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-05", 50))
        msg, each = self._alone(book, "2025-02-04")
        self.assertEqual(each, [("2025-02-03", "2025-02-04", "2025-02-03", None),
                                ("2025-02-04", "2025-02-05", "2025-02-04", "2025-02-05")])
        self.assertIn("`ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-05 ...`", msg)
        self.assertEqual(_named(book, "2025-02-05", 50.0),
                         (LO.STATUS_APPLIED, [("2025-02-04", "2025-02-05", 100.0)]))

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_shape_3_a_sale_settling_its_trade_day(self):
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-04", 50))
        self.assertEqual(_named(book, "2025-02-04", 50.0, "2025-02-04"),
                         (LO.STATUS_APPLIED, [("2025-02-04", "2025-02-04", 100.0)]))
        msg, _each = self._alone(book, "2025-02-04")
        self.assertIn("2025-02-04 settling 2025-02-04 (50 units, 100.00 denied): "
                      "`ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-04 ...`", msg)

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_shape_4_three_sales_on_three_dates(self):
        sales = (("2025-02-06", "2025-02-07", 50), ("2025-02-06", "2025-02-10", 50),
                 ("2025-02-07", "2025-02-10", 50))
        book = _book(*sales)
        for day, settle, _q in sales:
            for qty in (50.0, None):
                self.assertEqual(_named(book, day, qty, settle),
                                 (LO.STATUS_APPLIED, [(day, settle, 100.0)]), (day, settle, qty))
        msg, each = self._alone(book, "2025-02-07")
        self.assertEqual(each, [("2025-02-06", "2025-02-07", "2025-02-06", "2025-02-07"),
                                ("2025-02-07", "2025-02-10", "2025-02-07", "2025-02-10")])
        self.assertNotIn("none", msg)

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_the_total_of_shape_4s_first_two_gives_each_its_line(self):
        # The trade date with the two sales' total units names neither
        # (TJ-5995): each one's settlement date names the third sale too,
        # and its trade date the other, so each takes settled= (it said
        # "none" for both). Sales whose settlement date names them alone
        # keep "dated its settlement date".
        book = _book(("2025-02-06", "2025-02-07", 50), ("2025-02-06", "2025-02-10", 50),
                     ("2025-02-07", "2025-02-10", 50))
        (it,) = _items(book, _ov("2025-02-06", 100.0))
        (msg,) = LO.problems([it])
        self.assertIn("are 2 sales that settle on different days: one line per denied "
                      "sale (2025-02-07: 50 units, 100.00 denied: `ALLOWLOSS 2025-02-06 "
                      "XYZ.TO 50 settled=2025-02-07 ...`; 2025-02-10: 50 units, 100.00 "
                      "denied: `ALLOWLOSS 2025-02-06 XYZ.TO 50 settled=2025-02-10 ...`)", msg)
        book = _book(("2025-02-06", "2025-02-07", 50), ("2025-02-06", "2025-02-10", 50))
        (it,) = _items(book, _ov("2025-02-06", 100.0))
        (msg,) = LO.problems([it])
        self.assertIn("one line per denied sale, dated its settlement date (2025-02-07: "
                      "50 units, 100.00 denied; 2025-02-10: 50 units, 100.00 denied)", msg)

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_shape_2_a_sell_down_split_by_a_purchase_has_no_line(self):
        # Two sales with every date and their units alike: settled= names
        # both, and the message still says none names either (option c).
        book = _book(("2025-02-06", "2025-02-07", 50), ("2025-02-06", "2025-02-07", 50),
                     between=True)
        (it,) = _items(book, _ov("2025-02-06", 50.0, "2025-02-07"))
        self.assertEqual(it["status"], LO.STATUS_AMBIGUOUS)
        (msg,) = LO.problems([it])
        self.assertIn("names 2 denied sales of XYZ.TO sold 2025-02-06 settling "
                      "2025-02-07 (50 units)", msg)
        self.assertEqual(msg.count("none, a denied sale of the same units shares "
                                   "each of its dates"), 2)
        self.assertNotIn("`ALLOWLOSS", msg)

    @rule(R.CA_SL_18)
    def test_a_settled_that_names_no_denied_sale_stops_the_run(self):
        # The sale of 02-04 settled 02-05: a line saying 02-06 names
        # nothing (never the 02-04 sale), and the message lists the day's
        # trades with their settlement dates and gives the line with the
        # sale's own settlement date — never a sale a day off (it gave
        # the 02-03 sale's line).
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-05", 50),
                     ("2025-02-05", "2025-02-06", 50))
        (it,) = _items(book, _ov("2025-02-04", 50.0, "2025-02-06"))
        self.assertEqual((it["status"], it["sales"], it["settled"]),
                         (LO.STATUS_UNMATCHED, [], "2025-02-06"))
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-06 "
                              "reason=\"r\"' — no denied loss matches XYZ.TO sold 2025-02-04 "
                              "settling 2025-02-06 (50 units) in account margin; that day's "
                              "trades in account margin: XYZ.TO -50 settled 2025-02-05; the "
                              "books have a sale of XYZ.TO traded 2025-02-04, settled "
                              "2025-02-05 — write `ALLOWLOSS 2025-02-04 XYZ.TO 50 "
                              "settled=2025-02-05 ...` (`tjs wash-sales` lists the denied ones; "
                              "the symbol as the books spell it)")
        # A trade day with no trade: no hint at all.
        (it,) = _items(book, _ov("2025-02-08", None, "2025-02-10"))
        (msg,) = LO.problems([it])
        self.assertEqual(msg, f"{WHERE}: 'ALLOWLOSS 2025-02-08 XYZ.TO settled=2025-02-10 "
                              "reason=\"r\"' — no denied loss matches XYZ.TO sold 2025-02-08 "
                              "settling 2025-02-10 in account margin; account margin has no "
                              "trade traded that day (`tjs wash-sales` lists the denied ones; "
                              "the symbol as the books spell it)")

    @rule(R.CA_SL_18)
    def test_the_spelling_hint_keeps_settled(self):
        # The sale is booked as XYZ.TO; the line spelled XYZ.US: the line
        # the hint gives keeps the line's settled=.
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-05", 50))
        (it,) = _items(book, _ov("2025-02-04", 50.0, "2025-02-05", symbol="XYZ.US"))
        self.assertEqual(it["status"], LO.STATUS_UNMATCHED)
        (msg,) = LO.problems([it])
        self.assertIn("the books spell this sale XYZ.TO — write `ALLOWLOSS 2025-02-04 "
                      "XYZ.TO 50 settled=2025-02-05 ...`", msg)

    @rule(R.CA_SL_18)
    def test_the_spelling_hint_takes_the_sales_own_settlement_date(self):
        # The line spelled XYZ.US with a wrong settled=: the hint's line
        # takes the booked sale's settlement date (it kept 02-06, which
        # names nothing).
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-05", 50))
        (it,) = _items(book, _ov("2025-02-04", 50.0, "2025-02-06", symbol="XYZ.US"))
        (msg,) = LO.problems([it])
        self.assertIn("the books spell this sale XYZ.TO — write `ALLOWLOSS 2025-02-04 "
                      "XYZ.TO 50 settled=2025-02-05 ...`", msg)

    @rule(R.CA_SL_18)
    def test_a_line_without_settled_names_what_it_named(self):
        # Shape 1's middle date without settled= names the first sale (by
        # its settlement date) and the middle one (by its trade date).
        book = _book(("2025-02-03", "2025-02-04", 50), ("2025-02-04", "2025-02-05", 50),
                     ("2025-02-05", "2025-02-06", 50))
        (it,) = _items(book, _ov("2025-02-04", 50.0))
        self.assertEqual((it["status"], [(s["date"], s["date_settle"]) for s in it["sales"]]),
                         (LO.STATUS_AMBIGUOUS, [("2025-02-03", "2025-02-04"),
                                                ("2025-02-04", "2025-02-05")]))
        self.assertIsNone(it["settled"])

    @rule(R.CA_SL_18)
    def test_one_sale_by_both_spellings_is_named_twice(self):
        book = _book(("2025-02-06", "2025-02-07", 50))
        items = _items(book, _ov("2025-02-06", 50.0, "2025-02-07"),
                       _ov("2025-02-07", None, None, where="inputs/margin/x.tt:2"))
        self.assertEqual([it["status"] for it in items], [LO.STATUS_APPLIED] * 2)
        (msg,) = LO.problems(items)
        self.assertIn("inputs/margin/x.tt:2: 'ALLOWLOSS 2025-02-07 XYZ.TO reason=\"r\"' — "
                      "names the same sale as inputs/margin/x.tt:1", msg)


_ROWS = ("BUYSELL 2024-10-01 10:00:00 XYZ.TO 300 CAD 10.00 3000.00 0.00\n"
         "BUYSELL 2025-02-03 10:00:00 XYZ.TO -50 CAD 8.00 400.00 0.00 settled=2025-02-04\n"
         "BUYSELL 2025-02-04 11:00:00 XYZ.TO -50 CAD 8.00 400.00 0.00 settled=2025-02-05\n"
         "BUYSELL 2025-02-05 12:00:00 XYZ.TO -50 CAD 8.00 400.00 0.00 settled=2025-02-06\n"
         "BUYSELL 2025-02-20 10:00:00 XYZ.TO 300 CAD 5.00 1500.00 0.00\n")


class TestTheRunReadsSettled(unittest.TestCase):

    @staticmethod
    def _project(td, line):
        return projects_both(td, files={"inputs/margin/m.tt": _ROWS + line + "\n"})["canada"]

    @rule(R.CA_SL_18)
    def test_the_middle_sales_line_runs_and_files_its_position(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(
                td, 'ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-05 reason="r"')
            r = cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            doc = json.loads(cli(root, "sum", "--json").stdout)
        (fp,) = doc["filing_positions"]
        self.assertEqual((fp["date"], fp["date_settle"], fp["qty"]),
                         ("2025-02-04", "2025-02-05", 50.0))
        self.assertAlmostEqual(fp["would_disallow"], 100.0)

    @rule(R.CA_SL_18)
    def test_a_bad_settled_stops_the_run_naming_the_line(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(
                td, 'ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-31 reason="r"')
            r = cli(root, "run", "--no-input")
            out = " ".join((r.stdout + r.stderr).split())
            self.assertNotEqual(r.returncode, 0, out)
            self.assertIn("inputs/margin/m.tt:6: ALLOWLOSS settled= '2025-02-31' is not "
                          "a valid YYYY-MM-DD date", out)
            (root / "inputs" / "margin" / "m.tt").write_text(
                _ROWS + 'ALLOWLOSS 2025-02-04 XYZ.TO 50 settled=2025-02-06 reason="r"\n')
            r = cli(root, "run", "--no-input")
            out = " ".join((r.stdout + r.stderr).split())
            self.assertNotEqual(r.returncode, 0, out)
            self.assertIn("inputs/margin/m.tt:6: 'ALLOWLOSS 2025-02-04 XYZ.TO 50 "
                          "settled=2025-02-06 reason=\"r\"' — no denied loss matches "
                          "XYZ.TO sold 2025-02-04 settling 2025-02-06 (50 units)", out)


if __name__ == "__main__":
    unittest.main()
