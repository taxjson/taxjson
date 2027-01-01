"""Coinbase rows and layouts that leave something out: a Convert with no fee
stated (backlog TJ-6464), an export with no Price Currency column (TJ-6474),
a Receive that came from Coinbase itself (TJ-6544), a row repeated under one
ID (TJ-6533).

Each was read one way with nothing said: the Convert's Total ignored, every
amount in US dollars, a reward as a move between wallets, a Receive twice in
the transfer evidence. What the row states is read, and where it does not
state it the parse says so. Figures by hand. All data synthetic.
"""
import re
import unittest

from _support.cb_exports import NEW, cash_kept, cb_row, export, parse_exports
from tax_rules import rule
from taxjson.lib.tt_format import parse_tt_line, take_row_key
from taxjson.rules import ids as R

NO_FEE, NO_CUR = (tuple(c for c in NEW if c != x) for x in ("fee", "cur"))
UNSTATED = "state no fee, and their Total and price do not tell it"
UNNAMED = "no row names the currency of its amounts"


def _row(typ, notes, asset, qty, sub, fee, total, price=None, cur="CAD", rid="aa-1"):
    row = cb_row(rid, "2025-06-02 15:00:00", typ, asset, qty, sub or "0", fee or "0", total, notes,
                 cur, price)
    return dict(row, sub=sub, fee=fee)


class TestConvertWithNoFeeStated(unittest.TestCase):

    def check(self, sub, total, price, net, fee=0.0, *, said=False, sold=None, asset="ZYQ",
              qty="0.5"):
        """The cost of the 2 ZYX got for 0.5 ZYQ, with a blank fee cell and
        with no fee column."""
        row = _row("Convert", "Converted 0.5 ZYQ to 2 ZYX", asset, qty, sub, "", total, price)
        for cols in (NEW, NO_FEE):
            with self.subTest(sub=sub, total=total, price=price, cols=len(cols)):
                got = parse_exports({"cb.csv": export([row], cols)})
                self.assertEqual(got.code, 0, got.err)
                sell, buy = got.rows
                self.assertEqual((sell["net_amount"], buy["net_amount"], buy["fee"]),
                                 (sold if sold is not None else float(sub), net, fee))
                self.assertEqual(got.err.count(UNSTATED), int(said), got.err)

    @rule(R.CA_CRYPTO_01)
    def test_the_totals_gap_is_the_fee_where_the_price_makes_the_subtotal(self):
        self.check("200.00", "205.00", "400.00", 205.0, 5.0)
        self.check("200.00", "205.00", "100.00", 205.0, 5.0, asset="ZYX", qty="2")
        self.check("200.00", "200.50", "400.00", 200.5, 0.5)
        self.check("200.00", "213.00", "400.00", 213.0, 13.0)
        self.check("200.00", "200.00", "400.00", 200.0)
        self.check("200.00", "", "400.00", 200.0)

    def test_a_gap_the_row_does_not_explain_keeps_the_subtotal_and_is_said(self):
        self.check("200.00", "205.00", "", 200.0, said=True)            # no price
        self.check("200.00", "205.00", "410.00", 200.0, said=True)      # it makes the Total
        self.check("200.00", "205.00", "405.00", 200.0, said=True)      # half way
        self.check("200.00", "195.00", "400.00", 200.0, said=True)
        self.check("200.00", "213.10", "400.00", 200.0, said=True)      # over a fee's size
        self.check("200.00", "900.00", "400.00", 200.0, said=True)

    def test_no_subtotal_is_worth_the_total(self):
        # Both legs went out at no value, for a daily close.
        self.check("", "200.00", "400.00", 200.0, sold=200.0)
        self.check("", "205.00", "400.00", 205.0, sold=205.0, said=True)
        self.check("", "205.00", "", 205.0, sold=205.0, said=True)

    def test_a_stated_fee_is_read_as_before(self):
        got = parse_exports({"cb.csv": export([_row(
            "Convert", "Converted 0.5 ZYQ to 2 ZYX", "ZYQ", "0.5", "200.00", "5.00", "205.00",
            "400.00")])})
        self.assertEqual([(t["net_amount"], t["fee"]) for t in got.rows],
                         [(200.0, 0.0), (205.0, 5.0)])

    def test_a_stablecoin_side_whose_total_is_no_fee_is_said(self):
        for sub, total, net, said in (("97.50", "100.00", 97.5, False),     # the Notes tell it
                                      ("200.00", "900.00", 200.0, True),
                                      ("200.00", "199.00", 200.0, True),
                                      ("", "200.00", 200.0, False),     # the Notes say it
                                      ("", "205.00", 205.0, True)):
            with self.subTest(sub=sub, total=total):
                got = parse_exports({"cb.csv": export([_row(
                    "Convert", f"Converted 1 ZYQ to {97.5 if sub == '97.50' else 200:g} USDC", "ZYQ", "1", sub, "", total,
                    "100.00" if sub == "97.50" else "200.00", "USD")], NO_FEE)})
                self.assertEqual([t["net_amount"] for t in got.rows], [net])
                self.assertEqual(got.err.count(UNSTATED), int(said), got.err)


    def test_a_stablecoin_paid_that_is_worth_the_total_is_not_said(self):
        # 78.93 USDC at 1.399975 is the Total, 110.50: the cost was right, and
        # an ATTENTION line said it was at the Subtotal.
        for units, cost, said in (("78.93", 110.5, 0), ("70", 97.5, 1)):
            row = _row("Convert", f"Converted {units} USDC to 0.5 ZYQ", "USDC", units, "97.50", "",
                       "110.50", "1.399975")
            for cols in (NEW, NO_FEE):
                got = parse_exports({"cb.csv": export([row], cols)}, rate=1.40)
                self.assertEqual([t["net_amount"] for t in got.rows], [cost], got.err)
                self.assertEqual(got.err.count("ATTENTION"), said, got.err)


    def test_a_stablecoin_received_for_the_subtotal_less_the_gap_is_not_said(self):
        got = parse_exports({"cb.csv": export([_row(
            "Convert", "Converted 1 ZYQ to 170 USDC", "ZYQ", "1", "200.00", "", "230.00",
            "200.00", "USD")])})
        self.assertEqual([(t["net_amount"], t["fee"]) for t in got.rows], [(170.0, 30.0)])
        self.assertNotIn("ATTENTION", got.err)


