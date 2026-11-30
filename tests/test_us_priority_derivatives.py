"""Synthetic US audit regressions: contract class, short provenance and snapshots."""
import contextlib
import io
import json
import tempfile
import unittest

from tax_rules import rule
from tax_rules.dual import tx
from taxjson.rules import ids as R
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib import markets
from taxjson.lib.futures import section_1256_kind
from taxjson.lib.row_types import LOT_MOVE_TYPE
from taxjson.lib.tax_forms import build_8949
from _support.us_reports import _project, _tjs


class TestSecurityFutureOptions(unittest.TestCase):
    @rule(R.US_FUT_02)
    def test_declared_option_classification_and_public_form(self):
        # IRC 1256(b)(2)(A) excludes both the nondealer future and its option.
        option = "F:ZQFZ5250620C00010000.US"
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, [
                f"BUYSELL 2025-01-02 10:00:00 {option} 1 USD 1 100 0",
                f"BUYSELL 2025-02-03 10:00:00 {option} -1 USD 1.5 150 0",
            ], year=2025, ticker_map="SECFUT ZQF\n")
            markets.use_ticker_map(root / "ticker.map")
            self.addCleanup(markets.use_ticker_map, None)
            from taxjson.engine.us.terms import outside_1091
            for prefix in ("F:", "/", "\\"):
                symbol = prefix + "ZQFZ5250620C00010000.US"
                self.assertEqual(section_1256_kind(symbol), "")
                self.assertFalse(outside_1091(symbol))
                self.assertEqual(section_1256_kind(symbol.replace("ZQF", "ZQG")),
                                 "futures option")
            _tjs(root, "run", "--no-input")
            form = json.loads(_tjs(root, "form-export", "--json").stdout)
            self.assertEqual(form["section_1256"], [])
            self.assertEqual(form["part_I"][0]["gain"], 50)

    @rule(R.US_FUT_02, R.US_WASH_01)
    def test_declared_option_loss_is_subject_to_wash(self):
        option = "F:ZQFZ5250620C00010000.US"
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, [], year=2025, ticker_map="SECFUT ZQF\n")
            markets.use_ticker_map(root / "ticker.map")
            self.addCleanup(markets.use_ticker_map, None)
            with contextlib.redirect_stderr(io.StringIO()):
                result = USATaxRules().compute_gains([
                    tx("BUYSELL", "2025-01-02", option, 1, 100),
                    tx("BUYSELL", "2025-02-03", option, -1, 50),
                    tx("BUYSELL", "2025-02-10", option, 1, 60),
                ], per_account_basis=True, detect_wash_sales=True)
            sale = next(r for r in result["transactions"] if r.get("qty"))
            self.assertEqual(sale["disallowed_amount"], 50)
            self.assertEqual(sale["gain"], 0)


class TestDeliveredShortCompensation(unittest.TestCase):
    @rule(R.US_INC_04, R.US_BASIS_05)
    def test_public_transfer_delivery_capitalizes_compensation_in_form(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, [
                "BUYSELL 2025-01-02 10:00:00 SYN.US -10 USD 10 100 0",
                "DIVIDEND_IN_LIEU 2025-01-10 09:30:00 SYN.US 0 USD 0 -5 ex=2025-01-06",
            ], year=2025, more_toml='\n[accounts.long]\ntype="taxable"\n')
            long_dir = root / "inputs" / "long"
            long_dir.mkdir()
            (long_dir / "book.tt").write_text(
                "BUYSELL 2023-01-03 10:00:00 SYN.US 10 USD 10 100 0\n")
            for account, quantity in (("long", -10), ("margin", 10)):
                (root / "inputs" / account / "transfer.csv").write_text(
                    "Statement,Header,Field Name,Field Value\n"
                    "Statement,Data,BrokerName,Interactive Brokers LLC\n"
                    "Transfers,Header,Asset Category,Currency,Symbol,Date,Type,"
                    "Direction,Xfer Company,Xfer Account,Qty,Xfer Price,"
                    "Market Value,Realized P/L,Cash Amount,Code\n"
                    "Transfers,Data,Stocks,USD,SYN,2025-01-20,ACATS,"
                    f"{'Out' if quantity < 0 else 'In'},Other Broker,99900099,"
                    f"{quantity},0,{quantity},0,0,\n")
            _tjs(root, "run", "--no-input")
            form = json.loads(_tjs(root, "form-export", "--json").stdout)
            self.assertEqual(sum(r["gain"] for r in form["part_II"]), -5)
            self.assertEqual(sum(r["cost"] for r in form["part_II"]), 105)

    @rule(R.US_INC_04)
    def test_capitalization_uses_short_open_not_delivered_acquisition(self):
        # Section 263(h)(1): closing within 45 days capitalizes the payment.
        # A payment before the short opens belongs to no later obligation,
        # even though the delivered property was owned over the ex-date.
        for opened, expected in (("2025-01-02", 5), ("2025-01-15", 0)):
            with self.subTest(opened=opened):
                description = "own-account move #1: long -> short (synthetic)"
                rows = [tx("BUYSELL", "2023-01-03", "SYN.US", 10, 100,
                           account="long"),
                        tx("BUYSELL", opened, "SYN.US", -10, 100,
                           account="short"),
                        tx("DIVIDEND_IN_LIEU", "2025-01-10", "SYN.US", 0, -5,
                           account="short", gross_amount=-5, ex_date="2025-01-06")]
                rows += [tx("TRANSFER", "2025-01-20", "SYN.US", qty, 0,
                            account=account, type=LOT_MOVE_TYPE,
                            description=description)
                         for qty, account in ((-10, "long"), (10, "short"))]
                with contextlib.redirect_stderr(io.StringIO()):
                    result = USATaxRules().compute_gains(
                        rows, per_account_basis=True, detect_wash_sales=False)
                sale = next(r for r in result["transactions"] if r.get("qty"))
                self.assertEqual(sale.get("capitalized_263h", 0), expected)
                self.assertEqual(sale["gain"], -expected)
                self.assertEqual(sale["acquired_date"], "2023-01-03")
                self.assertEqual(sale["term"], "LONG_TERM")
                form = build_8949([sale], 2025)
                self.assertEqual(form["part_II"][0]["cost"], 100 + expected)
                payment = next(r for r in result["transactions"]
                               if r.get("action") == "DIVIDEND_IN_LIEU")
                self.assertEqual(payment["pil"], -5 + expected)


