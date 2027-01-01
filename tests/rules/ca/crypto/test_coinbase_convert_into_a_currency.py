"""A Coinbase Convert into or out of a currency has cash on that side
(backlog TJ-6463).

"Converted 100 USDC to 125 CAD" bought 125 units of a security named CAD, and
"Converted 1 ZYQ to 125 CAD" did too: holdings and the T1135 listed it, and
the cash ledger held nothing of either. Cash for cash is a currency
conversion; a coin is sold or bought for the money the Notes name. Figures by
hand. All data synthetic.
"""
import json
import os
import re
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from _support.cb_exports import NEW, OLD, cb_row, export, parse_exports
from _support.crypto_sends import _cli, _project
from tax_rules import rule
from taxjson.rules import ids as R

NO_FEE = tuple(c for c in OLD if c != "fee")
UNCLEAR = "name an amount of it in the Notes that the row's own amounts do not give"
UNSTATED = "state no fee, and their Total and price do not tell it"


def _conv(notes, asset, qty, sub, fee, total, cur="CAD", price=None):
    row = cb_row("aa-1", "2025-06-02 15:00:00", "Convert", asset, qty, sub or "0", fee or "0",
                 total, "Converted " + notes, cur, price)
    return dict(row, sub=sub, fee=fee)


class TestCashForCash(unittest.TestCase):

    def events(self, row, **kw):
        got = parse_exports({"cb.csv": export([row])}, rate=1.25, **kw)
        self.assertEqual((got.code, got.rows), (0, []), got.err)
        self.assertNotIn("ATTENTION", got.err)
        self.assertNotIn("GLOBAL", got.err)
        return [tuple(e[k] for k in ("kind", "from_ccy", "from_amt", "to_ccy", "to_amt",
                                     "currency", "amount") if k in e) for e in got.cash]

    @rule(R.CA_CRYPTO_02)
    def test_a_stablecoin_against_canadian_dollars_is_a_conversion(self):
        self.assertEqual(self.events(_conv("100 USDC to 125 CAD", "USDC", "100", "125.00", "0",
                                           "125.00")), [("FXCONV", "USD", 100.0, "CAD", 125.0)])
        self.assertEqual(self.events(_conv("125 CAD to 100 USDC", "CAD", "125", "125.00", "0",
                                           "125.00")), [("FXCONV", "CAD", 125.0, "USD", 100.0)])

    def test_one_currency_for_another(self):
        self.assertEqual(self.events(_conv("125 CAD to 100 USD", "CAD", "125", "125.00", "0",
                                           "125.00")), [("FXCONV", "CAD", 125.0, "USD", 100.0)])

    def test_a_stablecoin_for_us_dollars_moves_its_spread_alone(self):
        self.assertEqual(self.events(_conv("100 USDC to 99.5 USD", "USDC", "100", "99.50", "0",
                                           "99.50", "USD")), [("FLOW", "USD", -0.5)])
        self.assertEqual(self.events(_conv("100 USD to 100 USDC", "USD", "100", "100.00", "0",
                                           "100.00", "USD")), [])

    def test_the_dollar_pool_of_the_sends_reads_the_same_money(self):
        from taxjson.lib.crypto_sends import coinbase_pool_flows
        rows = [_conv("125 CAD to 100 USDC", "CAD", "125", "125.00", "0", "125.00"),
                dict(_conv("1 ZYQ to 80 USD", "ZYQ", "1", "80.00", "0", "80.00", "USD"), id="aa-2"),
                dict(_conv("50 USDC to 62 CAD", "USDC", "50", "62.00", "0", "62.00"), id="aa-3")]
        rows.append(rows[0])        # the first again, one ID: read once
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
                os.environ, {"TAXJSON_LOCAL_TZ": "America/Toronto"}):
            path = Path(td) / "cb.csv"
            path.write_text(export(rows))
            self.assertEqual([(f["units"], f["cad"]) for f in coinbase_pool_flows(path)],
                             [(100.0, -125.0), (80.0, 0.0), (-50.0, 0.0)])


