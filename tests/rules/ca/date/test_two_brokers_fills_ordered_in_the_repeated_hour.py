"""One account's fills on two exchanges in the hour the clocks repeat (TJ-1270):
ordered by their UTC instants, whichever broker is read first. Made-up books."""
import unittest

from _support.cb_price_fill import _HDR as _CB_HDR


class TestTwoBrokersInTheRepeatedHour(unittest.TestCase):
    """TJ-1270: a Kraken sale at 05:00:00 UTC and a Coinbase rebuy at
    05:00:01 are one local second (01:00:00); each broker is parsed apart,
    so the rows stood in the brokers' order."""

    KR = ("txid,ordertxid,pair,time,type,ordertype,price,cost,fee,vol,margin,misc,ledgers\n"
          "T1,O1,SOL/CAD,{},sell,limit,10,100,0,10,0,,\n")
    BUY = "C1,2025-01-06 15:00:00 UTC,Buy,SOL,10,CAD,5,50,50,0,Bought 10 SOL\n"
    REBUY = "C2,{} UTC,Buy,SOL,10,CAD,10.01,100.1,100.1,0,Bought 10 SOL\n"

    def _both(self, sale, rebuy):
        """The ids and the gain, Coinbase's rows first and Kraken's first."""
        from _support.parser_download_books import booked, gain
        cb = ("coinbase", {"coinbase_1.csv": _CB_HDR + self.BUY + self.REBUY.format(rebuy)})
        kr = ("kraken", {"kraken_1.csv": self.KR.format(sale)})
        for exports in ((cb, kr), (kr, cb)):
            rows, _said = booked(*exports, crypto=True)
            yield [r.id for r in rows], gain(rows), rows

    def test_the_sale_goes_first_whichever_broker_does(self):
        # 10 bought for 50.00, sold for 100.00, then 10 bought for 100.10:
        # a gain of 50.00. The rebuy first made the average 7.505, 24.95.
        for ids, got, rows in self._both("2025-11-02 05:00:00.5", "2025-11-02 05:00:01"):
            self.assertEqual(([i.split("-")[0] for i in ids], got), (["C1", "T1", "C2"], 50.0))
            self.assertEqual({r.time for r in rows if r.date == "2025-11-02"}, {"01:00:00"})
            # Read by the sort alone: not in the books.
            self.assertFalse(any("instant" in r.to_dict() for r in rows))

    def test_the_rebuy_first_when_it_was(self):
        for ids, got, _rows in self._both("2025-11-02 05:00:01", "2025-11-02 05:00:00"):
            self.assertEqual(([i.split("-")[0] for i in ids], got), (["C1", "C2", "T1"], 24.95))

    def test_the_sorts_order(self):
        from types import SimpleNamespace as NS
        from taxjson.bin.taxjson_sort import sort_transactions

        def order(*instants):
            rows = [NS(date="2025-11-02", time="01:00:00", instant=t, n=n)
                    for n, t in enumerate(instants)]
            return [r.n for r in sort_transactions(rows)]
        a, b = "2025-11-02T05:00:00", "2025-11-02T05:00:01"
        self.assertEqual(order(b, a), [1, 0])
        # A row with no instant keeps its place, the others change theirs.
        self.assertEqual(order(b, "", a), [2, 1, 0])
        self.assertEqual(order("", ""), [0, 1])
        # One UTC second: by the fraction only where every row states it.
        self.assertEqual(order(a + ".500000000", a + ".100000000"), [1, 0])
        self.assertEqual(order(a + ".500000000", a, a + ".100000000"), [0, 1, 2])

    def test_an_instant_is_no_part_of_an_id(self):
        from taxjson.model.transaction import TaxTransaction

        def row(**kw):
            return TaxTransaction(action="BUYSELL", date="2025-11-02", time="01:00:00",
                                  symbol="SOL", quantity=1, price=1, net_amount=1, **kw)
        self.assertEqual(row().compute_id(), row(instant="2025-11-02T05:00:01").compute_id())
        self.assertNotIn("instant", row().to_dict())


if __name__ == "__main__":
    unittest.main()
