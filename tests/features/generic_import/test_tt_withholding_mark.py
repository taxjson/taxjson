"""A .tt DIVIDEND, DIVIDEND_IN_LIEU or TAX line carries the assumed
withholding as `withholding=assumed_15%` (backlog TJ-6177).

An RBC dividend whose export gives only the net is booked at an assumed
15% and its rows marked `withholding_basis = "assumed"` (TJ-5548). The
mark had no `.tt` token: taxjson-convert-tt and `tjs events` wrote the
lines without it (each with a warning), and pasted into a `.tt` file the
lines read as the payer's own figures, said nowhere. Now:

- both writers end such a line with `withholding=assumed_15%` (the rate
  taxjson's own), a stated row's (TJ-6176) and a plain row's with none;
  the conversion's and the views' warnings that a line loses the mark
  are gone (the views still say the rows are assumed);
- the reader marks the row again; it refuses, naming the line, the mark
  on another action, a value it does not write, another rate (pointing
  to WITHHOLD in ticker.map, or the payer's own figures with no mark), a
  dividend whose gross is more than a cent off its net grossed up at
  15%, and, by payment day, marked TAX lines that do not add up to the
  marked dividends' gross less net, a TAX line with tax and no mark
  beside them where none is marked, or none where there is tax; where
  the marked TAX lines add up, a TAX line with no mark is another row
  (the export's own) and is read; a marked TAX line with no dividend is
  read as marked; `tjs check-tt` makes the same checks and names each
  line;
- every line taxjson writes is read: each converted book and the `tjs
  events` lines, with a reversal, two payments on a day, a payment in
  lieu, a base-currency book's nets that are not whole cents, and the
  export's own TAX row (an adjustment, a refund) on a payment's day;
- round trip: an RBC project's books converted to `.tt`, alone in a
  fresh project, give the same assumed payments in `tjs divs --json`
  and `tjs slip-audit --json` (six payments, one with a same-day plain
  dividend); so do the `tjs events` lines pasted into one; a WITHHOLD
  line in force on a marked line's payment stops the run.

All data synthetic: made-up tickers ZZQX and ZZQY, broker ids of 9s and 0s.
"""
import json
import tempfile
import unittest
from pathlib import Path

from _support.rbc_assumed_withholding import (buy, build, div, export, plain, slips, t5,
                                              taxrow, tjs, tool)
from taxjson.lib.tt_format import parse_tt_line, tt_to_json, tx_to_tt_line

DIV = "DIVIDEND 2024-03-14 09:30:00 ZZQX.US 100 USD 0.9412 94.12 80.00"
TAX = "TAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.1412 14.12"
MARK = " withholding=assumed_15%"


def _read(text):
    """tt_to_json of a file holding `text`: its rows."""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "margin.tt"
        p.write_text(text, encoding="utf-8")
        return tt_to_json(p, "margin", equity=True)["transactions"]


def _refused(test, text, *said):
    with test.assertRaises(ValueError) as cm:
        _read(text)
    msg = " ".join(str(cm.exception).split())
    for s in said:
        test.assertIn(s, msg)


class TestTheLinesCarryTheMark(unittest.TestCase):

    def test_both_lines_read_back_marked(self):
        rows = _read(f"{DIV}{MARK}\n{TAX}{MARK}\n")
        self.assertEqual([(r["action"], r["gross_amount"], r["net_amount"],
                           r.get("withholding_basis")) for r in rows],
                         [("DIVIDEND", 94.12, 80.0, "assumed"),
                          ("TAX", 14.12, 14.12, "assumed")])
        self.assertEqual(parse_tt_line(f"{TAX}{MARK}").get("withholding_basis"), "assumed")
        self.assertNotIn("withholding_basis", parse_tt_line(DIV))

    def test_a_pil_line_takes_it_and_a_reversal_too(self):
        pil = ("DIVIDEND_IN_LIEU 2024-03-14 09:30:00 ZZQX.US 100 USD 0.9412 94.12 80.00"
               + MARK)
        self.assertEqual(parse_tt_line(pil)["withholding_basis"], "assumed")
        rev = "DIVIDEND 2024-03-20 09:30:00 ZZQX.US 100 USD -0.9412 -94.12 -80.00" + MARK
        self.assertEqual(parse_tt_line(rev)["withholding_basis"], "assumed")

    def test_the_writer_marks_an_assumed_row_only(self):
        row = dict(action="DIVIDEND", date="2024-03-14", time="09:30:00", symbol="ZZQX.US",
                   quantity=100, price=0.9412, gross_amount=94.12, net_amount=80.0,
                   currency="USD", withholding_basis="assumed")
        self.assertTrue(tx_to_tt_line(row).endswith(MARK), tx_to_tt_line(row))
        stated = dict(row, gross_amount=100.0, price=1.0, withholding_basis="stated",
                      withholding_rate=0.2)
        self.assertNotIn("withholding", tx_to_tt_line(stated))
        self.assertNotIn("withholding", tx_to_tt_line(dict(row, withholding_basis="")))

    def test_a_marked_tax_line_alone_is_read_as_marked(self):
        rows = _read(f"{TAX}{MARK}\n")
        self.assertEqual(rows[0]["withholding_basis"], "assumed")