@rule(R.CA_CRYPTO_02)
class TestACoinAgainstACurrency(unittest.TestCase):

    def check(self, row, qty, net, cash, *, cols=NEW, cur="CAD", unclear=False, country="canada"):
        got = parse_exports({"cb.csv": export([row], cols)}, country=country)
        self.assertEqual(got.code, 0, got.err)
        (leg,), (ev,) = got.rows, got.cash
        self.assertEqual((leg["symbol"], leg["quantity"], leg["currency"]), ("ZYQ", qty, cur))
        self.assertAlmostEqual(leg["net_amount"], net, 6)
        self.assertEqual((ev["kind"], ev["amount"]), ("FLOW", cash))
        self.assertEqual(got.err.count(UNCLEAR), int(unclear), got.err)

    def test_sold_for_what_the_notes_say_was_received(self):
        # The Subtotal less the fee, the Subtotal; the export with no fee
        # column gives the fee as the Total's gap.
        self.check(_conv("1 ZYQ to 123 CAD", "ZYQ", "1", "125.00", "2.00", "127.00"),
                   -1.0, 123.0, 123.0)
        self.check(_conv("1 ZYQ to 125 CAD", "ZYQ", "1", "125.00", "2.00", "127.00"),
                   -1.0, 125.0, 125.0)
        self.check(_conv("1 ZYQ to 123 CAD", "ZYQ", "1", "125.00", "", "127.00"),
                   -1.0, 123.0, 123.0, cols=NO_FEE)

    def test_bought_for_what_the_notes_say_was_spent(self):
        self.check(_conv("127 CAD to 1 ZYQ", "ZYQ", "1", "125.00", "2.00", "127.00"),
                   1.0, 127.0, -127.0)
        self.check(_conv("125 CAD to 1 ZYQ", "CAD", "125", "125.00", "2.00", "127.00"),
                   1.0, 125.0, -125.0)
        self.check(_conv("127 CAD to 1 ZYQ", "ZYQ", "1", "125.00", "", "127.00"),
                   1.0, 127.0, -127.0, cols=NO_FEE)

    def test_a_row_with_no_amounts_is_worth_the_money_named(self):
        # It was left at no value, for a daily close.
        self.check(_conv("1 ZYQ to 125 CAD", "ZYQ", "1", "", "", "", "USD", price=""),
                   -1.0, 125.0, 125.0)

    def test_an_amount_the_row_does_not_know_keeps_the_figure_and_is_said(self):
        self.check(_conv("1 ZYQ to 140 CAD", "ZYQ", "1", "125.00", "2.00", "127.00"),
                   -1.0, 125.0, 140.0, unclear=True)
        self.check(_conv("140 CAD to 1 ZYQ", "ZYQ", "1", "125.00", "2.00", "127.00"),
                   1.0, 127.0, -140.0, unclear=True)
        # In another currency than the row's: not compared.
        self.check(_conv("1 ZYQ to 125 CAD", "ZYQ", "1", "100.00", "0", "100.00", "USD"),
                   -1.0, 100.0, 125.0, cur="USD", unclear=True)

    def test_the_other_directions_amount_is_said_and_moves_nothing(self):
        # Money spent is the Subtotal or the Total, money received the
        # Subtotal or the Subtotal less the fee: a purchase at 195 and a sale
        # at 205 were taken from the Notes with nothing said.
        row = partial(_conv, asset="ZYQ", qty="1", sub="200.00", fee="5.00", total="205.00")
        for paid, cost, unclear in ((205, 205.0, 0), (200, 200.0, 0), (195, 205.0, 1),
                                    (210, 205.0, 1)):
            self.check(row(f"{paid} CAD to 1 ZYQ"), 1.0, cost, -paid, unclear=unclear)
        for got, net, unclear in ((205, 200.0, 1), (200, 200.0, 0), (195, 195.0, 0),
                                  (190, 200.0, 1)):
            self.check(row(f"1 ZYQ to {got} CAD"), -1.0, net, got, unclear=unclear)
        # The Total as printed, a rounding off the Subtotal and the fee.
        self.check(_conv("201 CAD to 1 ZYQ", "ZYQ", "1", "200.00", "0.00", "201.00"),
                   1.0, 201.0, -201.0)

    def test_a_gap_that_is_no_fee_is_not_booked_as_one(self):
        # No fee stated; it was the cost with a fee of 700.00.
        for notes, total, net, unstated, unclear in (
                ("150 CAD to 1 ZYQ", "900.00", 200.0, 1, 1),
                ("150 CAD to 1 ZYQ", "230.00", 200.0, 1, 1),
                ("200 CAD to 1 ZYQ", "230.00", 200.0, 1, 0),
                ("230 CAD to 1 ZYQ", "230.00", 230.0, 0, 0),    # the Notes say the Total
                ("205 CAD to 1 ZYQ", "205.00", 205.0, 0, 0),
                ("150 CAD to 1 ZYQ", "205.00", 200.0, 0, 1),
                ("1 ZYQ to 200 CAD", "230.00", 200.0, 1, 0),
                ("1 ZYQ to 170 CAD", "230.00", 170.0, 0, 0),    # and here, less the 30
                ("1 ZYQ to 230 CAD", "230.00", 200.0, 1, 1),
                ("1 ZYQ to 170 CAD", "170.00", 200.0, 1, 1)):
            for cols in (NEW, tuple(c for c in NEW if c != "fee")):
                with self.subTest(notes=notes, total=total, cols=len(cols)):
                    got = parse_exports({"cb.csv": export([_conv(
                        notes, "ZYQ", "1", "200.00", "", total)], cols)})
                    self.assertEqual([t["net_amount"] for t in got.rows], [net], got.err)
                    self.assertEqual((got.err.count(UNSTATED), got.err.count(UNCLEAR)),
                                     (unstated, unclear), got.err)

    def test_a_row_with_no_coin_is_said_with_no_coin(self):
        got = parse_exports({"cb.csv": export([_conv(
            "100 USDC to 99 USD", "USDC", "100", "100.00", "0.00", "100.00", "USD")])})
        self.assertEqual((got.rows, got.err.count(UNCLEAR)), ([], 1), got.err)
        self.assertNotIn("coin sold", got.err)
        self.assertIn("Booked: the cash at the amount in the Notes.", got.err)

    @rule(R.US_CRYPTO_02)
    def test_a_us_book_sells_the_stablecoin_for_the_dollars(self):
        got = parse_exports({"cb.csv": export([_conv("100 USDC to 99.5 USD", "USDC", "100", "99.50",
                                                     "0", "99.50", "USD")])}, country="usa")
        self.assertEqual([(t["symbol"], t["quantity"], t["net_amount"]) for t in got.rows],
                         [("USDC", -100.0, 99.5)])

    def test_two_layouts_of_a_row_with_no_amounts_are_one_sale(self):
        bare = _conv("1 ZYQ to 125 CAD", "ZYQ", "1", "", "", "", price="")
        full = _conv("1 ZYQ to 125 CAD", "ZYQ", "1", "125.00", "0", "125.00")
        got = parse_exports({"a.csv": export([bare], OLD), "b.csv": export([full])})
        self.assertEqual((got.code, [t["net_amount"] for t in got.rows]), (0, [125.0]), got.err)


