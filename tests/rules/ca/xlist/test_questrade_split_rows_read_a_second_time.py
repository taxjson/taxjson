"""Questrade split rows under a bare symbol, read a second time (tax-logic
CA-XLIST-02, US-XLIST-02; backlog TJ-5947, TJ-6260, TJ-5948, TJ-6303).

Questrade writes a split as one row per side of each broker account
("<NAME> STK SPLIT ON N SHS", the units received, the side's currency),
under the bare symbol: the row says how many units the side held, not which
line of the books they are on. The parse books every such row on the one
listing the exports trade the ticker in. Where the account's rows fit
another reading (the names the exports use for each line, the shares each
line holds), the merge's findings say both (work/<account>_split_findings.state;
the closing block of `tjs run`, its `--details`, `tjs sum`), the rows and the
reason, and send the person to the statement: no line to write is offered.
The books stay as before: each test asserts the figure as the parse books
it, and the Warning's text; where nothing is said, that the parse wrote the
evidence the check reads.

Synthetic data only: made-up tickers and account ids, amounts under 1,000.
"""
import unittest

from _support.qt_split_readings import (A2, CA, FUND, US, books, buy, journal, run_books,
                                        sell, split, tt_buy)
from tax_rules import rule
from taxjson.lib.questrade_split_readings import TO_THE_STATEMENT
from taxjson.rules import ids as R

_START_TO = [tt_buy('2025-01-06', 'SYQ.TO', 100, 'CAD')]
_TJ5947 = [buy('2025-01-10', 'SYQ', US, 50, 'USD'),
           split('2025-04-01', 'SYQ', US, 100, 50, 'CAD'),
           split('2025-04-01', 'SYQ', US, 50, 25, 'USD')]
_TJ6260 = [buy('2025-06-10', 'SAMPLF.TO', FUND, 100, 'CAD', px=13),
           *journal('2025-09-02', 'SAMPLF', FUND, 100),
           split('2025-10-01', 'SAMPLF', FUND, 100, 100, 'USD'),
           sell('2025-11-03', 'SAMPLF.U.TO', FUND, 100, 'USD', px=8)]
_ZZQ = 'ZZQ INCOME FUND'
_TJ6303 = [buy('2025-06-10', 'ZZQ.TO', _ZZQ, 60, 'CAD', px=13),
           *journal('2025-09-02', 'ZZQ', _ZZQ, 60),
           split('2025-10-01', 'ZZQ', _ZZQ, 214, 214, 'USD')]
_TJ5948 = [buy('2025-06-10', 'SAMPLF.TO', FUND, 100, 'CAD', px=13),
           *journal('2025-09-02', 'SAMPLF', FUND, 55),
           split('2025-10-01', 'SAMPLF', FUND, 45, 22, 'CAD'),
           split('2025-10-01', 'SAMPLF', FUND, 55, 27, 'USD')]
_WVX = 'WVX MINES LTD'
_HAND = [buy('2025-01-10', 'WVX.TO', _WVX, 130, 'CAD'),
         split('2025-04-01', 'WVX', _WVX, 130, 260, 'CAD')]


def _no_line(test, said):
    """No line to write in a finding: none starts as a ticker.map or .tt line
    does, and the last sends the person to the statement."""
    test.assertEqual([ln for ln in said if ln.split(" ", 1)[0] in (
        "EXTRACT", "SPLIT", "TOBASE", "GLOBAL", "JOURNAL", "RENAME", "DISTINCT", "DELETE")], [])
    test.assertEqual(said[-1], TO_THE_STATEMENT)


