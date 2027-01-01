"""The order of one moment's rows that several downloads of an account hold
(TJ-6290; tax-logic CA-DATE-18, US-DATE-17): what the downloads list, not
their names. All data is synthetic (account 99900099, invented tickers)."""
import time
import unittest

from _support.parser_download_books import QT_HEAD, booked, every_naming, gain, qt_trade
from taxjson.lib.download_order import (AGAINST, CLASH, INFERRED, MIXED, NEWEST, OLDEST,
                                        UNKNOWN, UNSHOWN, listing_of, moment_order)

DAY = "2025-03-03"
BEFORE = qt_trade("2025-02-03", 100, 10)
AFTER = qt_trade("2025-03-04", 10, 12)


def _order(today, words, alike=None, **more):
    kinds = {r: (alike or {}).get(r, (r, 1)) for r in today}
    got = moment_order(today, words, kinds, **{
        k: v if k in ("account_way", "security") else frozenset(v) for k, v in more.items()})
    return got.rows, got.doubt


class TestTheOrderFunction(unittest.TestCase):
    """`moment_order`: rows are numbers, `today` the order they stand in."""

    def test_a_full_download_gives_the_order(self):
        rows, doubt = _order([3, 1, 2], {"a": [3], "b": [1, 2, 3]})
        self.assertEqual(rows, [1, 2, 3])
        self.assertEqual({doubt(1, 2), doubt(1, 3), doubt(2, 3)}, {""})

    def test_parts_that_chain(self):
        rows, doubt = _order([2, 3, 1], {"a": [2, 3], "b": [1, 2]})
        self.assertEqual((rows, doubt(1, 3)), ([1, 2, 3], ""))

    def test_parts_that_leave_a_pair_open(self):
        rows, doubt = _order([1, 3, 2], {"a": [1, 3], "b": [1, 2]})
        self.assertEqual((rows, doubt(3, 2), doubt(1, 2)), ([1, 3, 2], UNKNOWN, ""))

    def test_the_days_covered_place_a_part_and_that_is_said(self):
        # a ends in this moment, b begins in it.
        rows, doubt = _order([2, 1], {"a": [1], "b": [2]}, ends={"a"}, starts={"b"})
        self.assertEqual((rows, doubt(1, 2)), ([1, 2], INFERRED))

    def test_parts_that_go_round_keep_todays_order(self):
        rows, doubt = _order([1, 2, 3], {"a": [1, 2], "b": [2, 3], "c": [3, 1]})
        self.assertEqual((rows, doubt(1, 3)), ([1, 2, 3], CLASH))

    def test_two_full_downloads_in_two_orders_keep_todays(self):
        rows, doubt = _order([1, 2], {"a": [1, 2], "b": [2, 1]})
        self.assertEqual((rows, doubt(1, 2)), ([1, 2], AGAINST))

    def test_the_second_of_two_alike_fills(self):
        # b holds the whole day: a buy, a sale, the buy again. a begins at
        # the second buy, which its parse numbered the first.
        alike = {1: ("buy", 1), 2: ("sale", 1), 3: ("buy", 2), 4: ("last", 1)}
        rows, doubt = _order([1, 4, 2, 3], {"a": [1, 4], "b": [1, 2, 3, 4]}, alike)
        self.assertEqual((rows, doubt(3, 4), doubt(2, 3)), ([1, 2, 3, 4], "", ""))

    def test_a_download_of_unshown_direction_is_no_evidence_against_a_whole_one(self):
        for part in ([3, 2, 1], [2, 1], [1, 2]):
            rows, doubt = _order([3, 2, 1, 4], {"a": part, "b": [1, 2, 3, 4]}, unshown={"a"})
            self.assertEqual((rows, doubt(1, 2)), ([1, 2, 3, 4], ""))

    def test_a_download_of_unshown_direction_read_as_the_accounts_others(self):
        # b ends here with 1, so 2 comes after it: the one reading of a that fits.
        said = dict(ends={"b"}, unshown={"a"})
        rows, doubt = _order([2, 1], {"a": [2, 1], "b": [1]}, account_way=NEWEST, **said)
        self.assertEqual((rows, doubt(1, 2)), ([1, 2], ""))
        # The account's others say it is listed oldest first: they disagree.
        rows, doubt = _order([2, 1], {"a": [2, 1], "b": [1]}, account_way=OLDEST, **said)
        self.assertEqual((rows, doubt(2, 1)), ([2, 1], CLASH))

    def test_only_downloads_of_unshown_direction_keep_todays_order(self):
        for today in ([1, 2], [2, 1]):
            for way, said in (("", {(1, 2): UNSHOWN, (2, 1): UNSHOWN}),
                              (NEWEST, {(1, 2): "", (2, 1): UNSHOWN})):
                rows, doubt = _order(today, {"a": [2, 1], "b": [1]}, unshown={"a", "b"},
                                     account_way=way)
                self.assertEqual((rows, doubt(*today)), (today, said[tuple(today)]))

    def test_lists_the_days_covered_contradict_keep_todays_order(self):
        # b begins here, so 1 came before 2 and 3; a ends here, so 2 came
        # after 1 and 3: with 3 before 1 in a, no order holds them all.
        rows, doubt = _order([3, 1, 2], {"a": [3, 1], "b": [2, 3]}, ends={"a"}, starts={"b"})
        self.assertEqual((rows, doubt(3, 1)), ([3, 1, 2], CLASH))

    def test_a_gap_in_a_download_keeps_todays_order(self):
        rows, doubt = _order([2, 1, 3], {"a": [1, 2], "b": [2, 3]}, gaps={"a"})
        self.assertEqual((rows, doubt(1, 3)), ([2, 1, 3], UNKNOWN))
        rows, _doubt = _order([2, 1, 3], {"a": [1, 2], "b": [1, 2, 3]}, gaps={"a"})
        self.assertEqual(rows, [1, 2, 3])

    def test_an_order_that_would_move_an_open_pair_is_not_taken(self):
        # 2 before 1 is settled; 3 stands between them today, and nothing
        # says which side of either it came.
        rows, doubt = _order([1, 3, 2], {"a": [1], "b": [2, 1], "c": [3]})
        self.assertEqual((rows, doubt(1, 2), doubt(1, 3)), ([1, 3, 2], CLASH, UNKNOWN))

    def test_a_security_another_file_holds_keeps_todays_order(self):
        # 1 and 2 are one security's, 3 and 4 another's; both turned today.
        said = dict(security={1: "Z", 2: "Z", 3: "Q", 4: "Q"}, shared={"Z"})
        rows, doubt = _order([2, 4, 1, 3], {"a": [2, 4], "b": [1, 2, 3, 4]}, **said)
        self.assertEqual((rows, doubt(2, 1), doubt(3, 4)), ([2, 3, 1, 4], "", ""))

    def test_a_midday_download_whose_rows_a_list_puts_last(self):
        for alone, why in (([2], CLASH), ([1], "")):
            rows, doubt = _order([2, 1, 3], {"a": alone, "b": [1, 3, 2] if why else [1, 2, 3]},
                                 unshown={"a"}, midday={"a"})
            self.assertEqual((rows, doubt(rows[0], rows[1])),
                             ([2, 1, 3], CLASH) if why else ([1, 2, 3], ""))
        # Neither the first nor the last of the day: it says nothing of the list.
        rows, _doubt = _order([2, 1, 3], {"a": [2], "b": [1, 2, 3]}, unshown={"a"}, midday={"a"})
        self.assertEqual(rows, [1, 2, 3])

    def test_a_whole_list_that_a_file_of_the_day_contradicts(self):
        lists = {"a": [2, 1], "b": [1, 2]}
        for way, rows in ((OLDEST, [2, 1]), (MIXED, [2, 1]), (NEWEST, [1, 2]), ("", [1, 2])):
            got, doubt = _order([2, 1], lists, unshown={"a"}, account_way=way)
            self.assertEqual((got, doubt(*got)), (rows, CLASH if rows == [2, 1] else ""), way)

    def test_the_direction_a_download_shows(self):
        a, b, c = "2025-03-03", "2025-03-04", "2025-03-05"

        def said(*rows, **more):
            got = listing_of([(day, "", sym, line, True) for day, sym, line in rows], **more)
            return got.way, sorted(got.unshown)
        # Read bottom-up: newest first, by its dates.
        self.assertEqual(said((a, "Z", 4), (a, "Z", 3), (b, "Z", 2)), (NEWEST, []))
        self.assertEqual(said((a, "Z", 2), (a, "Z", 3), (b, "Z", 4)), (OLDEST, []))
        self.assertEqual(said((a, "Z", 2), (a, "Z", 3)), ("", [a]))
        self.assertEqual(said((c, "Z", 2), (a, "Z", 3), (a, "Z", 4), (b, "Z", 5)), ("", [a]))
        # A day pasted above an older download: its own part shows nothing.
        self.assertEqual(said((b, "Z", 2), (b, "Z", 3), (a, "Z", 6), (a, "Z", 5)), (NEWEST, [b]))
        # Webull: each security by itself, one of one day as the others.
        self.assertEqual(said((a, "Z", 2), (a, "Z", 3), (b, "Q", 4), grouped=True),
                         ("", [a + " Z"]))
        self.assertEqual(said((a, "Z", 2), (a, "Z", 3), (a, "Q", 4), (b, "Q", 5), grouped=True),
                         (OLDEST, []))
        # A broker that prints a clock shows it within one day.
        got = listing_of([(a, "10:00", "Z", 4, True), (a, "11:00", "Z", 3, True)])
        self.assertEqual(got, (NEWEST, frozenset(), False))
        self.assertIsNone(listing_of([(a, "", "Z", None, True)]))

    def test_too_many_alike_fills_to_try_keep_todays_order(self):
        alike = {n: ("buy", n) for n in range(1, 21)}
        alike[99] = ("sale", 1)
        today = [*range(1, 21), 99]
        rows, doubt = _order(today, {"a": list(range(1, 11)), "b": [*range(1, 11), 99]}, alike)
        self.assertEqual((rows, doubt(20, 99)), (today, UNKNOWN))


