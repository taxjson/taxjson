"""Canada: split rows the books count as several splits, which the rows
also read as one, said beside the books (CA-CORP-12; backlog TJ-6145,
TJ-6305, TJ-6310, TJ-6311).

The books count split rows by CA-CORP-12: a row at another ratio, more than
7 days after another, or after a ticker change, is another split, applied to
every account's shares. The rows' other reading (lib/split_identity) can count
them as one split, each account at its own row's ratio. Where the two
readings give a taxable account other units, `tjs run` says a Warning naming
both counts, each account's units on each and what its statement settles,
the closing block a line, and `tjs sum --json` a `split-reading` advisory.
The books, every figure filed and the readiness verdict are as before: the
gains below are the books' figures, the ones the backlog items name as
wrong. No line to write is offered: each finding ends sending the person to
the broker's statement. The counts are of the splits that scale the units a
finding prints.

Made-up tickers and accounts; amounts under 1,000.
"""
import re
import unittest
from unittest import mock

from tax_rules import rule
from taxjson.rules import ids as R
from _support.corp_split_books import kinds, run_books

Q, Z = "ZZQ.TO", "ZZR.TO"


def _buy(day, qty, price=10, sym=Q):
    return f"BUYSELL {day} 10:00:00 {sym} {qty} CAD {price} {-qty * price} 0\n"


def _split(day, ratio, old=Q, new=Q):
    return f"SPLIT {day} 00:00:00 {old} {new} {ratio}\n"


# TJ-6145: one 3-for-2, each broker's whole shares (25 -> 37, 10 -> 15).
TWO_RATIOS = {"aaa/a.tt": _buy("2025-01-07", 25) + _split("2025-02-03", 1.48)
              + _buy("2025-03-03", -37, 8),
              "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-03", 1.5)
              + _buy("2025-03-03", -15, 8)}
# TJ-6305: two accounts' splits two days apart at ratios no one split explains.
TWO_DAYS = {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
            + _buy("2025-03-03", -20, 6),
            "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-05", 3)
            + _buy("2025-03-03", -30, 6)}
# TJ-6310: one 3-for-2 whose second copy is nine days late.
LATE = {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 1.5)
        + _buy("2025-03-03", -15, 8),
        "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-12", 1.5)
        + _buy("2025-03-03", -15, 8)}
# TJ-6311: one 2-for-1 whose copies fall either side of a ticker change.
RENAMED = {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
           + _split("2025-02-06", 1, Q, Z) + _buy("2025-03-03", -20, 6, Z),
           "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-06", 1, Q, Z)
           + _split("2025-02-10", 2, Z, Z) + _buy("2025-03-03", -20, 6, Z)}
# Two 4-for-3s three days apart: aaa reports both (x1.333333), bbb the second
# only, at its broker's x1.333, after selling what the first gave it.
OTHER_ROWS = {"aaa/a.tt": _buy("2025-01-06", 61) + _split("2025-02-10", 1.333333)
              + _split("2025-02-13", 1.333333)
              + "BUYSELL 2025-02-17 10:00:00 ZZQ.TO -108.444444 CAD 7.51 814.42 0\n",
              "bbb/b.tt": _buy("2025-01-07", 41, 9)
              + "BUYSELL 2025-02-11 10:00:00 ZZQ.TO -54.665667 CAD 10.9 595.86 0\n"
              + _split("2025-02-13", 1.333)}

U, L = "ZZU.TO", "ZZQQLONGNAME.TO"
# TJ-6145's books with aaa's units an opening at an unknown cost (the run's
# missing-history log holds them; the books' rows do not).
OPENED = {"aaa/a.tt": "OPENING 2025-01-07 ZZQ.TO 25 cost=unknown\n" + _split("2025-02-03", 1.48)
          + _buy("2025-03-03", -37, 8), "bbb/b.tt": TWO_RATIOS["bbb/b.tt"]}