@rule(R.CA_XLIST_02)
class TestTwoReadingsOfOneSplit(unittest.TestCase):
    def test_a_cad_row_booked_on_the_us_line_a_start_file_lot_beside_it(self):
        # TJ-5947: the CAD row's 100 shares are the start file's SYQ.TO lot; the parse books
        # the row on SYQ.US (as before), the Warning names both readings and the lines.
        b = run_books(_TJ5947, tt=_START_TO)
        self.assertEqual(b.rc, 0, b.console)
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.said("2025-04-01: booked"), [
            "2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)",
            "Booked, as before: SYQ.TO 100 after the split.",
            "- questrade_2025.csv:3 (ON 100 SHS +50, CAD): SYQ.US x1.5",
            "- questrade_2025.csv:4 (ON 50 SHS +25, USD): SYQ.US x1.5",
            "Another reading: SYQ.TO 150.",
            "- questrade_2025.csv:3: SYQ.TO x1.5 (SYQ.TO holds the row's 100 shares; SYQ.US "
            "holds 50)",
            TO_THE_STATEMENT])
        # The closing block of `tjs run` names it under the account.
        self.assertIn("Warning: [margin] Split: 2025-04-01: booked SYQ.TO 100; could be "
                      "SYQ.TO 150 (CA-XLIST-02)", b.console)

    def test_the_persons_own_extract_line_of_the_other_reading_quiets_it(self):
        # No line is offered; one the person writes from the statement books the row there,
        # and the reading then agrees with the books.
        b = run_books(_TJ5947, tt=_START_TO,
                      ticker_map="EXTRACT SYQ CORP STK SPLIT ON 100 SHS | CAD | SYQ.TO\n")
        self.assertEqual(b.held, {"SYQ.TO": 150, "SYQ.US": 75})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 1)       # (the USD row's; the line books the CAD row)

    def test_rows_an_extract_line_names_carry_no_evidence(self):
        # A row the person's own EXTRACT line books carries no evidence: the check reads
        # nothing of it (no evidence file: none of the check's files), and the figure is the
        # line's.
        b = run_books(_TJ5947, tt=_START_TO,
                      ticker_map="EXTRACT SYQ CORP STK SPLIT ON 100 SHS | CAD | SYQ.US\n"
                                 "EXTRACT SYQ CORP STK SPLIT ON 50 SHS | USD | SYQ.US\n")
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.readings(), [])
        self.assertIsNone(b.evidence)

    def test_a_hand_split_line_quiets_it(self):
        b = run_books(_TJ5947, tt=_START_TO + ['SPLIT 2025-04-01 09:30:00 SYQ.TO SYQ.TO 1.5'])
        self.assertEqual(b.held, {"SYQ.TO": 150, "SYQ.US": 75})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 2)

    def test_the_row_on_the_line_another_company_holds(self):
        # The mirror: the row's name is the CAD company's, the parse scales the US line.
        b = run_books([buy('2025-01-10', 'SYQ', US, 50, 'USD'),
                       split('2025-04-01', 'SYQ', CA, 100, 50, 'CAD')], tt=_START_TO)
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.readings(), [
            "2025-04-01: booked SYQ.TO 100, SYQ.US 75; could be SYQ.TO 150, SYQ.US 50 "
            "(CA-XLIST-02)"])

    def test_a_fund_journaled_to_its_usd_side(self):
        # TJ-6260: the USD row's 100 shares were journaled to SAMPLF.U.TO, the pool of
        # SAMPLF.TO; the parse books the row on SAMPLF.US, which holds none.
        b = run_books(_TJ6260)
        self.assertEqual(b.held, {})
        said = b.said("2025-10-01: booked")
        self.assertEqual(said[0], "2025-10-01: booked SAMPLF.TO 100; could be SAMPLF.TO 200 "
                                  "(CA-XLIST-02)")
        self.assertIn("- questrade_2025.csv:5: SAMPLF.TO x2 (the 100 shares were journaled to "
                      "the USD side: SAMPLF.U.TO)", said)
        _no_line(self, said)

    def test_the_persons_own_fund_line_books_the_other_reading(self):
        b = run_books(_TJ6260, ticker_map="EXTRACT SAMPLF US DOLLAR FUND STK SPLIT ON 100 SHS | "
                                          "USD | SAMPLF.U.TO\n")
        self.assertEqual(b.held, {"SAMPLF.TO": 100})
        self.assertEqual(b.readings(), [])
        self.assertIsNone(b.evidence)         # (the line books the one row: no evidence file)

    def test_one_usd_row_over_two_lines(self):
        # TJ-6303: the USD row's 214 shares are the journaled ZZQ.TO 60 and the start file's
        # ZZQ.US 154; no EXTRACT line books both, a .tt SPLIT line does.
        b = run_books(_TJ6303, tt=[tt_buy('2025-01-06', 'ZZQ.US', 154, 'USD')])
        self.assertEqual(b.held, {"ZZQ.TO": 60, "ZZQ.US": 308})
        said = b.said("2025-10-01: booked")
        self.assertEqual(said[0], "2025-10-01: booked ZZQ.TO 60; could be ZZQ.TO 120 "
                                  "(CA-XLIST-02)")
        self.assertIn("- questrade_2025.csv:5: ZZQ.TO x2 and ZZQ.US x2 (its 214 shares are "
                      "ZZQ.TO 60 + ZZQ.US 154)", said)
        _no_line(self, said)
        # The person's own .tt SPLIT line, from the statement, books it; nothing more is said.
        b = run_books(_TJ6303, tt=[tt_buy('2025-01-06', 'ZZQ.US', 154, 'USD'),
                                   "SPLIT 2025-10-01 09:30:00 ZZQ.TO ZZQ.TO 2"])
        self.assertEqual(b.held, {"ZZQ.TO": 120, "ZZQ.US": 308})
        self.assertEqual(b.readings(), [])

    def test_unequal_rows_on_one_pool(self):
        # TJ-5948: the rows of one pool split 45 -> 67 and 55 -> 82; the books take each
        # row's ratio on the one pool (148.889), the rows together keep 149.
        b = run_books(_TJ5948)
        self.assertAlmostEqual(b.held["SAMPLF.TO"], 148.8888888889, places=6)
        said = b.said("2025-10-01: booked")
        self.assertEqual(said[0], "2025-10-01: booked SAMPLF.TO 148.889; could be SAMPLF.TO 149 "
                                  "(CA-XLIST-02)")
        self.assertIn("- the rows together keep 149 of 100 shares: every line x1.49", said)
        _no_line(self, said)

    def test_a_line_of_another_currency_holds_the_count(self):
        # The start file's QZM.US lot is the CAD side's US share: the row booked on QZM.TO,
        # which holds none.
        rows = [split('2025-04-01', 'QZM', 'QZM CORP', 20, 20, 'CAD')]
        tt = [tt_buy('2024-11-06', 'QZM.US', 20, 'USD', px=8)]
        b = run_books(rows, tt=tt)
        self.assertEqual(b.held, {"QZM.US": 20})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked QZM.US 20; could be QZM.US 40 (CA-XLIST-02)")
        self.assertIn("- questrade_2025.csv:2: QZM.US x2 (QZM.US holds the row's 20 shares in "
                      "USD)", said)
        _no_line(self, said)

    def test_a_listing_cell_of_another_currency_is_read_again(self):
        # Both split rows name the TSX listing, one of them on a USD row: the parse books
        # both on ZRT.TO; the USD row's 50 shares are the USD line's (TJ-5947).
        name = 'ZRT BANK OF SOMEWHERE'
        b = run_books([buy('2025-01-22', 'ZRT.TO', name, 200, 'CAD'),
                       buy('2025-01-24', 'ZRT', name, 50, 'USD'),
                       split('2025-02-20', 'ZRT.TO', name, 200, 200, 'CAD'),
                       split('2025-02-20', 'ZRT.TO', name, 50, 50, 'USD')])
        self.assertEqual(b.held, {"ZRT.TO": 400, "ZRT.US": 50})
        self.assertEqual(b.evidence, 2)
        said = b.said("2025-02-20: booked")
        self.assertEqual(said[0], "2025-02-20: booked ZRT.US 50; could be ZRT.US 100 (CA-XLIST-02)")
        _no_line(self, said)

    def test_nothing_of_a_lines_units_the_rows_cannot_show(self):
        # A renamed company: the USD purchase under the earlier name, a start file's lot of
        # the TSX line of the same count, the USD row under the new name. The books are right
        # (the USD row splits the USD line); the other reading names the line that holds the
        # row's count, and says nothing of the booked line's units, which the rows cannot
        # show (ZRT.US holds the 45 bought under the earlier name).
        old, new = 'ZIRTQ FINANCIAL', 'ZRT BANK OF SOMEWHERE'
        b = run_books([buy('2025-02-12', 'ZRT', old, 45, 'USD'),
                       split('2025-05-31', 'ZRT', new, 45, 45, 'USD')],
                      tt=[tt_buy('2025-01-06', 'ZRT.TO', 45, 'CAD')])
        self.assertEqual(b.held, {"ZRT.TO": 45, "ZRT.US": 90})
        said = b.said("2025-05-31: booked")
        self.assertEqual(said[0], "2025-05-31: booked ZRT.TO 45, ZRT.US 90; could be ZRT.TO 90, "
                                  "ZRT.US 45 (CA-XLIST-02)")
        self.assertNotIn("holds none", " ".join(said))
        self.assertNotIn("ZRT.US holds", " ".join(said))
        self.assertIn("- questrade_2025.csv:3: ZRT.TO x2 (ZRT.TO holds the row's 45 shares in CAD)",
                      said)
        _no_line(self, said)

    def test_a_line_held_under_the_old_name_of_a_renamed_company(self):
        # The base is right here (a renamed company keeps its line); the Warning says the
        # name the line is held under.
        rows = [buy('2025-01-10', 'QZM', 'ALPHAQ CORP', 100, 'USD', fx=True),
                split('2025-04-01', 'QZM', 'ZENITHQ METALS INC', 100, 100, 'CAD')]
        b = run_books(rows, tt=[tt_buy('2024-11-06', 'QZM.TO', 100, 'CAD')])
        self.assertEqual(b.held, {"QZM.TO": 100, "QZM.US": 200})
        said = b.said("2025-04-01: booked")
        self.assertIn("under the name ALPHAQ CORP; a renamed company keeps its line: then the "
                      "booking is right)", said[4])
        _no_line(self, said)

    def test_a_company_renamed_after_its_purchases_beside_its_usd_side(self):
        # The company renamed after its purchases, a start file's QZM.U.TO beside.
        old, new = 'ALPHAQ CORP', 'ZENITHQ METALS INC'
        b = run_books([buy('2025-01-10', 'QZM.TO', old, 100, 'CAD'),
                       buy('2025-01-10', 'QZM', old, 50, 'USD'),
                       split('2025-04-01', 'QZM', new, 100, 100, 'CAD'),
                       split('2025-04-01', 'QZM', new, 50, 50, 'USD')],
                      tt=[tt_buy('2024-11-06', 'QZM.U.TO', 50, 'USD')])
        self.assertEqual(b.held, {"QZM.TO": 100, "QZM.U.TO": 50, "QZM.US": 100})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked QZM.U.TO 50, QZM.US 100; could be QZM.U.TO "
                                  "100, QZM.US 50 (CA-XLIST-02)")
        _no_line(self, said)

    def test_two_broker_accounts_rows_with_the_same_words(self):
        # Two broker accounts' CAD rows with the same words, a consolidation.
        zrt = 'ZRT BANK OF SOMEWHERE'
        b = run_books([buy('2025-01-08', 'ZRT.TO', zrt, 100, 'CAD'),
                       split('2025-04-01', 'ZRT', zrt, 100, -50, 'CAD'),
                       split('2025-04-01', 'ZRT', zrt, 45, -23, 'USD'),
                       split('2025-04-01', 'ZRT', zrt, 100, -50, 'CAD', acct=A2),
                       sell('2025-06-10', 'ZRT', zrt, 22, 'USD')],
                      tt=[tt_buy('2024-11-06', 'ZRT.US', 45, 'USD'),
                          tt_buy('2024-11-06', 'ZRT.TO', 100, 'CAD')])
        self.assertEqual(b.held, {"ZRT.TO": 200, "ZRT.US": -11})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked ZRT.TO 200, ZRT.US 11; could be ZRT.TO 100, "
                                  "ZRT.US 22 (CA-XLIST-02)")
        _no_line(self, said)

    def test_a_purchase_between_the_rows_of_one_split(self):
        b = run_books([buy('2025-01-08', 'ZRT', 'ZRT BANK OF SOMEWHERE', 140, 'USD'),
                       buy('2025-01-08', 'ZRT', 'ZRT BANK OF SOMEWHERE', 55, 'CAD'),
                       split('2025-04-01', 'ZRT', 'ZRT BANK OF SOMEWHERE', 55, 55, 'CAD'),
                       buy('2025-04-02', 'ZRT', 'ZRT BANK OF SOMEWHERE', 10, 'USD'),
                       split('2025-04-04', 'ZRT', 'ZRT BANK OF SOMEWHERE', 150, 150, 'USD')])
        self.assertEqual(b.held, {"ZRT.TO": 110, "ZRT.US": 300})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked ZRT.US 300; could be ZRT.US 290 "
                                  "(CA-XLIST-02)")
        self.assertIn("- one split dated 2025-04-01 on both lines: the 10 shares bought "
                      "2025-04-02 are not split", said)
        _no_line(self, said)

    def test_a_hand_split_line_30_days_after_the_row(self):
        b = run_books(_HAND, tt=['SPLIT 2025-05-01 00:00:00 WVX.TO WVX.TO 3'])
        self.assertEqual(b.held, {"WVX.TO": 1170})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked WVX.TO 1170; could be WVX.TO 390 "
                                  "(CA-XLIST-02)")
        self.assertIn("- start.tt:1 (SPLIT 2025-05-01 WVX.TO x3) is this split entered on "
                      "another day: one split, not two", said)
        _no_line(self, said)

    def test_the_hand_line_within_the_week_is_the_rows_split(self):
        b = run_books(_HAND, tt=['SPLIT 2025-04-05 00:00:00 WVX.TO WVX.TO 3'])
        self.assertEqual(b.held, {"WVX.TO": 390})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 1)

    def test_a_hand_line_of_a_line_no_row_books_is_no_second_figure(self):
        # TJ-5947's account mended by hand a month after the rows, on the TSX line the rows
        # are not booked on: the hand line left out would split that line not at all, which
        # is no reading of the rows; whether it is this split or another is not told.
        b = run_books(_TJ5947, tt=_START_TO + ['SPLIT 2025-05-01 00:00:00 SYQ.TO SYQ.TO 1.5'])
        self.assertEqual(b.held, {"SYQ.TO": 150, "SYQ.US": 75})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked SYQ.US 75; which lines of SYQ split is not "
                                  "told (CA-XLIST-02)")
        self.assertNotIn("could be", " ".join(said))
        self.assertIn("Why: start.tt:2 (SPLIT 2025-05-01 SYQ.TO x1.5) is 8 to 60 days from the "
                      "rows: this split entered on another day, or a split of its own", said)
        _no_line(self, said)

    def test_a_hand_split_line_9_days_before_the_row(self):
        b = run_books(_HAND, tt=['SPLIT 2025-03-23 00:00:00 WVX.TO WVX.TO 3'])
        self.assertEqual(b.held, {"WVX.TO": 1170})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked WVX.TO 1170; could be WVX.TO 390 "
                                  "(CA-XLIST-02)")
        _no_line(self, said)


