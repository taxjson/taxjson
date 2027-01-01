"""A purchase booked under a listing of another currency than its cash (a
Questrade reinvestment paid in US dollars buying the TSX listing) is restated
in the listing's currency at the rate of the day the filing books convert it
at, its settlement date (CA-FX-01; lib/exchange_rates `rate_date`): the
holdings export took the trade date's, so a project opened from it held
another cost than the filed one (TJ-6431). Synthetic rows; the rates are made
up: 1.40 on the settlement day, 1.30 on every other."""
import json
import tempfile
import tomllib
import unittest
from decimal import Decimal
from pathlib import Path

from _planted_rates import plant
from _qa_project import gains, project, tj
from _support.qt_gambit_rows import q
from tax_rules import rule
from taxjson.rules import ids as R

HEAD = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,"
        "Gross Amount,Commission,Net Amount,Currency,Account #,Activity Type,Account Type\n")
KIND = "Individual margin"


def rates(*days, base="1.30", settle="2026-06-16", at="1.40"):
    return "".join(f"2026-{m:02d}-{d:02d} 12:00:00 USD CAD "
                   f"{at if f'2026-{m:02d}-{d:02d}' == settle else base} boc\n"
                   for m in (5, 6, 7) for d in range(1, 31))


class _Books(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def ran(self, name, files, at="1.40"):
        root = project(self.tmp, name, files, year=2026)
        plant(root / "work" / "to_base.csv", rates(at=at), cleanup=self.addCleanup)
        r = tj(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
        return root

    def questrade(self, *rows, at="1.40"):
        return self.ran("qt", {"margin/questrade.csv": HEAD + "".join(rows)}, at)

    def holding(self, root, symbol):
        doc = tomllib.loads((root / "reports" / "margin_holdings.toml").read_text())
        return next(h for h in doc["holding"] if h["symbol"] == symbol)


BUY = q("2026-06-01", "Buy", "ZYQ.TO", "ZYQ CORP WE ACTED AS AGENT", "10", price="10",
        gross="-100.00", net="-100.00", act="Trades", sd="2026-06-02", acct="99900099",
        atype=KIND)


def rei(cur="USD", net="-10.00", qty="1", sd="2026-06-16", td="2026-06-15",
        sym="ZYQ", desc="ZYQ CORP REINV@U$10.00"):
    return q(td, "REI", sym, desc, qty, net=net, cur=cur,
             act="Dividend reinvestment", sd=sd, acct="99900099", atype=KIND)


class TestTheHoldingsExport(_Books):

    @rule(R.CA_FX_01)
    def test_a_reinvestment_settling_the_next_day(self):
        # 100 + 10 x 1.40 = 114 in the filing books and in the export; the
        # export had 113, and the project opened from it a gain of 19.
        root = self.questrade(BUY, rei())
        base = json.loads((root / "work" / "margin_base.json").read_text())
        self.assertEqual(sorted(abs(t["net_amount"]) for t in base["transactions"]
                                if t["action"] == "BUYSELL"), [14.0, 100.0])
        h = self.holding(root, "ZYQ.TO")
        self.assertEqual((h["quantity"], h["total_cost"], h["base_total_cost"]),
                         (11.0, 114.0, 114.0))
        # Opened from it, all 11 sold at 12: 132 - 114 = 18.
        later = project(self.tmp, "later", {"margin/a.tt":
                        "BUYSELL 2026-07-10 10:00:00 ZYQ.TO -11 CAD 12 132 0\n"},
                        year=2026)
        plant(later / "work" / "to_base.csv", rates(), cleanup=self.addCleanup)
        r = tj(later, "opening", "margin", str(root / "reports" / "margin_holdings.toml"),
               "--force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # (the export is dated today: the snapshot put before the sale)
        tt = next((later / "inputs" / "margin").glob("opening_*.tt"))
        day = tt.stem.split("_")[1]
        self.assertIn(f"OPENING {day} ZYQ.TO 11 CAD 114", tt.read_text())
        tt.write_text(tt.read_text().replace(f"OPENING {day}", "OPENING 2026-06-30"))
        tj(later, "run", "--no-input")
        sale = [g for g in gains(later) if g.get("symbol") == "ZYQ.TO" and g.get("qty")]
        self.assertEqual([round(float(g["gain"]), 2) for g in sale], [18.0])

    def test_one_that_settles_the_day_it_trades(self):
        root = self.questrade(BUY, rei(sd="2026-06-15"))
        self.assertEqual(self.holding(root, "ZYQ.TO")["base_total_cost"], 113.0)

    def test_the_reinvestment_reversed(self):
        # Taken back on its own dates: the pool is the first purchase's again.
        root = self.questrade(BUY, rei(), rei(net="10.00", qty="-1"))
        h = self.holding(root, "ZYQ.TO")
        self.assertEqual((h["quantity"], h["base_total_cost"]), (10.0, 100.0))


class TestTheRestatement(unittest.TestCase):
    """pipeline/inputs `_raw_align_adjust_currency` on rows of its own."""

    def restated(self, row, buy_cur, rates_text):
        from taxjson.pipeline.inputs import _raw_align_adjust_currency
        with tempfile.TemporaryDirectory() as td:
            raw, rp = Path(td) / "raw.json", Path(td) / "to_base.csv"
            raw.write_text(json.dumps({"transactions": [
                dict(action="BUYSELL", symbol=row["symbol"], quantity=10, price=10, net_amount=100,
                     currency=buy_cur, date="2026-06-01", date_settle="2026-06-02"), row]}))
            rp.write_text(rates_text)
            notes = _raw_align_adjust_currency(raw, rp, "CAD")
            return json.loads(raw.read_text())["transactions"][1], notes

    @rule(R.CA_FX_01)
    def test_canadian_cash_for_a_us_listing_comes_back_whole(self):
        # Restated at the rate it converts back at: 14 CAD is 10 USD, and 14.
        from taxjson.bin.taxjson_convert_currency import convert_transaction
        from taxjson.lib.tx_load import TaxTransaction
        got, notes = self.restated(
            dict(action="BUYSELL", symbol="ZYQ.US", quantity=1, price=14, net_amount=14,
                 currency="CAD", listing_currency="USD", date="2026-06-15",
                 date_settle="2026-06-16", time="10:00:00", account="margin"),
            "USD", rates())
        self.assertEqual((got["currency"], round(got["net_amount"], 6)), ("USD", 10.0))
        self.assertEqual(len(notes), 1)
        self.assertIn("2026-06-16", notes[0])
        tx = TaxTransaction(**{k: v for k, v in got.items()})
        back = convert_transaction(tx, "CAD", {"USD": {"2026-06-15": Decimal("1.30"),
                                                       "2026-06-16": Decimal("1.40")}}, None)
        self.assertAlmostEqual(back.net_amount, 14.0, places=6)

    def test_a_settlement_day_with_no_rate_leaves_the_row(self):
        # As the converter finds none (June 24: five days back): left as it
        # is, never at the trade date's (June 15's) instead.
        got, notes = self.restated(
            dict(action="BUYSELL", symbol="ZYQ.TO", quantity=1, price=10, net_amount=10,
                 currency="USD", listing_currency="CAD", date="2026-06-15",
                 date_settle="2026-06-24"),
            "CAD", "2026-06-15 12:00:00 USD CAD 1.30 boc\n")
        self.assertEqual((got["currency"], got["net_amount"], notes), ("USD", 10, []))

    def test_an_adjust_row_with_no_settlement_date(self):
        got, _notes = self.restated(
            dict(action="ADJUST", symbol="ZYQ.TO", quantity=0, net_amount=-10,
                 currency="USD", date="2026-06-15"), "CAD", rates())
        self.assertEqual((got["currency"], round(got["net_amount"], 6)), ("CAD", -13.0))


if __name__ == "__main__":
    unittest.main()
