"""TJ-5364: one option-day order for retained rows and all export copies."""
import json
import tempfile
import unittest
from dataclasses import fields
from pathlib import Path

from _support.cli_command_runs import _gains_file, _tjs
from _support.rbc_rows import HDR, HDR_NOACCT, parse_files, row
from taxjson.model.transaction import TaxTransaction


SYMBOL = "XYZ250620C00050000.US"
DESCRIPTION = "CALL XYZ 06/20/25 50 XYZ CORP"


def trade(day, opening, quantity=3, account=None):
    price = 1.4 if opening else 0.9
    return row(day, "Sell" if opening else "Buy", "8XYZAA1", "",
               -quantity if opening else quantity, price,
               quantity * 100 * price * (1 if opening else -1), "USD",
               DESCRIPTION + (" CA OPEN CONTRACT" if opening else " DA CLOSE CONTRACT"),
               acct=account)


def interest(account=None):
    return row("December 31, 2025", "Interest", "", "", 0, 0, 1,
               "USD", "INTEREST ON CREDIT BALANCE", acct=account)


def order(rows):
    return sorted((r["time"], r["quantity"], r.get("open_close"))
                  for r in rows if r["symbol"] == SYMBOL)


def identities(rows):
    names = {field.name for field in fields(TaxTransaction)}
    return {TaxTransaction(**{k: v for k, v in r.items() if k in names}).compute_id()
            for r in rows}


class TestAcrossExports(unittest.TestCase):
    def test_full_overlap_keeps_copies_identical(self):
        day = trade("June 6, 2025", True) + trade("June 6, 2025", False)
        rows, err, _ = parse_files({"a.csv": day,
                                    "b.csv": interest() + day},
                                   header=HDR_NOACCT, country="canada")
        self.assertEqual(order(rows), sorted([
            ("09:30:00", -3.0, "O"), ("09:30:01", 3.0, "C")] * 2))
        self.assertEqual(len(identities([r for r in rows if r["symbol"] == SYMBOL])), 2)
        self.assertNotIn("The order rests", err)

    def test_split_day_is_ordered_on_the_union_in_both_filename_orders(self):
        for files in ({"a.csv": trade("June 6, 2025", False),
                       "b.csv": interest() + trade("June 6, 2025", True)},
                      {"b.csv": trade("June 6, 2025", False),
                       "a.csv": interest() + trade("June 6, 2025", True)}):
            with self.subTest(files=tuple(files)):
                rows, _err, _ = parse_files(files, header=HDR_NOACCT, country="canada")
                self.assertEqual(order(rows), [("09:30:00", -3.0, "O"),
                                                ("09:30:01", 3.0, "C")])

    def test_two_identical_fills_stay_two_in_every_copy(self):
        day = (trade("June 6, 2025", True, 1) * 2
               + trade("June 6, 2025", False, 2))
        rows, _err, _ = parse_files({"a.csv": day, "b.csv": interest() + day},
                                    header=HDR_NOACCT, country="canada")
        opts = [r for r in rows if r["symbol"] == SYMBOL]
        self.assertEqual(len(opts), 6)
        self.assertEqual(len(identities(opts)), 3)
        self.assertEqual(order(rows), sorted([
            ("09:30:00", -1.0, "O"), ("09:30:01", -1.0, "O"),
            ("09:30:02", 2.0, "C")] * 2))

    def test_unproven_overlap_keeps_copy_identity_and_says_the_assumption(self):
        day = trade("June 6, 2025", True) + trade("June 6, 2025", False)
        rows, err, _ = parse_files({"a.csv": day, "b.csv": day},
                                   header=HDR_NOACCT, country="canada")
        self.assertEqual(order(rows), sorted([
            ("09:30:00", -3.0, "O"), ("09:30:01", 3.0, "C")] * 2))
        self.assertEqual(len(identities(rows)), 2)
        self.assertIn("The order rests on that day's own rows", err)

    def test_a_different_broker_account_cannot_back_a_close(self):
        rows, err, _ = parse_files({
            "a.csv": interest("99900001") + trade("June 6, 2025", True, account="99900001"),
            "b.csv": interest("99900002") + trade("June 6, 2025", False, account="99900002")},
            header=HDR, country="canada")
        self.assertEqual(len([r for r in rows if r["symbol"] == SYMBOL]), 2)
        self.assertNotIn("open/close order", err)

    def test_public_run_overlap_and_split_match_one_export(self):
        opening, closing = trade("June 6, 2025", True), trade("June 6, 2025", False)
        variants = ({"rbc.csv": interest() + closing + opening},
                    {"rbc_a.csv": opening + closing,
                     "rbc_b.csv": interest() + opening + closing},
                    {"rbc_a.csv": closing, "rbc_b.csv": interest() + opening})
        results = []
        with tempfile.TemporaryDirectory() as tmp:
            for i, files in enumerate(variants):
                root = Path(tmp) / str(i)
                inputs = root / "inputs" / "margin"
                inputs.mkdir(parents=True)
                (root / "taxjson.toml").write_text(
                    '[settings]\ncountry="canada"\nyear=2025\nbase_currency="CAD"\n'
                    'source_currencies=["USD"]\nlocal_timezone="America/Toronto"\n'
                    '[accounts.margin]\ntype="taxable"\n')
                (root / "ticker.map").write_text("")
                for name, body in files.items():
                    (inputs / name).write_text(HDR_NOACCT + body)
                ran = _tjs(root, "run", "--no-input")
                self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
                self.assertNotIn("reported by hand", ran.stdout + ran.stderr)
                results.append(json.loads(_gains_file(root).read_text()))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])
