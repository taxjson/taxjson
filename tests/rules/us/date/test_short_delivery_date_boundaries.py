"""TJ-5498/5517: separate short entry, covering trade and delivery dates.

Reg. 1.1091-1(g), IRC 1233(b)(2), and Rev. Rul. 2002-44. The PIL control
rejects the original TJ-5516 claim: IRC 263(h)(4)(A) suspends the clock
once the covering purchase creates an obligation to acquire the shares.
"""
import contextlib
import copy
import io
import json
import tempfile
import unittest

from tax_rules import rule, rule_absent
from tax_rules.dual import gains_both, tx
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.row_types import LOT_MOVE_TYPE
from taxjson.lib.tax_forms import build_8949
from taxjson.rules import ids as R
from _support.us_reports import _project, _tjs


def _trade(day, qty, cash, account="margin", **kw):
    return tx("BUYSELL", day, "SYN.US", qty, cash, account=account, **kw)


def _move(day, qty, source="long", target="short"):
    description = f"own-account move #1: {source} -> {target} (synthetic)"
    return [tx("TRANSFER", day, "SYN.US", q, 0, account=account,
               type=LOT_MOVE_TYPE, description=description)
            for q, account in ((-qty, source), (qty, target))]


def _run(rows, wash=False, **kw):
    with contextlib.redirect_stderr(io.StringIO()):
        return USATaxRules().compute_gains(copy.deepcopy(rows),
            per_account_basis=True, detect_wash_sales=wash,
            **{"lots_at": "2026-12-31", **kw})


def _cover(result):
    return next(row for row in result["transactions"]
                if row.get("direction") == "SHORT")


