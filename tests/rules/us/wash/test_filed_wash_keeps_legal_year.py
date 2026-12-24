"""US-005: a filed snapshot cannot create a deduction in another year.

Authority: Reg. 1.461-1(a)(3), with the replacement basis adjustment in
IRC 1091(d). Expected amounts are computed independently of the engine:
the December replacement's basis is 100 + 100, proceeds 110, gain -90;
the January loss is disallowed and contributes zero to January's year.
"""
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from tax_rules.dual import tx
from taxjson.lib.json_input import dump_filing_json
from taxjson.lib.pipeline import GainsRequest, run_gains
from taxjson.rules import ids as R


def _book():
    return [tx("BUYSELL", "2024-11-01", "SYN.US", 10, 200, account="a"),
            tx("BUYSELL", "2024-12-27", "SYN.US", 10, 100, account="b"),
            tx("BUYSELL", "2024-12-30", "SYN.US", -10, 110, account="b"),
            tx("BUYSELL", "2025-01-10", "SYN.US", -10, 100, account="a")]


def _run(year, *, records=(), locked=True, book=None):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = run_gains(copy.deepcopy(book or _book()), [], [],
                           req=GainsRequest(country="usa", year=year,
                                            taxable=True, tax_date="trade",
                                            per_account_basis=True,
                                            locked_years=(2024,) if locked else (),
                                            locked_records=records), unconverged='caller')
    return result, err.getvalue()