@rule(R.CA_XLIST_02)
class TestTwoBrokerAccountsRows(unittest.TestCase):
    def test_the_rows_of_both_accounts_over_two_lines(self):
        # Each account's CAD side holds a start file's SYQ.TO lot, its USD side 50 bought:
        # the rows' 300 shares are the lines' SYQ.US 100 + SYQ.TO 200.
        rows = [buy('2025-01-10', 'SYQ', US, 50, 'USD'),
                split('2025-04-01', 'SYQ', US, 100, 50, 'CAD'),
                split('2025-04-01', 'SYQ', US, 50, 25, 'USD'),
                buy('2025-01-10', 'SYQ', US, 50, 'USD', acct=A2),
                split('2025-04-01', 'SYQ', US, 100, 50, 'CAD', acct=A2),
                split('2025-04-01', 'SYQ', US, 50, 25, 'USD', acct=A2)]
        b = run_books(rows, tt=[tt_buy('2025-01-06', 'SYQ.TO', 200, 'CAD')])
        self.assertEqual(b.held, {"SYQ.TO": 200, "SYQ.US": 150})
        said = b.said("2025-04-01: booked")
        self.assertEqual(said[0], "2025-04-01: booked SYQ.TO 200; could be SYQ.TO 300 "
                                  "(CA-XLIST-02)")
        self.assertIn("- questrade_2025.csv:3: SYQ.US x1.5 and SYQ.TO x1.5 (the rows' 300 shares "
                      "are SYQ.US 100 + SYQ.TO 200)", said)
        _no_line(self, said)


