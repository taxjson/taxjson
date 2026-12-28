"""Which rows are copies of one split, read once over every account's books
(lib/split_identity `split_events`; CA-CORP-12, US-CORP-13; backlog TJ-6145,
TJ-6162, TJ-6163, TJ-6305, TJ-6309, TJ-6310, TJ-6311): the other reading the
run says beside the books (lib/split_readings), which no figure reads.

A broker derives a split's ratio from the whole shares it delivered: a
3-for-2 of 25 shares delivers 37 (1.48), of 10, 15 (1.5). The books read a
copy's ratio as part of the split's identity: two copies at two ratios are
two splits, each applied to every account's shares (the pool holds 77.7
where the accounts hold 52). In the other reading the earliest unplaced
copy opens a split, and each other account's earliest unplaced copy is
read against it by the first line of a table that fits: on one day,
the same split; ratios on two sides of 1, or an account that held none and
bought before its copy, another; the same ratio within a week, the same;
within a month, the same where the account held the shares and either its
copy at its ratio leaves it none or one ratio delivers every account's
whole shares while an account still held them; where the rows cannot tell
(two ratios within a week from accounts that each held the shares, or an
account with no history that bought before its copy), another split,
marked (`unclear`): the one split they may be is the other reading said.

An account with no copy is counted at the taxable copies' one ratio, else
at their combined ratio (`lent`, `lent_why`); one only a registered account
reports is not counted in Canada's taxable pool.

Made-up tickers and accounts; amounts under 1,000.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R


def _buy(acct, day, qty, sym="ZZQ.TO"):
    return {"action": "BUYSELL", "account": acct, "date": day, "symbol": sym, "quantity": qty}


def _split(acct, day, ratio, sym="ZZQ.TO", new=""):
    return {"action": "SPLIT", "account": acct, "date": day, "symbol": sym, "symbol_new": new,
            "quantity": ratio}


def _events(taxable, registered=()):
    from taxjson.lib.split_identity import split_events
    return split_events([list(taxable), list(registered), []])


def _copies(events):
    return [[(c["account"], c["date"], c["quantity"]) for c in e.copies] for e in events]


class TestOneSplit(unittest.TestCase):
    """The lines that read a copy as the open split's."""

    @rule(R.CA_CORP_12)
    def test_one_day_two_ratios_each_broker_s_whole_shares(self):
        """I1: aaa's 25 at 1.48 and bbb's 10 at 1.5, one day: one split, one
        ratio (1.48 to 1.5) delivering both."""
        evs = _events([_buy("aaa", "2025-01-07", 25), _buy("bbb", "2025-01-09", 10),
                       _split("aaa", "2025-02-03", 1.48), _split("bbb", "2025-02-03", 1.5)])
        self.assertEqual(_copies(evs), [[("aaa", "2025-02-03", 1.48), ("bbb", "2025-02-03", 1.5)]])
        self.assertEqual((evs[0].delivered, evs[0].unmatched), ({"aaa": 1.48, "bbb": 1.5}, False))

    @rule(R.CA_CORP_12)
    def test_one_day_no_one_ratio_delivers_both(self):
        """I1: 10 at 1.3 and 10 at 1.5 on one day: one split, each account
        at its own ratio, marked for an advisory."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _buy("bbb", "2025-01-09", 10),
                       _split("aaa", "2025-02-03", 1.3), _split("bbb", "2025-02-03", 1.5)])
        self.assertEqual((len(evs), evs[0].unmatched), (1, True))

    @rule(R.CA_CORP_12)
    def test_a_later_copy_after_a_purchase_between(self):
        """I6: aaa's 200 at 1.5 on 02-03; bbb held 7, bought 20 on 02-05,
        and its broker's 1.428571 on 02-08 is of the 27 it then held (backlog
        TJ-6145: two events, the pool 472.14 where 330). Another ratio read as
        the split within the week is said as booked late."""
        evs = _events([_buy("aaa", "2025-01-07", 200), _buy("bbb", "2025-01-09", 7),
                       _split("aaa", "2025-02-03", 1.5), _buy("bbb", "2025-02-05", 20),
                       _split("bbb", "2025-02-08", 1.428571)])
        self.assertEqual(len(evs), 1)
        self.assertEqual((evs[0].day, evs[0].late), ("2025-02-03", {"bbb": 5}))

    @rule(R.CA_CORP_12)
    def test_a_copy_that_leaves_the_account_none(self):
        """I5: bbb sold its 15 before its own copy's day; its copy at its
        ratio leaves it none: the same split."""
        evs = _events([_buy("aaa", "2025-01-07", 25), _split("aaa", "2025-02-03", 1.48),
                       _buy("bbb", "2025-01-09", 10), _buy("bbb", "2025-02-05", -15),
                       _split("bbb", "2025-02-08", 1.5)])
        self.assertEqual(len(evs), 1)

    @rule(R.CA_CORP_12)
    def test_a_copy_of_an_account_that_held_none_and_bought_none(self):
        """I7: bbb sold out before the split, or its books start at its own
        copy, and bought nothing between: its copy twelve days later is the
        same split, booked late (it scales none of the other accounts'
        shares a second time)."""
        aaa = [_buy("aaa", "2025-01-07", 10), _split("aaa", "2025-02-03", 1.5)]
        sold_out = [_buy("bbb", "2025-01-09", 10), _buy("bbb", "2025-01-20", -10),
                    _split("bbb", "2025-02-15", 1.5)]
        for bbb in (sold_out, [_split("bbb", "2025-02-15", 1.5)]):
            evs = _events(aaa + bbb)
            self.assertEqual((len(evs), evs[0].late), (1, {"bbb": 12}))

    @rule(R.CA_CORP_12)
    def test_copies_nine_days_apart_are_one_booked_late(self):
        """I6 past the week (backlog TJ-6310): each account held its shares
        through both copies, one split, the later copy said booked late."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _buy("bbb", "2025-01-09", 10),
                       _split("aaa", "2025-02-03", 1.5), _split("bbb", "2025-02-12", 1.5)])
        self.assertEqual((len(evs), evs[0].late), (1, {"bbb": 9}))

    @rule(R.CA_CORP_12)
    def test_copies_either_side_of_a_ticker_change(self):
        """I4 within the security (backlog TJ-6311): aaa's 2 under ZZQ.TO,
        bbb's under ZZR.TO after both renamed, seven days apart: one split."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _buy("bbb", "2025-01-09", 10),
                       _split("aaa", "2025-02-03", 2),
                       _split("aaa", "2025-02-06", 1, new="ZZR.TO"),
                       _split("bbb", "2025-02-06", 1, new="ZZR.TO"),
                       _split("bbb", "2025-02-10", 2, sym="ZZR.TO")])
        self.assertEqual(_copies(evs), [[("aaa", "2025-02-03", 2), ("bbb", "2025-02-10", 2)]])

    @rule(R.CA_CORP_12)
    def test_a_chain_over_twelve_days_read_alike_in_any_order(self):
        """Backlog TJ-6163: 1.48, 1.5, 1.52 six days apart, read alike whatever
        the rows' order. ccc's 76 of 50, twelve days after the first copy, is
        delivered by no ratio a row prints (1.5 gives it 75): another split
        (I6); ccc and ddd, which hold 50 and 20 and report none of the first,
        at its combined ratio."""
        rows = [_buy("aaa", "2025-01-07", 25), _buy("bbb", "2025-01-08", 10),
                _buy("ccc", "2025-01-09", 50), _buy("ddd", "2025-01-10", 20),
                _split("aaa", "2025-02-03", 1.48), _split("bbb", "2025-02-09", 1.5),
                _split("ccc", "2025-02-15", 1.52)]
        want = [[("aaa", "2025-02-03", 1.48), ("bbb", "2025-02-09", 1.5)],
                [("ccc", "2025-02-15", 1.52)]]
        for order in (rows, rows[::-1]):
            evs = _events(order)
            self.assertEqual(_copies(evs), want)
            self.assertEqual(evs[0].lent_why, {"ccc": "several", "ddd": "several"})
            self.assertAlmostEqual(evs[0].lent["ddd"], 52 / 35, places=12)


class TestAnotherSplit(unittest.TestCase):
    """The lines that read a copy as another split's."""

    @rule(R.CA_CORP_12)
    def test_a_reverse_and_a_forward_split(self):
        """I2 (backlog TJ-6162): aaa's 0.5 on 02-03, bbb's 2 on 02-04 after
        buying: two splits; ccc, which held through both, lacks each at its
        one ratio."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _split("aaa", "2025-02-03", 0.5),
                       _buy("aaa", "2025-02-03", -5), _buy("bbb", "2025-02-03", 10),
                       _split("bbb", "2025-02-04", 2), _buy("ccc", "2025-01-09", 10)])
        self.assertEqual(_copies(evs), [[("aaa", "2025-02-03", 0.5)], [("bbb", "2025-02-04", 2)]])
        self.assertEqual([(e.lent, e.lent_why) for e in evs],
                         [({"ccc": 0.5}, {"ccc": "one"}), ({"ccc": 2.0}, {"ccc": "one"})])

    @rule(R.CA_CORP_12)
    def test_an_account_that_held_none_and_bought_before_its_copy(self):
        """I3: ccc sold out before eee's split and bought again before its
        own copy, at the same ratio: another split."""
        evs = _events([_buy("eee", "2025-01-07", 10), _split("eee", "2025-02-10", 2),
                       _buy("ccc", "2025-01-07", 3), _buy("ccc", "2025-02-01", -3),
                       _buy("ccc", "2025-02-12", 30), _split("ccc", "2025-02-15", 2)])
        self.assertEqual(len(evs), 2)

    @rule(R.CA_CORP_12)
    def test_copies_more_than_a_month_apart(self):
        """I8: the same ratio 40 days apart is two splits."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _buy("bbb", "2025-01-09", 10),
                       _split("aaa", "2025-02-03", 2), _split("bbb", "2025-03-15", 2)])
        self.assertEqual(len(evs), 2)