@rule(R.US_WASH_22)
class TestFiledWashKeepsLegalYear(unittest.TestCase):
    def test_lock_does_not_change_either_year_or_create_a_sale(self):
        for year, expected in ((2024, -90), (2025, 0)):
            with self.subTest(year=year):
                plain, _ = _run(year, locked=False)
                locked, said = _run(year)
                self.assertEqual(locked["summary"]["total_gain"], expected)
                self.assertEqual(locked["transactions"], plain["transactions"])
                self.assertFalse(any(t.get("deemed") for t in locked["transactions"]))
                self.assertIn("No loss is moved to a later year", said)

    def test_filed_snapshot_and_difference_remain_separate(self):
        row = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
               "qty": 10, "cost": 100, "proceeds": 110, "gain": 10, "denied": 0}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "2024.json"
            before = json.dumps({"year": 2024, "dispositions": [row]}).encode()
            path.write_bytes(before)
            result, said = _run(2025, records=(str(path),))
            self.assertEqual(path.read_bytes(), before)
        review, = result["prior_year_wash_review"]
        self.assertEqual(review["filed_rows"], [row])
        self.assertEqual(review["filed_totals"]["gain"], 10)
        self.assertEqual(review["corrected_totals"]["gain"], -90)
        self.assertEqual(review["difference"]["gain"], -100)
        self.assertTrue(review["needs_review"])
        self.assertIn("1040-X", said)
        from taxjson.bin.taxjson_split_gains import split_for_account
        self.assertEqual(split_for_account(result, "b", None)[
            "prior_year_wash_review"], [review])
        self.assertNotIn("prior_year_wash_review", split_for_account(result, "a", None))

    def test_correctly_filed_snapshot_does_not_warn_or_duplicate(self):
        row = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
               "qty": 10, "cost": 200, "proceeds": 110, "gain": -90, "denied": 0}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "2024.json"
            before = json.dumps({"year": 2024, "dispositions": [row]}).encode()
            path.write_bytes(before)
            result, said = _run(2025, records=(str(path),))
            self.assertEqual(path.read_bytes(), before)
        review, = result["prior_year_wash_review"]
        self.assertFalse(review["needs_review"])
        self.assertTrue(all(v == 0 for v in review["difference"].values()))
        self.assertNotIn("ATTENTION: wash sale reaches a filed year", said)
        self.assertEqual(result["summary"]["total_gain"], 0)
        output = io.StringIO()
        dump_filing_json(result, output)
        self.assertEqual(json.loads(output.getvalue()), result)

    def test_nonfinite_saved_values_leave_comparison_unknown(self):
        row = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
               "qty": 10, "cost": 200, "proceeds": 110, "gain": -90, "denied": 0}
        for field in ("qty", "cost", "proceeds", "gain", "denied", "metadata"):
            for token in ("NaN", "Infinity", "-Infinity", "1e400"):
                with self.subTest(field=field, token=token):
                    damaged = {**row, field: "NONFINITE"}
                    if field == "metadata":
                        damaged[field] = {"nested": [{"amount": "NONFINITE"}]}
                    before = json.dumps({"year": 2024, "dispositions": [damaged]})
                    before = before.replace('"NONFINITE"', token).encode()
                    with tempfile.TemporaryDirectory() as td:
                        path = Path(td) / "2024.json"
                        path.write_bytes(before)
                        result, _ = _run(2024, records=(str(path),))
                        self.assertEqual(path.read_bytes(), before)
                    review, = result["prior_year_wash_review"]
                    self.assertEqual(result["summary"]["total_gain"], -90)
                    self.assertEqual(review["corrected_totals"]["gain"], -90)
                    self.assertEqual(review["filed_rows"], [])
                    self.assertTrue(all(v is None for v in review["filed_totals"].values()))
                    self.assertTrue(all(v is None for v in review["difference"].values()))
                    self.assertTrue(review["needs_review"])
                    output = io.StringIO()
                    dump_filing_json(result, output)
                    self.assertEqual(json.loads(output.getvalue()), result)

    def test_unrepresentable_saved_totals_preserve_rows_and_need_review(self):
        row = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
               "qty": 10, "cost": 200, "proceeds": 110, "gain": -90, "denied": 0}
        for field in ("qty", "cost", "proceeds", "gain", "denied"):
            for problem, value, count in (("large integer", 10**400, 1),
                                          ("sum overflow", 1e308, 2)):
                with self.subTest(field=field, problem=problem):
                    saved = [{**row, field: value} for _ in range(count)]
                    before = json.dumps({"year": 2024, "dispositions": saved},
                                        allow_nan=False).encode()
                    with tempfile.TemporaryDirectory() as td:
                        path = Path(td) / "2024.json"
                        path.write_bytes(before)
                        result, _ = _run(2024, records=(str(path),))
                        self.assertEqual(path.read_bytes(), before)
                    review, = result["prior_year_wash_review"]
                    key = "disallowed_amount" if field == "denied" else field
                    self.assertEqual(result["summary"]["total_gain"], -90)
                    self.assertEqual(review["corrected_totals"]["gain"], -90)
                    self.assertEqual(review["filed_rows"], saved)
                    self.assertIsNone(review["filed_totals"][key])
                    self.assertIsNone(review["difference"][key])
                    self.assertTrue(review["needs_review"])
                    output = io.StringIO()
                    dump_filing_json(result, output)
                    self.assertEqual(json.loads(output.getvalue()), result)

    def test_overflowing_difference_is_unknown(self):
        from taxjson.lib.pipeline import _wash_filed_comparison
        row = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
               "qty": 10, "cost": 200, "proceeds": 1e308, "gain": 1e308,
               "disallowed_amount": 0}
        saved = {**row, "gain": -1e308, "denied": 0}
        review = _wash_filed_comparison([row], [saved], "date")
        self.assertEqual(review["filed_totals"]["gain"], -1e308)
        self.assertIsNone(review["difference"]["gain"])
        self.assertTrue(review["needs_review"])
        output = io.StringIO()
        dump_filing_json(review, output)
        self.assertEqual(json.loads(output.getvalue()), review)

    def test_income_same_day_is_not_part_of_the_disposition_comparison(self):
        from taxjson.lib.pipeline import place_retro_wash_adjustments
        sale = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
                "qty": 10, "cost": 200, "proceeds": 110, "gain": -90,
                "disallowed_amount": 0,
                "wash_basis_added": [{"amount": 100, "loss_date": "2025-01-10"}]}
        filed = {k: v for k, v in sale.items() if k != "wash_basis_added"}
        filed["denied"] = filed.pop("disallowed_amount")
        income = {"account": "b", "symbol": "SYN.US", "date": "2024-12-30",
                  "action": "DIVIDEND", "qty": 10, "dividend": 5}
        result = {"transactions": [sale, income]}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "2024.json"
            path.write_text(json.dumps({"year": 2024, "dispositions": [filed]}))
            with contextlib.redirect_stderr(io.StringIO()):
                place_retro_wash_adjustments(result, "trade", (2024,), 2025,
                                             (str(path),))
        review, = result["prior_year_wash_review"]
        self.assertFalse(review["needs_review"])
        self.assertEqual(review["corrected_totals"]["qty"], 10)
        self.assertIn("term", review["unchecked_fields"])

    def test_cent_rounded_rows_of_a_correct_lock_need_no_review(self):
        # One sale over three lots: each row's proceeds is a third of 100.
        # close-year keeps each row to the cent, the run does not round.
        book = [tx("BUYSELL", "2024-11-01", "SYN.US", 9, 200, account="a"),
                tx("BUYSELL", "2024-12-20", "SYN.US", 3, 31, account="b"),
                tx("BUYSELL", "2024-12-23", "SYN.US", 3, 32, account="b"),
                tx("BUYSELL", "2024-12-27", "SYN.US", 3, 33, account="b"),
                tx("BUYSELL", "2024-12-30", "SYN.US", -9, 100, account="b"),
                tx("BUYSELL", "2025-01-10", "SYN.US", -9, 100, account="a")]
        corrected, _ = _run(2024, book=book)
        rows = [{"account": t["account"], "symbol": t["symbol"],
                 "date": t["date"], "qty": float(t["qty"]),
                 "proceeds": round(float(t["proceeds"]), 2),
                 "cost": round(float(t["cost"]), 2),
                 "gain": round(float(t["gain"]), 2),
                 "denied": round(float(t["disallowed_amount"]), 2)}
                for t in corrected["transactions"]
                if t["date"].startswith("2024")]
        self.assertEqual(len(rows), 3)
        self.assertNotEqual(sum(r["proceeds"] for r in rows), 100)
        for moved, review_needed in ((0, False), (0.05, True)):
            with self.subTest(moved=moved), tempfile.TemporaryDirectory() as td:
                saved = [dict(r) for r in rows]
                saved[0]["cost"] += moved
                path = Path(td) / "2024.json"
                path.write_text(json.dumps({"year": 2024,
                                            "dispositions": saved}))
                result, said = _run(2025, records=(str(path),), book=book)
                review, = result["prior_year_wash_review"]
                self.assertEqual(review["needs_review"], review_needed,
                                 review["difference"])
                self.assertEqual(
                    "ATTENTION: wash sale reaches a filed year" in said,
                    review_needed)

    def test_absent_snapshot_does_not_invent_filed_figures(self):
        result, _ = _run(2025)
        review, = result["prior_year_wash_review"]
        self.assertEqual(review["filed_rows"], [])
        self.assertTrue(all(v is None for v in review["difference"].values()))
        self.assertTrue(review["needs_review"])

    def test_unlocked_note_never_offers_a_different_deduction_year(self):
        _, said = _run(2025, locked=False)
        self.assertIn("locking a year does not move the adjustment", said)
        self.assertNotIn("or lock the year", said)


if __name__ == "__main__":
    unittest.main()
