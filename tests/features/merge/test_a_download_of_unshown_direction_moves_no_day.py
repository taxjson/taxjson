"""TJ-6290: a day two downloads hold keeps the order it had wherever the
downloads do not settle it: a file whose dates do not show which way it lists
its rows, two trades taken for one row, two whole downloads in two orders. The
true list of each book is written oldest first; Questrade lists newest first.
All data is synthetic (account 99900099, invented tickers)."""
import unittest

from _support.parser_download_books import (QT_HEAD, WB_HEAD, every_naming, gain, qt_trade,
                                            wb_trade)

DAY = "2025-03-03"
BUY = ("2025-02-03", 100, 10)
SALE, AGAIN = (DAY, -100, 20), (DAY, 100, 30)
OTHER, AFTER = (DAY, 5, 7, "ZXQ.TO"), ("2025-03-04", 10, 12)


def newest(*true):
    return QT_HEAD + "".join(qt_trade(*r) for r in reversed(true))


def oldest(*true):
    return QT_HEAD + "".join(qt_trade(*r) for r in true)


def figures(texts, broker="questrade", country="canada"):
    """[(gain, whether the order is said)] for every naming, the texts' own
    order first."""
    return [(gain(rows, country), any("one moment" in ln for ln in said))
            for rows, said in every_naming(texts, broker, country)]


class TestADayAlone(unittest.TestCase):
    """100 bought at 10, sold at 20, 100 bought at 30 after it: 1000."""

    def test_beside_a_download_taken_during_the_day(self):
        for more in ((), (OTHER,)):
            got = figures([newest(BUY, SALE, *more), newest(SALE, *more, AGAIN)])
            self.assertEqual(got, [(1000.0, False)] * 2, more)

    def test_added_as_the_line_once_said(self):
        parts = [newest(BUY, SALE), newest(AGAIN, AFTER)]
        self.assertEqual(figures(parts), [(1000.0, True)] * 2)
        self.assertEqual(figures([*parts, newest(SALE, AGAIN)]), [(1000.0, False)] * 6)
        # The remedy the line gives now ends it.
        self.assertEqual(figures([*parts, newest(BUY, SALE, AGAIN)]), [(1000.0, False)] * 6)

    def test_the_day_downloaded_twice(self):
        # No file of several days shows the direction: the base's order, said.
        got = figures([newest(BUY), newest(SALE, OTHER), newest(SALE, OTHER, AGAIN)])
        self.assertEqual(got[0], (1000.0, True))
        self.assertEqual({said for _g, said in got}, {True})

    def test_the_day_twice_beside_a_month(self):
        # The month shows newest first, so the order that agrees is quiet and
        # the other one is said.
        got = figures([newest(("2025-01-06", 1, 5, "ZXQ.TO"), BUY), newest(SALE, OTHER),
                       newest(SALE, OTHER, AGAIN)])
        self.assertEqual(set(got), {(1000.0, False), (0.0, True)})
        self.assertEqual(got[0], (1000.0, False))

    def test_a_whole_month_needs_no_reading_of_it(self):
        got = figures([newest(BUY, SALE, AGAIN, AFTER), newest(SALE, AGAIN)])
        self.assertEqual(got, [(1000.0, False)] * 2)

    def test_listed_oldest_first(self):
        got = figures([oldest(BUY, SALE), oldest(SALE, AGAIN)])
        self.assertEqual(got, [(1000.0, False)] * 2)


class TestADownloadSortedAgainByDate(unittest.TestCase):
    """A whole download sorted by date in a spreadsheet: its days ascend and
    each day's rows stay newest first, so its dates show a direction its days
    do not have. The day's own download, named first, had the day right."""
    SHEET = QT_HEAD + "".join(qt_trade(*r) for r in (BUY, AGAIN, SALE, AFTER))

    def test_beside_the_day_taken_at_midday(self):
        # The purchase it lacks came after its sale.
        got = figures([newest(SALE), self.SHEET])
        self.assertEqual(got, [(1000.0, True), (0.0, True)])

    def test_beside_the_whole_day_listed_oldest_first(self):
        # Read as the sheet's dates say, the two disagree.
        got = figures([oldest(SALE, AGAIN), self.SHEET])
        self.assertEqual(got, [(1000.0, True), (0.0, True)])

    def test_beside_the_day_in_an_account_that_lists_both_ways(self):
        # Oldest first by the broker, the whole one sorted again newest
        # first: a third download shows the way the broker lists.
        sheet = QT_HEAD + "".join(qt_trade(*r) for r in (AFTER, SALE, AGAIN, BUY))
        got = figures([oldest(SALE, AGAIN), oldest(("2025-01-06", 1, 5, "ZXQ.TO"), BUY),
                       sheet])
        self.assertEqual(got[0], (1000.0, True))
        self.assertEqual({said for _g, said in got}, {True})

    def test_a_midday_download_beside_a_whole_one_in_the_brokers_order(self):
        for whole in (newest(BUY, SALE, AGAIN, AFTER), oldest(BUY, SALE, AGAIN, AFTER)):
            self.assertEqual(figures([newest(SALE), whole]), [(1000.0, False)] * 2)


