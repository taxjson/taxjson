"""Questrade split rows whose Symbol cell names a listing of their own
currency are read a second time as every other split row of the account is
(tax-logic CA-XLIST-02, US-XLIST-02; backlog TJ-6344, TJ-5947).

The parse writes the split evidence wherever the account's Questrade export
holds a split row (work/<account>_questrade_split_evidence.state), so the
merge reads each such row again, alone in the account or beside another
company's row, and says what it finds; the books stay as the parse books the
rows. A cell naming the row's own listing does not mean the books hold the
row's count on that line: the row may state both lines' units, or the units
of a line the cell does not name, or a count the line does not hold. An
account whose export holds no split row has none of the check's files.

Synthetic data only: made-up tickers and account ids, amounts under 1,000.
"""
import json
import unittest

from _support.qt_split_readings import (A2, US, books, buy, drop, project, run_books, sell,
                                        split, tt_buy, write)
from tax_rules import rule
from taxjson.lib.questrade_split_readings import TO_THE_STATEMENT
from taxjson.rules import ids as R

_START_TO = [tt_buy('2025-01-06', 'SYQ.TO', 100, 'CAD')]
# a. the row names SYQ.TO; its "ON 150 SHS" is the units of both lines (SYQ.TO 100, SYQ.US 50)
_BOTH = [buy('2025-01-10', 'SYQ', US, 50, 'USD'),
         split('2025-04-01', 'SYQ.TO', US, 150, 75, 'CAD'),
         sell('2025-08-05', 'SYQ.TO', US, 60, 'CAD', px=8)]
# c. the row names SYQ.TO; its "ON 80 SHS" is not the 100 the line holds
_OFF = [split('2025-04-01', 'SYQ.TO', US, 80, 40, 'CAD'),
        sell('2025-08-05', 'SYQ.TO', US, 60, 'CAD', px=8)]
# b. the USD row names the fund's JXW.U.TO line; the account's USD units are on JXW.US
_JXW = 'JXW HOLDINGS LTD CL A'
_FUND_LINE = [buy('2025-01-20', 'JXW.TO', _JXW, 60, 'CAD'),
              buy('2025-01-22', 'JXW', _JXW, 80, 'USD'),
              split('2025-04-01', 'JXW.to', _JXW, 60, 30, 'CAD'),
              split('2025-04-01', 'JXW.U.TO', _JXW, 80, 40, 'USD')]
# Another company's bare split row that fits its booking.
_KYD = 'KYD INCOME FUND'
_UNRELATED = [buy('2025-01-10', 'KYD.TO', _KYD, 40, 'CAD'),
              split('2025-05-01', 'KYD', _KYD, 40, 40, 'CAD')]
# Split rows that each name their own listing and fit their booking.
_FITS = [buy('2025-01-10', 'SYQ.TO', US, 100, 'CAD'),
         split('2025-04-01', 'SYQ.TO', US, 100, 100, 'CAD')]
_A = "2025-04-01: booked SYQ.US 50; could be SYQ.US 75 ({})"
_C = "2025-04-01 SYQ: split stated on 80 shares, its lines held 100 (CA-XLIST-02)"


def _dated(rows):
    """The export's rows in date order."""
    return sorted(rows, key=lambda r: r.split(",")[0])


def _advisories(b):
    return [a["detail"] for a in (b.summary.get("readiness") or {}).get("advisories") or []
            if a.get("kind") == "questrade-split-reading"]


class _Said(unittest.TestCase):
    def assert_said_alone(self, b, head, evidence):
        """`head` said, and only it: the findings, the closing block, the `tjs sum`
        advisory; the evidence of each split row written; no line offered."""
        self.assertEqual(b.rc, 0, b.console)
        self.assertEqual(b.evidence, evidence)
        self.assertTrue(b.findings_file)
        self.assertEqual(b.readings(), [head])
        said = b.said(head)
        self.assertEqual(said[-1], TO_THE_STATEMENT)
        self.assertIn(f"Warning: [margin] Split: {head}", b.console)
        self.assertEqual(_advisories(b), [f"margin: {head}"])


