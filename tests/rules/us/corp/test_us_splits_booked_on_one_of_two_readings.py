"""US: split rows the books count as several splits, which the rows also
read as one, said beside the books (US-CORP-13; backlog TJ-6145, TJ-6310).

As in Canada (tests/rules/ca/corp/test_splits_booked_on_one_of_two_readings.py):
the books count the rows by US-CORP-13 and scale every account's lots by
each split; the other reading counts one split, each account at its own
row's ratio. The Warning names both counts and what each account's
statement settles, and offers no line to write; each account's lots, the
filed gain and the readiness verdict are the books'.

Made-up tickers and accounts; amounts under 1,000.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support.corp_split_books import run_books


def _buy(day, qty, price=10, sym="ZZQ"):
    return f"BUYSELL {day} 10:00:00 {sym} {qty} USD {price} {-qty * price} 0\n"


def _split(day, ratio, sym="ZZQ"):
    return f"SPLIT {day} 00:00:00 {sym} {sym} {ratio}\n"


CHECK = ("Check the broker's statement for the units after each split; no line is offered "
         "for it (docs/limits.md, Splits).")


def _said(r):
    return [a for a in r.advisories if a["kind"] == "split-reading"]


class TestTheWarning(unittest.TestCase):

    @rule(R.US_CORP_13)
    def test_two_ratios_on_one_day(self):
        """TJ-6145: x1.48 and x1.5 on one day: each account's lots scaled
        twice (18.5 and 7.2 left, a gain of 181.76), 37 and 15 on the other
        reading."""
        r = run_books({"aaa/a.tt": _buy("2025-01-07", 25) + _split("2025-02-03", 1.48)
                       + _buy("2025-03-03", -37, 8),
                       "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-03", 1.5)
                       + _buy("2025-03-03", -15, 8)}, country="usa")
        self.assertEqual((r.code, r.gain), (0, 181.76))
        self.assertEqual(r.held, {"aaa": [("ZZQ", 18.5)], "bbb": [("ZZQ", 7.2)]})
        head = "ZZQ: split rows of 2025-02-03 (aaa x1.48, bbb x1.5): booked as 2 splits, may be 1"
        self.assertIn(
            f"  warning: {head}\n"
            "    Booked (US-CORP-13: a row at another ratio is another split): aaa 55.5, "
            "bbb 22.2 at the close of 2025-02-03.\n"
            "    The other reading (1 split, each account at its own row's ratio): aaa 37, "
            "bbb 15.\n"
            "    If the statements show the second figures at the close of 2025-02-03, the "
            f"figures filed for ZZQ are wrong. {CHECK}\n", r.out)
        self.assertEqual(r.summary, [{"symbol": "ZZQ", "text": head}])
        (adv,) = _said(r)
        self.assertEqual((adv["rule"], adv["taxable"]), ("US-CORP-13", True))
        self.assertEqual((r.complete, r.issues), (True, []))

    @rule(R.US_CORP_13)
    def test_one_ratio_nine_days_apart(self):
        """TJ-6310: one 3-for-2 whose second copy is nine days late: a gain
        of 106.66 where each account's statement may give 40.00; no line to
        write is offered, in the text or in `--json`."""
        files = {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 1.5)
                 + _buy("2025-03-03", -15, 8),
                 "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-12", 1.5)
                 + _buy("2025-03-03", -15, 8)}
        r = run_books(files, country="usa")
        self.assertEqual((r.code, r.gain), (0, 106.66))
        self.assertIn(
            "  warning: ZZQ: split rows of 2025-02-03 (aaa x1.5) and 2025-02-12 (bbb x1.5): "
            "booked as 2 splits, may be 1\n"
            "    Booked (US-CORP-13: a row more than 7 days after is another split): aaa 22.5, "
            "bbb 22.5 at the close of 2025-02-12.\n"
            "    The other reading (1 split on 2025-02-03, bbb's row booked late): aaa 15, "
            "bbb 15.\n"
            "    If the statements show the second figures at the close of 2025-02-12, the "
            f"figures filed for ZZQ are wrong. {CHECK}\n", r.out)
        self.assertNotRegex(r.out + r.err, r"SPLIT 20\d\d-|\.tt file")
        (adv,) = _said(r)
        self.assertNotIn("line", adv)
        self.assertEqual((r.complete, r.issues), (True, []))


if __name__ == "__main__":
    unittest.main()