# Two real 5-for-4 splits a month apart: aaa's rows twice each (one a file of
# its own), x's once, a registered account's two more, 20 days after each.
COUNTED = {"aaa/a.tt": _buy("2025-01-17", 30, 12.5, U) + _split("2025-03-04", 1.25, U, U)
           + _split("2025-04-03", 1.25, U, U) + _split("2025-04-05", 1.25, U, U)
           + _buy("2025-05-27", -40, 13.75, U),
           "aaa/aaa_corp.tt": _split("2025-03-11", 1.25, U, U),
           "x/x.tt": _buy("2025-01-17", 30, 12.5, U) + _split("2025-03-04", 1.25, U, U)
           + _split("2025-04-03", 1.25, U, U) + _buy("2025-06-10", -23, 6.25, U),
           "fhsa/f.tt": _buy("2025-01-15", 100, 12.5, U) + _split("2025-03-24", 1.25, U, U)
           + _split("2025-04-23", 1.25, U, U)}
# TJ-6145's shape with a long ticker and many units: a wide default line.
WIDE = {"aaa/a.tt": _buy("2025-01-07", 2500, 1, L) + _split("2025-02-03", 1.48, L, L)
        + _buy("2025-03-03", -37, 1, L),
        "bbb/b.tt": _buy("2025-01-09", 1000, 1, L) + _split("2025-02-03", 1.5, L, L)
        + _buy("2025-03-03", -15, 1, L)}
CHECK = ("Check the broker's statement for the units after each split; no line is offered "
         "for it (docs/limits.md, Splits).")


def _wrong(day, sym=Q):
    return (f"If the statements show the second figures at the close of {day}, the figures "
            f"filed for {sym} are wrong. {CHECK}")


def _said(r):
    return [a for a in r.advisories if a["kind"] == "split-reading"]


