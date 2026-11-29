"""TJ-5475: Canada's gift label must disclose the unsupported spouse case."""
import tempfile
import unittest

from _support.cb_send_projects import CB_HEADER, _proj
from _support.crypto_sends import _cli
from taxjson.lib import crypto_sends as CS
from taxjson.rules import ids as R
from tax_rules import rule


class TestGiftRecipientLimit(unittest.TestCase):
    def _entry(self, decision):
        return dict(id="SYN-GIFT", date="2025-06-02", time="12:00:00",
                    decision=decision, exchange="coinbase", kind="Send",
                    quantity=10, symbol="SYN", fee_booked=0,
                    fair_value=dict(price=2, currency="CAD", source="test"),
                    tt="BUYSELL 2025-06-02 12:00:00 SYN -10 CAD 2 20 0")

    @rule(R.CA_CRYPTO_05)
    def test_generated_gift_header_names_the_unsupported_recipient(self):
        entries = [self._entry("gift"), dict(self._entry("gift"), id="SYN-2")]
        text = CS.render_tt("coins", entries, "canada")
        self.assertEqual(text.count("cost rollover"), 1)
        self.assertIn("spouse or common-law partner", text)
        self.assertIn("not modelled", text)
        self.assertIn("election out", " ".join(
            line.removeprefix("# ") for line in text.splitlines()))
        self.assertEqual([line for line in text.splitlines()
                          if line.startswith("BUYSELL")],
                         [entry["tt"] for entry in entries])

    @rule(R.CA_CRYPTO_05)
    @rule(R.US_SEND_02)
    def test_payment_headers_keep_the_country_boundary(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                text = CS.render_tt("coins", [self._entry("payment")], country)
                self.assertNotIn("cost rollover", text)
                self.assertNotIn("common-law partner", text)
                if country == "usa":
                    self.assertIn("a gift is not a sale for a US donor", text)

    @rule(R.CA_CRYPTO_05)
    def test_public_listing_warns_once_for_gifts_and_not_payments(self):
        csv = CB_HEADER + (
            "SYN-1,2025-06-01 12:00:00 UTC,Buy,SYN,100,CAD,1,100,100,0,Bought SYN\n"
            "SYN-2,2025-06-02 12:00:00 UTC,Send,SYN,10,CAD,2,20,20,0,Sent SYN\n")
        with tempfile.TemporaryDirectory() as tmp:
            root, home = _proj(tmp, {"coins": {"coinbase.csv": csv}})
            result = _cli(root, home, "run", "--no-input")
            self.assertEqual(result.returncode, 0, result.stderr)
            sid = "cb-20250602T080000-SYN-10"
            for decision in ("gift", "payment"):
                result = _cli(root, home, "crypto-sends", "coins", "--set",
                              f"{sid}={decision}")
                self.assertEqual(result.returncode, 0, result.stderr)
                for options in ((), ("--details",)):
                    result = _cli(root, home, "crypto-sends", "coins", *options)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.count("cost rollover"),
                                     int(decision == "gift"), result.stdout)
                    if decision == "gift":
                        self.assertIn("warning:", result.stdout.lower())
                        self.assertIn("common-law partner", result.stdout)
                        flat = " ".join(result.stdout.split())
                        self.assertIn("fair value", flat)
                        self.assertIn("election out", flat)
                        if options:
                            self.assertIn(CS.CANADIAN_GIFT_LIMIT, flat)
                        else:
                            self.assertIn("non-spouse recipients", flat)
                            self.assertIn("is unsupported.", flat)


if __name__ == "__main__":
    unittest.main()
