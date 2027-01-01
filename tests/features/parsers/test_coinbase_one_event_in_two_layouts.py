"""One Coinbase trade in two exports of different layouts is one trade
(backlog TJ-6376, TJ-6462).

A row with no ID (an older layout without the column, a blank cell) got an
id made from its cells as written, and the duplicate-rows rule compares
ids: beside its copy with an ID, or in a layout of other columns or another
spelling of the time, it was booked twice, with nothing said. Now the parse
pairs the rows of the account's exports by what they state
(lib/export_rows). Two rows alike in one file stay two; a pair
that agrees in all but an amount is refused, naming both rows. All data
synthetic.
"""
import itertools
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.cb_exports import (MIXED, NEW, OLD, cash_kept, cb_row, export, parse_exports)
from tax_rules import rule
from taxjson.rules import ids as R

BUY = cb_row("aa-1", "2025-01-10 15:00:00", "Buy", "ZYQ", "0.01", "500.00", "5.00")
SELL = cb_row("aa-2", "2025-03-10 15:00:00", "Sell", "ZYQ", "-0.01", "600.00", "5.00")
CONV = cb_row("aa-3", "2025-04-10 15:00:00", "Convert", "ZYQ", "1", "100.00", "2.00",
              notes="Converted 1 ZYQ to 4 ZXQ")
TO_CASH = cb_row("aa-4", "2025-05-10 15:00:00", "Convert", "ZYQ", "1", "97.50", "2.50",
                 cur="USD", price="100.00", notes="Converted 1 ZYQ to 97.5 USDC")


def _no_id(*rows):
    return [dict(r, id="") for r in rows]


def _trades(got):
    return sorted((t["symbol"], t["quantity"], round(t["net_amount"], 2)) for t in got.rows)


