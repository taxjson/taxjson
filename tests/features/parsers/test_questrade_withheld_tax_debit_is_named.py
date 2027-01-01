"""A Questrade NON-RES TAX WITHHELD row that takes money out is named
(backlog TJ-6535).

It is booked as a negative dividend, and the ATTENTION for net-only
dividends listed positive rows alone, so 100.00 and -15.00 read as 85.00 of
dividends with no foreign tax and no word. The export does not say whether
the debit is the tax or a net dividend's reversal: the figure stays, the row
is named with what to check, and the `.tt` line it gives books the tax. All
data synthetic.
"""
import unittest

from _support.qt_parse import qrow, qt_parse


def _div(desc, net, **kw):
    return qrow(td="2025-06-02", action="DIV", sym="ZYQ", desc=desc, qty="0", price="0",
                gross="0", net=net, cur="USD", act="Dividends", **kw)


GROSS = _div("ZYQ INC CASH DIV ON 100 SHS", "100.00")
TAX = _div("ZYQ INC NON-RES TAX WITHHELD ON 100 SHS", "-15.00")
NET = _div("ZYQ INC CASH DIV ON 100 SHS NON-RES TAX WITHHELD", "85.00")
SAID = "take money out (ZYQ.US 2025-06-02 -15.00)"


class TestTheDebitIsNamed(unittest.TestCase):

    def test_the_tax_as_a_row_of_its_own(self):
        txs, err = qt_parse({"qt.csv": GROSS + TAX}, taxable=True)
        self.assertEqual([(t["action"], t["net_amount"]) for t in txs],
                         [("DIVIDEND", 100.0), ("DIVIDEND", -15.0)])
        self.assertIn("ATTENTION: qt.csv: 1 row(s) marked NON-RES TAX WITHHELD " + SAID, err)
        self.assertNotIn("booked at the NET amount", err)

    def test_the_line_it_gives_books_the_tax(self):
        from taxjson.lib.tt_format import parse_tt_line
        _txs, err = qt_parse({"qt.csv": GROSS + TAX}, taxable=True)
        row = parse_tt_line(err.split("(`")[1].split("`")[0])
        self.assertEqual((row["action"], row["date"], row["symbol"], row["currency"],
                          row["net_amount"]), ("TAX", "2025-06-02", "ZYQ.US", "USD", 15.0))

    def test_beside_a_net_dividend_both_are_named(self):
        _txs, err = qt_parse({"qt.csv": NET + TAX}, taxable=True)
        self.assertIn("booked at the NET amount", err)
        self.assertIn("(ZYQ.US 2025-06-02 85.00)", err)
        self.assertIn(SAID, err)

    def test_an_unknown_account_says_so_and_a_sheltered_one_nothing(self):
        _txs, err = qt_parse({"qt.csv": GROSS + TAX.replace("Individual margin", "API")})
        self.assertIn("Account type unknown", err)
        _txs, err = qt_parse({"qt.csv": GROSS + TAX}, taxable=False)
        self.assertNotIn("NON-RES TAX", err)

    def test_the_reversal_of_a_net_dividend_is_not_named(self):
        # +85.00, taken back, booked again at 86.00: the export newest first
        # as well. The tax beside them undoes nothing and is named.
        def net(day, amount):
            return _div("ZYQ INC CASH DIV ON 100 SHS NON-RES TAX WITHHELD", amount).replace(
                "2025-06-02", day)
        rows = [net("2025-03-15", "85.00"), net("2025-03-20", "-85.00"),
                net("2025-03-21", "86.00")]
        for body in (rows, rows[::-1]):
            _txs, err = qt_parse({"qt.csv": "".join(body)}, taxable=True)
            self.assertNotIn("take money out", err)
        _txs, err = qt_parse({"qt.csv": "".join(rows) + TAX}, taxable=True)
        self.assertIn(SAID, err)

    def test_a_debit_undoing_no_such_dividend_is_named(self):
        # Another amount, a dividend paid after it, another security, and a
        # second debit of one dividend.
        later = NET.replace("2025-06-02", "2025-06-20")
        other = NET.replace("ZYQ", "ZXQ")
        back = _div("ZYQ INC CASH DIV ON 100 SHS NON-RES TAX WITHHELD", "-85.00")
        for body, n in ((NET + back.replace("-85.00", "-84.00"), 1), (later + back, 1),
                        (other + back, 1), (NET + back + back.replace("06-02", "06-03"), 1)):
            _txs, err = qt_parse({"qt.csv": body}, taxable=True)
            self.assertIn(f"{n} row(s) marked NON-RES TAX WITHHELD take money out", err)

    def test_an_ordinary_reversal_and_a_net_dividend_are_as_before(self):
        back = _div("ZYQ INC CASH DIV REVERSAL ON 100 SHS", "-100.00")
        _txs, err = qt_parse({"qt.csv": GROSS + back + NET}, taxable=True)
        self.assertNotIn("take money out", err)


if __name__ == "__main__":
    unittest.main()