@rule(R.US_HOLD_01, R.US_DATE_01)
class TestDeliveryHoldingPeriod(unittest.TestCase):
    @rule_absent(R.US_HOLD_01, country="canada")
    @rule_absent(R.US_DATE_01, country="canada")
    def test_reset_uses_delivery_and_public_form_keeps_legal_year(self):
        rows = [_trade("2025-01-02", 10, 100, "long"),
                _trade("2025-12-01", -10, 100),
                _trade("2025-12-30", 10, 110, settle="2026-01-02"),
                _trade("2026-12-31", -10, 120, "long")]
        both = gains_both(rows, year=2026, tax_date="trade", per_account_basis=True)
        us_long = next(r for r in both["usa"]["transactions"] if r["account"] == "long")
        self.assertEqual((us_long["gain"], us_long["term"], us_long["holding_period_reset"]),
                         (20, "SHORT_TERM", "2026-01-02"))
        self.assertTrue(all("holding_period_reset" not in r for r in both["canada"]["transactions"]))
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, [
                "BUYSELL 2025-12-01 10:00:00 SYN.US -10 USD 10 100 0",
                "BUYSELL 2025-12-30 10:00:00 SYN.US 10 USD 11 110 0 settled=2026-01-02",
            ], year=2026, more_toml='\n[accounts.long]\ntype="taxable"\n')
            long = root / "inputs" / "long"
            long.mkdir()
            (long / "book.tt").write_text(
                "BUYSELL 2025-01-02 10:00:00 SYN.US 10 USD 10 100 0\n"
                "BUYSELL 2026-12-31 10:00:00 SYN.US -10 USD 12 120 0\n")
            _tjs(root, "run", "--no-input")
            form = json.loads(_tjs(root, "form-export", "--json").stdout)
            self.assertEqual(form["part_II"], [])
            self.assertEqual(sorted(r["gain"] for r in form["part_I"]), [-10, 20])
            self.assertEqual({r["date_sold"] for r in form["part_I"]},
                             {"2026-01-02", "2026-12-31"})

    def test_disposal_before_delivery_resets_at_earlier_disposal(self):
        result = _run([_trade("2025-01-02", 10, 100, "long"),
            _trade("2025-12-01", -10, 100),
            _trade("2025-12-30", 10, 110, settle="2026-01-05"),
            _trade("2026-01-02", -10, 120, "long")])
        sale = next(r for r in result["transactions"] if r["account"] == "long")
        self.assertEqual(sale["holding_period_reset"], "2026-01-02")
        self.assertEqual(sale["term"], "SHORT_TERM")

    def test_cover_purchase_uses_capacity_before_another_purchase(self):
        result = _run([_trade("2025-12-01", -10, 100),
            _trade("2025-12-30", 10, 110, settle="2026-01-05"),
            _trade("2025-12-31", 10, 100, "long"),
            _trade("2027-01-04", -10, 120, "long")])
        sale = next(r for r in result["transactions"] if r["account"] == "long")
        self.assertNotIn("holding_period_reset", sale)
        self.assertEqual(sale["term"], "LONG_TERM")

    def test_cover_purchase_excess_long_shares_keep_their_acquisition_period(self):
        result = _run([_trade("2025-12-01", -10, 100),
            _trade("2025-12-30", 25, 250, settle="2026-01-05"),
            _trade("2026-12-31", -15, 180)])
        sale = next(r for r in result["transactions"] if r["direction"] == "LONG")
        self.assertNotIn("holding_period_reset", sale)
        self.assertEqual((sale["gain"], sale["term"]), (30, "LONG_TERM"))

    def test_acquisition_after_partial_cover_reserves_only_unallocated_units(self):
        result = _run([_trade("2025-12-01", -10, 100),
            _trade("2025-12-30", 4, 44, settle="2026-01-05"),
            _trade("2025-12-31", 10, 100, "long"),
            _trade("2026-01-06", 6, 66),
            _trade("2027-01-04", -10, 120, "long")])
        sales = [r for r in result["transactions"] if r["account"] == "long"]
        self.assertEqual({(r["qty"], r["term"], r.get("holding_period_reset"))
                          for r in sales}, {(6, "SHORT_TERM", "2026-01-06"),
                                           (4, "LONG_TERM", None)})

    def test_partial_cover_move_and_split_keep_pending_units(self):
        rows = [_trade("2025-01-02", 10, 100, "long"),
            _trade("2025-12-01", -10, 100),
            _trade("2025-12-30", 4, 44, settle="2026-01-05")]
        rows += _move("2025-12-31", 10, "long", "moved")
        rows += [tx("SPLIT", "2026-01-02", "SYN.US", 2, 0, account="moved"),
                 _trade("2026-01-06", -20, 120, "moved")]
        result = _run(rows)
        sales = [r for r in result["transactions"] if r["account"] == "moved"]
        self.assertEqual({(r["qty"], r["holding_period_reset"]) for r in sales},
                         {(8, "2026-01-05"), (12, "2026-01-06")})
        self.assertEqual(sum(r["gain"] for r in sales), 20)

    def test_snapshots_capture_before_and_after_delivery_without_a_later_trade(self):
        base = [_trade("2025-01-02", 10, 100, "long"),
                _trade("2025-12-01", -10, 100),
                _trade("2025-12-30", 10, 110, settle="2026-01-02")]
        for extra in ([], [_trade("2026-01-03", 1, 1, "other")]):
            with self.subTest(later_row=bool(extra)):
                before = _run(base + extra, lots_at="2025-12-31", year_end="2026-12-31")
                after = _run(base + extra, lots_at="2026-01-03", year_end="2025-12-31")
                old, = [r for r in before["lots_at"] if r["account"] == "long"]
                new, = [r for r in after["lots_at"] if r["account"] == "long"]
                self.assertEqual(old["holding_start"], "2025-01-02")
                self.assertEqual(new["holding_start"], "2026-01-02")

    def test_final_lots_show_a_delivery_recorded_after_the_last_row(self):
        # The book ends on the cover; its delivery is recorded for January 2.
        result = _run([_trade("2025-01-02", 10, 100, "long"),
            _trade("2025-12-01", -10, 100),
            _trade("2025-12-30", 10, 110, settle="2026-01-02")], lots_at=None)
        held, = result["inventory"]
        self.assertEqual((held["account"], held["holding_start_date"]),
                         ("long", "2026-01-02"))