class TestTheWarning(unittest.TestCase):
    """Each shape's Warning, its closing line and advisory; the books' figures."""

    @rule(R.CA_CORP_12)
    def test_two_ratios_on_one_day(self):
        """TJ-6145: x1.48 and x1.5 on one day are two splits in the books
        (the pool 25.7 units no account holds, a gain of 181.77), one on the
        other reading (37 and 15)."""
        r = run_books(TWO_RATIOS)
        self.assertEqual((r.code, r.gain, r.pool), (0, 181.77, [(Q, 25.7)]))
        head = ("ZZQ.TO: split rows of 2025-02-03 (aaa x1.48, bbb x1.5): booked as 2 "
                "splits, may be 1")
        self.assertIn(
            f"  warning: {head}\n"
            "    Booked (CA-CORP-12: a row at another ratio is another split): aaa 55.5, "
            "bbb 22.2 at the close of 2025-02-03.\n"
            "    The other reading (1 split, each account at its own row's ratio): aaa 37, "
            "bbb 15.\n"
            f"    {_wrong('2025-02-03')}\n", r.out)
        self.assertIn(f"\nWarning: {head}\nInfo: Then run `tjs checklist --run`", r.out)
        self.assertEqual(r.summary, [{"symbol": Q, "text": head}])
        (adv,) = _said(r)
        self.assertEqual((adv["rule"], adv["symbol"], adv["on"], adv["taxable"]),
                         ("CA-CORP-12", Q, "2025-02-03", True))
        self.assertEqual((adv["booked"], adv["other"]),
                         ({"aaa": 55.5, "bbb": 22.2}, {"aaa": 37.0, "bbb": 15.0}))
        self.assertNotIn("line", adv)
        self.assertEqual(adv["fix"], "check the broker's statement for the units after each "
                         "split (each account's shares at the close of 2025-02-03); no line is "
                         "offered for it (docs/limits.md, Splits)")
        # The readiness verdict is the books': nothing said changes it.
        self.assertEqual((r.complete, r.issues), (True, []))

    @rule(R.CA_CORP_12)
    def test_two_ratios_two_days_apart_the_rows_cannot_tell(self):
        """TJ-6305: x2 and x3 two days apart, each account holding through the
        other's: two splits in the books (a gain of 216.67, 70 units left),
        one on the other reading, bbb at its own row's ratio; no line to
        write is offered."""
        r = run_books(TWO_DAYS)
        self.assertEqual((r.code, r.gain, r.pool), (0, 216.67, [(Q, 70.0)]))
        self.assertIn(
            "  warning: ZZQ.TO: split rows of 2025-02-03 (aaa x2) and 2025-02-05 (bbb x3): "
            "booked as 2 splits, may be 1\n"
            "    Booked (CA-CORP-12: a row at another ratio is another split): aaa 60, bbb 60 "
            "at the close of 2025-02-05.\n"
            "    The other reading (1 split on 2025-02-03, bbb at its own row's ratio, booked "
            "late): aaa 20, bbb 30.\n"
            f"    {_wrong('2025-02-05')}\n", r.out)
        self.assertNotIn("SPLIT 2025-", r.out + r.err)
        (adv,) = _said(r)
        self.assertNotIn("line", adv)
        self.assertEqual((r.complete, r.issues), (True, []))

    @rule(R.CA_CORP_12)
    def test_one_ratio_nine_days_apart(self):
        """TJ-6310: one 3-for-2 whose second copy is nine days late is two
        splits in the books (a gain of 106.67, 7.5 units left in each
        account), one on the other reading."""
        r = run_books(LATE)
        self.assertEqual((r.code, r.gain, r.pool), (0, 106.67, [(Q, 15.0)]))
        self.assertEqual(r.held, {"aaa": [(Q, 7.5)], "bbb": [(Q, 7.5)]})
        self.assertIn(
            "  warning: ZZQ.TO: split rows of 2025-02-03 (aaa x1.5) and 2025-02-12 (bbb x1.5): "
            "booked as 2 splits, may be 1\n"
            "    Booked (CA-CORP-12: a row more than 7 days after is another split): aaa 22.5, "
            "bbb 22.5 at the close of 2025-02-12.\n"
            "    The other reading (1 split on 2025-02-03, bbb's row booked late): aaa 15, "
            "bbb 15.\n"
            f"    {_wrong('2025-02-12')}\n", r.out)
        (adv,) = _said(r)
        self.assertEqual(adv["fix"], (
            "check the broker's statement for the units after each split (each account's "
            "shares at the close of 2025-02-12); no line is offered for it (docs/limits.md, "
            "Splits)"))

    @rule(R.CA_CORP_12)
    def test_no_line_to_write_is_offered(self):
        """No finding offers a `.tt` line, in the captured console, with
        `--details` at a terminal or in `--json`: each ends sending the
        person to the broker's statement."""
        for files in (TWO_RATIOS, TWO_DAYS, LATE, RENAMED, OTHER_ROWS):
            r = run_books(files, then=[("run", "--no-input", "--details")],
                          env={"TAXJSON_WIDTH": "117"})
            c = run_books(files)
            text = r.out + r.err + r.then[0][2] + c.out + c.err
            self.assertNotRegex(text, r"SPLIT 20\d\d-|\.tt file|add this line")
            self.assertEqual(c.out.count(CHECK), 1, c.out)
            self.assertIn(CHECK, r.then[0][1])
            for adv in _said(c):
                self.assertNotIn("line", adv)
                self.assertIn("no line is offered for it", adv["fix"])

    @rule(R.CA_CORP_12)
    def test_the_counts_are_the_warned_accounts_own(self):
        """The splits counted are those that scale the units printed: two
        only the registered account reports scale no taxable share in
        Canada, so not "booked as 4" (the review's r202_0041): fewer
        splits, fewer units, as the figures say."""
        r = run_books(COUNTED, accounts={"aaa": "taxable", "x": "taxable",
                                         "fhsa": "sheltered"})
        self.assertEqual(r.code, 0)
        self.assertIn("(fhsa x1.25): booked as 2 splits, may be 3\n"
                      "    Booked (CA-CORP-12: a row more than 7 days after is another split): "
                      "aaa 46.875, x 46.875 at the close of 2025-04-23.\n"
                      "    The other reading (3 splits, ", r.out)
        (adv,) = _said(r)
        self.assertEqual((adv["booked"], adv["other"]),
                         ({"aaa": 46.875, "x": 46.875}, {"aaa": 58.59375, "x": 58.59375}))
        (f,) = r.state["passes"]["blend"]["readings"]
        self.assertTrue(f["short"].startswith(
            "ZZU.TO: booked as 2 splits, may be 3: 93.75 units held, 117.1875 if 3"), f["short"])

    @rule(R.CA_CORP_12)
    def test_the_default_line_keeps_its_command_at_a_terminal(self):
        """At a terminal's width where the figures do not fit, the default
        line drops them, never the command it names; where they fit it
        keeps them."""
        for width, want in (("100", f"Warning: {L}: booked as 2 splits, may be 1 — "
                                    "tjs run --details"),
                            ("160", f"Warning: {L}: booked as 2 splits, may be 1: 7770 units "
                                    "held, 5200 if 1 — tjs run --details")):
            with self.subTest(width=width):
                r = run_books(WIDE, env={"TAXJSON_WIDTH": width})
                self.assertEqual(r.code, 0)
                got = [x for x in r.out.split("\n") if x.startswith(f"Warning: {L}: booked")]
                self.assertEqual(got, [want])

    @rule(R.CA_CORP_12)
    def test_copies_either_side_of_a_ticker_change(self):
        """TJ-6311: aaa's 2-for-1 under the old ticker and bbb's under the new
        are two splits in the books (a gain of 140.00), one on the other
        reading."""
        r = run_books(RENAMED)
        self.assertEqual((r.code, r.gain, r.pool), (0, 140.0, [(Z, 40.0)]))
        self.assertIn(
            "  warning: ZZR.TO: split rows of 2025-02-03 (aaa x2, as ZZQ.TO) and 2025-02-10 "
            "(bbb x2): booked as 2 splits, may be 1\n"
            "    Booked (CA-CORP-12: a row after a ticker change is another split): aaa 40, "
            "bbb 40 at the close of 2025-02-10.\n"
            "    The other reading (1 split): aaa 20, bbb 20.\n"
            f"    {_wrong('2025-02-10', Z)}\n", r.out)
        (adv,) = _said(r)
        self.assertEqual((adv["booked"], adv["other"]),
                         ({"aaa": 40.0, "bbb": 40.0}, {"aaa": 20.0, "bbb": 20.0}))

    @rule(R.CA_CORP_12)
    def test_as_many_splits_of_other_rows(self):
        """Both readings count two splits, of other rows: the books join
        aaa's first row with bbb's (one ratio within 7 days) and keep aaa's
        second apart; the other reading joins the two rows of 2025-02-13.
        aaa's units differ by what it sells more than it holds; the books'
        figures (a gain of 431.09, the short and its readiness issue) are
        as before."""
        r = run_books(OTHER_ROWS)
        self.assertEqual((r.code, r.gain, r.pool), (0, 431.09, [(Q, -0.0258)]))
        head = ("ZZQ.TO: split rows of 2025-02-10 (aaa x1.333333) and 2025-02-13 (aaa "
                "x1.333333, bbb x1.333): booked as 2 splits, may be 2 splits of other rows")
        self.assertIn(
            f"  warning: {head}\n"
            "    Booked (CA-CORP-12: rows at one ratio within 7 days are one split): "
            "2025-02-10 (aaa) and 2025-02-13 (bbb): aaa 108.4173 at the close of 2025-02-13.\n"
            "    The other reading: 2025-02-10 (aaa) and 2025-02-13 (aaa, bbb): aaa 108.4444.\n"
            "    As booked, aaa sells 0.0271 more than it holds on 2025-02-17.\n"
            f"    {_wrong('2025-02-13')}\n", r.out)
        self.assertEqual(r.summary, [{"symbol": Q, "text": head}])
        (adv,) = _said(r)
        self.assertEqual((adv["booked"], adv["other"]),
                         ({"aaa": 108.417306}, {"aaa": 108.44439}))
        self.assertEqual((r.complete, kinds(r.issues)), (False, ["no-purchase"]))

    @rule(R.CA_CORP_12)
    def test_the_conditional_never_says_the_figures_are_wrong(self):
        """Every finding's text says what is wrong only if the statement shows
        the other reading."""
        for files in (TWO_RATIOS, TWO_DAYS, LATE, RENAMED, OTHER_ROWS):
            r = run_books(files)
            text = r.out + r.err + "".join(a["detail"] + a["fix"] for a in r.advisories)
            found = list(re.finditer(r"the figures filed for ZZ[QR]\.TO are wrong", text))
            self.assertTrue(found)
            for m in found:
                self.assertRegex(text[:m.start()], r"If the statements show the second figures "
                                                   r"at the close of \d{4}-\d\d-\d\d, $")