class TestNoPriceCurrencyColumn(unittest.TestCase):

    def buy(self, notes="Bought 1 ZYQ", total="101.00", cur="CAD", typ="Buy"):
        return _row(typ, notes, "ZYQ", "1", "100.00", "1.00", total, "100.00", cur)

    def refused(self, row, named, cols=NO_CUR, names=None):
        got = parse_exports({"cb.csv": export([row], cols, names=names)})
        self.assertEqual(got.code, 1)
        self.assertIn(f"cb.csv line 2: the row names {named}, and the export has no "
                      f"`Price Currency` column", got.err)

    def usd(self, row, said, cols=NO_CUR, names=None):
        got = parse_exports({"cb.csv": export([row], cols, names=names)})
        self.assertEqual((got.code, [t["currency"] for t in got.rows]), (0, ["USD"]), got.err)
        self.assertEqual(got.err.count(UNNAMED), int(said), got.err)

    @rule(R.CA_FX_01)
    def test_a_row_that_names_another_currency_is_refused(self):
        self.refused(self.buy("Bought 1 ZYQ for 101 CAD"), "CAD")
        self.refused(self.buy("Bought 1 ZYQ for $101.00 CAD"), "CAD")
        self.refused(self.buy(total="CA$101.00"), "CAD")
        self.refused(self.buy(total="€101.00"), "EUR")
        self.refused(self.buy(), "CAD", NEW, {"cur": "Currency"})
        self.refused(_row("Buy", "Bought 100 USDC for 125 CAD", "USDC", "100", "125.00", "0",
                          "125.00"), "CAD")

    def test_us_dollars_named_are_read_with_nothing_said(self):
        self.usd(self.buy("Bought 1 ZYQ for 101 USD"), False)
        self.usd(self.buy(total="US$101.00"), False)
        self.usd(self.buy(cur="USD"), False, NEW, {"cur": "Currency"})

    def test_us_dollars_taken_for_want_of_a_name_are_said(self):
        self.usd(self.buy(), True)
        self.usd(self.buy("Bought 1 ZYQ for $101.00"), True)
        # A pair's quote is not the currency the row is valued in.
        self.usd(self.buy("Sold 1 ZYQ for 90 EUR on ZYQ-EUR", "99.00", typ="Advanced Trade Sell"),
                 True)
        self.usd(self.buy(cur="ZYQ"), True, NEW, {"cur": "Asset Currency"})

    def test_a_move_of_a_currency_names_its_own(self):
        got = parse_exports({"cb.csv": export([_row("Deposit", "Deposit", "CAD", "100", "100.00",
                                                    "0", "100.00")], NO_CUR)})
        self.assertEqual((got.code, cash_kept(got)), (0, [100.0]), got.err)
        self.assertNotIn(UNNAMED, got.err)

    def test_a_blank_cell_of_the_column_is_refused_as_before(self):
        got = parse_exports({"cb.csv": export([self.buy(cur="")])})
        self.assertIn("blank Price Currency cell", got.err)