@rule(R.CA_XLIST_02)
class TestReadingsWithoutASecondFigure(unittest.TestCase):
    def test_no_set_of_lines_holds_the_rows_count(self):
        b = run_books([buy('2025-01-10', 'SYQ', US, 50, 'USD'),
                       split('2025-04-01', 'SYQ', US, 70, 35, 'CAD')], tt=_START_TO)
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.said("2025-04-01: booked"), [
            "2025-04-01: booked SYQ.US 75; which lines of SYQ split is not told (CA-XLIST-02)",
            "Booked, as before: SYQ.US 75 after the split.",
            "- questrade_2025.csv:3 (ON 70 SHS +35, CAD): SYQ.US x1.5",
            "Why: the rows are stated on 70 shares; no line or set of lines of SYQ holds that "
            "many: SYQ.TO 100, SYQ.US 50",
            TO_THE_STATEMENT])

    def test_the_rows_count_another_number_than_the_lines_hold(self):
        # (provisional: owner question, TJ-6343) The count is said too: the second row's 60 shares
        # against the 90 the books hold after the first.
        F = 'WVX INCOME FUND'
        b = run_books([split('2025-04-01', 'WVX', F, 30, 60, 'USD'),
                       split('2025-04-10', 'WVX', F, 60, 120, 'CAD'),
                       *journal('2025-07-15', 'WVX', F, 180)],
                      tt=[tt_buy('2024-11-06', 'WVX.TO', 60, 'CAD'),
                          tt_buy('2024-11-06', 'WVX.U.TO', 30, 'USD')])
        self.assertEqual(b.held, {"WVX.TO": 270})
        said = b.said("2025-04-10 WVX")
        self.assertEqual(said[0], "2025-04-10 WVX: split stated on 60 shares, its lines held 90 "
                                  "(CA-XLIST-02)")
        self.assertIn("The books hold units the rows do not count (a purchase not yet settled, a "
                      "fraction, units from another source).", said)
        _no_line(self, said)

    def test_rows_on_the_line_the_parse_books_say_nothing(self):
        b = run_books([buy('2025-01-10', 'SYQ', US, 50, 'USD'),
                       split('2025-04-01', 'SYQ', US, 50, 25, 'USD')])
        self.assertEqual(b.held, {"SYQ.US": 75})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 1)
        self.assertNotIn("Split:", b.console)