@rule(R.US_WASH_05, R.US_BASIS_05)
class TestPreownedShortWashDate(unittest.TestCase):
    def _book(self, replacement_qty=10, replacement_day="2025-10-16", acquired="2025-06-04"):
        return [_trade(acquired, 10, 100, "long"),
                _trade("2025-10-15", -10, 75, "short"),
                _trade(replacement_day, replacement_qty, 75, "new")]

    def test_irs_example_and_reshort_use_entry_window(self):
        for qty, basis in ((10, 100), (-10, -50)):
            with self.subTest(replacement_qty=qty):
                result = _run(self._book(qty) + _move("2025-11-19", 10), wash=True)
                cover = _cover(result)
                self.assertEqual((cover["date"], cover["wash_effective_date"],
                                  cover["gain"], cover["disallowed_amount"]),
                                 ("2025-11-19", "2025-10-15", 0, 25))
                lot, = result["lots_at"]
                self.assertEqual((lot["basis"], lot["deferred"]), (basis, 25))
                form = build_8949(result["transactions"], 2025)
                self.assertEqual(form["part_I"][0]["adjustment"], 25)

    def test_public_irs_example_exports_wash_adjustment_on_delivery(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, [
                "BUYSELL 2025-10-15 10:00:00 SYN.US -10 USD 7.5 75 0",
            ], year=2025, more_toml='\n[accounts.long]\ntype="taxable"\n'
                 '\n[accounts.new]\ntype="taxable"\n')
            for account, line in (("long", "BUYSELL 2025-06-04 10:00:00 SYN.US 10 USD 10 100 0"),
                                  ("new", "BUYSELL 2025-10-16 10:00:00 SYN.US 10 USD 7.5 75 0")):
                folder = root / "inputs" / account
                folder.mkdir()
                (folder / "book.tt").write_text(line + "\n")
            for account, quantity in (("long", -10), ("margin", 10)):
                (root / "inputs" / account / "transfer.csv").write_text(
                    "Statement,Header,Field Name,Field Value\n"
                    "Statement,Data,BrokerName,Interactive Brokers LLC\n"
                    "Transfers,Header,Asset Category,Currency,Symbol,Date,Type,"
                    "Direction,Xfer Company,Xfer Account,Qty,Xfer Price,"
                    "Market Value,Realized P/L,Cash Amount,Code\n"
                    "Transfers,Data,Stocks,USD,SYN,2025-11-19,ACATS,"
                    f"{'Out' if quantity < 0 else 'In'},Other Broker,99900099,"
                    f"{quantity},0,{quantity},0,0,\n")
            _tjs(root, "run", "--no-input")
            form = json.loads(_tjs(root, "form-export", "--json").stdout)
            row, = form["part_I"]
            self.assertEqual((row["date_sold"], row["cost"], row["proceeds"],
                              row["adjustment"], row["gain"]),
                             ("2025-11-19", 100, 75, 25, 0))

    def test_same_day_original_execution_order_controls_entry_exception(self):
        for clock, expected in (("09:00:00", 25), ("11:00:00", 0)):
            with self.subTest(acquired_time=clock):
                rows = self._book(acquired="2025-10-15")
                rows[0].time = clock
                cover = _cover(_run(rows + _move("2025-11-19", 10), wash=True))
                self.assertEqual(cover["disallowed_amount"], expected)
        rows = self._book(acquired="2025-10-15")
        rows[0].time = ""
        with self.assertRaisesRegex(ValueError, "original execution order is unknown"):
            _run(rows + _move("2025-11-19", 10), wash=True)

    def test_split_changes_delivery_units_without_moving_wash_window(self):
        rows = self._book()
        rows += [tx("SPLIT", "2025-11-03", "SYN.US", 2, 0, account="short")]
        result = _run(rows + _move("2025-11-19", 20), wash=True)
        cover = _cover(result)
        self.assertEqual((cover["qty"], cover["disallowed_amount"]), (20, 25))
        self.assertEqual(cover["wash_replacements"][0]["match_qty"], 20)
        lot, = result["lots_at"]
        self.assertEqual((lot["qty"], lot["basis"]), (20, 100))

    def test_window_is_not_delivery_window_and_later_acquisition_does_not_qualify(self):
        for replacement, acquired in (("2025-11-16", "2025-06-04"),
                                      ("2025-10-16", "2025-10-17")):
            with self.subTest(replacement=replacement, acquired=acquired):
                result = _run(self._book(-10, replacement, acquired)
                              + _move("2025-11-19", 10), wash=True)
                self.assertEqual(_cover(result)["gain"], -25)

    def test_preowned_old_symbol_window_survives_rename_before_delivery(self):
        for replacement_qty, basis in ((10, 100), (-10, -50)):
            with self.subTest(replacement_qty=replacement_qty):
                rows = [tx("BUYSELL", "2025-06-04", "OLD.US", 10, 100, account="long"),
                    tx("BUYSELL", "2025-10-15", "OLD.US", -10, 75, account="short"),
                    tx("BUYSELL", "2025-10-16", "OLD.US", replacement_qty, 75, account="new"),
                    tx("SPLIT", "2025-11-03", "OLD.US", 2, 0, account="short", symbol_new="NEW.US")]
                moved = _move("2025-11-19", 20)
                for row in moved:
                    row.symbol = "NEW.US"
                result = _run(rows + moved, wash=True)
                cover = _cover(result)
                self.assertEqual((cover["symbol"], cover["qty"], cover["disallowed_amount"]),
                                 ("NEW.US", 20, 25))
                self.assertEqual(cover["wash_effective_date"], "2025-10-15")
                lot, = result["lots_at"]
                self.assertEqual((lot["symbol"], lot["basis"]), ("NEW.US", basis))

    def test_cash_cover_of_preexisting_short_does_not_take_entry_exception(self):
        rows = self._book()
        rows.append(_trade("2025-11-19", 10, 100, "short"))
        cover = _cover(_run(rows, wash=True))
        self.assertEqual(cover["gain"], -25)
        self.assertEqual(cover["wash_effective_date"], "2025-11-19")
        self.assertNotIn("delivered_acquisition_id", cover)

    def test_partial_original_purchase_cannot_replace_its_own_delivered_shares(self):
        rows = [_trade("2025-10-01", 20, 200, "long"),
                _trade("2025-10-15", -10, 75, "short")]
        result = _run(rows + _move("2025-11-19", 10), wash=True)
        self.assertEqual(_cover(result)["gain"], -25)
        self.assertEqual(result["lots_at"][0]["basis"], 100)

    def test_retained_and_sold_fills_of_delivered_order_are_not_replacements(self):
        rows = [_trade("2025-10-01", 5, cash, "long") for cash in (50, 60, 70)]
        rows += [_trade("2025-10-15", -5, 40, "short"),
                 _trade("2025-10-18", -5, 80, "long")]
        result = _run(rows + _move("2025-11-19", 5), wash=True)
        cover = _cover(result)
        self.assertEqual((cover["gain"], cover["disallowed_amount"]), (-20, 0))
        sale = next(r for r in result["transactions"] if r["account"] == "long")
        self.assertEqual(sale["gain"], 30)
        self.assertEqual(result["lots_at"][0]["basis"], 70)

    def test_replacement_sold_before_delivery_gets_basis_adjustment(self):
        rows = self._book() + [_trade("2025-10-20", -10, 90, "new")]
        result = _run(rows + _move("2025-11-19", 10), wash=True)
        self.assertEqual(_cover(result)["disallowed_amount"], 25)
        replacement = next(r for r in result["transactions"] if r["account"] == "new")
        self.assertEqual((replacement["cost"], replacement["gain"]), (100, -10))

    def test_long_and_short_candidates_compete_in_acquisition_order(self):
        rows = self._book(-5) + [_trade("2025-10-17", 10, 80, "later")]
        result = _run(rows + _move("2025-11-19", 10), wash=True)
        replacements = [r for cover in result["transactions"]
                        for r in cover.get("wash_replacements", [])]
        self.assertEqual([(r["account"], r["match_qty"]) for r in replacements],
                         [("new", 5), ("later", 5)])
        self.assertEqual(sum(r.get("basis_bump", r.get("proceeds_reduction", 0))
                             for r in replacements), 25)

    def test_ordinary_cash_cover_window_uses_delivery_not_cover_trade(self):
        for replacement, expected in (("2025-03-06", 50),
                                      ("2025-03-07", 50),
                                      ("2025-03-08", 0)):
            with self.subTest(replacement=replacement):
                result = _run([_trade("2025-01-02", -10, 100),
                    _trade("2025-02-04", 10, 150, settle="2025-02-05"),
                    _trade(replacement, -10, 100, "new")], wash=True)
                cover = _cover(result)
                self.assertEqual(cover["disallowed_amount"], expected)
                self.assertEqual(cover["wash_effective_date"], "2025-02-05")
                self.assertEqual(cover["date"], "2025-02-04")

    def test_preowned_retest_keeps_original_entry_window_and_long_side(self):
        rows = [_trade("2023-06-01", 10, 200, "source"),
                _trade("2025-09-20", 10, 75, "rep"),
                _trade("2025-10-01", 10, 100, "long"),
                _trade("2025-10-15", -10, 110, "short")]
        rows += _move("2025-10-20", 10)
        rows += [_trade("2025-10-25", -10, 100, "source")]
        result = _run(rows, wash=True)
        cover = _cover(result)
        self.assertEqual((cover["gain"], cover["disallowed_amount"]), (0, 90))
        self.assertIn("basis_bump", cover["wash_replacements"][0])
        lot, = result["lots_at"]
        self.assertEqual((lot["account"], lot["basis"]), ("rep", 165))

    def test_ordinary_retest_uses_delivery_window_but_not_long_purchases(self):
        result = _run([_trade("2025-08-01", -10, 100, "source"),
            _trade("2025-09-25", 10, 75, "long"),
            _trade("2025-10-01", -10, 100, "short"),
            _trade("2025-10-20", 10, 90, "short", settle="2025-10-22"),
            _trade("2025-10-25", 10, 200, "source"),
            _trade("2025-11-21", -10, 100, "rep")], wash=True)
        cover = _cover(result)
        self.assertEqual((cover["gain"], cover["disallowed_amount"]), (0, 90))
        self.assertEqual(cover["wash_replacements"][0]["account"], "rep")
        lots = {r["account"]: r for r in result["lots_at"]}
        self.assertEqual(lots["long"]["basis"], 75)
        self.assertEqual(lots["rep"]["basis"], -10)


@rule(R.US_INC_04)
class TestPilCoverContractSuspension(unittest.TestCase):
    def test_cover_purchase_suspends_clock_until_delivery(self):
        rows = [_trade("2025-01-02", -10, 100),
                tx("DIVIDEND_IN_LIEU", "2025-02-03", "SYN.US", 0, -5,
                   gross_amount=-5, ex_date="2025-01-31"),
                _trade("2025-02-14", 10, 100, settle="2025-02-18")]
        result = _run(rows)
        self.assertEqual(_cover(result)["capitalized_263h"], 5)
        self.assertEqual(_cover(result)["gain"], -5)
        payment = next(r for r in result["transactions"] if r.get("action"))
        self.assertEqual(payment["pil"], 0)


if __name__ == "__main__":
    unittest.main()
