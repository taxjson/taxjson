"""US-039 and US-015: conversion fees and wallet custody, synthetic only."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import _paths
from _support.crypto_project import CB_HEADER, _cb_row
from _support.crypto_send_flows import _project
from tax_rules import rule
from taxjson.characterize import characterize_rows
from taxjson.lib import crypto_sends
from taxjson.lib.brokerages.coinbase import CoinbaseBrokerage
from taxjson.lib.dispatch import python_module_argv
from taxjson.parsers.settings import ParseSettings
from taxjson.rules import ids as R


def _convert(year=2025, fee=2, received="QXB"):
    return _cb_row("swap1", f"{year}-06-03 12:00:00 UTC", "Convert",
                   "QXA", 10, "USD", 2, 20, 20 + fee, fee,
                   f"Converted 10 QXA to 20 {received}")


def _rows(country, year=2025, fee=2, received="QXB"):
    with tempfile.TemporaryDirectory() as td:
        source = Path(td) / "coinbase.csv"
        source.write_text(CB_HEADER + _convert(year, fee, received))
        parser = CoinbaseBrokerage()
        parser.configure(ParseSettings.for_country(country))
        with patch.dict(os.environ, {"TAXJSON_LOCAL_TZ": "UTC"}), \
                contextlib.redirect_stderr(io.StringIO()):
            rows = parser.parse_file(source)
    characterize_rows(rows, country=country)
    return rows


class TestConversionFee(unittest.TestCase):
    @rule(R.US_CRYPTO_01)
    def test_cash_fee_example_and_effective_date(self):
        # Reg. 1.1001-7(b)(5)(ii): FMV 20, cash fee 2 -> proceeds 18;
        # 1.1012-1(h) gives acquired basis 20, with no fee counted twice.
        for year in (2025, 2026):
            with self.subTest(year=year):
                sell, buy = _rows("usa", year)
                self.assertEqual((sell["net_amount"], sell["fee"]), (18, 2))
                self.assertEqual((buy["net_amount"], buy["fee"]), (20, 0))
        sell, buy = _rows("usa", 2024)
        self.assertEqual((sell["net_amount"], buy["net_amount"]), (20, 22))

    @rule(R.US_CRYPTO_01)
    def test_dust_conversion_deducts_full_fee(self):
        sell, buy = _rows("usa", fee=22)
        self.assertEqual((sell["net_amount"], buy["net_amount"]), (-2, 20))

    @rule(R.US_CRYPTO_01)
    @rule(R.US_CRYPTO_02)
    def test_stablecoin_is_property_and_fee_belongs_to_disposal(self):
        sell, buy = _rows("usa", received="USDC")
        self.assertEqual((sell["net_amount"], buy["net_amount"]), (18, 20))

    @rule(R.CA_CRYPTO_01)
    def test_canadian_conversion_keeps_existing_allocation(self):
        sell, buy = _rows("canada")
        self.assertEqual((sell["net_amount"], buy["net_amount"]), (20, 22))


class TestCustodyBoundary(unittest.TestCase):
    @rule(R.US_SEND_02)
    @rule(R.CA_CRYPTO_05)
    def test_country_year_and_same_custodian_boundaries(self):
        # An older withdrawal still matters when FIFO sells a coin in
        # 2025. Hybrid Earn stays in the same broker custody.
        cases = (("usa", 2024, "2024-02-03", "withdrawal", False),
                 ("usa", 2025, "2024-02-03", "withdrawal", True),
                 ("usa", 2026, "2026-02-03", "withdrawal", True),
                 ("usa", 2025, "2025-02-03", "hybridearn withdrawal", False),
                 ("canada", 2025, "2025-02-03", "withdrawal", False))
        for country, year, day, kind, refused in cases:
            with self.subTest(country=country, year=year, kind=kind), \
                    tempfile.TemporaryDirectory() as td:
                sid = crypto_sends.send_id("kraken", day, "12:00:00", "QXA", -1)
                row = {"date": day, "time": "12:00:00", "symbol": "QXA",
                       "quantity": -1, "description": kind, "currency": "USD",
                       "price": 150}
                root, cfg = _project(td, country=country, base="USD",
                                     sidecar=[row], rates="\n",
                                     decisions={sid: {"decision": "self"}})
                cfg["settings"]["year"] = year
                report = crypto_sends.build_report(root, cfg, with_pool=False)
                entry = report["accounts"]["a"]["sends"][0]
                self.assertEqual(bool(entry.get("refused")), refused)


    @rule(R.US_SEND_02)
    def test_self_send_a_hand_written_line_already_sells_is_not_refused(self):
        # The duplicate-line message advises `self` to keep a hand-written
        # sale: the coins leave the account by that sale (TJ-5592).
        day = "2025-02-03"
        sid = crypto_sends.send_id("kraken", day, "12:00:00", "QXA", -1)
        row = {"date": day, "time": "12:00:00", "symbol": "QXA",
               "quantity": -1, "description": "withdrawal", "currency": "USD",
               "price": 150}
        for line, refused in (("BUYSELL 2025-02-03 12:00:00 QXA -1 150 USD", False),
                              ("BUYSELL 2025-02-03 12:00:00 QXB -1 150 USD", True),
                              ("BUYSELL 2025-02-03 12:00:00 QXA -0.4 60 USD", True),
                              ("BUYSELL 2025-03-03 12:00:00 QXA -1 150 USD", True)):
            with self.subTest(line=line), tempfile.TemporaryDirectory() as td:
                root, cfg = _project(td, country="usa", base="USD",
                                     sidecar=[row], rates="\n",
                                     decisions={sid: {"decision": "self"}})
                cfg["settings"]["year"] = 2025
                acct_dir = root / "inputs" / "a"
                acct_dir.mkdir(parents=True, exist_ok=True)
                (acct_dir / "hand.tt").write_text(line + "\n")
                report = crypto_sends.build_report(root, cfg, with_pool=False)
                entry = report["accounts"]["a"]["sends"][0]
                self.assertEqual(bool(entry.get("refused")), refused)


class TestPublicCryptoPaths(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exchange = self.root / "inputs" / "exchange"
        self.exchange.mkdir(parents=True)
        (self.root / "taxjson.toml").write_text(
            '[settings]\ncountry = "usa"\nyear = 2025\n'
            'base_currency = "USD"\nlocal_timezone = "UTC"\n'
            'source_currencies = []\n[accounts.exchange]\n'
            'type = "taxable"\ncrypto = true\n')
        (self.root / "ticker.map").write_text(
            "CRYPTO QXA QXA55501\nCRYPTO QXB QXB55502\n")

    def cli(self, *args):
        return subprocess.run(
            python_module_argv("taxjson.bin.taxjson_run",
                               ["-C", str(self.root), *args]),
            cwd=_paths.REPO, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=120,
            env=dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                     TAXJSON_LOCAL_TZ="UTC", NO_COLOR="1"))

    def run_ok(self):
        result = self.cli("run", "--no-input")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def gains(self):
        return json.loads((self.root / "work" / "exchange_gains.json").read_text())

    @rule(R.US_CRYPTO_01)
    def test_conversion_through_run_and_form_export(self):
        # The regulation example: acquired basis 5; exchange gain 13.
        (self.exchange / "coinbase.csv").write_text(
            CB_HEADER + _cb_row("buy1", "2025-01-02 12:00:00 UTC", "Buy",
                                "QXA", 10, "USD", 0.5, 5, 5, 0)
            + _convert())
        self.run_ok()
        sale = next(r for r in self.gains()["transactions"] if r.get("term"))
        self.assertEqual((sale["cost"], sale["proceeds"], sale["gain"]), (5, 18, 13))
        exported = self.cli("form-export", "--json")
        self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
        row = json.loads(exported.stdout)["part_I"][0]
        self.assertEqual((row["proceeds"], row["cost"], row["gain"]), (18, 5, 13))
        held = self.gains()["inventory"][0]
        self.assertEqual((held["symbol"], held["qty"], held["total_cost"]),
                         ("QXB", 20, 20))

    def withdrawal_history(self):
        (self.exchange / "coinbase.csv").write_text(
            CB_HEADER + _cb_row("buy1", "2025-01-02 12:00:00 UTC", "Buy",
                                "QXA", 1, "USD", 100, 100, 100, 0)
            + _cb_row("send1", "2025-02-03 12:00:00 UTC", "Send",
                      "QXA", 1, "USD", 150, 150, 150, 0)
            + _cb_row("buy2", "2025-03-03 12:00:00 UTC", "Buy",
                      "QXA", 1, "USD", 200, 200, 200, 0)
            + _cb_row("sale1", "2025-06-03 12:00:00 UTC", "Sell",
                      "QXA", 1, "USD", 300, 300, 300, 0))

    @rule(R.US_SEND_02)
    def test_external_self_refuses_write_run_and_checklist(self):
        self.withdrawal_history()
        self.run_ok()
        result = self.cli("crypto-sends", "exchange", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        sid = json.loads(result.stdout)["accounts"]["exchange"]["sends"][0]["id"]
        result = self.cli("crypto-sends", "exchange", "--set", sid + "=self")
        self.assertEqual(result.returncode, 0, result.stderr)
        for args in (("crypto-sends", "exchange", "--write"),
                     ("run", "--no-input")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("destination wallet", result.stdout + result.stderr)
        result = self.cli("crypto-sends", "exchange", "--json")
        entry = json.loads(result.stdout)["accounts"]["exchange"]["sends"][0]
        self.assertIn("destination wallet", entry["refused"])
        result = self.cli("checklist", "--run", "--only", "crypto-sends", "--json")
        self.assertIn("destination wallet", result.stdout + result.stderr)
        result = self.cli("form-export", "--json")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse((self.exchange / "crypto_sends.tt").exists())

    @rule(R.US_CRYPTO_05)
    def test_paired_accounts_move_basis_and_preserve_exchange_fifo(self):
        self.withdrawal_history()
        with (self.root / "taxjson.toml").open("a") as stream:
            stream.write('[accounts.wallet]\ntype = "taxable"\ncrypto = true\n')
        wallet = self.root / "inputs" / "wallet"
        wallet.mkdir()
        (wallet / "coinbase.csv").write_text(
            CB_HEADER + _cb_row("receive1", "2025-02-03 12:01:00 UTC", "Receive",
                                "QXA", 1, "USD", 150, 150, 150, 0))
        self.run_ok()
        sale = next(r for r in self.gains()["transactions"] if r.get("term"))
        self.assertEqual((sale["cost"], sale["gain"]), (200, 100))
        self.assertEqual(self.gains()["inventory"], [])
        held = json.loads((self.root / "work" / "wallet_gains_wash.json").read_text())["inventory"][0]
        self.assertEqual((held["account"], held["qty"], held["total_cost"],
                          held["position_start_date"]),
                         ("wallet", 1, 100, "2025-01-02"))


if __name__ == "__main__":
    unittest.main()