class TestAWrongMarkIsRefused(unittest.TestCase):

    def test_on_another_action(self):
        _refused(self, "BUYSELL 2024-01-10 09:30:00 ZZQX.US 100 USD 20 2009.95 9.95"
                       " withholding=assumed_15%\n",
                 "margin.tt:1: withholding=assumed_15%: only a DIVIDEND, DIVIDEND_IN_LIEU or "
                 "TAX line takes withholding=")
        _refused(self, "ADJUST 2024-01-10 09:30:00 ZZQX.US USD 5 withholding=assumed_15%\n",
                 "only a DIVIDEND, DIVIDEND_IN_LIEU or TAX line takes withholding=")

    def test_a_value_taxjson_does_not_write(self):
        for value in ("assumed", "stated_20%", "assumed_x%", "15%"):
            with self.subTest(value=value):
                _refused(self, f"{DIV} withholding={value}\n",
                         f"margin.tt:1: withholding={value}: the one mark is "
                         f"withholding=assumed_15%")

    def test_another_rate_points_to_the_ticker_map_line(self):
        _refused(self, "DIVIDEND 2024-03-14 09:30:00 ZZQX.US 100 USD 1 100.00 80.00"
                       " withholding=assumed_20%\n",
                 "withholding=assumed_20%: taxjson assumes 15%, never 20%. A payer's own rate "
                 "goes in ticker.map (`WITHHOLD ZZQX.US 20`", "write the payer's own gross "
                 "and tax with no mark")

    def test_a_gross_not_grossed_up_at_15(self):
        _refused(self, "DIVIDEND 2024-03-14 09:30:00 ZZQX.US 100 USD 1 100.00 80.00"
                       f"{MARK}\n",
                 "margin.tt:1: withholding=assumed_15% marks a gross inferred from the net at "
                 "15%: net 80.00 gives gross 94.12, not 100.00 — delete the mark if these are "
                 "the payer's figures")

    def test_a_tax_line_not_its_dividends_gross_less_net(self):
        _refused(self, f"{DIV}{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.2 20.00{MARK}\n",
                 "margin.tt:2: the dividend marked withholding=assumed_15% at line 1 (ZZQX.US "
                 "2024-03-14) was inferred with tax 14.12 USD, but the TAX line 2 marked "
                 "withholding=assumed_15% gives 20.00")

    def test_a_cent_off_is_read_and_more_is_refused(self):
        # A base-currency book's figures are the native ones times a rate,
        # uncut: within a cent of the net grossed up (the owner, 2026-12-22).
        rows = _read("DIVIDEND 2024-03-14 09:30:00 ZZQX.US 100 CAD 1.27062 127.062 108.00"
                     f"{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 CAD 0.19062 19.062{MARK}\n")
        self.assertEqual([r["withholding_basis"] for r in rows], ["assumed", "assumed"])
        _refused(self, "DIVIDEND 2024-03-14 09:30:00 ZZQX.US 100 USD 0.9414 94.14 80.00"
                       f"{MARK}\n{TAX}{MARK}\n",
                 "margin.tt:1: withholding=assumed_15% marks a gross inferred from the net at "
                 "15%: net 80.00 gives gross 94.12, not 94.14")