class TestOneEvent(unittest.TestCase):

    def assert_one(self, files, rows=1, **kw):
        """The exports together hold what the first alone does, in either
        order of the files."""
        want = _trades(parse_exports(dict(list(files.items())[:1]), **kw))
        for order in itertools.permutations(files):
            got = parse_exports({n: files[n] for n in order}, **kw)
            self.assertEqual(got.code, 0, got.err)
            self.assertEqual(_trades(got), want, order)
        self.assertEqual(len(want), rows)
        return got

    @rule(R.CA_CRYPTO_01)
    def test_an_export_with_no_id_column_beside_one_with_ids(self):
        got = self.assert_one({"coinbase_new.csv": export([BUY, SELL]),
                               "coinbase_old.csv": export([BUY, SELL], OLD)}, rows=2)
        self.assertEqual({t["id"] for t in got.rows}, {"aa-1", "aa-2"})

    def test_a_convert_with_no_id_in_two_layouts(self):
        for cols, kw in ((MIXED, {}), (OLD, {"iso": True}), (NEW, {}),
                         (("ts", "type", "asset", "qty", "cur", "price", "total", "fee", "sub",
                           "notes"), {"names": {"cur": "Spot Price Currency",
                                                "price": "Spot Price at Transaction"}})):
            with self.subTest(cols=cols, **kw):
                self.assert_one({"a.csv": export(_no_id(CONV), OLD),
                                 "b.csv": export(_no_id(CONV), cols, **kw)}, rows=2)

    def test_every_kind_of_row_beside_its_copy_with_an_id(self):
        rows = [BUY, SELL, CONV, TO_CASH,
                cb_row("aa-5", "2025-06-01 10:00:00", "Staking Income", "ZXQ", "0.5", "10.00",
                       "1.00"),
                cb_row("aa-6", "2025-06-02 10:00:00", "Advanced Trade Buy", "ZYQ", "2", "80.00",
                       "1.00", notes="Bought 2 ZYQ for 8 ZXQ on ZYQ-ZXQ at 4 ZXQ/ZYQ")]
        got = self.assert_one({"new.csv": export(rows), "old.csv": export(rows, OLD, iso=True)},
                              rows=9)
        self.assertEqual(cash_kept(got), [97.5])

    def test_three_exports_and_a_partial_overlap(self):
        later = dict(BUY, id="aa-9", ts="2025-06-10 15:00:00")
        got = parse_exports({"a.csv": export([BUY, SELL], OLD),
                             "b.csv": export([SELL, CONV], MIXED),
                             "c.csv": export(_no_id(BUY, SELL, CONV, later), NEW, iso=True)})
        self.assertEqual(_trades(got), [("ZXQ", 4.0, 102.0), ("ZYQ", -1.0, 100.0),
                                        ("ZYQ", -0.01, 595.0), ("ZYQ", 0.01, 505.0),
                                        ("ZYQ", 0.01, 505.0)])

    def test_two_layouts_of_a_convert_with_no_id_and_a_third_with_one(self):
        self.assert_one({"a.csv": export(_no_id(CONV), OLD),
                         "b.csv": export(_no_id(CONV), MIXED),
                         "c.csv": export([CONV])}, rows=2)

    def test_a_column_the_older_layout_lacks(self):
        # No fee column: the fee is the gap of the Total and the Subtotal; no
        # Subtotal: the value the Total holds.
        for lacks in ("fee", "sub"):
            cols = tuple(c for c in OLD if c != lacks)
            with self.subTest(lacks=lacks):
                got = self.assert_one({"new.csv": export([BUY, SELL]),
                                       "old.csv": export([BUY, SELL], cols)}, rows=2)
                self.assertEqual({t["fee"] for t in got.rows}, {5.0})

    def test_a_convert_beside_a_layout_with_no_fee_column(self):
        # The fee is the Total's gap there, and the legs read it another way:
        # one trade, with the fee the other layout states.
        untold = cb_row("aa-5", "2025-05-11 15:00:00", "Convert", "ZYQ", "1", "131.60", "0.70",
                        price="", notes="Converted 1 ZYQ to 97.2 USDC")
        cols = tuple(c for c in OLD if c != "fee")
        self.assert_one({"new.csv": export([CONV, TO_CASH, untold]),
                         "old.csv": export([CONV, TO_CASH, untold], cols)}, rows=4)

    def test_a_cent_of_rounding_is_one_trade(self):
        old = dict(BUY, sub="500.004", total="505.004")
        got = self.assert_one({"new.csv": export([BUY]), "old.csv": export([old], OLD)})
        self.assertEqual(got.rows[0]["net_amount"], 505.0)

    def test_the_us_books_too(self):
        self.assert_one({"new.csv": export([BUY, SELL, CONV]),
                         "old.csv": export([BUY, SELL, CONV], OLD)}, rows=4, country="usa")