class TestReceivedFromCoinbaseItself(unittest.TestCase):

    def said(self, asset="ZYQ", sub="6.00", price="2.00", notes=None):
        row = _row("Receive", notes or f"Received 3 {asset} from Coinbase Earn", asset, "3", sub,
                   "0", sub, price, "USD")
        got = parse_exports({"cb.csv": export([row])})
        self.assertEqual((got.code, got.rows), (0, []), got.err)
        return got, [ln for ln in got.err.splitlines() if "UNBOOKED" in ln]

    @rule(R.CA_INC_04)
    def test_a_reward_is_unbooked_with_the_lines_that_book_it(self):
        got, (line,) = self.said()
        self.assertEqual((got.sent, got.cash), ([], []))    # no arrival of a send
        div, buy = re.findall(r"`((?:DIVIDEND|BUYSELL) .*?)`", line)
        text, key = take_row_key(div)
        self.assertIn(f"[row={key}] 2025-06-02 Receive 3 ZYQ: ", line)
        for tt, action in ((text, "DIVIDEND"), (buy, "BUYSELL")):
            tx = parse_tt_line(tt)
            self.assertEqual((tx["action"], tx["symbol"], tx["quantity"], tx["currency"],
                              tx["net_amount"], tx["time"]),
                             (action, "ZYQ", 3.0, "USD", 6.0, "11:00:00"))

    def test_a_row_with_no_value_says_so_and_never_0(self):
        _got, (line,) = self.said(sub="", price="")
        self.assertIn("the row states no value", line)
        self.assertEqual(line.count("ZYQ 3 USD <price> <value>"), 2)
        # Under a cent is not 0.00 either.
        _got, (line,) = self.said(sub="", price="0.0013")
        self.assertEqual(line.count("ZYQ 3 USD 0.0013 0.0039 "), 2)

    def test_a_stablecoin_reward_is_income_alone(self):
        got, (line,) = self.said("USDC", "3.00", "1.00", "Received 3 USDC from Coinbase Rewards")
        self.assertIn("DIVIDEND 2025-06-02 11:00:00 USDC 3 USD 1 3.00", line)
        self.assertNotIn("BUYSELL", line)
        self.assertEqual(got.cash, [])

    def test_an_arrival_from_a_wallet_stays_one(self):
        for notes in ("Received 3 ZYQ from Coinbase", "Received 3 ZYQ from Coinbase Wallet",
                      "Received 3 ZYQ from an external account"):
            got, unbooked = self.said(notes=notes)
            self.assertEqual((len(got.sent), unbooked), (1, []), notes)


class TestOneIdTwiceInOneFile(unittest.TestCase):

    RECEIVE = _row("Receive", "Received 2 ZYQ", "ZYQ", "2", "60.00", "0", "60.00", rid="99900001")

    def test_a_receive_is_one_arrival(self):
        twice, once = export([self.RECEIVE] * 2), export([self.RECEIVE])
        for files in ({"a.csv": twice}, {"a.csv": twice, "b.csv": once},
                      {"a.csv": once, "b.csv": twice}):
            got = parse_exports(files)
            self.assertEqual([t["quantity"] for t in got.sent], [2.0])
            self.assertIn("1 row(s) repeat an ID with the same content (line 3): read once",
                          got.err)

    @rule(R.CA_CRYPTO_06)
    def test_the_payment_before_the_move_is_left_to_decide(self):
        from taxjson.lib.crypto_sends import match_transfers
        got = parse_exports({"a.csv": export([self.RECEIVE] * 2)})
        rows = [dict(r, exchange="coinbase", account="cb") for r in got.sent]
        rows += [{"exchange": "kraken", "account": "kr", "date": "2025-06-02", "time": at,
                  "symbol": "ZYQ", "quantity": -2.0} for at in ("10:30:00", "10:59:00")]
        unmatched, pairs = match_transfers(rows)
        self.assertEqual((len(pairs), [r["time"] for r in unmatched]), (1, ["10:30:00"]))

    def test_every_other_row_too(self):
        for row, rows, cash, unbooked in (
                (_row("Buy", "", "ZYQ", "1", "100.00", "0", "100.00"), 1, [], 0),
                (_row("Deposit", "", "CAD", "100", "100.00", "0", "100.00"), 0, [100.0], 0),
                (_row("Airdrop", "", "ZYQ", "1", "100.00", "0", "100.00"), 0, [], 1)):
            got = parse_exports({"a.csv": export([row] * 2)})
            self.assertEqual((len(got.rows), cash_kept(got), got.err.count("UNBOOKED: ")),
                             (rows, cash, unbooked), row["type"])

    def test_a_file_that_books_nothing_is_not_called_unread(self):
        # `tjs run --strict` stops on "parsed to 0 transactions".
        dep = _row("Deposit", "", "CAD", "100", "100.00", "0", "100.00", rid="aa-2")
        earn = _row("Receive", "Received 3 ZYQ from Coinbase Earn", "ZYQ", "3", "6.00", "0", "6.00")
        for rows in ([dep, dep], [dep, earn], [earn, earn]):
            got = parse_exports({"a.csv": export(rows)})
            self.assertEqual((got.code, got.rows), (0, []))
            self.assertIn("a.csv: 0 tax objects", got.err)
            self.assertNotIn("parsed to 0 transactions", got.err)
        drop = dict(dep, type="Airdrop", asset="ZYQ", id="aa-3")
        self.assertIn("parsed to 0 transactions",
                      parse_exports({"a.csv": export([earn, drop])}).err)

    def test_two_rows_with_no_id_stay_two(self):
        got = parse_exports({"a.csv": export([dict(self.RECEIVE, id="")] * 2)})
        self.assertEqual(len(got.sent), 2)


if __name__ == "__main__":
    unittest.main()