@rule(R.CA_XLIST_02)
class TestAListingTheParseReadsFromTheEvidence(unittest.TestCase):
    """A listing the parse reads from the evidence (lib/listing_suffix: QZAX
    on a USD row is the TSX listing, its shares the transfer out of QZAA at
    another broker): the split's reading is said as of any other, and no
    line is offered (a ticker.map line naming QZAX.US would move the
    transfer's figures)."""

    _US_LOT = "BUYSELL 2026-01-06 10:00:00 QZAX.US 24 USD 10 -240 0"

    def _run(self, ticker_map=""):
        import tempfile
        from pathlib import Path

        from _support import symbols_listing_suffix as SL
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        SL._project(root, "canada", ticker_map, cleanup=self.addCleanup)
        export = root / "inputs" / "qt" / next(p.name for p in (root / "inputs" / "qt").iterdir())
        export.write_text(export.read_text() + SL.qt(
            '2026-09-20', 'DIS', 'QZAX', 'QZALPHA MINES CORP STK SPLIT ON 24 SHS', '24',
            act='Dividends'))
        (root / "inputs" / "qt" / "start.tt").write_text(self._US_LOT + "\n")
        return books(root, account="qt")

    def test_the_reading_is_said_with_no_line(self):
        b = self._run()
        self.assertEqual(b.held, {"QZAX.TO": 24, "QZAX.US": 24, "QZBX.TO": 30, "QZGG.US": 12})
        said = b.said("2026-09-20: booked")
        self.assertEqual(said[0], "2026-09-20: booked QZAX.TO 48, QZAX.US 24; could be QZAX.TO "
                                  "24, QZAX.US 48 (CA-XLIST-02)")
        _no_line(self, said)