class TestTwoEventsStayTwo(unittest.TestCase):

    def count(self, files):
        got = parse_exports(files)
        self.assertEqual(got.code, 0, got.err)
        return len(got.rows)

    def test_identical_fills_of_one_file(self):
        two = [BUY, dict(BUY, id="aa-7")]
        bare = _no_id(BUY, BUY)
        for a, b, want in ((export(two), export(two, OLD), 2),
                           (export(two), export([BUY], OLD), 2),
                           (export([BUY]), export(bare, OLD), 2),
                           (export([BUY] + _no_id(BUY)), export(bare, OLD), 2),
                           (export([BUY] + _no_id(BUY)), export(bare + bare[:1], OLD), 3),
                           (export(bare, MIXED), export(bare, OLD, iso=True), 2)):
            for x, y in ((a, b), (b, a)):
                self.assertEqual(self.count({"a.csv": x, "b.csv": y}), want)

    def test_identical_converts_of_one_file(self):
        bare = _no_id(CONV, CONV)
        self.assertEqual(self.count({"a.csv": export(bare, OLD),
                                     "b.csv": export(bare, MIXED)}), 4)
        self.assertEqual(self.count({"a.csv": export(bare, OLD), "b.csv": export([CONV])}), 4)

    def test_two_executions_with_ids_of_their_own(self):
        # Alike in all but the ID, each in one export; the older holds one.
        files = {"a.csv": export([BUY]), "b.csv": export([dict(BUY, id="aa-7")]),
                 "c.csv": export([BUY], OLD)}
        self.assertEqual(self.count(files), 2)

    def test_the_same_trade_at_another_time_of_the_day(self):
        # Each export holds both days' ends: a trade of 10:00 and one of
        # 15:00 are two, in the books and in the cash ledger alike.
        other = dict(TO_CASH, id="aa-8", ts="2025-05-10 18:00:00")
        got = parse_exports({"a.csv": export([TO_CASH], OLD), "b.csv": export([other])})
        self.assertEqual((got.code, len(got.rows)), (0, 2))
        self.assertEqual(cash_kept(got), [97.5, 97.5])

    def test_consecutive_reports_with_trades_seconds_apart(self):
        a = dict(BUY, ts="2025-01-01 04:59:50")
        b = dict(BUY, ts="2025-01-01 05:00:10")
        got = parse_exports({"a.csv": export([a], OLD), "b.csv": export([b])})
        self.assertEqual((got.code, len(got.rows)), (0, 2))
        self.assertIn("ATTENTION: Coinbase Buy: a.csv line 2 (no ID; 2025-01-01 04:59:50 UTC: "
                      "+0.01 ZYQ for 505.00 CAD) and b.csv line 2 (ID aa***", got.err)
        self.assertIn("are booked as two", got.err)


class TestADoubtfulPairIsRefused(unittest.TestCase):

    def refused(self, a, b, *parts):
        for files in ({"a.csv": a, "b.csv": b}, {"b.csv": b, "a.csv": a}):
            got = parse_exports(files)
            self.assertEqual(got.code, 1, got.err)
            for part in parts:
                self.assertIn(part, got.err)
        self.assertNotIn("Traceback", got.err)

    def test_another_amount(self):
        self.refused(export([dict(BUY, sub="510.00", total="515.00", price="51000")], OLD),
                     export([BUY]),
                     "a.csv line 2 (no ID; 2025-01-10 15:00:00 UTC: +0.01 ZYQ for 515.00 CAD)",
                     "b.csv line 2 (ID aa***; 2025-01-10 15:00:00 UTC: +0.01 ZYQ for 505.00 CAD)",
                     "`BUYSELL 2025-01-10 10:00:00 ZYQ 0.01", "keeping both files")

    def test_another_quantity_and_another_currency(self):
        self.refused(export([dict(BUY, qty="0.02", price="25000")], OLD), export([BUY]),
                     "+0.02 ZYQ")
        self.refused(export([dict(BUY, cur="USD")], OLD), export([BUY]), "505.00 USD")

    def test_two_exports_with_no_ids(self):
        self.refused(export([dict(CONV, total="101.00", fee="1.00")], OLD),
                     export(_no_id(CONV), MIXED), "Coinbase Convert", "-1 ZYQ and +4 ZXQ for 100.00 CAD, 1.00 CAD fee")

    def test_seconds_cut_from_a_time_the_other_export_covers(self):
        late = dict(BUY, ts="2025-01-10 15:00:23")
        self.refused(export([dict(late, ts="2025-01-10 15:00:00"), SELL], OLD),
                     export([dict(SELL, ts="2025-01-02 15:00:00", id="aa-0"), late, SELL]),
                     "15:00:23")

    def test_a_coin_send_of_two_quantities(self):
        send = cb_row("aa-5", "2025-02-01 10:00:00", "Send", "ZYQ", "-2", "80.00")
        self.refused(export([dict(send, qty="-2.1", price="40.00")], OLD), export([send]),
                     "Coinbase Send", "put each row in the other export too")

    def test_a_convert_with_a_stablecoin_side_keeps_its_cash_either_way(self):
        # A .tt line of the coin alone would leave the stablecoins out of the
        # cash ledger: the other way out, which holds both trades and both
        # cash events.
        other = cb_row("", TO_CASH["ts"], "Convert", "ZYQ", "1", "98.50", "2.50", cur="USD",
                       price="101.00", notes="Converted 1 ZYQ to 98.5 USDC")
        self.refused(export([other], OLD), export([TO_CASH]),
                     "If they are two: put each row in the other export too")
        got = parse_exports({"a.csv": export([other], OLD), "b.csv": export([TO_CASH])})
        self.assertNotIn("BUYSELL", got.err)
        got = parse_exports({"a.csv": export([other, TO_CASH], OLD),
                             "b.csv": export([TO_CASH, other])})
        self.assertEqual((_trades(got), cash_kept(got)),
                         ([("ZYQ", -1.0, 97.5), ("ZYQ", -1.0, 98.5)], [97.5, 98.5]))

    def test_both_rows_in_both_exports_are_two(self):
        other = dict(BUY, id="aa-7", sub="510.00", total="515.00", price="51000")
        got = parse_exports({"a.csv": export([BUY, other], OLD), "b.csv": export([BUY, other])})
        self.assertEqual((got.code, len(got.rows)), (0, 2))


