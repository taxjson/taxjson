"""Opening balances (OPENING rows): a position and its cost from a broker's
positions report, which is NOT a purchase (tax-logic CA-OPEN-01..03,
US-OPEN-01..03). Synthetic data only."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule, rule_absent
from tax_rules.dual import gains_both, tx
from taxjson.rules import ids as R

from taxjson.lib.tt_format import parse_tt_line, tx_to_tt_line
from taxjson.model.transaction import TaxTransaction
from taxjson.lib.row_types import OPENING_TYPE, is_opening_row
from taxjson.lib.opening import (ATTENTION_OPENING, OpeningError,
                                 apply_opening_cutoff)
from _support.suite_child_env import child_env


def opening(day, sym, qty, total, *, lot="", account="margin",
            currency="USD"):
    """The row a .tt OPENING line becomes."""
    line = f"OPENING {day} {sym} {qty} {currency} {total}" + (
        f" {lot}" if lot else "")
    return TaxTransaction(**parse_tt_line(line, account))


def _sale_gains(res):
    return [g for g in res["transactions"] if g.get("qty")]


class TestTtLine(unittest.TestCase):
    def test_parse_fields(self):
        t = parse_tt_line("OPENING 2024-12-31 SAMPB.TO 20 CAD 204.95",
                          "margin")
        self.assertEqual(t["action"], "BUYSELL")
        self.assertEqual(t["type"], OPENING_TYPE)
        self.assertEqual((t["date"], t["date_settle"], t["time"]),
                         ("2024-12-31", "2024-12-31", "00:00:00"))
        self.assertEqual((t["quantity"], t["net_amount"]), (20.0, 204.95))
        self.assertAlmostEqual(t["price"], 10.2475)
        self.assertNotIn("lot_date", t)
        self.assertTrue(is_opening_row(t))

    def test_round_trip_and_lot_date_in_id(self):
        a = parse_tt_line("OPENING 2024-12-31 SAMPU.US 10 USD 1000 "
                          "2019-03-04", "margin")
        b = parse_tt_line("OPENING 2024-12-31 SAMPU.US 10 USD 1000 "
                          "2020-03-04", "margin")
        self.assertEqual(a["lot_date"], "2019-03-04")
        self.assertNotEqual(a["id"], b["id"])
        line = tx_to_tt_line(a)
        self.assertEqual(line, "OPENING 2024-12-31 SAMPU.US 10.00000000 "
                               "USD 1000.00000 2019-03-04")
        self.assertEqual(parse_tt_line(line, "margin")["id"], a["id"])
        # The engine row keeps the lot date (an evidence field).
        row = TaxTransaction(**a).to_dict()
        self.assertEqual(row["lot_date"], "2019-03-04")

    def test_option_price_per_share(self):
        t = parse_tt_line("OPENING 2024-12-31 SAMPU250117C00010000.US 2 "
                          "USD 300", "margin")
        self.assertAlmostEqual(t["price"], 1.5)

    def test_refusals(self):
        bad = {
            "OPENING 2024-12-31 SAMPU.US -10 USD 1000": "must be positive",
            "OPENING 2024-12-31 SAMPU.US 10 USD -5": "negative",
            "OPENING 2024-12-31 SAMPU.US 10 USD 1000 2025-01-02":
                "after the snapshot",
            "OPENING 2024-12-31 SAMPU.US 10 USD": "malformed OPENING",
            "OPENING 2024-12-31 09:30:00 SAMPU.US 10 USD 1000":
                "no time column",
            "OPENING 2024-13-31 SAMPU.US 10 USD 1000": "not a valid",
            "OPENING 2024-12-31 F:SAMPCL 1 USD 1000": "futures",
        }
        for line, msg in bad.items():
            with self.assertRaises(ValueError, msg=line) as cm:
                parse_tt_line(line, "margin", source="x.tt:1")
            self.assertIn(msg, str(cm.exception), line)


class TestNotAPurchase(unittest.TestCase):
    """An opening snapshot is not a new acquisition inside a loss window."""

    def _book(self, as_opening):
        first = (opening("2025-01-31", "SAMPX.US", 200, 2000,
                         lot="2020-05-01") if as_opening else
                 tx("BUYSELL", "2025-01-31", "SAMPX.US", 200, 2000))
        return [first, tx("BUYSELL", "2025-02-10", "SAMPX.US", -100, 800)]

    @rule(R.CA_OPEN_01)
    @rule(R.US_OPEN_01)
    def test_opening_never_replaces_a_loss(self):
        bought = gains_both(self._book(False), year=2025)
        opened = gains_both(self._book(True), year=2025)
        for c in ("canada", "usa"):
            # Canada includes the retained purchase in its pool; a US
            # partial sale cannot wash against its own acquisition.
            self.assertAlmostEqual(
                bought[c]["summary"]["total_disallowed"],
                200.0 if c == "canada" else 0.0, places=2)
            self.assertAlmostEqual(
                opened[c]["summary"]["total_disallowed"], 0.0, places=2)
            g = _sale_gains(opened[c])[0]
            self.assertAlmostEqual(g["gain"], -200.0, places=2)
            # No "recent acquisition" either: the snapshot day is not a
            # purchase date for the planning views.
            inv = {i["symbol"]: i for i in opened[c]["inventory"]}
            self.assertNotEqual(inv["SAMPX.US"].get("last_acq_date"),
                                "2025-01-31")

    @rule(R.CA_OPEN_01)
    @rule(R.US_OPEN_01)
    def test_distinct_purchase_replaces_a_loss_but_opening_does_not(self):
        results = {}
        for as_opening in (False, True):
            replacement = (
                opening("2025-01-31", "SAMPX.US", 100, 1000,
                        lot="2020-05-01", account="replacement")
                if as_opening else
                tx("BUYSELL", "2025-01-31", "SAMPX.US", 100, 1000,
                   account="replacement"))
            book = [
                tx("BUYSELL", "2024-12-02", "SAMPX.US", 100, 1000,
                   account="sale"),
                replacement,
                tx("BUYSELL", "2025-02-10", "SAMPX.US", -100, 800,
                   account="sale"),
            ]
            results[as_opening] = gains_both(book, year=2025)
        for c in ("canada", "usa"):
            with self.subTest(country=c):
                # Only a distinct recent acquisition replaces this loss.
                self.assertAlmostEqual(
                    results[False][c]["summary"]["total_disallowed"],
                    200.0, places=2)
                self.assertAlmostEqual(
                    results[True][c]["summary"]["total_disallowed"],
                    0.0, places=2)
                self.assertAlmostEqual(
                    _sale_gains(results[True][c])[0]["gain"],
                    -200.0, places=2)

    @rule(R.CA_OPEN_01)
    @rule_absent(R.CA_OPEN_01, country="usa")
    @rule(R.US_OPEN_01)
    def test_canada_pools_the_opening_us_keeps_its_lot(self):
        book = [opening("2025-01-31", "SAMPX.US", 10, 1000,
                        lot="2020-05-01"),
                tx("BUYSELL", "2025-03-03", "SAMPX.US", 10, 2000),
                tx("BUYSELL", "2025-04-01", "SAMPX.US", -10, 1700)]
        r = gains_both(book, year=2025)
        ca = _sale_gains(r["canada"])[0]
        us = _sale_gains(r["usa"])[0]
        # Canada: s.47 average cost of the opening and the purchase.
        self.assertAlmostEqual(ca["gain"], 1700 - 1500, places=2)
        # USA: FIFO sells the opening lot, held since its own date.
        self.assertAlmostEqual(us["gain"], 1700 - 1000, places=2)
        self.assertEqual(us["term"], "LONG_TERM")
        self.assertEqual(us["acquired_date"], "2020-05-01")
        self.assertEqual(ca["days_held"] > 365, False)  # last purchase

    @rule(R.US_OPEN_01)
    @rule_absent(R.US_OPEN_01, country="canada")
    @rule(R.CA_OPEN_01)
    def test_us_lot_needs_its_date_canada_does_not(self):
        book = [opening("2025-01-31", "SAMPX.US", 10, 1000),
                tx("BUYSELL", "2025-04-01", "SAMPX.US", -10, 1700)]
        from taxjson.lib.pipeline import GainsRequest, run_gains
        ca = run_gains(list(book), [], [],
                       req=GainsRequest(country="canada", taxable=True,
                                        year=2025), unconverged='caller')
        self.assertAlmostEqual(_sale_gains(ca)[0]["gain"], 700.0, places=2)
        with self.assertRaises(ValueError) as cm:
            run_gains(list(book), [], [],
                      req=GainsRequest(country="usa", taxable=True,
                                       year=2025), unconverged='caller')
        self.assertIn("no lot date", str(cm.exception))

    @rule(R.CA_OPEN_01)
    @rule(R.US_OPEN_01)
    def test_a_lot_bought_inside_the_window_is_flagged_not_denied(self):
        book = [opening("2025-01-31", "SAMPX.US", 100, 2000,
                        lot="2020-05-01"),
                opening("2025-01-31", "SAMPX.US", 100, 2000,
                        lot="2025-01-20"),
                tx("BUYSELL", "2025-02-10", "SAMPX.US", -100, 800)]
        r = gains_both(book, year=2025)
        for c in ("canada", "usa"):
            self.assertAlmostEqual(r[c]["summary"]["total_disallowed"],
                                   0.0, places=2)
            flags = [w for w in r[c]["option_replacement_warnings"]
                     if w["rule"] == "opening_lot_vs_loss"]
            self.assertEqual(len(flags), 1, c)
            self.assertEqual(flags[0]["option_acquired"], "2025-01-20")
            self.assertIn("review it by hand", r[c]["_stderr"])

    @rule(R.CA_OPEN_01)
    def test_an_opening_call_does_not_replace_the_shares(self):
        # A long call held at the snapshot is not a call bought in the
        # window (CA-SL-05 would deny the share loss).
        book = [tx("BUYSELL", "2024-06-03", "SAMPX.TO", 100, 2000,
                   currency="CAD"),
                opening("2025-01-31", "SAMPX250620C00020000.TO", 1, 150,
                        currency="CAD"),
                tx("BUYSELL", "2025-02-10", "SAMPX.TO", -100, 1500,
                   currency="CAD")]
        from taxjson.lib.pipeline import GainsRequest, run_gains
        res = run_gains(book, [], [], req=GainsRequest(
            country="canada", taxable=True, year=2025), unconverged='caller')
        self.assertAlmostEqual(res["summary"]["total_disallowed"], 0.0,
                               places=2)


class TestCutoff(unittest.TestCase):
    def _rows(self):
        return [
            tx("BUYSELL", "2023-03-01", "SAMPB.TO", 10, 100, currency="CAD"),
            tx("BUYSELL", "2023-06-01", "SAMPB.TO", -5, 70, currency="CAD"),
            tx("DIVIDEND", "2024-06-30", "SAMPB.TO", 0, 3, currency="CAD"),
            tx("BUYSELL", "2023-03-01", "SAMPC.TO", 10, 100, currency="CAD"),
            tx("BUYSELL", "2023-03-01", "SAMPB.TO", 4, 40, currency="CAD",
               account="tfsa"),
            opening("2024-12-31", "SAMPB.TO", 5, 50, currency="CAD"),
            tx("BUYSELL", "2025-02-03", "SAMPB.TO", 1, 12, currency="CAD"),
        ]

    def _apply(self, rows, **kw):
        import io
        err = io.StringIO()
        out = apply_opening_cutoff(rows, report=err, **kw)
        return out, err.getvalue()

    @rule(R.CA_OPEN_03)
    def test_earlier_rows_of_snapshot_symbols_left_out(self):
        rows = self._rows()
        out, err = self._apply(rows, year=2025, country="canada")
        kept = [(t.action, t.date, t.symbol, t.account) for t in out]
        # SAMPB.TO trades before the snapshot in margin: out.
        self.assertNotIn(("BUYSELL", "2023-03-01", "SAMPB.TO", "margin"),
                         kept)
        self.assertNotIn(("BUYSELL", "2023-06-01", "SAMPB.TO", "margin"),
                         kept)
        # Income, another symbol, another account, later rows: kept.
        for k in [("DIVIDEND", "2024-06-30", "SAMPB.TO", "margin"),
                  ("BUYSELL", "2023-03-01", "SAMPC.TO", "margin"),
                  ("BUYSELL", "2023-03-01", "SAMPB.TO", "tfsa"),
                  ("BUYSELL", "2025-02-03", "SAMPB.TO", "margin"),
                  ("BUYSELL", "2024-12-31", "SAMPB.TO", "margin")]:
            self.assertIn(k, kept)
        self.assertIn(ATTENTION_OPENING + "margin", err)
        self.assertIn("2 earlier row(s) of SAMPB.TO", err)

    @rule(R.US_OPEN_03)
    def test_us_cutoff_is_the_same(self):
        rows = [r for r in self._rows() if not is_opening_row(r)] + [
            opening("2024-12-31", "SAMPB.TO", 5, 50, lot="2023-03-01",
                    currency="USD")]
        out, _err = self._apply(rows, year=2025, country="usa",
                                base_currency="USD")
        self.assertEqual(len(out), len(rows) - 2)

    @rule(R.CA_OPEN_03)
    def test_rename_into_the_symbol_is_left_out_too(self):
        rows = [tx("BUYSELL", "2023-03-01", "SAMPOLD.TO", 10, 100,
                   currency="CAD"),
                tx("SPLIT", "2024-02-01", "SAMPOLD.TO", 1, 0, currency="",
                   symbol_new="SAMPB.TO"),
                opening("2024-12-31", "SAMPB.TO", 10, 100, currency="CAD")]
        out, _err = self._apply(rows, year=2025)
        self.assertEqual([t.action for t in out], ["BUYSELL"])
        self.assertTrue(is_opening_row(out[0]))

    @rule(R.CA_OPEN_03)
    def test_a_ticker_reused_after_its_rename_is_kept(self):
        # SAMPOLD.TO became SAMPB.TO in February; a different holding
        # bought under the reused SAMPOLD.TO in March is not the
        # snapshot's: its purchase stays, so its 2025 sale has a cost.
        rows = [tx("BUYSELL", "2024-01-02", "SAMPOLD.TO", 10, 100,
                   currency="CAD"),
                tx("SPLIT", "2024-02-03", "SAMPOLD.TO", 1, 0, currency="",
                   symbol_new="SAMPB.TO"),
                tx("BUYSELL", "2024-03-03", "SAMPOLD.TO", 10, 100,
                   currency="CAD"),
                opening("2024-12-31", "SAMPB.TO", 10, 100, currency="CAD"),
                tx("BUYSELL", "2025-04-01", "SAMPOLD.TO", -10, 300,
                   currency="CAD")]
        out, err = self._apply(rows, year=2025)
        kept = [(t.action, t.date, t.symbol) for t in out
                if not is_opening_row(t)]
        self.assertEqual(kept, [
            ("BUYSELL", "2024-03-03", "SAMPOLD.TO"),
            ("BUYSELL", "2025-04-01", "SAMPOLD.TO")])
        self.assertIn("2 earlier row(s) of SAMPB.TO", err)
        import contextlib
        import io
        from taxjson.lib.pipeline import GainsRequest, run_gains
        with contextlib.redirect_stderr(io.StringIO()):
            res = run_gains(out, [], [], req=GainsRequest(
                country="canada", taxable=True, year=2025), unconverged='caller')
        self.assertAlmostEqual(_sale_gains(res)[0]["gain"], 200.0,
                               places=2)

    @rule(R.CA_OPEN_03)
    def test_sale_of_the_tax_year_refused(self):
        rows = [tx("BUYSELL", "2025-01-10", "SAMPB.TO", 10, 100,
                   currency="CAD"),
                tx("BUYSELL", "2025-02-10", "SAMPB.TO", -5, 70,
                   currency="CAD"),
                opening("2025-03-31", "SAMPB.TO", 5, 50, currency="CAD")]
        with self.assertRaises(OpeningError) as cm:
            self._apply(rows, year=2025)
        self.assertIn("1 sale(s) of the 2025 tax year", str(cm.exception))
        # A sale of an earlier year is history the snapshot replaces.
        out, _ = self._apply(rows, year=2026)
        self.assertEqual(len(out), 1)

    # Issue #11: a short COVER is a positive-quantity row, so the sale
    # refusal above never saw it; whether a left-out row realizes a gain
    # is read from the position (walked back from the snapshot's).
    @staticmethod
    def _short_book(lot=""):
        return [tx("BUYSELL", "2024-12-02", "SYNTH.US", -10, 100,
                   account="demo"),
                tx("BUYSELL", "2025-01-06", "SYNTH.US", 10, 80,
                   account="demo"),
                tx("BUYSELL", "2025-01-15", "SYNTH.US", 5, 50,
                   account="demo"),
                opening("2025-01-31", "SYNTH.US", 5, 50, lot=lot,
                        account="demo")]

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_short_cover_of_the_tax_year_refused(self):
        book = self._short_book(lot="2025-01-15")
        # Without the snapshot the cover realizes 20 in both countries.
        r = gains_both(book[:3], year=2025)
        for c in ("canada", "usa"):
            self.assertAlmostEqual(r[c]["summary"]["total_gain"], 20.0,
                                   places=6, msg=c)
        for country in ("canada", "usa"):
            with self.assertRaises(OpeningError, msg=country) as cm:
                self._apply(self._short_book(lot="2025-01-15"),
                            year=2025, country=country,
                            base_currency="USD")
            msg = str(cm.exception)
            self.assertIn("1 short cover(s) of the 2025 tax year", msg)
            self.assertIn("2025-01-06 cover of 10 SYNTH.US", msg)
            self.assertNotIn("sale(s)", msg)
            # A cover of an earlier year is history the snapshot replaces.
            out, _ = self._apply(self._short_book(lot="2025-01-15"),
                                 year=2026, country=country,
                                 base_currency="USD")
            self.assertEqual(len(out), 1)
            self.assertTrue(is_opening_row(out[0]))

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_buy_crossing_from_short_to_long_refused(self):
        rows = [tx("BUYSELL", "2024-11-04", "SYNTH.US", -10, 100,
                   account="demo"),
                tx("BUYSELL", "2025-01-06", "SYNTH.US", 15, 120,
                   account="demo"),
                opening("2025-01-31", "SYNTH.US", 5, 40, lot="2025-01-06",
                        account="demo")]
        for country in ("canada", "usa"):
            with self.assertRaises(OpeningError, msg=country) as cm:
                self._apply(list(rows), year=2025, country=country,
                            base_currency="USD")
            self.assertIn("2025-01-06 cover of 10 SYNTH.US",
                          str(cm.exception))

    @rule(R.CA_OPEN_03)
    def test_sale_and_cover_named_together(self):
        rows = [tx("BUYSELL", "2024-11-04", "SAMPB.TO", -10, 100,
                   currency="CAD"),
                tx("BUYSELL", "2025-01-06", "SAMPB.TO", 12, 96,
                   currency="CAD"),
                tx("BUYSELL", "2025-01-10", "SAMPB.TO", 0.5, 4,
                   currency="CAD"),
                tx("BUYSELL", "2025-01-20", "SAMPB.TO", -2, 20,
                   currency="CAD"),
                opening("2025-01-31", "SAMPB.TO", 0.5, 4, currency="CAD")]
        with self.assertRaises(OpeningError) as cm:
            self._apply(rows, year=2025)
        msg = str(cm.exception)
        self.assertIn("1 sale(s) and 1 short cover(s) of the 2025 tax year",
                      msg)
        self.assertIn("(first: 2025-01-06 cover of 10 SAMPB.TO", msg)

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_buy_after_a_sale_of_unrecorded_shares_is_not_a_cover(self):
        # The books start after the shares were bought: walked back from
        # the snapshot, the 2024 sale sold shares that were held, so the
        # 2025 buy closes nothing.
        rows = [tx("BUYSELL", "2024-06-03", "SYNTH.US", -10, 100,
                   account="demo"),
                tx("BUYSELL", "2025-01-06", "SYNTH.US", 10, 80,
                   account="demo"),
                opening("2025-01-31", "SYNTH.US", 20, 160,
                        lot="2025-01-06", account="demo")]
        for country in ("canada", "usa"):
            out, err = self._apply(list(rows), year=2025, country=country,
                                   base_currency="USD")
            self.assertEqual(len(out), 1, country)
            self.assertIn("2 earlier row(s) of SYNTH.US", err)

    @rule(R.CA_OPEN_03)
    def test_cover_of_a_renamed_symbol_refused(self):
        rows = [tx("BUYSELL", "2024-11-04", "SAMPOLD.TO", -10, 100,
                   currency="CAD"),
                tx("SPLIT", "2024-12-02", "SAMPOLD.TO", 2, 0, currency="",
                   symbol_new="SAMPB.TO"),
                tx("BUYSELL", "2025-01-06", "SAMPB.TO", 20, 90,
                   currency="CAD"),
                tx("BUYSELL", "2025-01-08", "SAMPB.TO", 3, 30,
                   currency="CAD"),
                opening("2025-01-31", "SAMPB.TO", 3, 30, currency="CAD")]
        with self.assertRaises(OpeningError) as cm:
            self._apply(rows, year=2025)
        self.assertIn("2025-01-06 cover of 20 SAMPB.TO", str(cm.exception))

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_cover_before_a_split_another_account_carries_refused(self):
        # A split is the security's event: carried only by another
        # account's rows it still turns the 2 left after the cover into
        # the snapshot's 20 (walked back: 20 -> 2 -> -10, a cover of 10).
        book = [tx("BUYSELL", "2024-12-02", "SYNTH.US", -10, 100,
                   account="demo"),
                tx("BUYSELL", "2025-01-06", "SYNTH.US", 12, 96,
                   account="demo"),
                tx("SPLIT", "2025-01-10", "SYNTH.US", 10, 0,
                   account="other", currency=""),
                opening("2025-01-31", "SYNTH.US", 20, 16,
                        lot="2025-01-06", account="demo")]
        for country in ("canada", "usa"):
            with self.assertRaises(OpeningError, msg=country) as cm:
                self._apply(list(book), year=2025, country=country,
                            base_currency="USD")
            self.assertIn("2025-01-06 cover of 10 SYNTH.US",
                          str(cm.exception))
        # Carried by both accounts, the one event is undone once.
        both = book[:3] + [tx("SPLIT", "2025-01-10", "SYNTH.US", 10, 0,
                              account="demo", currency="")] + book[3:]
        with self.assertRaises(OpeningError) as cm:
            self._apply(both, year=2025)
        self.assertIn("2025-01-06 cover of 10 SYNTH.US", str(cm.exception))

    # Issue #77: a return of capital beyond the cost is a gain of its
    # year (s.40(3) / §301(c)(3)), but the ADJUST row is not a sale or a
    # cover, so a snapshot after it dropped the gain silently. The cost
    # is walked back from the snapshot's, like the quantity.
    @staticmethod
    def _roc_book(cost=0.0, *, roc=-1500.0):
        rows = [tx("BUYSELL", "2024-01-08", "SYN.TO", 100, 1000,
                   currency="CAD", account="demo"),
                tx("ADJUST", "2025-02-03", "SYN.TO", 0, roc,
                   currency="CAD", account="demo", type="roc")]
        snap = [opening("2025-03-03", "SYN.TO", 100, cost, lot="2024-01-08",
                        currency="CAD", account="demo")]
        return rows, snap

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_return_of_capital_beyond_the_cost_refused(self):
        rows, snap = self._roc_book()
        # Without the snapshot the excess (500) is a gain of 2025 in
        # both countries.
        r = gains_both(rows, year=2025)
        for c in ("canada", "usa"):
            self.assertAlmostEqual(r[c]["summary"]["total_gain"], 500.0,
                                   places=6, msg=c)
        for country in ("canada", "usa"):
            with self.assertRaises(OpeningError, msg=country) as cm:
                self._apply(rows + snap, year=2025, country=country,
                            base_currency="CAD")
            msg = str(cm.exception)
            self.assertIn("1 return(s) of capital of the 2025 tax year",
                          msg)
            self.assertIn("2025-02-03 return of capital of 1500 CAD on "
                          "SYN.TO", msg)
            self.assertIn("40(3)" if country == "canada" else "301(c)(3)",
                          msg)
            self.assertNotIn("sale(s)", msg)
            # One of an earlier year is history the snapshot replaces.
            out, _ = self._apply(rows + snap, year=2026, country=country,
                                 base_currency="CAD")
            self.assertEqual(len(out), 1)

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_return_of_capital_within_the_cost_is_history(self):
        # The snapshot's cost (400) shows the ROC (-600) stayed within
        # the cost: nothing realized, the snapshot replaces it.
        rows, snap = self._roc_book(400.0, roc=-600.0)
        for country in ("canada", "usa"):
            out, err = self._apply(rows + snap, year=2025, country=country,
                                   base_currency="CAD")
            self.assertEqual(len(out), 1, country)
            self.assertIn("2 earlier row(s) of SYN.TO", err)
        # A basis INCREASE (a notional distribution) realizes nothing.
        rows, snap = self._roc_book(1200.0, roc=200.0)
        out, _ = self._apply(rows + snap, year=2025, country="canada")
        self.assertEqual(len(out), 1)

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_return_of_capital_to_nil_then_a_buy_refused(self):
        # After the ROC took the cost to nil, a buy of the year gave the
        # position cost again: walked back past the buy, the cost at the
        # ROC is nil.
        rows, _snap = self._roc_book()
        rows.append(tx("BUYSELL", "2025-02-20", "SYN.TO", 50, 600,
                       currency="CAD", account="demo"))
        snaps = {
            # Canada: one pool of 150 shares costing 600.
            "canada": [opening("2025-03-03", "SYN.TO", 150, 600,
                               currency="CAD", account="demo")],
            # USA: the old lot at nil, the new one at 600.
            "usa": [opening("2025-03-03", "SYN.TO", 100, 0,
                            lot="2024-01-08", currency="CAD",
                            account="demo"),
                    opening("2025-03-03", "SYN.TO", 50, 600,
                            lot="2025-02-20", currency="CAD",
                            account="demo")]}
        for country, snap in snaps.items():
            with self.assertRaises(OpeningError, msg=country) as cm:
                self._apply(rows + snap, year=2025, country=country,
                            base_currency="CAD")
            self.assertIn("2025-02-03 return of capital of 1500 CAD",
                          str(cm.exception))

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_return_of_capital_on_a_closed_position_refused(self):
        # Sold in 2024, ROC paid in 2025 with no shares held, bought back
        # before the snapshot: Canada books the whole ROC as a gain
        # (ACB nil); the US engine asks for it by hand — either way the
        # snapshot must not hide it.
        rows = [tx("BUYSELL", "2024-01-08", "SYN.TO", 100, 1000,
                   currency="CAD", account="demo"),
                tx("BUYSELL", "2024-06-03", "SYN.TO", -100, 1100,
                   currency="CAD", account="demo"),
                tx("ADJUST", "2025-02-03", "SYN.TO", 0, -30,
                   currency="CAD", account="demo", type="roc"),
                tx("BUYSELL", "2025-02-20", "SYN.TO", 10, 120,
                   currency="CAD", account="demo"),
                opening("2025-03-03", "SYN.TO", 10, 120, lot="2025-02-20",
                        currency="CAD", account="demo")]
        for country in ("canada", "usa"):
            with self.assertRaises(OpeningError, msg=country) as cm:
                self._apply(list(rows), year=2025, country=country,
                            base_currency="CAD")
            self.assertIn("2025-02-03 return of capital of 30 CAD",
                          str(cm.exception))

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_return_of_capital_beyond_one_us_lot_differs_by_country(self):
        # Two lots, 100 shares each, costing 10 and 1000; a ROC of 100.
        # Canada pools the cost (1010 -> 910: nothing realized); the US
        # apportions it per share (50 a lot): the cheap lot's excess, 40,
        # is a gain (§301(c)(3)) its nil-basis snapshot lot cannot show.
        rows = [tx("BUYSELL", "2024-01-08", "SYN.TO", 100, 10,
                   currency="CAD", account="demo"),
                tx("BUYSELL", "2024-02-08", "SYN.TO", 100, 1000,
                   currency="CAD", account="demo"),
                tx("ADJUST", "2025-02-03", "SYN.TO", 0, -100,
                   currency="CAD", account="demo", type="roc")]
        r = gains_both(rows, year=2025)
        self.assertAlmostEqual(r["canada"]["summary"]["total_gain"], 0.0,
                               places=6)
        self.assertAlmostEqual(r["usa"]["summary"]["total_gain"], 40.0,
                               places=6)
        snap = [opening("2025-03-03", "SYN.TO", 100, 0, lot="2024-01-08",
                        currency="CAD", account="demo"),
                opening("2025-03-03", "SYN.TO", 100, 950, lot="2024-02-08",
                        currency="CAD", account="demo")]
        out, _ = self._apply(rows + snap, year=2025, country="canada")
        self.assertEqual(len(out), 2)
        with self.assertRaises(OpeningError) as cm:
            self._apply(rows + snap, year=2025, country="usa",
                        base_currency="CAD")
        self.assertIn("2025-02-03 return of capital of 100 CAD",
                      str(cm.exception))

    @rule(R.CA_OPEN_03)
    def test_return_of_capital_in_another_currency_refused(self):
        # The snapshot's cost is in USD, the ROC in CAD: the walk cannot
        # compare them, so the refusal errs on the loud side.
        rows, _snap = self._roc_book(400.0, roc=-600.0)
        snap = [opening("2025-03-03", "SYN.TO", 100, 300, currency="USD",
                        account="demo")]
        with self.assertRaises(OpeningError):
            self._apply(rows + snap, year=2025, country="canada")

    @rule(R.CA_OPEN_03)
    def test_a_row_without_a_time_is_at_midnight(self):
        # A consolidation (ratio 0.1) stamped 00:00:00, then a buy of the
        # same day with no time, in that order: the engines order the
        # missing time as 00:00:00, after the consolidation (its place in
        # the input breaks the tie), so the buy of 10 covers the 5 short
        # left (-50 -> -5 -> +5). Sorting the missing time first walked
        # the buy before the consolidation and saw no cover.
        rows = [tx("BUYSELL", "2024-12-02", "SAMPB.TO", -50, 500,
                   currency="CAD", account="demo"),
                tx("SPLIT", "2025-01-06", "SAMPB.TO", 0.1, 0, currency="",
                   account="demo", time="00:00:00"),
                tx("BUYSELL", "2025-01-06", "SAMPB.TO", 10, 100,
                   currency="CAD", account="demo", time=""),
                opening("2025-01-31", "SAMPB.TO", 5, 50, currency="CAD",
                        account="demo")]
        with self.assertRaises(OpeningError) as cm:
            self._apply(rows, year=2025)
        self.assertIn("2025-01-06 cover of 5 SAMPB.TO", str(cm.exception))

    @rule(R.CA_OPEN_03)
    def test_two_snapshot_dates_for_one_symbol_refused(self):
        rows = [opening("2024-12-31", "SAMPB.TO", 5, 50, currency="CAD"),
                opening("2025-06-30", "SAMPB.TO", 5, 50, currency="CAD")]
        with self.assertRaises(OpeningError) as cm:
            self._apply(rows)
        self.assertIn("one snapshot date per symbol", str(cm.exception))

    @rule(R.US_OPEN_01)
    def test_us_opening_without_lot_date_refused_before_the_engine(self):
        with self.assertRaises(OpeningError) as cm:
            self._apply([opening("2024-12-31", "SAMPB.US", 5, 50)],
                        country="usa", base_currency="USD")
        self.assertIn("no lot date", str(cm.exception))

    def test_no_opening_rows_is_a_no_op(self):
        rows = [r for r in self._rows() if not is_opening_row(r)]
        out, err = self._apply(rows, year=2025)
        self.assertIs(out, rows)
        self.assertEqual(err, "")


def _merge2(rows, *args):
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "in.json"
        src.write_text(json.dumps({"transactions": [
            r.to_dict() if hasattr(r, "to_dict") else r for r in rows]}))
        rates = Path(td) / "to_base.csv"
        rates.write_text("2019-03-04 00:00:00 USD CAD 1.33\n"
                         "2024-12-31 00:00:00 USD CAD 1.44\n"
                         "2024-12-31 00:00:00 CAD USD 0.70\n")
        r = subprocess.run(
            [sys.executable, "-m", "taxjson.bin.taxjson_merge2", "--sort",
             "--dedup", "--rates", str(rates), *args, str(src)],
            capture_output=True, text=True,
            env=child_env(PATH="/usr/bin:/bin", TAXJSON_OFFLINE="1"))
        return r


class TestCurrency(unittest.TestCase):
    @rule(R.CA_OPEN_02)
    @rule_absent(R.CA_OPEN_02, country="usa")
    @rule(R.US_OPEN_02)
    def test_foreign_cost_at_the_snapshot_rate_in_canada_only(self):
        row = opening("2024-12-31", "SAMPU.US", 10, 1000,
                      lot="2019-03-04")
        r = _merge2([row], "--to", "CAD", "--country", "canada")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)["transactions"][0]
        # The snapshot day's rate (1.44), not the lot date's (1.33).
        self.assertAlmostEqual(out["net_amount"], 1440.0, places=2)
        self.assertEqual(out["currency"], "CAD")
        # USA: a lot in another currency than USD stops the books.
        cad = opening("2024-12-31", "SAMPU.TO", 10, 1000,
                      lot="2019-03-04", currency="CAD")
        r = _merge2([cad], "--to", "USD", "--country", "usa")
        self.assertEqual(r.returncode, 1)
        self.assertIn("US-OPEN-02", r.stderr)


if __name__ == "__main__":
    unittest.main()


class TestDistributionsBeforeASnapshot(unittest.TestCase):
    """Issue #77's sibling: a taxjson.toml [[distributions]] return of
    capital is added after the cut-off, sized on the record date's
    balance — nil before a snapshot that replaced those rows. Skipped
    as a NOTE, it hid a possible gain beyond the cost: ATTENTION now."""

    def _apply(self, per_share, country):
        import io
        from contextlib import redirect_stderr
        from taxjson.bin.taxjson_apply_distributions import (
            apply_distributions)
        book = {"transactions": [
            opening("2025-03-03", "SYN.TO", 100, 0, lot="2024-01-08",
                    currency="CAD", account="demo").to_dict()]}
        err = io.StringIO()
        with redirect_stderr(err):
            _doc, n = apply_distributions(
                book, [("SYN.TO", "2025-02-03", per_share)], "demo",
                country=country)
        return n, err.getvalue()

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_return_of_capital_before_the_snapshot_is_attention(self):
        for country, law in (("canada", "ITA s.40(3)"),
                             ("usa", "IRC §301(c)(3)")):
            n, err = self._apply(-15.0, country)
            self.assertEqual(n, 0, country)
            self.assertIn("ATTENTION: [[distributions]]: SYN.TO return of "
                          "capital of 2025-02-03 is dated before the "
                          "opening snapshot of 2025-03-03", err)
            self.assertIn(f"gain of 2025 ({law})", err)

    @rule(R.CA_OPEN_03)
    def test_an_increase_before_the_snapshot_is_a_note(self):
        n, err = self._apply(0.5, "canada")
        self.assertEqual(n, 0)
        self.assertNotIn("ATTENTION", err)
        self.assertIn("(before its opening snapshot of 2025-03-03)", err)

    @rule(R.CA_OPEN_03)
    @rule(R.US_OPEN_03)
    def test_one_on_the_snapshot_day_is_applied_and_said(self):
        """2026-10 audit #26: a distribution dated on the snapshot's
        own day is applied on top of its cost (a year-end statement's
        book cost often does not carry it yet), said in a NOTE."""
        import io
        from contextlib import redirect_stderr
        from taxjson.bin.taxjson_apply_distributions import (
            apply_distributions)
        for country in ("canada", "usa"):
            book = {"transactions": [
                opening("2025-03-03", "SYN.TO", 10, 110, lot="2024-01-08",
                        currency="CAD", account="demo").to_dict()]}
            err = io.StringIO()
            with redirect_stderr(err):
                doc, n = apply_distributions(
                    book, [("SYN.TO", "2025-03-03", 1.0)], "demo",
                    country=country)
            self.assertEqual(n, 1, country)
            self.assertIn("dated on the opening snapshot's own day — "
                          "applied on top of the snapshot's cost",
                          err.getvalue())
            adj = [t for t in doc["transactions"]
                   if str(t.get("id") or "").startswith("DIST-")]
            self.assertAlmostEqual(abs(adj[0]["net_amount"]), 10.0)
        # A later record date says nothing about the snapshot.
        book = {"transactions": [
            opening("2025-03-03", "SYN.TO", 10, 110, lot="2024-01-08",
                    currency="CAD", account="demo").to_dict()]}
        err = io.StringIO()
        with redirect_stderr(err):
            apply_distributions(book, [("SYN.TO", "2025-04-03", 1.0)],
                                "demo", country="canada")
        self.assertNotIn("own day", err.getvalue())