@rule(R.CA_XLIST_02)
class TestTheBooksAcrossTaxableAccounts(unittest.TestCase):
    """The taxable accounts' books carry one another's splits: where
    another taxable account's split scales a line the finding states units
    of, what the account's own rows book is not what its books hold, and
    the finding is not said (lib/questrade_split_readings `said`)."""

    def _two(self, other_rows, other_type="taxable", other_tt=None, margin_rows=_TJ5947):
        from _support.qt_split_readings import drop, project, write
        root = project(accounts={"margin": "taxable", "joint": other_type})
        write(root, margin_rows, tt=_START_TO)
        write(root, other_rows, tt=other_tt, account="joint")
        self.addCleanup(drop, root)
        return books(root), books(root, account="joint")

    def test_another_taxable_accounts_split_of_the_line_says_nothing(self):
        # The second account's own row books its split on SYQ.TO: the books across the
        # accounts split margin's SYQ.TO 100 too (150, the statement's); nothing is said.
        b, _j = self._two([buy('2025-02-03', 'SYQ.TO', US, 40, 'CAD', acct=A2),
                           split('2025-04-01', 'SYQ', US, 40, 20, 'CAD', acct=A2)])
        self.assertEqual(b.held, {"SYQ.TO": 150, "SYQ.US": 75})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 2)
        self.assertNotIn("Split:", b.console)

    def test_a_sheltered_accounts_split_is_its_own(self):
        # A sheltered account's books are its own: margin's SYQ.TO stays 100, and it is said.
        b, _j = self._two([buy('2025-02-03', 'SYQ.TO', US, 40, 'CAD', acct=A2),
                           split('2025-04-01', 'SYQ', US, 40, 20, 'CAD', acct=A2)],
                          other_type="sheltered")
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.readings(), [
            "2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)"])
        # (the run reads every account: the closing block says it too)
        self.assertIn("Warning: [margin] Split: 2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150",
                      b.console)

    def test_both_accounts_rows_on_the_other_line_are_both_said(self):
        # Both accounts' CAD rows booked on SYQ.US: no split reaches SYQ.TO in either, the
        # books across the accounts hold margin's SYQ.TO 100 unsplit, and each is said.
        b, j = self._two([buy('2025-01-10', 'SYQ', US, 50, 'USD', acct=A2),
                          split('2025-04-01', 'SYQ', US, 40, 20, 'CAD', acct=A2),
                          split('2025-04-01', 'SYQ', US, 50, 25, 'USD', acct=A2)],
                         other_tt=[tt_buy('2025-01-06', 'SYQ.TO', 40, 'CAD')])
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.readings(), [
            "2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)"])
        self.assertEqual(j.readings(), [
            "2025-04-01: booked SYQ.TO 40; could be SYQ.TO 60 (CA-XLIST-02)"])