class TestTheBooksOfTheDownloads(unittest.TestCase):
    """Through the parse and the merge: the same figure whatever the names."""

    def _figures(self, texts):
        """{(gain, rows, whether the order is said)} over every naming."""
        return {(gain(rows), len(rows), any("one moment" in ln for ln in said))
                for rows, said in every_naming(texts)}

    def test_a_later_download_that_begins_after_the_days_sale(self):
        # True list: 100 at 10; on the day all sold at 20, then 100 bought
        # at 30. The gain is 1000: the purchase came after the sale.
        full = QT_HEAD + BEFORE + qt_trade(DAY, -100, 20) + qt_trade(DAY, 100, 30) + AFTER
        part = QT_HEAD + qt_trade(DAY, 100, 30) + AFTER
        self.assertEqual(self._figures([full, part]), {(1000.0, 4, False)})

    def test_neither_shows_which_came_first(self):
        a = QT_HEAD + qt_trade(DAY, 100, 10) + qt_trade(DAY, -50, 20)
        b = QT_HEAD + qt_trade(DAY, 100, 10) + qt_trade(DAY, 50, 30)
        for rows, said in every_naming([a, b]):
            line = next(ln for ln in said if "one moment" in ln)
            self.assertIn("each hold a trade of one moment that the other lacks, and neither "
                          "shows which came first: booked as 2025-03-03 BUYSELL ZYQ.TO", line)
            self.assertIn("add one download that covers the whole day and at least one other "
                          "day with trades, for every broker account of these files", line)
            self.assertIn("If this line stays, put one download from the broker that covers every "
                          "day and every broker account of these files", line)
            self.assertEqual(len(rows), 3)

    def test_the_download_that_settles_it(self):
        a = QT_HEAD + qt_trade(DAY, 100, 10) + qt_trade(DAY, -50, 20)
        b = QT_HEAD + qt_trade(DAY, 100, 10) + qt_trade(DAY, 50, 30)
        whole = QT_HEAD + BEFORE + qt_trade(DAY, 100, 10) + qt_trade(DAY, -50, 20) \
            + qt_trade(DAY, 50, 30) + AFTER
        self.assertEqual(self._figures([a, b, whole]), {(500.0, 5, False)})

    def test_a_circle_is_said(self):
        x, y, z = qt_trade(DAY, 100, 30), qt_trade(DAY, -50, 20), qt_trade(DAY, -20, 25)
        got = self._figures([QT_HEAD + BEFORE + x + y, QT_HEAD + y + z + AFTER,
                             QT_HEAD + z + x + AFTER])
        self.assertEqual({(n, said) for _g, n, said in got}, {(5, True)})

    def test_two_securities_of_one_moment_are_not_said(self):
        got = self._figures([QT_HEAD + BEFORE + qt_trade(DAY, -50, 20),
                             QT_HEAD + qt_trade(DAY, 30, 5, "ZXQ.TO") + AFTER])
        self.assertEqual(got, {(500.0, 4, False)})

    def test_one_download_is_left_as_it_is(self):
        text = QT_HEAD + BEFORE + qt_trade(DAY, 100, 30) + qt_trade(DAY, -100, 20) + AFTER
        rows, said = booked(("questrade", {"questrade_a.csv": text}))
        self.assertEqual(([r.quantity for r in rows], said), ([100, 100, -100, 10], []))

    def test_many_trades_of_one_day_take_no_long_time(self):
        day = [qt_trade(DAY, 10 if n % 2 else -10, 10 + n / 100) for n in range(400)]
        texts = [QT_HEAD + BEFORE + "".join(day[:200]), QT_HEAD + BEFORE + "".join(day) + AFTER]
        start = time.process_time()
        rows, said = booked(("questrade", {f"questrade_{n}.csv": t for n, t in enumerate(texts)}))
        self.assertEqual((len(rows), said), (402, []))
        self.assertLess(time.process_time() - start, 8)


if __name__ == "__main__":
    unittest.main()