@rule(R.CA_XLIST_02)
class TestARowNamingItsOwnListingAlone(_Said):
    def test_its_count_the_units_of_two_lines(self):
        # a: the parse splits the line the cell names (SYQ.TO 100 -> 150, 90 after the sale);
        # SYQ.US's 50 stay unsplit, the other reading's 75.
        b = run_books(_dated(_BOTH), tt=_START_TO)
        self.assertEqual(b.held, {"SYQ.TO": 90, "SYQ.US": 50})
        self.assertEqual(b.splits, [("2025-04-01", "SYQ.TO", 1.5)])
        self.assert_said_alone(b, _A.format("CA-XLIST-02"), 1)

    def test_a_usd_row_naming_the_funds_line_where_the_usd_units_are_on_its_us_line(self):
        # b: the USD row is booked on JXW.U.TO, which holds none; the account's 80 USD units
        # are on JXW.US, unsplit (the other reading's 120).
        b = run_books(_dated(_FUND_LINE))
        self.assertEqual(b.held, {"JXW.TO": 90, "JXW.US": 80})
        self.assert_said_alone(b, "2025-04-01: booked JXW.US 80; could be JXW.US 120 "
                                  "(CA-XLIST-02)", 2)

    def test_its_count_not_its_lines_units(self):
        # c (provisional: owner question, TJ-6343): the row states 80 shares; SYQ.TO held 100.
        b = run_books(_dated(_OFF), tt=_START_TO)
        self.assertEqual(b.held, {"SYQ.TO": 90})
        self.assertEqual(b.splits, [("2025-04-01", "SYQ.TO", 1.5)])
        self.assert_said_alone(b, _C, 1)


@rule(R.US_XLIST_02)
class TestARowNamingItsOwnListingAloneInAUsProject(_Said):
    def test_its_count_the_units_of_two_lines(self):
        b = run_books(_dated(_BOTH), tt=_START_TO, country="usa")
        self.assertEqual(b.held, {"SYQ.TO": 90, "SYQ.US": 50})
        self.assert_said_alone(b, _A.format("US-XLIST-02"), 1)


@rule(R.CA_XLIST_02)
class TestBesideAnotherCompanysRow(_Said):
    def test_the_same_warning_as_alone(self):
        # a beside a bare row of another company that fits its booking: said as before.
        b = run_books(_dated(_BOTH + _UNRELATED), tt=_START_TO)
        self.assertEqual(b.held, {"KYD.TO": 80, "SYQ.TO": 90, "SYQ.US": 50})
        self.assert_said_alone(b, _A.format("CA-XLIST-02"), 2)

    def test_the_count_as_alone(self):
        b = run_books(_dated(_OFF + _UNRELATED), tt=_START_TO)
        self.assert_said_alone(b, _C, 2)


@rule(R.CA_XLIST_02)
class TestTheChecksFilesByAccount(unittest.TestCase):
    def test_rows_that_fit_their_booking_write_the_evidence_and_say_nothing(self):
        b = run_books(_FITS, keep=True)
        self.addCleanup(drop, b.root)
        self.assertEqual(b.held, {"SYQ.TO": 200})
        self.assertEqual(b.evidence, 1)
        self.assertFalse(b.findings_file)
        self.assertEqual(b.readings(), [])
        self.assertNotIn("Split:", b.console)
        self.assertEqual(_advisories(b), [])
        # The account's base merge reads it: its record names the file.
        rec = json.loads((b.root / "work" / ".deps" / "margin_base.json.json").read_text())
        self.assertEqual([k for k in rec["inputs"] if "split_" in k],
                         [k for k in rec["inputs"]
                          if k.endswith("margin_questrade_split_evidence.state")])
        self.assertTrue([k for k in rec["inputs"] if "split_" in k], rec["inputs"])

    def test_an_account_with_no_split_row_has_none_of_the_checks_files(self):
        # Beside an account whose rows name their own listing (read, said): the account
        # with no split row has no evidence file, no findings file, no record of either,
        # and its merge's record names neither.
        root = project(accounts={"margin": "taxable", "second": "taxable"})
        self.addCleanup(drop, root)
        write(root, _dated(_BOTH), tt=_START_TO)
        write(root, [buy('2025-02-03', 'KYD.TO', _KYD, 40, 'CAD', acct=A2),
                     sell('2025-06-02', 'KYD.TO', _KYD, 20, 'CAD', acct=A2)], account="second")
        b = books(root)
        self.assertEqual(b.readings(), [_A.format("CA-XLIST-02")])
        second = books(root, account="second")
        self.assertIsNone(second.evidence)
        self.assertFalse(second.findings_file)
        self.assertEqual(second.readings(), [])
        work = root / "work"
        self.assertEqual(sorted(p.name for p in work.rglob("*") if "split_" in p.name
                                and p.name.startswith("second")), [])
        rec = json.loads((work / ".deps" / "second_base.json.json").read_text())
        self.assertEqual([k for k in rec["inputs"] if "split_" in k], [], rec["inputs"])


if __name__ == "__main__":
    unittest.main()