@rule(R.CA_XLIST_02)
class TestNoReadingThatIsNoReadingOfTheRows(unittest.TestCase):
    def test_two_splits_of_other_ratios_weeks_apart_are_not_one(self):
        # A 3:2 split in a CAD row and a 1:2 consolidation in a USD row five weeks later: the
        # second is not the first read again, so no figure of it is offered; what is said of
        # it is that the rows do not tell which lines it is of.
        F = 'VBN US DOLLAR FUND'
        b = run_books([buy('2025-01-17', 'VBN.TO', F, 100, 'CAD'),
                       buy('2025-01-19', 'VBN', F, 80, 'USD'),
                       split('2025-04-15', 'VBN', F, 100, 50, 'CAD'),
                       split('2025-05-20', 'VBN', F, 120, -60, 'USD')])
        self.assertEqual(b.held, {"VBN.TO": 100, "VBN.US": 60})
        later = [h for h in b.readings() if h.startswith("2025-05-20")]
        self.assertEqual(later, [
            "2025-05-20: booked VBN.US 60; which lines of VBN split is not told (CA-XLIST-02)"])
        said = b.said("2025-05-20")
        self.assertNotIn("could be", " ".join(said))
        self.assertFalse([ln for ln in said if ln.startswith("Another reading")])
        _no_line(self, said)

    def test_a_long_and_a_short_rows_summed_are_no_ratio(self):
        # One line, two broker accounts: a short 10 and a long 80, a 1:2 consolidation. The
        # rows' sum (55 of 90) is no ratio; the books take each row's (35, right): nothing
        # is said, the count of each account's units (10 + 80) being the rows'.
        b = run_books([sell('2025-01-10', 'SYQ', US, 10, 'USD'),
                       buy('2025-01-10', 'SYQ', US, 80, 'USD', acct=A2),
                       split('2025-04-15', 'SYQ', US, 10, 5, 'USD'),
                       split('2025-04-15', 'SYQ', US, 80, -40, 'USD', acct=A2)])
        self.assertEqual(b.held, {"SYQ.US": 35})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 2)

    def test_two_splits_days_apart_in_one_pool(self):
        # TOBASE books both lines as one pool: a 3:2 split and a 1:2 consolidation five days
        # apart, each in two rows (CAD and USD), are two splits, each booked by its own rows
        # (180 x1.5 x0.5 = 135, right): not one split read twice; nothing is said.
        F = 'VBN US DOLLAR FUND'
        b = run_books([buy('2025-01-17', 'VBN.TO', F, 100, 'CAD'),
                       buy('2025-01-19', 'VBN', F, 80, 'USD'),
                       split('2025-04-15', 'VBN', F, 100, 50, 'CAD'),
                       split('2025-04-15', 'VBN', F, 80, 40, 'USD'),
                       split('2025-04-20', 'VBN', F, 150, -75, 'CAD'),
                       split('2025-04-20', 'VBN', F, 120, -60, 'USD')],
                      ticker_map="TOBASE VBN.US VBN.TO\n")
        self.assertEqual(b.held, {"VBN.TO": 135})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 4)