class TestNothingSaid(unittest.TestCase):
    """Rows both readings count alike, and the shapes this build leaves
    unsaid."""

    @rule(R.CA_CORP_12)
    def test_one_split_two_brokers_report_alike(self):
        r = run_books({"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
                       + _buy("2025-03-03", -20, 8),
                       "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-05", 2)
                       + _buy("2025-03-03", -20, 8)})
        self.assertEqual((r.code, r.gain, r.pool), (0, 120.0, []))
        # (nothing to say: no state, no summary key)
        self.assertEqual((r.state, r.summary, _said(r)), (None, "absent", []))

    @rule(R.CA_CORP_12)
    def test_one_accounts_two_rows_at_one_ratio_are_not_said(self):
        """TJ-6308 (1): one account's two 1-for-2 rows two days apart, which
        the books count as one split (a gain of 300.00) and the other reading
        as two, are not said (provisional: owner question, TJ-6356)."""
        r = run_books({"aaa/a.tt": _buy("2025-01-07", 40) + _split("2025-02-03", 0.5)
                       + _split("2025-02-05", 0.5) + _buy("2025-03-03", -10, 50)})
        self.assertEqual((r.code, r.gain, r.pool), (0, 300.0, [(Q, 10.0)]))
        self.assertEqual((r.summary, _said(r)), ("absent", []))
        self.assertNotIn("split rows of", r.out + r.err)

    @rule(R.CA_CORP_12)
    def test_a_registered_copy_before_the_taxable_one_is_not_said(self):
        """A registered account's copy two days before the taxable one's, and
        a sale between them: both readings count one split, on the first
        copy's day; nothing said."""
        r = run_books({"tfs/t.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2),
                       "aaa/a.tt": _buy("2025-01-09", 10) + _buy("2025-02-04", -5, 12)
                       + _split("2025-02-05", 2) + _buy("2025-03-03", -10, 8)},
                      accounts={"tfs": "sheltered", "aaa": "taxable"})
        self.assertEqual(r.code, 0)
        self.assertIsNone(r.state)
        self.assertNotIn("split rows of", r.out + r.err)

    @rule(R.CA_CORP_12)
    def test_an_account_with_no_copy_is_not_said(self):
        """TJ-6309: what the broker of an account with no copy delivered is
        not in this build (provisional: owner question, TJ-6356): nothing said, the
        books' gain of 78.75."""
        r = run_books({"bbb/b.tt": _buy("2025-01-07", 5) + _split("2025-02-10", 1.6),
                       "aaa/a.tt": _buy("2025-01-08", 30) + _buy("2025-03-03", -45, 8)})
        self.assertEqual((r.code, r.gain), (0, 78.75))
        self.assertEqual((r.summary, _said(r)), ("absent", []))