class TestTheOtherReaders(unittest.TestCase):

    def test_a_send_is_one_send_in_the_custody_evidence(self):
        rows = [cb_row("aa-5", "2025-02-01 10:00:00", "Send", "ZYQ", "-2", "80.00"),
                cb_row("aa-6", "2025-02-03 10:00:00", "Receive", "ZYQ", "2", "80.00")]
        got = parse_exports({"a.csv": export(rows, OLD, iso=True), "b.csv": export(rows)})
        self.assertEqual(sorted((t["id"], t["quantity"]) for t in got.sent),
                         [("aa-5-xfer", -2.0), ("aa-6-xfer", 2.0)])

    @rule(R.CA_FX_07)
    def test_the_cash_ledger_reads_the_events_the_books_do(self):
        twin = dict(TO_CASH, id="aa-8", ts="2025-05-10 18:00:00")
        for a, b, n in ((export([TO_CASH, twin], OLD), export([TO_CASH, twin]), 2),
                        (export([TO_CASH, twin], OLD), export([twin]), 2),
                        (export(_no_id(TO_CASH), OLD), export(_no_id(twin), MIXED), 2),
                        (export(_no_id(TO_CASH), OLD), export(_no_id(TO_CASH), MIXED), 1)):
            got = parse_exports({"a.csv": a, "b.csv": b})
            self.assertEqual(len(got.rows), n, got.err)
            self.assertEqual(cash_kept(got), [97.5] * n)

    @rule(R.CA_CRYPTO_08)
    def test_the_stablecoin_pool_reads_a_row_once(self):
        from taxjson.lib.crypto_sends import account_pool_flows
        spend = cb_row("aa-5", "2025-02-01 10:00:00", "Buy", "USDC", "100", "136.00")
        rows = [spend, dict(spend, id="aa-6"), TO_CASH]
        with tempfile.TemporaryDirectory() as td:
            files = []
            for name, text in {"a.csv": export(rows, OLD, iso=True), "b.csv": export(rows),
                               "c.csv": export(_no_id(*rows), MIXED)}.items():
                (Path(td) / name).write_text(text)
                files.append(("coinbase", Path(td) / name))
            for order in itertools.permutations(files):
                with mock.patch.dict(os.environ, {"TAXJSON_LOCAL_TZ": "America/Toronto"}):
                    flows = account_pool_flows({"cb": list(order)}, ["cb"])
                self.assertEqual(sorted((f["units"], f["cad"]) for f in flows),
                                 [(97.5, 0.0), (100.0, -136.0), (100.0, -136.0)])


if __name__ == "__main__":
    unittest.main()
