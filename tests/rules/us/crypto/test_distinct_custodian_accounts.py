"""TJ-5589: broker custody must not collapse into one configured FIFO book."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import _paths
from _support.crypto_project import CB_HEADER, _cb_row
from tax_rules import rule
from taxjson.lib.dispatch import python_module_argv
from taxjson.rules import ids as R


KR_HEADER = "txid,refid,time,type,subtype,aclass,asset,wallet,amount,fee,balance\n"


class TestDistinctCryptoCustody(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exchange = self.root / "inputs" / "exchange"
        self.exchange.mkdir(parents=True)
        (self.root / "ticker.map").write_text("CRYPTO QXA QXA55501\n")

    def configure(self, country="usa", year=2025, *, transfers=False):
        base = "CAD" if country == "canada" else "USD"
        (self.root / "taxjson.toml").write_text(
            f'[settings]\ncountry = "{country}"\nyear = {year}\n'
            f'base_currency = "{base}"\nlocal_timezone = "UTC"\n'
            'source_currencies = []\n[accounts.exchange]\n'
            'type = "taxable"\ncrypto = true\n'
            + ('transfers = true\n' if transfers else ''))
        return base

    def history(self, country="usa", year=2025, *, transfer=True):
        currency = self.configure(country, year)
        rows = _cb_row("buy1", f"{year}-01-02 12:00:00 UTC", "Buy",
                       "QXA", 1, currency, 100, 100, 100, 0)
        if transfer:
            rows += _cb_row("send1", f"{year}-02-03 12:00:00 UTC", "Send",
                            "QXA", 1, currency, 150, 150, 150, 0)
        rows += _cb_row("buy2", f"{year}-03-03 12:00:00 UTC", "Buy",
                        "QXA", 1, currency, 200, 200, 200, 0)
        rows += _cb_row("sell1", f"{year}-06-03 12:00:00 UTC", "Sell",
                        "QXA", 1, currency, 300, 300, 300, 0)
        (self.exchange / "coinbase.csv").write_text(CB_HEADER + rows)
        (self.exchange / "kr_ledgers.csv").write_text(
            KR_HEADER + f"arrival1,ref1,{year}-02-03 12:01:00,deposit,,"
            "currency,QXA,spot,1,0,1\n")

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

    def gains(self, account="exchange", *, wash=False):
        suffix = "_gains_wash.json" if wash else "_gains.json"
        return json.loads((self.root / "work" / (account + suffix)).read_text())

    def assert_custody_refused(self, *args):
        result = self.cli(*args)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        text = result.stdout + result.stderr
        self.assertIn("combines Coinbase and Kraken", text)
        self.assertIn("separate taxable crypto account", text)
        return result

    @rule(R.US_CRYPTO_05)
    def test_mixed_custody_refuses_run_write_and_confirmation_before_mutation(self):
        self.history()
        # This is not cured by a self/payment decision or by explicit
        # TRANSFER inclusion: custody is a property of the whole book.
        original = {p: p.read_bytes() for p in self.exchange.iterdir()}
        for transfers in (False, True):
            with self.subTest(transfers=transfers):
                self.configure(transfers=transfers)
                self.assert_custody_refused("run", "--no-input")
        self.assertFalse((self.root / "work" / "exchange_gains.json").exists())
        self.assert_custody_refused("crypto-sends", "exchange", "--write")
        result = self.assert_custody_refused("crypto-sends", "exchange", "--json")
        self.assertIn("custody_problem", json.loads(result.stdout))
        result = self.cli("checklist", "--run", "--only", "crypto-sends", "--json")
        self.assertIn("combines Coinbase and Kraken", result.stdout)
        result = self.cli("checklist", "--done", "crypto-sends")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("marked attention", result.stderr)
        self.assertEqual({p: p.read_bytes() for p in self.exchange.iterdir()}, original)

    @rule(R.US_CRYPTO_05)
    def test_checklist_keeps_its_verdicts_beside_an_unreadable_export(self):
        # One custodian, then an empty download beside its export: the
        # custody check cannot read the folder, and the list still answers.
        self.configure()
        (self.exchange / "coinbase.csv").write_text(CB_HEADER + _cb_row(
            "buy1", "2025-01-02 12:00:00 UTC", "Buy", "QXA", 1, "USD",
            100, 100, 100, 0))
        self.run_ok()
        (self.exchange / "broken.csv").write_text("")
        result = self.cli("checklist", "--run", "--only", "crypto-sends", "--json")
        step, = json.loads(result.stdout)["steps"]
        self.assertEqual(step["id"], "crypto-sends")
        self.assertNotIn("combines Coinbase and Kraken", result.stdout)

    @rule(R.US_CRYPTO_05)
    def test_stale_books_cannot_be_exported_or_reported_complete(self):
        self.history(year=2024)
        self.run_ok()
        self.configure(year=2025)
        # Historical mixed custody can supply a later year's opening
        # holdings, so old transfer dates do not exempt a 2025 book.
        result = self.assert_custody_refused("crypto-sends", "exchange", "--json")
        self.assertIn("custody_problem", json.loads(result.stdout))
        self.assert_custody_refused("crypto-sends", "exchange", "--write")
        self.assert_custody_refused("run", "--no-input")
        exported = self.cli("form-export", "--json")
        self.assertNotEqual(exported.returncode, 0, exported.stdout)
        summary = self.cli("sum", "--json")
        self.assertNotEqual(summary.returncode, 0, summary.stdout)

    @rule(R.US_CRYPTO_05)
    def test_separating_the_custodians_restores_correct_basis_and_export(self):
        # Coinbase sells its new cost-200 lot for 300; the cost-100 lot
        # remains at Kraken. Reg. 1.1012-1(j)(3)(i) limits FIFO to custody.
        self.history()
        self.assert_custody_refused("run", "--no-input")
        wallet = self.root / "inputs" / "wallet"
        wallet.mkdir()
        (self.exchange / "kr_ledgers.csv").rename(wallet / "kr_ledgers.csv")
        with (self.root / "taxjson.toml").open("a") as handle:
            handle.write('[accounts.wallet]\ntype = "taxable"\ncrypto = true\n')
        self.run_ok()
        sale = next(row for row in self.gains()["transactions"] if row.get("term"))
        self.assertEqual((sale["cost"], sale["proceeds"], sale["gain"]), (200, 300, 100))
        self.assertEqual(self.gains()["inventory"], [])
        held = self.gains("wallet", wash=True)["inventory"][0]
        self.assertEqual((held["qty"], held["total_cost"], held["position_start_date"]),
                         (1, 100, "2025-01-02"))
        exported = self.cli("form-export", "--json")
        self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
        doc = json.loads(exported.stdout)
        self.assertTrue(doc["readiness"]["complete"])
        row = doc["part_I"][0]
        self.assertEqual((row["cost"], row["proceeds"], row["gain"]), (200, 300, 100))

    @rule(R.US_CRYPTO_05)
    def test_mixed_custody_is_unsafe_even_without_a_pairable_send(self):
        self.history(transfer=False)
        self.assert_custody_refused("run", "--no-input")

    @rule(R.US_CRYPTO_05)
    @rule(R.CA_CRYPTO_05)
    def test_pre2025_and_canadian_calculations_are_unchanged(self):
        for country, year, cost, gain in (("usa", 2024, 100, 200),
                                           ("canada", 2025, 150, 150)):
            with self.subTest(country=country):
                self.history(country, year)
                self.run_ok()
                sales = [row for row in self.gains()["transactions"]
                         if row.get("gain") is not None and row.get("proceeds")]
                sale = sales[-1]
                self.assertEqual((sale["cost"], sale["gain"]), (cost, gain))

    @rule(R.US_CRYPTO_05)
    @rule(R.US_SEND_02)
    def test_multiple_same_custodian_exports_and_hybrid_earn_remain_supported(self):
        self.configure()
        (self.exchange / "hand.tt").write_text(
            "BUYSELL 2025-01-02 12:00:00 QXA 1 USD 100 100\n"
            "BUYSELL 2025-06-03 12:00:00 QXA -1 USD 300 300\n")
        for day in (3, 4):
            (self.exchange / f"kr_ledger_{day}.csv").write_text(
                KR_HEADER + f"sweep{day},ref{day},2025-02-0{day} 12:00:00,"
                "hybridearnwithdrawal,,currency,QXA,spot,-0.1,0,0.9\n")
        self.run_ok()
        sale = next(row for row in self.gains()["transactions"] if row.get("term"))
        self.assertEqual((sale["cost"], sale["gain"]), (100, 200))
        result = self.cli("crypto-sends", "exchange", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sends = json.loads(result.stdout)["accounts"]["exchange"]["sends"]
        self.assertEqual(len(sends), 2)
        self.assertTrue(all(row["auto"] and row["decision"] == "self" for row in sends))
        self.assertTrue(all(not row.get("refused") for row in sends))


if __name__ == "__main__":
    unittest.main()