@rule(R.CA_XLIST_02)
class TestTheCountIsTheRowsOwnLinesAndAccounts(unittest.TestCase):
    def test_each_days_rows_count_their_own_line(self):
        # One split's rows two days apart, each booked on its own line of one account: the
        # USD row's line held its 30 (its count); the CAD row's held 40 of the 50 it states.
        # The other line's units are not either row's count.
        b = run_books([buy('2025-01-15', 'WVX', _WVX, 30, 'USD'),
                       buy('2025-01-16', 'WVX.TO', _WVX, 40, 'CAD'),
                       split('2025-04-01', 'WVX', _WVX, 30, 30, 'USD'),
                       split('2025-04-03', 'WVX.TO', _WVX, 50, 50, 'CAD')])
        self.assertEqual(b.held, {"WVX.TO": 80, "WVX.US": 60})
        self.assertEqual(b.readings(), [
            "2025-04-03 WVX: split stated on 50 shares, its lines held 40 (CA-XLIST-02)"])
        _no_line(self, b.said("2025-04-03 WVX"))

    def _with_webull(self, rows, wb_rows):
        from _support.qt_split_readings import drop, project, webull, write
        root = project()
        write(root, rows)
        (root / "inputs" / "margin" / "webull.csv").write_text(webull(wb_rows))
        self.addCleanup(drop, root)
        return books(root)

    def test_another_lines_units_are_not_the_rows_count(self):
        # The CAD row is booked on WVX.TO, which held nothing that day; the 30 WVX.US are
        # another broker's: the count is WVX.TO's own, 0.
        b = self._with_webull([split('2025-01-31', 'WVX', _WVX, 154, 154, 'CAD'),
                               buy('2025-02-14', 'WVX.TO', _WVX, 154, 'CAD', px=2)],
                              [('USD', '15-01-2025', 'BUY', 'WVX', _WVX, 30, 10.0)])
        said = b.said("2025-01-31 WVX")
        self.assertEqual(said[0], "2025-01-31 WVX: split stated on 154 shares, its lines held 0 "
                                  "(CA-XLIST-02)")
        self.assertEqual(said[1], "Booked, as before: WVX.TO 0 after the split.")
        self.assertNotIn("WVX.US", " ".join(said))
        _no_line(self, said)

    def test_another_brokers_units_make_no_count(self):
        # A short of 260 consolidated 1:10 beside another broker's 30 on the one line: the
        # Questrade account's 260 are the rows' count; the line's 230 are not it.
        b = self._with_webull([sell('2024-01-16', 'ZRT', 'ZRT BANK OF SOMEWHERE', 260, 'USD',
                                    px=1),
                               split('2024-05-06', 'ZRT', 'ZRT BANK OF SOMEWHERE', 260, 234,
                                     'USD')],
                              [('USD', '16-01-2024', 'BUY', 'ZRT', 'ZRT BANK OF SOMEWHERE', 30,
                                10.0)])
        self.assertAlmostEqual(b.held["ZRT.US"], -23.0, places=6)
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 1)


@rule(R.CA_XLIST_02)
class TestATickerMapDeleteOfTheSplitRows(unittest.TestCase):
    def test_deleted_rows_are_no_fault_of_the_check(self):
        # A DELETE line of the line the rows are booked on takes them from the merge: the
        # check reads nothing of them and says nothing (not that it did not run).
        b = run_books(_TJ5947, tt=_START_TO, ticker_map="DELETE SYQ.US\n")
        self.assertEqual(b.held, {"SYQ.TO": 100})
        self.assertEqual(b.readings(), [])
        self.assertEqual(b.evidence, 2)
        self.assertNotIn("did not run", b.console)


@rule(R.US_XLIST_02)
class TestUsProjectCitesItsOwnRule(unittest.TestCase):
    def test_the_two_readings_cite_us_xlist_02(self):
        b = run_books(_TJ5947, tt=_START_TO, country="usa")
        self.assertEqual(b.held, {"SYQ.TO": 100, "SYQ.US": 75})
        self.assertEqual(b.readings(), [
            "2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (US-XLIST-02)"])


if __name__ == "__main__":
    unittest.main()
