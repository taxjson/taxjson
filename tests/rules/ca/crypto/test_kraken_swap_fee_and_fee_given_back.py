"""The fee of a Kraken trade between two spellings of one coin, and a fee Kraken
gave back (backlog TJ-6468, TJ-6469).

A fill of DOT28.S for DOT at 1:1 moves nothing, but its fee's coin left the
account and stayed in the books with nothing said. A negative fee (a
withdrawal reversed) was read by its size: the fee was sold twice where the
ledger nets nothing. Figures by hand. All data synthetic.
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _siblings import with_siblings
from tax_rules import rule
from taxjson.lib.brokerages.kraken import KrakenBrokerage
from taxjson.rules import ids as R

_TR = "txid,ordertxid,pair,time,type,ordertype,price,cost,fee,vol,margin,misc,ledgers\n"
_LG = "txid,refid,time,type,subtype,aclass,asset,amount,fee,balance,feeusd\n"


def _parse(name="kr_ledgers.csv", **files):
    err = io.StringIO()
    with tempfile.TemporaryDirectory() as td, mock.patch.dict(
            os.environ, {"TAXJSON_LOCAL_TZ": "America/Toronto"}):
        for n, text in files.items():
            (Path(td) / f"kr_{n}.csv").write_text((_TR if n == "trades" else _LG) + text)
        with contextlib.redirect_stderr(err):
            txs = with_siblings(KrakenBrokerage()).parse_file(Path(td) / name)
    return txs, err.getvalue()


def _sales(txs):
    return [(t["symbol"], t["quantity"], t["net_amount"], t.get("id")) for t in txs
            if t["action"] == "BUYSELL"]


def _led(txid, ref, typ, asset, amount, fee, usd="", sub=""):
    return f"{txid},{ref},2025-02-10 14:25:18,{typ},{sub},currency,{asset},{amount},{fee},,{usd}\n"


class TestFeeOfARelabelFill(unittest.TestCase):

    # The spot coin is in the export, so DOT28.S is read as DOT.
    COIN = _led("L0", "R0", "deposit", "DOT", 300, 0)

    def fill(self, fee, legs=None, txid="T1", side="sell"):
        trades = f"{txid},O1,DOT28.S/DOT,2025-02-10 14:25:18,{side},limit,1,100,{fee},100,0,,\n"
        files = {"trades": trades}
        if legs is not None:
            files["ledgers"] = self.COIN + "".join(
                _led(f"L{i}", txid, "trade", a, q, f) for i, (a, q, f) in enumerate(legs, 1))
        return _parse("kr_trades.csv", **files)

    @rule(R.CA_CRYPTO_03)
    def test_the_fees_coins_are_sold(self):
        for legs in (None, [("DOT28.S", -100, 0), ("DOT", 100, 1)],
                     [("DOT28.S", -100, 1), ("DOT", 100, 0)]):
            txs, err = self.fill(1, legs)
            self.assertEqual(_sales(txs), [("DOT", -1.0, 0.0, "T1-fee")], err)
            self.assertEqual((txs[0]["date"], txs[0]["time"]), ("2025-02-10", "09:25:18"))

    def test_the_swap_alone_still_moves_nothing(self):
        for legs in (None, [("DOT28.S", -100, 0), ("DOT", 100, 0)]):
            txs, err = self.fill(0, legs)
            self.assertEqual(txs, [])
            self.assertIn("DOT relabel swap", err)

    def test_a_fee_paid_with_credits_takes_no_coin(self):
        txs, err = self.fill(1, [("DOT28.S", -100, 0), ("DOT", 100, 0), ("KFEE", 0, 25)])
        self.assertEqual(txs, [])
        self.assertIn("DOT relabel swap", err)

    def test_a_ledger_that_disagrees_is_refused(self):
        with self.assertRaisesRegex(ValueError, r"trades fee 1 DOT but the ledger charged 0 DOT"):
            self.fill(1, [("DOT28.S", -100, 0), ("DOT", 100, 0)])

    def test_a_fee_given_back_is_refused(self):
        with self.assertRaisesRegex(ValueError, r"the trade row has a fee of -1 DOT"):
            self.fill(-1)

    def test_two_fills_with_no_txid_are_two_fees(self):
        row = ",O1,DOT28.S/DOT,2025-02-10 14:25:18,sell,limit,1,100,1,100,0,,\n"
        txs, _err = _parse("kr_trades.csv", trades=row * 2)
        self.assertEqual(len({s[3] for s in _sales(txs)} - {None}), 2)


class TestFeeGivenBack(unittest.TestCase):

    def refused(self, *rows):
        with self.assertRaisesRegex(ValueError, r"txid=L\d\*\*\*: the \w+ row has a fee of -0.05 "
                                                r"DOT — a negative fee is a fee given back"):
            _parse(ledgers="".join(rows))

    @rule(R.CA_CRYPTO_03)
    def test_a_reversed_withdrawal_is_refused_and_nothing_without_its_rows(self):
        out = _led("L1", "R1", "withdrawal", "DOT", -4, 0.05, 10)
        back = _led("L2", "R1", "withdrawal", "DOT", 4, -0.05, 10)
        self.refused(out, back)
        self.assertEqual(_sales(_parse(ledgers=out)[0]), [("DOT", -0.05, 10.0, "L1-fee")])

    def test_every_row_that_read_the_size_of_the_fee(self):
        cad = _led("L2", "R1", "receive", "CAD", 40, 0)
        self.refused(_led("L1", "R1", "deposit", "DOT", 4, -0.05, 10))
        self.refused(_led("L1", "R1", "spend", "DOT", -4, -0.05), cad)
        self.refused(_led("L1", "R1", "earn", "DOT", 4, -0.05, sub="reward"))

    def test_a_reward_in_cash_is_refused_with_no_word_of_coins(self):
        for asset in ("CAD", "USDC"):
            with self.assertRaises(ValueError) as cm:
                _parse(ledgers=_led("L1", "R1", "earn", asset, 4, -0.05, sub="reward"))
            self.assertIn("a fee given back", str(cm.exception))
            self.assertNotIn("coin", str(cm.exception))

    def test_cash_given_back_on_an_instant_trade_lowers_the_cost(self):
        # Spent 40.00, a fee of 1.00 charged or given back.
        for fee, net in ((1, 41.0), (-1, 39.0)):
            txs, _err = _parse(ledgers=_led("L1", "R1", "spend", "CAD", -40, fee)
                               + _led("L2", "R1", "receive", "DOT", 4, 0))
            self.assertEqual(_sales(txs), [("DOT", 4.0, net, "R1")])
            txs, _err = _parse(ledgers=_led("L1", "R1", "spend", "DOT", -4, 0)
                               + _led("L2", "R1", "receive", "CAD", 40, fee))
            self.assertEqual(_sales(txs), [("DOT", -4.0, 80.0 - net, "R1")])

    def test_cash_and_dust_given_back_with_a_coin_are_not_refused(self):
        for asset, fee in (("USDC", -1), ("DOT", "-0.0000000001"), ("DOT", "-0.00")):
            txs, _err = _parse(ledgers=_led("L1", "R1", "withdrawal", asset, -4, fee))
            self.assertEqual(_sales(txs), [], asset)


if __name__ == "__main__":
    unittest.main()