class TestAFileOfSeveralDaysThatShowsNoDirection(unittest.TestCase):
    def test_a_row_out_of_date_order(self):
        x = "ZXQ.TO"
        mixed = QT_HEAD + "".join(qt_trade(*r) for r in (
            ("2025-02-20", 5, 7, x), ("2025-03-05", 10, 7, x), AGAIN, SALE, BUY))
        self.assertEqual(figures([newest(BUY, SALE), mixed]), [(1000.0, False)] * 2)

    def test_a_day_pasted_above_an_older_download(self):
        sale = (DAY, -50, 20)
        pasted = newest(sale, AGAIN) + newest(("2025-02-02", 1, 5, "ZXQ.TO"), BUY)
        self.assertEqual(figures([newest(BUY, sale), pasted]), [(500.0, False)] * 2)

    def test_webull_groups_of_one_date(self):
        first = WB_HEAD + wb_trade(*SALE) + wb_trade(*BUY)
        second = (WB_HEAD + wb_trade("2025-03-05", 10, 12, "ZXQ") + wb_trade(*AGAIN)
                  + wb_trade(*SALE))
        self.assertEqual(figures([first, second], "webull"), [(1000.0, False)] * 2)

    def test_webull_groups_in_two_orders(self):
        zyq = wb_trade(*AGAIN) + wb_trade(*SALE) + wb_trade(*BUY)
        zxq = (wb_trade("2025-03-04", 10, 7, "ZXQ") + wb_trade(DAY, -50, 9, "ZXQ")
               + wb_trade("2025-02-03", 100, 8, "ZXQ"))
        late = WB_HEAD + wb_trade("2025-03-04", 10, 7, "ZXQ") + wb_trade(*AGAIN)
        got = figures([late, WB_HEAD + zxq + zyq, WB_HEAD + zyq + zxq], "webull")
        self.assertEqual(got, [(1050.0, False)] * 6)


class TestListsThatDoNotFit(unittest.TestCase):
    def test_two_trades_taken_for_one_row(self):
        # The true day: 100 bought at 30, 100 sold at 20, 50 sold at 40, 100
        # bought at 30 again. Average cost 20: 0 + 50 x 20 = 1000.
        a = oldest(BUY, AGAIN, SALE)
        b = oldest((DAY, -50, 40), AGAIN, ("2025-04-01", 10, 12))
        self.assertEqual(figures([a, b])[0], (1000.0, True))
        self.assertEqual(figures([a, b], country="usa")[0], (1500.0, True))

    def test_two_whole_downloads_in_two_orders(self):
        good = newest(BUY, SALE, AGAIN, AFTER)
        sheet = QT_HEAD + "".join(qt_trade(*r) for r in (BUY, AGAIN, SALE, AFTER))
        for texts in ([sheet, good], [sheet, good, newest(BUY, SALE, AGAIN)]):
            for _rows, said in every_naming(texts):
                line = next(ln for ln in said if "one moment" in ln)
                self.assertIn("list rows of one moment in two orders", line)
                self.assertIn("put one download from the broker that covers every day and every "
                              "broker account of these files, and at least two days with trades, in "
                              "their place", line)
                self.assertNotIn("add one download", line)

    def test_what_the_line_says_keeps_the_files_other_days(self):
        # January's gain of 400 is in the file sorted again alone.
        january = [("2025-01-06", 100, 5, "ZXQ.TO"), ("2025-01-20", -100, 9, "ZXQ.TO")]
        sheet = QT_HEAD + "".join(qt_trade(*r) for r in (*january, BUY, AGAIN, SALE))
        part = newest(SALE, AGAIN, AFTER)
        self.assertEqual(figures([sheet, part]), [(400.0, True), (1400.0, True)])
        for _rows, said in every_naming([sheet, part]):
            line = next(ln for ln in said if "one moment" in ln)
            self.assertIn("a file only taken out takes its other days with it", line)
        self.assertEqual(figures([newest(*january, BUY, SALE, AGAIN, AFTER)]), [(1400.0, False)])

    def test_many_alike_fills_no_download_places(self):
        fills = [(DAY, 100, 30)] * 12
        texts = [oldest(("2025-02-03", 2000, 10), *fills[:5]), oldest(*fills),
                 oldest(*fills[:11], (DAY, -1000, 20), ("2025-03-04", 1, 12))]
        got = figures(texts)
        self.assertEqual({said for _g, said in got}, {True})
        self.assertIn((2500.0, True), got)


class TestAnOrderThatMovesNoGain(unittest.TestCase):
    def _two(self, held, first, second, country="canada"):
        parts = [newest(("2025-02-03", held, 10), (DAY, *first)), newest((DAY, *second), AFTER)]
        return figures(parts, country=country)

    def test_two_trades_on_one_side(self):
        self.assertEqual(self._two(300, (-100, 20), (-100, 21)), [(2100.0, False)] * 2)
        self.assertEqual(self._two(300, (100, 30), (100, 31)), [(0.0, False)] * 2)

    def test_first_in_first_out_can_tell_them(self):
        self.assertTrue(all(s for _g, s in self._two(300, (-100, 20), (-100, 21), "usa")))

    def test_a_sale_that_opens_a_short_can(self):
        self.assertTrue(all(s for _g, s in self._two(100, (-100, 20), (-100, 21))))


if __name__ == "__main__":
    unittest.main()