class TestHalfMarkedLines(unittest.TestCase):
    """A marked dividend's TAX lines of its day carry its inferred tax, by
    the same check `tjs run` and `tjs check-tt` make (TJ-6177)."""

    def test_an_unmarked_tax_line(self):
        _refused(self, f"{DIV}{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.2 20.00\n",
                 "margin.tt:2: the dividend marked withholding=assumed_15% at line 1 (ZZQX.US "
                 "2024-03-14) was inferred with tax 14.12 USD, but the TAX line 2 of that day "
                 "has no mark")

    def test_no_tax_line(self):
        _refused(self, f"{DIV}{MARK}\n",
                 "margin.tt:1: the dividend marked withholding=assumed_15% at line 1 (ZZQX.US "
                 "2024-03-14) was inferred with tax 14.12 USD, but no TAX line of that day "
                 "carries withholding=assumed_15%")

    def test_marked_tax_lines_that_add_to_another_figure(self):
        _refused(self, f"{DIV}{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.2 20.00{MARK}\n"
                       f"TAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.05 5.00{MARK}\n",
                 "but the TAX lines 2, 3 marked withholding=assumed_15% give 25.00")

    def test_an_unmarked_tax_line_beside_marked_ones_that_add_up(self):
        # The export's own TAX row of the day (an adjustment, a refund):
        # another row, read as one.
        own = "TAX 2024-03-14 09:30:00 ZZQX.US 0 USD 0 6.00\n"
        rows = _read(f"{DIV}{MARK}\n{TAX}{MARK}\n{own}")
        self.assertEqual([(r["action"], r["net_amount"], r.get("withholding_basis"))
                          for r in rows], [("DIVIDEND", 80.0, "assumed"),
                                           ("TAX", 14.12, "assumed"), ("TAX", 6.0, None)])
        _refused(self, f"{DIV}{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.1 10.00{MARK}\n"
                       f"{own}", "but the TAX line 2 marked withholding=assumed_15% gives 10.00")

    def test_what_adds_up_is_read(self):
        rows = _read(f"{DIV}{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.1 10.00{MARK}\n"
                     f"TAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.0412 4.12{MARK}\n"
                     "DIVIDEND 2024-04-15 09:30:00 ZZQX.US 100 USD 0.0002 0.02 0.02"
                     f"{MARK}\n")
        self.assertEqual(len(rows), 4)


def _divs(root):
    return [(r["date"], r["gross_amount"], r["net_amount"], r.get("withholding_basis"))
            for r in json.loads(tjs(root, "divs", "--json")[1])["rows"]]


def _assumed(root):
    doc = json.loads(tjs(root, "slip-audit", "--json", check=False)[1])
    return [{k: v for k, v in e.items() if k != "source"} for e in doc["assumed_withholding"]]


