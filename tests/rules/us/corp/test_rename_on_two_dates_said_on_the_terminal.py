"""A rename two taxable accounts book on two dates, both tickers traded
between the rows: the pass across the accounts keeps the earlier date
and says why on the terminal, in a US project as in a Canadian one
(backlog TJ-6056; US-CORP-13). Made-up tickers and accounts; amounts
under 1,000."""
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R


class TestARenameOnTwoDatesIsSaidOnTheTerminal(unittest.TestCase):

    @rule(R.US_CORP_13)
    def test_the_pass_across_the_accounts_says_it(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            accounts_files_project(td, country="usa", accounts={"margin": "taxable", "cash": "taxable"}, files={
                "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 SYN 5 USD 10 -50 0\n"
                             "SPLIT 2025-03-10 00:00:00 SYN SYM 1\n"
                             "BUYSELL 2025-03-11 10:00:00 SYM -3 USD 12 36 0\n",
                "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 SYN 40 USD 10 -400 0\n"
                               "BUYSELL 2025-03-11 09:30:00 SYN 10 USD 10 -100 0\n"
                               "SPLIT 2025-03-12 00:00:00 SYN SYM 1\n"})
            code, out, err = inproc(td, "run", "--no-input")
            line = ("warning: ATTENTION: split: SYN: the rename to SYM is booked on 2025-03-10 (cash) and on "
                    "2025-03-12 (margin), and the taxable accounts trade both SYN and SYM between: applied on "
                    "2025-03-10")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual((out + err).count(line), 1, (out + err)[-3000:])
            # the blended pass says it, and the account's wash summary
            # carries it
            self.assertIn(line, Path(td, "work", ".blend_gains_wash.json.diag").read_text())
            self.assertIn(line, " ".join(Path(td, "reports", "margin_wash.sum").read_text().split()))


if __name__ == "__main__":
    unittest.main()
