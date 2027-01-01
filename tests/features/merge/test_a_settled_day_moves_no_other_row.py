"""TJ-6290: the order the downloads of one account give a day moves only the
rows it is about: not another security's past a row of a file outside them,
nor one of its own past such a row. Where rows these downloads cannot place
belong to the security's day too (another account's, a second ticker the books
join to it), the day is booked as its files are named, and nothing is said:
no download of the one account would settle it. The true list of each book is
written oldest first; Questrade lists newest first. All data is synthetic
(accounts 99900099 and 99900088, invented tickers)."""
import unittest

from _paths import REPO
from _support.parser_download_books import (GENERIC_HEAD, QT_HEAD, WB_HEAD, every_naming, gain,
                                            generic_trade, qt_trade, wb_trade)
from taxjson.bin.taxjson_sort import _joined_names, deduplicate

DAY = "2025-03-03"
ZXQ = "ZXQ.TO"
SMALL, LATER = (DAY, 10, 7), ("2025-03-04", 10, 8)


def newest(*true, account="99900099"):
    return QT_HEAD + "".join(qt_trade(*r, account=account) for r in reversed(true))


def figures(texts, **more):
    return [(gain(rows), any("one moment" in ln for ln in said))
            for rows, said in every_naming(texts, **more)]


class TestARowOfAnotherBrokerAccount(unittest.TestCase):
    """99900088 holds 100 bought at 10 and sells them at 20 before 99900099,
    whose two downloads overlap that day, buys 100 at 30: 1000."""
    SOLD = newest(("2025-02-03", 100, 10, ZXQ), (DAY, -100, 20, ZXQ), account="99900088")

    def test_another_securitys_rows_do_not_carry_a_purchase_past_it(self):
        got = figures([newest(SMALL, LATER), self.SOLD, newest((DAY, 100, 30, ZXQ), SMALL, LATER)])
        self.assertEqual(got[0][0], 1000.0)

    def test_its_own_rows_do_not_cross_it(self):
        # 99900099's two purchases stand round the sale by the file names.
        # Its downloads say the one at 30 came first, and nothing says which
        # side of the sale either was.
        first, again = (DAY, 100, 30, ZXQ), (DAY, 50, 5, ZXQ)
        late = ("2025-03-04", 10, 8, ZXQ)
        got = figures([newest(again, late), self.SOLD, newest(first, again, late)])
        # As the files are named: 150 held at 1250 when 100 are sold at 20.
        self.assertEqual(got[0], (1166.67, False))

    def test_no_line_asks_for_a_download_that_cannot_settle_it(self):
        # The sale came first: 1000. One download of 99900099 alone, in place
        # of its two, is booked before the sale by its name.
        first, again = (DAY, 100, 30, ZXQ), (DAY, 50, 10, ZXQ)
        late = ("2025-03-04", 10, 12, ZXQ)
        got = figures([newest(again, late), self.SOLD, newest(first, again, late)])
        self.assertEqual(got[0], (1000.0, False))
        self.assertEqual({said for _g, said in got}, {False})
        both = QT_HEAD + "".join(
            qt_trade(*r, account=a) for r, a in (
                (late, "99900099"), (again, "99900099"), (first, "99900099"),
                ((DAY, -100, 20, ZXQ), "99900088"), (("2025-02-03", 100, 10, ZXQ), "99900088")))
        self.assertEqual(figures([both]), [(1000.0, False)])

    def test_accounts_that_only_an_older_export_of_both_links(self):
        # 99900099's file ends that day and 99900088's begins in it. That
        # tells nothing of the other account's trades.
        old = QT_HEAD + qt_trade("2025-01-07", 10, 5, "ZYQ.TO") + qt_trade(
            "2025-01-06", 100, 10, ZXQ, "99900088")
        buys = newest(("2025-01-07", 10, 5), (DAY, 100, 30, ZXQ))
        sells = newest((DAY, -100, 20, ZXQ), LATER, account="99900088")
        got = figures([old, sells, buys])
        self.assertEqual(got[0], (1000.0, False))
        self.assertEqual(got, [(g, False) for g in (1000.0, 0.0, 1000.0, 1000.0, 0.0, 0.0)])

    def test_what_the_troubleshooting_entry_says_of_a_day_no_line_names(self):
        # 99900088 buys 100 at 10 and at 16 and sells 100 at 20, a gain of 700;
        # then 99900099 buys 100 at 30 and later sells 50 at 40, held at 21.50:
        # 925. A download of the day and one other, in place of both files,
        # drops the rest.
        mine, other = "99900088", "99900099"
        true = [(("2025-02-03", 100, 10), mine), (("2025-02-10", 100, 16), mine),
                ((DAY, -100, 20), mine), ((DAY, 100, 30), other), (("2025-04-01", -50, 40), other)]

        def one(rows):
            return figures([QT_HEAD + "".join(qt_trade(*r, account=a) for r, a in reversed(rows))])
        self.assertEqual(one(true), [(1625.0, False)])
        self.assertEqual(one(true[1:4]), [(400.0, False)])
        page = (REPO / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
        entry = next(ln for ln in page.splitlines() if "kinds of day that no line names" in ln)
        self.assertIn("covers every day and every broker account of the files that hold some of the "
                      "day's trades, in their place", entry)

    def test_a_dividend_of_the_other_account_does_not_hold_the_order(self):
        paid = (f"{DAY} 12:00:00 AM,{DAY} 12:00:00 AM,,{ZXQ},ZXQ CORP CASH DIV,0,0.00,0.00,0.00,"
                "25.00,CAD,99900088,Dividends,Individual\n")
        true = (("2025-02-03", 100, 10, ZXQ), (DAY, -100, 20, ZXQ), (DAY, 100, 30, ZXQ),
                ("2025-03-04", 10, 8, ZXQ))
        got = figures([newest(*true[2:]), QT_HEAD + paid + qt_trade("2025-01-06", 1, 5, "ZYQ.TO",
                                                                    "99900088"), newest(*true)])
        self.assertEqual(got, [(1000.0, False)] * 6)


def unnamed(*true):
    """An export that states no account number, newest first."""
    return GENERIC_HEAD + "".join(generic_trade(*r) for r in reversed(true))


class TestFilesThatStateNoAccount(unittest.TestCase):
    """Two files that state no account have one trade of ZXQ alike. They may
    be one account's downloads or two accounts' own, and the lists of two
    accounts give no one order. In truth two: one buys 100 at 30 before the
    other sells its 100, held at 10, at 20. 200 held at 20: no gain."""
    ALIKE, LAST = (DAY, 10, 9, ZXQ), ("2025-04-01", 10, 12, ZXQ)
    HELD, SOLD, BOUGHT = ("2025-01-06", 100, 10), (DAY, -100, 20), (DAY, 100, 30)
    TWO = [unnamed(ALIKE, BOUGHT, LAST), unnamed(HELD, SOLD, ALIKE)]

    def test_one_trade_alike_gives_no_order(self):
        self.assertEqual(figures(self.TWO, broker="generic"), [(0.0, True), (1000.0, True)])

    def test_what_the_line_says(self):
        for _rows, said in every_naming(self.TWO, broker="generic"):
            line = next(ln for ln in said if "one moment" in ln)
            self.assertIn("each hold a trade of one moment that the other lacks, and neither shows "
                          "which came first", line)
            self.assertIn("add one download that covers the whole day and at least one other day "
                          "with trades, for every broker account of these files", line)

    def test_what_the_line_asks_for_settles_it(self):
        # Of two accounts: the line stays, and then asks for one download in
        # the place of these.
        day = (self.ALIKE, self.BOUGHT, self.SOLD, self.ALIKE)
        for _rows, said in every_naming([*self.TWO, unnamed(self.HELD, *day)], broker="generic"):
            self.assertIn("put one download from the broker that covers every day and every broker "
                          "account of these files", next(ln for ln in said if "one moment" in ln))
        self.assertEqual(figures([unnamed(self.HELD, *day, self.LAST)], broker="generic"),
                         [(0.0, False)])

    def test_what_the_line_asks_for_settles_one_accounts_day(self):
        # One account's: the sale came first, 1000, and the whole day says so.
        day = (self.SOLD, self.ALIKE, self.BOUGHT)
        parts = [unnamed(self.ALIKE, self.BOUGHT, self.LAST), unnamed(self.HELD, self.SOLD, self.ALIKE)]
        self.assertEqual(figures([*parts, unnamed(self.HELD, *day)], broker="generic"),
                         [(1000.0, False)] * 6)

    def test_webull_exports_without_their_account_line(self):
        head = WB_HEAD.replace("Account Number: 99900909\n", "")
        held, sold, bought = (wb_trade(*r) for r in (self.HELD, self.SOLD, self.BOUGHT))
        alike, last = wb_trade(DAY, 10, 9, "ZXQ"), wb_trade("2025-04-01", 10, 12)
        got = figures([head + alike + last + bought, head + alike + sold + held], broker="webull")
        self.assertEqual(got, [(0.0, True), (1000.0, True)])

    def test_a_file_of_the_day_alone_that_lists_both_trades(self):
        # Nothing but that file lists the two, and it may list them newest first.
        day = unnamed(self.SOLD, self.ALIKE, self.BOUGHT)
        for _rows, said in every_naming([day, unnamed(self.ALIKE, self.LAST)], broker="generic"):
            self.assertIn("its dates do not show whether it lists the newest first",
                          next(ln for ln in said if "one moment" in ln))

    def test_downloads_that_overlap_as_copies_are_one_accounts(self):
        # Two rows alike and none the other lacks: the sale came first, 1000.
        true = (self.HELD, self.SOLD, self.BOUGHT, self.LAST)
        self.assertEqual(figures([unnamed(self.BOUGHT, self.LAST), unnamed(*true)],
                                 broker="generic"), [(1000.0, False)] * 2)

    def test_a_brokers_own_id_in_both_is_one_account(self):
        def row(key, source, qty, price):
            return {"id": key, "source": source, "action": "BUYSELL", "date": DAY,
                    "time": "10:00:00", "symbol": "ZYQ", "quantity": qty, "price": price,
                    "net_amount": -qty * price, "currency": "CAD", "account": "margin"}
        older, later = ("X1", "b.csv", -100, 20), ("X3", "a.csv", 100, 30)
        rows = [row("X2", "a.csv", 10, 9), row(*later), row(*older), row("X2", "b.csv", 10, 9),
                {**row("X0", "b.csv", 100, 10), "date": "2025-01-06"},
                {**row("X4", "a.csv", 10, 12), "date": "2025-04-01"}]
        rows.sort(key=lambda t: t["date"])
        self.assertEqual([t["id"] for t in deduplicate(rows)], ["X0", "X1", "X2", "X3", "X4"])


class TestTwoTickersTheBooksJoin(unittest.TestCase):
    """Two tickers of one security (a ticker.map line) trade in one day: the
    downloads order each ticker's rows, not one's among the other's."""
    MAP = "GLOBAL ZXQ.TO ZYQ.TO\n"

    def test_a_day_the_names_had_right_stays(self):
        # 700 held at 10; the day's gains by average cost: 2357.14.
        day = ((DAY, -100, 20), (DAY, 100, 20), (DAY, -50, 30, ZXQ), (DAY, -50, 20))
        true = (("2025-02-03", 400, 10), ("2025-02-04", 300, 10, ZXQ), *day,
                ("2025-04-01", 10, 12))
        got = figures([newest(*day), newest(*true)], ticker_map=self.MAP)
        self.assertEqual(got, [(2357.14, False)] * 2)

    def test_two_rounds_in_one_day(self):
        # Two purchases of one ticker, two sales of the other. The whole
        # download named first is right: 3750. Named last, the day is booked
        # upside down, as the names have it, and in no third order.
        day = ((DAY, 100, 20), (DAY, -100, 30, ZXQ), (DAY, 100, 40), (DAY, -100, 50, ZXQ))
        true = (("2025-02-03", 100, 10), *day, ("2025-04-01", 10, 12))
        got = figures([newest(*true), newest(*day)], ticker_map=self.MAP)
        self.assertEqual(got, [(3750.0, False), (4000.0, False)])

    def test_apart_without_the_line(self):
        # Two securities: each one's rows take the whole download's order.
        day = ((DAY, -50, 20), (DAY, 100, 30), (DAY, 50, 8, ZXQ), (DAY, -100, 9, ZXQ))
        true = (("2025-02-03", 50, 10), ("2025-02-04", 50, 4, ZXQ), *day,
                ("2025-04-01", 10, 12))
        self.assertEqual(figures([newest(*day), newest(*true)]), [(800.0, False)] * 2)

    def test_the_names_that_are_one_security(self):
        rows = [{"symbol": "ZYQ.TO"}, {"symbol": "ZXQ.U.TO"}, {"symbol": "QZD.TO"},
                {"symbol": "QZE.TO", "symbol_new": "QZD.TO"}]
        one = _joined_names(rows, [{"ZXQ.U.TO": "ZYQ.TO"}])
        self.assertEqual(one["ZXQ.U"], one["ZYQ"])
        self.assertEqual(one["QZE"], one["QZD"])
        self.assertNotEqual(one["QZD"], one["ZYQ"])
        # (A stage that does not know the map: any two may be one.)
        self.assertEqual(set(_joined_names(rows, None).values()), {""})


if __name__ == "__main__":
    unittest.main()