class TestSnapshotDeliveryAmbiguity(unittest.TestCase):
    def _book(self, delivery="BUYSELL", cut="BUYSELL", snapshot=True):
        option = "SYNO250620C00010000.US"
        rows = [f"{cut} 2025-06-01 10:01:00 SYNO.US 100 USD 10 1000 0",
                f"BUYSELL 2024-06-03 10:00:00 {option} 1 USD 1 100 0",
                f"ASSIGN 2025-06-02 10:00:00 {option} -1 USD 0 0 0"]
        if snapshot:
            rows.append("OPENING 2025-06-04 SYNO.US 100 USD 1000 2025-06-01")
        rows += [f"{delivery} 2025-06-05 10:01:00 SYNO.US 100 USD 10 1000 0",
                 "BUYSELL 2025-06-20 10:00:00 SYNO.US -200 USD 12 2400 0"]
        return rows

    @rule(R.US_OPEN_03)
    @rule(R.CA_OPEN_03)
    def test_plain_candidates_across_snapshot_require_delivery_identity(self):
        for country in ("usa", "canada"):
            with self.subTest(country=country), tempfile.TemporaryDirectory() as td:
                root = _project(td, self._book(), year=2025)
                config = root / "taxjson.toml"
                config.write_text(config.read_text().replace('country = "usa"',
                                                            f'country = "{country}"'))
                if country == "canada":
                    config.write_text(config.read_text().replace('"USD"', '"CAD"'))
                    book = root / "inputs" / "margin" / "book.tt"
                    book.write_text(book.read_text().replace(" USD ", " CAD "))
                result = _tjs(root, "run", "--no-input", ok=False)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("ambiguous", (result.stdout + result.stderr).lower())
                self.assertIn("ASSIGN", result.stdout + result.stderr)

    @rule(R.US_OPEN_03, R.US_OPT_01)
    def test_explicit_post_snapshot_delivery_retains_premium(self):
        for snapshot in (True, False):
            with self.subTest(snapshot=snapshot), tempfile.TemporaryDirectory() as td:
                root = _project(td, self._book(delivery="ASSIGN", snapshot=snapshot),
                                year=2025)
                _tjs(root, "run", "--no-input")
                form = json.loads(_tjs(root, "form-export", "--json").stdout)
                self.assertEqual(sum(r["cost"] for r in form["part_I"]), 2100)
                self.assertEqual(sum(r["gain"] for r in form["part_I"]), 300)

    @rule(R.US_OPEN_03, R.US_OPT_01)
    def test_explicit_cut_delivery_keeps_premium_in_snapshot_only(self):
        with tempfile.TemporaryDirectory() as td:
            rows = [r.replace("100 USD 1000 2025-06-01", "100 USD 1100 2025-06-01")
                    for r in self._book(cut="ASSIGN")]
            root = _project(td, rows, year=2025)
            _tjs(root, "run", "--no-input")
            form = json.loads(_tjs(root, "form-export", "--json").stdout)
            self.assertEqual(sum(r["cost"] for r in form["part_I"]), 2100)
            self.assertEqual(sum(r["gain"] for r in form["part_I"]), 300)


if __name__ == "__main__":
    unittest.main()