class TestTheRowsCannotTell(unittest.TestCase):
    """Z1 and Z2: counted as two splits, as the books count them, marked: the
    one split they may be is the other reading."""

    @rule(R.CA_CORP_12)
    def test_two_ratios_from_accounts_that_each_held_the_shares(self):
        """Z1 (backlog TJ-6305): 10 at 2 on 02-03, 10 at 3 on 02-05."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _buy("bbb", "2025-01-09", 10),
                       _split("aaa", "2025-02-03", 2), _split("bbb", "2025-02-05", 3)])
        self.assertEqual(len(evs), 2)
        self.assertEqual(evs[1].unclear, ("Z1", 0, "bbb"))

    @rule(R.CA_CORP_12)
    def test_a_holder_that_bought_between(self):
        """Z1: aaa's 10 at 2, sold out; bbb held 1, bought 3, its 3 on 02-06."""
        evs = _events([_buy("aaa", "2025-01-07", 10), _split("aaa", "2025-02-03", 2),
                       _buy("aaa", "2025-02-04", -20), _buy("bbb", "2025-01-09", 1),
                       _buy("bbb", "2025-02-04", 3), _split("bbb", "2025-02-06", 3)])
        self.assertEqual([e.unclear for e in evs], [None, ("Z1", 0, "bbb")])

    @rule(R.CA_CORP_12)
    def test_an_account_with_no_history_that_bought_before_its_copy(self):
        """Z2: bbb's books start after aaa's split, its 20 bought before its
        own copy."""
        evs = _events([_buy("aaa", "2025-01-07", 20), _split("aaa", "2025-02-03", 1.05),
                       _buy("aaa", "2025-02-04", -21), _buy("bbb", "2025-02-04", 20),
                       _split("bbb", "2025-02-06", 1.1)])
        self.assertEqual([e.unclear for e in evs], [None, ("Z2", 0, "bbb")])