class TestTheRun(unittest.TestCase):

    def test_no_security_named_cad_and_the_earn_line_books_its_row(self):
        # A Coinbase Earn Receive beside them (TJ-6544): its two printed
        # lines, pasted, book the row and a --strict run passes.
        with tempfile.TemporaryDirectory() as td:
            root, home = _project(td)
            acct = root / "inputs" / "crypto"
            (acct / "kr_ledgers.csv").unlink()
            toml = root / "taxjson.toml"
            toml.write_text(toml.read_text().replace("year = 2026", "year = 2025"))
            (acct / "cb_2025.csv").write_text(export([
                cb_row("aa-1", "2025-03-03 15:00:00", "Buy", "USDC", "500", "675.00", "0",
                       "675.00", "Bought 500 USDC for 675 CAD", "CAD"),
                _conv("100 USDC to 135 CAD", "USDC", "100", "135.00", "0", "135.00"),
                cb_row("aa-3", "2025-06-04 15:00:00", "Receive", "ZXQ", "3", "9.00", "0",
                       "9.00", "Received 3 ZXQ from Coinbase Earn", "CAD")]))
            (acct / "cb_2025.csv").write_text(
                (acct / "cb_2025.csv").read_text().replace("aa-1,2025-06", "aa-2,2025-06"))
            run = _cli(root, home, "run", "--no-input", "--details")
            said = run.stdout + run.stderr
            self.assertEqual(run.returncode, 0, said[-3000:])
            (line,) = {ln.strip() for ln in said.splitlines() if "UNBOOKED: [" in ln}
            (acct / "earn.tt").write_text(
                "\n".join(re.findall(r"`((?:DIVIDEND|BUYSELL) .*?)`", line)) + "\n")
            run = _cli(root, home, "run", "--no-input", "--strict")
            self.assertEqual(run.returncode, 0, (run.stdout + run.stderr)[-3000:])
            held = json.loads(_cli(root, home, "list", "crypto", "--json").stdout)
            self.assertEqual([(p["symbol"], p["qty"], p["cost"])
                              for p in held["rows"]], [("ZXQ", 3, 9.0)])
            cash = _cli(root, home, "cash", "crypto").stdout
            self.assertRegex(cash, r"FXCONV 2025-06-02 USD +100\.00 CAD 135\.00")


if __name__ == "__main__":
    unittest.main()