class TestARegisteredAccountsUnits(unittest.TestCase):
    """A difference in a registered account's units only, which can move a
    superficial-loss count: in `tjs run --details`, the captured console and
    `--json` only, never the default view or the closing block
    (provisional: owner question, TJ-6356)."""

    FILES = {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
             + _buy("2025-03-03", -20, 8),
             "tfs/t.tt": _buy("2025-01-09", 10) + _split("2025-02-12", 2)}
    ACCOUNTS = {"aaa": "taxable", "tfs": "sheltered"}
    HEAD = ("ZZQ.TO: split rows of 2025-02-03 (aaa x2) and 2025-02-12 (tfs x2): booked as 2 "
            "splits, may be 1")

    @rule(R.CA_CORP_12)
    def test_said_in_the_details_and_json(self):
        r = run_books(self.FILES, accounts=self.ACCOUNTS,
                      then=[("run", "--no-input", "--details")])
        self.assertEqual((r.code, r.gain), (0, 60.0))
        self.assertIn(
            f"  warning: {self.HEAD}\n"
            "    Booked (CA-CORP-12: a row more than 7 days after is another split): tfs 40 "
            "at the close of 2025-02-12.\n"
            "    The other reading (1 split on 2025-02-03, tfs's row booked late): tfs 20.\n"
            "    If the statements show the second figures at the close of 2025-02-12, a "
            f"superficial-loss count of ZZQ.TO that reads tfs's shares is wrong. {CHECK}\n",
            r.out)
        self.assertIn(self.HEAD, r.then[0][1])
        (adv,) = _said(r)
        self.assertEqual((adv["taxable"], adv["booked"], adv["other"]),
                         (False, {"tfs": 40.0}, {"tfs": 20.0}))
        # Not a closing line: the summary names a taxable account's alone.
        self.assertEqual(r.summary, "absent")
        self.assertNotIn(f"Warning: {self.HEAD}", r.out)
        self.assertEqual((r.complete, r.issues), (True, []))

    @rule(R.CA_CORP_12)
    def test_not_in_the_default_view(self):
        """At a terminal's width the default view says nothing of it, and
        `--details` there says it whole."""
        r = run_books(self.FILES, accounts=self.ACCOUNTS, env={"TAXJSON_WIDTH": "100"},
                      then=[("run", "--no-input", "--details")])
        self.assertEqual(r.code, 0)
        for text in ("booked as 2 splits", "split rows", "one of two readings"):
            self.assertNotIn(text, r.out + r.err)
        self.assertIn(self.HEAD, r.then[0][1])