class TestAnAccountWithNoCopy(unittest.TestCase):
    """The ratio an account that held the shares and reports no copy is
    counted at."""

    @rule(R.CA_CORP_12)
    def test_the_taxable_copies_one_ratio(self):
        """Backlog TJ-6309: bbb's 5 at 1.6; aaa's 30 with no row, at 1.6."""
        evs = _events([_buy("bbb", "2025-01-07", 5), _split("bbb", "2025-02-10", 1.6),
                       _buy("aaa", "2025-01-08", 30)])
        self.assertEqual((evs[0].lent, evs[0].lent_why), ({"aaa": 1.6}, {"aaa": "one"}))

    @rule(R.CA_CORP_12)
    def test_a_registered_copy_decides_nothing(self):
        """A TFSA's 1.5 beside taxable bbb's 1.48: taxable ccc at 1.48."""
        evs = _events([_buy("bbb", "2025-01-09", 25), _split("bbb", "2025-02-03", 1.48),
                       _buy("ccc", "2025-01-10", 10)],
                      [_buy("tfs", "2025-01-07", 10), _split("tfs", "2025-02-03", 1.5)])
        self.assertEqual((evs[0].lent["ccc"], evs[0].lent_why["ccc"]), (1.48, "one"))

    @rule(R.CA_CORP_12)
    def test_a_split_only_a_registered_account_reports(self):
        """The taxable pool is not scaled in Canada (CA-CORP-12); the US
        engine's units are (US-CORP-13, `registered_reaches`)."""
        evs = _events([_buy("bbb", "2025-01-09", 25)],
                      [_buy("tfs", "2025-01-07", 10), _split("tfs", "2025-02-03", 1.5)])
        self.assertEqual(evs[0].lent_why, {"bbb": "registered"})
        self.assertEqual((evs[0].ratio_for("bbb"),
                          evs[0].ratio_for("bbb", registered_reaches=True)), (None, 1.5))

    @rule(R.CA_CORP_12)
    def test_two_rows_of_one_account_at_one_ratio_are_said(self):
        """One account's two copies at one ratio in one file: a day apart one
        split, more than a day apart two; in two files, within the week of
        the split's first copy one split, one more than a week after it
        another. Each is marked (`twice`) where the other count is as
        likely: one file's rows a day apart, two files' within the week."""
        def one_file(day):
            return dict(_split("aaa", day, 0.5), source="a")
        evs = _events([_buy("aaa", "2025-01-07", 40), one_file("2025-02-03"),
                       one_file("2025-02-04")])
        self.assertEqual((len(evs), evs[0].twice),
                         (1, [("aaa", "2025-02-03", "2025-02-04", "one")]))
        evs = _events([_buy("aaa", "2025-01-07", 40), one_file("2025-02-03"),
                       one_file("2025-02-05")])
        self.assertEqual(([e.day for e in evs], [e.twice for e in evs]),
                         (["2025-02-03", "2025-02-05"], [[], []]))
        # (rows naming no file: not one file, one split, as before)
        evs = _events([_buy("aaa", "2025-01-07", 40), _split("aaa", "2025-02-03", 0.5),
                       _split("aaa", "2025-02-05", 0.5)])
        self.assertEqual(([e.day for e in evs], evs[0].twice), (["2025-02-03"], []))
        rows = [_buy("aaa", "2025-01-07", 40), _buy("bbb", "2025-01-08", 40),
                _split("bbb", "2025-02-03", 0.5), dict(_split("aaa", "2025-02-08", 0.5), source="a"),
                dict(_split("aaa", "2025-02-12", 0.5), source="a")]
        evs = _events(rows)
        self.assertEqual(_copies(evs), [[("bbb", "2025-02-03", 0.5), ("aaa", "2025-02-08", 0.5)],
                                        [("aaa", "2025-02-12", 0.5)]])
        self.assertEqual([e.twice for e in evs], [[], []])
        rows[-1]["source"] = "a2"
        self.assertEqual(_events(rows)[0].twice, [("aaa", "2025-02-08", "2025-02-12", "two")])


if __name__ == "__main__":
    unittest.main()
