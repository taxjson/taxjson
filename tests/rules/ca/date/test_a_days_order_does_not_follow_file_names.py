"""TJ-6290: a day two downloads of one account hold is booked in the order
the downloads list it, whatever the files are called. All data is synthetic
(account 99900099, an invented ticker)."""
import unittest

from _support.parser_download_books import QT_HEAD, every_naming, gain, gains, qt_trade
from tax_rules import rule
from taxjson.rules import ids as R


class TestADaysOrder(unittest.TestCase):
    # 10 bought at 10 and 10 at 20; on the day 10 sold at 15, then 10 bought
    # at 50. A second download begins at the last purchase.
    DAY = "2025-03-03"
    FULL = (QT_HEAD + qt_trade("2025-02-03", 10, 10) + qt_trade("2025-02-04", 10, 20)
            + qt_trade(DAY, -10, 15) + qt_trade(DAY, 10, 50) + qt_trade("2025-03-04", 1, 15))
    PART = QT_HEAD + qt_trade(DAY, 10, 50) + qt_trade("2025-03-04", 1, 15)

    @rule(R.CA_DATE_18)
    def test_the_canadian_average_cost(self):
        # Average cost 300 / 20 = 15: proceeds 150, no gain. The purchase at
        # 50 first made it 800 / 30, a loss of 116.67.
        for rows, _said in every_naming([self.FULL, self.PART]):
            self.assertEqual([r.quantity for r in rows], [10, 10, -10, 10, 1])
            self.assertEqual(gain(rows), 0.0)

    @rule(R.US_DATE_17)
    def test_the_us_lots(self):
        # The day's two sales, 10 at 15 then 10 at 40, and a download of the
        # second alone: the first takes the lot at 10, the second that at 20.
        day = qt_trade(self.DAY, -10, 15), qt_trade(self.DAY, -10, 40)
        last = qt_trade("2025-03-04", 1, 15)
        full = (QT_HEAD + qt_trade("2025-02-03", 10, 10) + qt_trade("2025-02-04", 10, 20)
                + day[0] + day[1] + last)
        for rows, _said in every_naming([full, QT_HEAD + day[1] + last]):
            sales = gains(rows, "usa")["transactions"]
            self.assertEqual(sorted((round(s["proceeds"]), round(s["cost"])) for s in sales),
                             [(150, 100), (400, 200)])


if __name__ == "__main__":
    unittest.main()