class TestNotComparedAndMore(unittest.TestCase):

    @rule(R.CA_CORP_12)
    def test_books_the_check_cannot_read_back_are_not_compared(self):
        """Where the pass's pool is not what the check's walk of the booked
        splits counts, nothing of the other reading is said: one line that the
        splits were not compared."""
        from taxjson.lib import split_readings as SR
        real = SR.recorded_units

        def off(*a, **k):
            return {sec: {acct: u + 5 for acct, u in by.items()}
                    for sec, by in real(*a, **k).items()}
        with mock.patch.object(SR, "recorded_units", off):
            r = run_books(TWO_RATIOS)
        self.assertEqual((r.code, r.gain), (0, 181.77))
        self.assertIn("  warning: ZZQ.TO: splits not compared with the other reading (run "
                      "holds 30.7, check counts 25.7) — tjs splits\n", r.out)
        self.assertNotIn("split rows of", r.out)
        (adv,) = _said(r)
        self.assertEqual((adv["compared"], adv["fix"]), (False, SR.NOT_COMPARED_FIX))
        self.assertEqual(r.summary, "absent")
        # (a terminal's default view and its closing block say nothing of it, and
        # --details says it: the final review's P2-2)
        from _support.cli_inproc import inproc_let_go
        env = {"TAXJSON_WIDTH": "100"}
        got = []
        with mock.patch.object(SR, "recorded_units", off):
            t = run_books(TWO_RATIOS, env=env, keep=lambda root: got.append(
                inproc_let_go(root, "run", "--no-input", "--details", env=env)))
        self.assertNotIn("not compared", t.out + t.err)
        self.assertNotIn("booked on one of two readings", t.out + t.err)
        self.assertEqual([a["compared"] for a in _said(t)], [False])
        # (--details wraps it at the width)
        self.assertIn("Warning: ZZQ.TO: splits not compared with the other reading (run holds "
                      "30.7, check counts 25.7) — tjs splits", " ".join(got[0][1].split()))

    @rule(R.CA_CORP_12)
    def test_an_opening_at_an_unknown_cost_is_counted(self):
        """aaa's units an `OPENING ... cost=unknown` line holds (in no
        book's rows): the check counts them, and compares (the review's
        g404_0001: "not compared", a negative count)."""
        r = run_books(OPENED)
        self.assertEqual(r.code, 0)
        self.assertNotIn("not compared", r.out + r.err)
        self.assertIn("    The other reading (1 split, each account at its own row's ratio): "
                      "aaa 37, bbb 15.\n", r.out)
        (adv,) = _said(r)
        self.assertEqual((adv["compared"], adv["booked"], adv["other"]),
                         (True, {"aaa": 55.5, "bbb": 22.2}, {"aaa": 37.0, "bbb": 15.0}))

    @rule(R.CA_CORP_12)
    def test_nothing_where_both_readings_book_one_split(self):
        """Two copies of one split on one day at two clock times, a trade
        that day read at its own account's copy's time (the pool's 60): the
        check's walk counts 54, but both readings book the one split, so
        nothing is compared and nothing said."""
        files = {"aaa/a.tt": _buy("2024-10-01", 12)
                 + "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n"
                 + "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n",
                 "bbb/b.tt": _buy("2024-10-01", 12) + _split("2025-02-03", 2)}
        r = run_books(files)
        self.assertEqual((r.code, r.pool), (0, [(Q, 60.0)]))
        self.assertNotIn("not compared", r.out + r.err)
        self.assertEqual((r.state, r.summary, _said(r)), (None, "absent", []))

    @rule(R.CA_CORP_12)
    def test_past_the_first_findings_one_line(self):
        """Four securities: the first three said whole in the captured
        console, one line for the rest; at a terminal's width, two, as the
        console folds a kind past two."""
        files = {"aaa/a.tt": "", "bbb/b.tt": ""}
        for sym in ("ZZA.TO", "ZZB.TO", "ZZC.TO", "ZZD.TO"):
            files["aaa/a.tt"] += (_buy("2025-01-07", 25, sym=sym)
                                  + _split("2025-02-03", 1.48, sym, sym))
            files["bbb/b.tt"] += (_buy("2025-01-09", 10, sym=sym)
                                  + _split("2025-02-03", 1.5, sym, sym))
        r = run_books(files)
        self.assertEqual(r.code, 0)
        self.assertEqual(r.out.count("  warning: ZZ"), 3)
        self.assertIn("  warning: 1 more security's splits booked on one of two readings — "
                      "tjs run --details\n", r.out)
        self.assertEqual(len(_said(r)), 4)
        self.assertEqual([i["symbol"] for i in r.summary],
                         ["ZZA.TO", "ZZB.TO", "ZZC.TO", "ZZD.TO"])
        w = run_books(files, env={"TAXJSON_WIDTH": "120"})
        self.assertIn("Warning: ZZA.TO: booked as 2 splits, may be 1: 77.7 units held, 52 if 1 "
                      "— tjs run --details\n", w.out)
        self.assertEqual(w.out.count(": booked as 2 splits, may be 1: "), 2)
        self.assertIn("Warning: 2 more securities' splits booked on one of two readings — "
                      "tjs run --details", w.out)
        self.assertIn("Warning: splits of 4 securities booked on one of two readings (ZZA.TO, "
                      "ZZB.TO, 2 more) — tjs run --details", w.out)
        self.assertEqual(kinds(w.issues), [])


if __name__ == "__main__":
    unittest.main()
