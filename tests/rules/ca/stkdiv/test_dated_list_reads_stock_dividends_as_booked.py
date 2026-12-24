"""`tjs list --date` reads a stock dividend posted on a short as the gains
run booked it, as `tjs list` does (backlog TJ-6103; CA-STKDIV-02). A
short of 100 ZZQ.TO, bought back with 150, and a stock dividend of 10
with an ex-dividend date the short was open on, posted after the cover
(`delivered_cost=40`): the run books it as no shares (the pass's
`stock_dividends_after_cover`). `tjs list` showed 50 at 220.00; `tjs
list --date 2025-05-01` counted the row as shares and showed 60 at
264.00, both with clean books. The same for a dividend received while
the short was open (`stock_dividends_owed`, the short grows by it):
the dated walk counted it as shares received.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest

from tax_rules import rule
from taxjson.rules import ids as R

AFTER_COVER = ("BUYSELL 2025-03-03 10:00:00 ZZQ.TO -100 CAD 5 500 0\n"
               "BUYSELL 2025-03-25 10:00:00 ZZQ.TO 150 CAD 4.4 660 0\n"
               "BUYSELL 2025-04-01 10:00:00 ZZQ.TO 10 CAD 0 0 type=stock_dividend "
               "ex=2025-03-20 delivered_cost=40\n")
WHILE_SHORT = ("BUYSELL 2025-03-03 10:00:00 ZZQ.TO -100 CAD 5 500 0\n"
               "BUYSELL 2025-04-01 10:00:00 ZZQ.TO 10 CAD 0 0 0 type=stock_dividend\n"
               "BUYSELL 2025-05-05 10:00:00 ZZQ.TO 110 CAD 4 440 0\n"
               "BUYSELL 2025-06-02 10:00:00 ZZQ.TO 50 CAD 4 200 0\n")


class TestTheDatedListCountsTheRowAsBooked(unittest.TestCase):

    def _lists(self, text, *dates):
        """{date or None: [(symbol, qty, cost)]} of `tjs list --json` and
        `tjs list --date DATE --json` on a one-account project of `text`;
        every listing's books clean."""
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(td, files={"margin/a.tt": text})
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            got = {}
            for when in (None,) + dates:
                code, out, err = inproc(root, "list", *(("--date", when) if when else ()),
                                        "--json")
                self.assertEqual(code, 0, err[-1500:])
                doc = json.loads(out)
                self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
                got[when] = [(r["symbol"], r["qty"], r["cost"]) for r in doc["rows"]]
            return got

    @rule(R.CA_STKDIV_02)
    def test_a_row_after_the_cover_is_no_shares_on_a_date(self):
        got = self._lists(AFTER_COVER, "2025-05-01")
        self.assertEqual(got, {None: [("ZZQ.TO", 50, 220.0)],
                               "2025-05-01": [("ZZQ.TO", 50, 220.0)]})

    @rule(R.CA_STKDIV_02)
    def test_a_row_owed_on_the_short_grows_it_on_a_date(self):
        """While the short is open it is 110 short at its 500.00 of
        proceeds (it was 90 at 409.09); after the cover and a purchase,
        50 at 200.00 (it was 70 at 280.00)."""
        got = self._lists(WHILE_SHORT, "2025-04-15", "2025-07-01")
        self.assertEqual(got, {None: [("ZZQ.TO", 50, 200.0)],
                               "2025-04-15": [("ZZQ.TO", -110, -500.0)],
                               "2025-07-01": [("ZZQ.TO", 50, 200.0)]})


if __name__ == "__main__":
    unittest.main()