class TestEveryLineTaxjsonWritesIsRead(unittest.TestCase):
    """The lines of each book taxjson converts and of `tjs events`, with a
    reversal and a re-post on one day, two payments on a day, a payment
    in lieu beside a dividend, a base-currency book's nets that are not
    whole cents, and the export's own TAX row of the symbol on a
    payment's day with no other dividend (a tax adjustment, a refund):
    read by a fresh project (TJ-6177)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        rows = (buy(), div("March 14, 2024", "80.00"), div("March 20, 2024", "-80.00"),
                div("March 20, 2024", "85.00"), div("April 15, 2024", "80.00"),
                div("April 15, 2024", "33.33"), div("May 14, 2024", "10.00"),
                div("May 14, 2024", "7.11", shares="50"), div("June 14, 2024", "80.00"),
                div("June 14, 2024", "40.00", words="PAYMENT IN LIEU OF DIVIDEND"),
                div("July 15, 2024", "50.00"), taxrow("July 15, 2024", "-6.00"),
                div("August 15, 2024", "40.00"), taxrow("August 15, 2024", "6.00"))
        cls.rbc = build(cls._tmp.name, "rbc", {"margin/rbc.csv": export(*rows)})
        tjs(cls.rbc, "run")

    def _run(self, name, lines):
        root = build(self._tmp.name, name, {"margin/margin.tt": lines})
        rc, out, err = tjs(root, "run", check=False)
        self.assertEqual(rc, 0, (out + err)[-3000:])
        return root

    def test_each_book_converted(self):
        for book in ("margin_rbc_direct.json", "margin_raw.json", "margin_base.json"):
            with self.subTest(book=book):
                rc, lines, err = tool("taxjson_convert_tt", str(self.rbc / "work" / book),
                                      cwd=self.rbc)
                self.assertEqual(rc, 0, err)
                root = self._run(f"conv_{book[7:10]}", lines)
                if book != "margin_base.json":
                    self.assertEqual(_divs(root), _divs(self.rbc))

    def test_the_events_lines(self):
        _rc, text, _err = tjs(self.rbc, "events", "2024", "margin")
        lines = [ln for ln in text.splitlines() if ln.split() and ln.split()[0] in (
            "BUYSELL", "DIVIDEND", "DIVIDEND_IN_LIEU", "TAX")]
        root = self._run("events", "\n".join(lines) + "\n")
        self.assertEqual(_divs(root), _divs(self.rbc))


class TestCheckTtSaysWhatTheRunRefuses(unittest.TestCase):
    """`tjs check-tt` makes the run's mark checks, the TAX lines' too, and
    names each line it refuses (TJ-6177)."""

    def test_each_line_the_run_refuses(self):
        text = ("BUYSELL 2024-01-10 09:30:00 ZZQX.US 100 USD 20 2009.95 9.95\n"
                f"{DIV}{MARK}\nTAX 2024-03-14 09:30:00 ZZQX.US 100 USD 0.2 20.00{MARK}\n"
                "DIVIDEND 2024-04-15 09:30:00 ZZQX.US 100 USD 0.9412 94.12 80.00"
                f"{MARK}\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = build(tmp, "chk", {"margin/margin.tt": text})
            rc, out, err = tjs(root, "check-tt", check=False)
            said = " ".join((out + err).split())
            self.assertNotEqual(rc, 0, said)
            self.assertIn("inputs/margin/margin.tt:3: the dividend marked "
                          "withholding=assumed_15% at line 2 (ZZQX.US 2024-03-14) was inferred "
                          "with tax 14.12 USD, but the TAX line 3 marked withholding=assumed_15% "
                          "gives 20.00", said)
            self.assertIn("inputs/margin/margin.tt:4: the dividend marked "
                          "withholding=assumed_15% at line 4 (ZZQX.US 2024-04-15) was inferred "
                          "with tax 14.12 USD, but no TAX line of that day carries", said)
            rc, out, err = tjs(root, "run", check=False)
            self.assertNotEqual(rc, 0)
            self.assertIn("margin.tt:3: the dividend marked withholding=assumed_15% at line 2",
                          " ".join((out + err).split()))


class TestTheRoundTrip(unittest.TestCase):
    """Six payments, the second with a same-day plain dividend."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        rows = [buy()] + [div(f"{m} 14, 2024", "80.00") for m in (
            "January", "March", "May", "July", "September", "November")]
        rows.append(plain("March 14, 2024", "40.00"))
        cls.files = {"slips/slips.toml": slips(t5())}
        cls.rbc = build(cls._tmp.name, "rbc", {"margin/rbc.csv": export(*rows), **cls.files})
        tjs(cls.rbc, "run")

    def _fresh(self, name, lines, map_text=""):
        root = build(self._tmp.name, name, {"margin/margin.tt": lines, **self.files})
        if map_text:
            (root / "ticker.map").write_text(map_text, encoding="utf-8")
        return root

    def test_the_converted_books_give_the_same_payments(self):
        for book in ("margin_rbc_direct.json", "margin_raw.json"):
            with self.subTest(book=book):
                rc, lines, err = tool("taxjson_convert_tt", str(self.rbc / "work" / book),
                                      cwd=self.rbc)
                self.assertEqual(rc, 0, err)
                self.assertNotIn("withholding", err)
                self.assertEqual(lines.count(MARK), 12, lines)
                root = self._fresh(f"conv_{book[7:10]}", lines)
                _rc, out, err = tjs(root, "run")
                self.assertIn("Warning: Assumed 15% withholding: margin: 6 dividends", out + err)
                self.assertEqual(_divs(root), _divs(self.rbc))
                self.assertEqual(len(_assumed(self.rbc)), 6)
                self.assertEqual(_assumed(root), _assumed(self.rbc))

    def test_the_events_lines_pasted_give_the_same_payments(self):
        _rc, text, err = tjs(self.rbc, "events", "2024", "margin")
        self.assertNotIn(".tt line", err)
        lines = [ln for ln in text.splitlines()
                 if ln.split() and ln.split()[0] in ("BUYSELL", "DIVIDEND", "TAX")]
        root = self._fresh("events", "\n".join(lines) + "\n")
        tjs(root, "run")
        self.assertEqual(_divs(root), _divs(self.rbc))
        self.assertEqual(_assumed(root), _assumed(self.rbc))

    def test_a_withhold_line_on_a_marked_payment_stops_the_run(self):
        root = self._fresh("mapped", f"{DIV}{MARK}\n{TAX}{MARK}\n", "WITHHOLD ZZQX.US 20\n")
        rc, out, err = tjs(root, "run", check=False)
        self.assertNotEqual(rc, 0)
        self.assertIn("margin: 2024-03-14 ZZQX.US (margin.tt): the line carries "
                      "withholding=assumed_15%, but ticker.map:1 ('WITHHOLD ZZQX.US 20') gives "
                      "the payer's rate: write the payer's figures (at 20%: gross 100.00, tax "
                      "20.00 USD) on its DIVIDEND and TAX lines with no mark, or delete the "
                      "WITHHOLD line", " ".join((out + err).split()))


if __name__ == "__main__":
    unittest.main()
