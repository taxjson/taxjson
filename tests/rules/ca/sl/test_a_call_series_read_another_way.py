"""A superficial loss whose call series CA-SL-08 can read another way than the
denial pass books it (engine/ca/call_reading, backlog TJ-6246, TJ-6298): the
pass books every call row at its own size and date and each account's rows
where they are, and that stays the figure filed. Beside it the engine reads a
series some account had open through a split, merger or rename as one series
(each contract delivering what its first one does), a call bought under a
root renamed away as the same contracts under the broker's old text, and a
move of calls between your accounts as carrying its contracts; where that
reading gives the loss another denial, another part lost for good or another
replacement, one Warning per loss sale says both figures and what settles it.
Said by the pass whose denial is filed (the pass across the accounts), after
the solve; a fault in the check never stops or changes the run.

Made-up tickers, accounts and amounts.
"""
import io
import json
import unittest
from contextlib import redirect_stderr
from unittest import mock

from tax_rules import rule, rule_absent
from taxjson.rules import ids as R

C_OLD, R_NEW = "ZZQ250620C00010000.TO", "ZZR250620C00010000.TO"
HEAD = "warning: ATTENTION: [end of run] call series: "
BOOK = {"margin": 0, "cash": 0, "rrsp": 1, "tfsa": 1, "spouse": 2}
# Shapes A and B's last settle line (TJ-6327).
KEPT = "Contracts kept as they were: that reading denies the second figure; no line is offered for it."


def _rows(text):
    """Rows of `account date symbol qty [px=N] [act=SPLIT|TRANSFER] [new=SYM]
    [mult=N]`, as (taxable, sheltered, affiliated) lists; a TRANSFER is a move
    between your own accounts; `mult`: an option row's shares a contract."""
    from taxjson.model.transaction import TaxTransaction
    out = ([], [], [])
    for i, ln in enumerate(x for x in text.strip().splitlines() if x.strip()):
        acct, day, sym, qty, *rest = ln.split()
        kw = dict(x.split("=", 1) for x in rest)
        act, px = kw.get("act", "BUYSELL"), float(kw.get("px", 1.0))
        if act == "SPLIT":
            tx = TaxTransaction(action="SPLIT", date=day, date_settle=day, time="09:00:00", symbol=sym,
                                symbol_new=kw.get("new") or sym, quantity=float(qty), account=acct,
                                currency="CAD")
        else:
            size = float(kw.get("mult", 100.0 if len(sym) > 12 else 1.0))
            tx = TaxTransaction(action=act, date=day, date_settle=day, time=f"10:{i // 60:02d}:{i % 60:02d}",
                                symbol=sym, account=acct, currency="CAD", quantity=float(qty), price=px,
                                net_amount=abs(float(qty)) * px * size,
                                **({"type": "own_account_move"} if act == "TRANSFER" else {}),
                                **({"multiplier": size} if "mult" in kw else {}))
        out[BOOK[acct]].append(tx)
    return out


def _run(text, renames=(), **kw):
    """The Canadian engine on the book `text` as the pass across the accounts
    (the one filed) runs it: the result and its stderr. `renames`: .tt lines
    `RENAME <date> OLD NEW late=fold`, each with the account whose .tt holds
    it, booked as the run books them (lib/dated_events, lib/renames)."""
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.lib import once
    tax, shel, aff = _rows(text)
    if renames:
        from taxjson.lib.dated_events import resolve_renames
        from taxjson.lib.rename_decl import KIND_SECURITIES, DatedRename
        from taxjson.lib.renames import apply_dated_renames
        drs = []
        for acct, line in renames:
            _kw, day, old, new, late = line.split()
            drs.append(DatedRename(old, new, day, late.split("=")[1], f"inputs/{acct}/x.tt:1", line, "tt",
                                   account=acct, kind=KIND_SECURITIES))
        events, _notes, problems = resolve_renames(drs, [])
        assert not problems, problems
        rows = apply_dated_renames(sorted(tax + shel + aff, key=lambda t: (t.date, t.time)), events,
                                   stream=io.StringIO(), kind=KIND_SECURITIES, country="canada")
        tax, shel, aff = ([t for t in rows if BOOK[t.account] == i] for i in range(3))
    err = io.StringIO()
    with once.own_process(), redirect_stderr(err):
        r = CanadaTaxRules().compute_gains(tax, sheltered_transactions=shel or None,
                                           affiliated_transactions=aff or None,
                                           **{"across_accounts": True, **kw})
    return r, err.getvalue()


def _said(err):
    """The call-series Warnings of a run's stderr, each whole."""
    out, on = [], False
    for ln in err.splitlines():
        if ln.startswith(HEAD):
            out.append([ln[len(HEAD):]])
            on = True
        elif on and ln.startswith("  "):
            out[-1].append(ln[2:])
        else:
            on = False
    return ["\n".join(w) for w in out]


def _rest(err):
    """A run's stderr less its call-series Warnings."""
    out, on = [], False
    for ln in err.splitlines():
        if ln.startswith(HEAD):
            on = True
        elif not (on and ln.startswith("  ")):
            on = False
            out.append(ln)
    return out


def _figures(r):
    """(units denied, amount denied, the part lost for good)."""
    ws = r["wash_sales"]
    return (round(sum(w["disallowed_qty"] for w in ws), 6),
            round(float(sum(w["disallowed_amount"] for w in ws)), 2),
            round(sum(float(t.get("permanently_disallowed") or 0) for t in r["transactions"]), 2))


def _doc(r):
    return json.dumps(r, sort_keys=True, default=str)


# A ticker change one for one on 2025-02-04; 200 ZZR.TO sold at a loss of 1,000.00 on 02-10 (window 01-11..03-12).  # pii-ok (the test's made-up figures)
SH_F = """margin 2024-10-01 ZZQ.TO 400 px=10
margin 2025-02-04 ZZQ.TO 1 act=SPLIT new=ZZR.TO
margin 2025-02-10 ZZR.TO -200 px=5
"""
# The RRSP holds 1 call of the old text from 01-03 and buys 1 more under it on 02-12, both held; no row renames it.
NOROW = SH_F + f"""tfsa 2025-01-03 {C_OLD} 1
rrsp 2025-01-03 {C_OLD} 1
rrsp 2025-02-12 {C_OLD} 1
"""
# The same, the TFSA's contract renamed by its own SPLIT row on 02-05: the RRSP's purchase names a root renamed away.
RENAMED = SH_F + f"""tfsa 2025-01-03 {C_OLD} 1
rrsp 2025-01-03 {C_OLD} 1
tfsa 2025-02-05 {C_OLD} 1 act=SPLIT new={R_NEW}
rrsp 2025-02-12 {C_OLD} 1
"""
# 500 ZZQ.TO sold 03-05 at a loss of 4,000.00 (window 02-03..04-04); a ticker change on 03-13, the TFSA's contract  # pii-ok (the test's made-up figures)
# (from 01-21) renamed by its own SPLIT row that day; cash writes 1 on 02-18.
SH_X = f"""margin 2024-08-15 ZZQ.TO 2000 px=10
tfsa 2025-01-21 {C_OLD} 1
margin 2025-03-05 ZZQ.TO -500 px=2
margin 2025-03-13 ZZQ.TO 1 act=SPLIT new=ZZR.TO
tfsa 2025-03-13 {C_OLD} 1 act=SPLIT new={R_NEW}
cash 2025-02-18 {C_OLD} -1
"""
# ... buys it back under the old text on 03-24 and 1 under the new text on 03-30, held: 100 units booked.
KEPT_ALLOWED = SH_X + f"""cash 2025-03-24 {C_OLD} 1
cash 2025-03-30 {R_NEW} 1
"""
# ... buys it back under the new text on 03-24 and 1 more on 03-30, held: 200 units booked.
KEPT_FEWER = SH_X + f"""cash 2025-03-24 {R_NEW} 1
cash 2025-03-30 {R_NEW} 1
"""
# ... buys 1 more under the old text on 03-16 and sells 1 under the new text on 04-01: 100 units booked.
RENAMED_MORE = f"""margin 2024-08-15 ZZQ.TO 2000 px=10
tfsa 2025-01-21 {C_OLD} 1
margin 2025-03-05 ZZQ.TO -500 px=2
margin 2025-03-13 ZZQ.TO 1 act=SPLIT new=ZZR.TO
tfsa 2025-03-13 {C_OLD} 1 act=SPLIT new={R_NEW}
cash 2025-02-24 {C_OLD} 1
cash 2025-03-16 {C_OLD} 1
cash 2025-04-01 {R_NEW} -1
"""
# A 3:2 split on 03-13, the spouse's own SPLIT row renames the series (its contract from 01-21); margin buys 4 on
# 03-04 and sells 2 under the new text on 03-21; the RRSP buys 2 under the new text on 03-26, held.
C_NEW = "ZZQ1250620C00010000.TO"
LOST = f"""margin 2024-08-15 ZZQ.TO 2000 px=10
spouse 2025-01-21 {C_OLD} 1
margin 2025-03-03 ZZQ.TO -2000 px=2
margin 2025-03-04 {C_OLD} 4
margin 2025-03-13 ZZQ.TO 1.5 act=SPLIT new=ZZQ.TO
spouse 2025-03-13 {C_OLD} 1 act=SPLIT new={C_NEW}
margin 2025-03-21 {C_NEW} -2
rrsp 2025-03-26 {C_NEW} 2
"""
# 300 ZZQ.TO sold at a loss of 1,800.00 on 03-03 (window 02-01..04-02); the TFSA buys 1 call on 03-10 and moves it to  # pii-ok (the test's made-up figures)
# the RRSP on 03-27, held there.
MOVED = f"""margin 2024-10-01 ZZQ.TO 300 px=10
margin 2025-03-03 ZZQ.TO -300 px=4
tfsa 2025-03-10 {C_OLD} 1 px=2
tfsa 2025-03-27 {C_OLD} -1 act=TRANSFER
rrsp 2025-03-27 {C_OLD} 1 act=TRANSFER
"""
# The same call bought before the window: no reading counts it.
MOVED_OLD = MOVED.replace("tfsa 2025-03-10", "tfsa 2024-12-10")
# A 2:1 split on 02-04; 600 ZZQ.TO sold at a loss of 1,800.00 on 02-10; the RRSP's call from 2024-12-02 is open  # pii-ok (the test's made-up figures)
# through it and it buys 1 more on 02-12, both held.
SPLIT2 = f"""margin 2024-10-01 ZZQ.TO 300 px=10
margin 2025-02-04 ZZQ.TO 2 act=SPLIT new=ZZQ.TO
margin 2025-02-10 ZZQ.TO -600 px=2
rrsp 2024-12-02 {C_OLD} 1 px=2
rrsp 2025-02-12 {C_OLD} 1 px=2
"""
# KEPT_FEWER and margin's call of the old text from 01-05, held: the taxable holder holds 2 at day 30.
KEPT_COVER = SH_X + f"""margin 2025-01-05 {C_OLD} 1
cash 2025-03-24 {R_NEW} 1
cash 2025-03-30 {R_NEW} 1
"""
# NOROW and margin's 200 ZZR.TO bought back on 02-15, held: they take the 200 units either way.
EXTRA = NOROW + "margin 2025-02-15 ZZR.TO 200 px=5\n"
# 300 ZZQ.TO sold 03-03 at a loss of 2,400.00; a ticker change at 1.04 on 03-10. The TFSA's calls: 3 of the  # pii-ok (the test's made-up figures)
# 06-20 text from 02-12, sold 03-08; 1 of the 09-19 text 03-08 to 03-11, through the change, 1 more of it on
# 03-30 and 04-09; 1 call on ZZR.TO 03-15; 3 more of the 06-20 text under the old ticker after the change.
OLD_AFTER = f"""margin 2024-08-15 ZZQ.TO 300 px=20
tfsa 2025-02-12 {C_OLD} 3
margin 2025-03-03 ZZQ.TO -300 px=12
tfsa 2025-03-08 ZZQ250919C00010000.TO 1
tfsa 2025-03-08 {C_OLD} -3
margin 2025-03-10 ZZQ.TO 1.04 act=SPLIT new=ZZR.TO
tfsa 2025-03-11 ZZQ250919C00010000.TO -1
tfsa 2025-03-11 {C_OLD} 1
tfsa 2025-03-15 ZZR250620C00012000.TO 1
tfsa 2025-03-25 {C_OLD} 2
tfsa 2025-03-30 ZZQ250919C00010000.TO 1
tfsa 2025-04-09 ZZQ250919C00010000.TO 1
"""
# What a RENAME line late=fold would reach besides the series: SH_F with the TFSA's call from 01-03, the RRSP's
# bought under the old text on 02-12 and sold under the new one on 02-20 (U1); with 50 ZZQ.TO bought under the old
# ticker on 02-14 in margin (US1); NOROW with those shares (S1).
U1 = SH_F + f"""tfsa 2025-01-03 {C_OLD} 1
rrsp 2025-02-12 {C_OLD} 1
rrsp 2025-02-20 {R_NEW} -1
"""
US1 = U1 + "margin 2025-02-14 ZZQ.TO 50 px=6\n"
S1 = NOROW + "margin 2025-02-14 ZZQ.TO 50 px=6\n"
# No event and no move: a call bought in the window and held.
PLAIN = f"""margin 2024-10-01 ZZQ.TO 300 px=10
margin 2025-03-03 ZZQ.TO -300 px=4
cash 2025-03-10 {C_OLD} 1 px=2
"""


class TestSaidWhereTheUnitsDiffer(unittest.TestCase):
    """Shape A: a series open through an event of its shares, read as one
    series, denies other units than booked."""

    @rule(R.CA_SL_08)
    def test_no_row_restates_the_series(self):
        r, err = _run(NOROW)
        self.assertEqual(_figures(r), (0, 0, 0))
        self.assertEqual(_said(err), [
            "0 units denied as booked, 100 (500.00) read the other way: ZZR.TO loss of 2025-02-10 (margin).\n"
            f"{C_OLD} (rrsp, tfsa) was open on 2025-02-04, when ZZQ.TO became ZZR.TO at 1, and no row restates\n"
            "it.\n"
            "Booked: each call row at its own size and date. Other reading (CA-SL-08): one series through the rename, "
            "each\ncontract delivering what its first one does.\n"
            "Settle it from the option's adjustment notice for 2025-02-04.\n"
            f"{KEPT}\n"
            "`tjs wash-sales --explain` shows the booked units."])

    @rule(R.CA_SL_08)
    def test_no_line_is_offered_for_the_kept_contracts(self):
        # No .tt line is offered for contracts kept as they were (TJ-6327): a
        # RENAME line late=fold reaches every late row under the old ticker,
        # shares too, and books another figure than the second (100): 50 where
        # margin buys 50 shares under the old ticker after the change and the
        # RRSP's late call is sold under the new text before day 30 (US1), 0
        # without the shares (U1), 150 on NOROW with the shares (S1).
        line = [("rrsp", "RENAME 2025-02-04 ZZQ.TO ZZR.TO late=fold")]
        for name, book, folded in (("US1", US1, 50.0), ("U1", U1, 0), ("S1", S1, 150.0)):
            with self.subTest(book=name):
                r, err = _run(book)
                (w,) = _said(err)
                self.assertEqual(_figures(r), (0, 0, 0))
                self.assertTrue(w.startswith("0 units denied as booked, 100 (500.00) read the other way: ZZR.TO "
                                             "loss of 2025-02-10 (margin)."), w)
                self.assertEqual(w.splitlines()[-2:], [KEPT, "`tjs wash-sales --explain` shows the booked units."])
                self.assertNotIn("RENAME", w)
                self.assertEqual(_figures(_run(book, renames=line)[0])[0], folded)
        # Nor beside a move, a call under a root renamed away, an own SPLIT
        # row to another text, an account trading two texts or another size.
        for book in (NOROW + f"cash 2025-02-15 {R_NEW} 1 px=2\ncash 2025-02-20 {R_NEW} -1 act=TRANSFER\n"
                     f"tfsa 2025-02-20 {R_NEW} 1 act=TRANSFER\n",
                     OLD_AFTER.replace("ZZQ.TO 1.04 act=SPLIT", "ZZQ.TO 1 act=SPLIT"),
                     NOROW.replace(f"rrsp 2025-02-12 {C_OLD} 1", "tfsa 2025-02-12 ZZQ1250620C00010000.TO 1")
                     + f"tfsa 2025-02-06 {C_OLD} 1 act=SPLIT new=ZZQ1250620C00010000.TO\n",
                     KEPT_FEWER, KEPT_COVER,
                     NOROW.replace(f"rrsp 2025-02-12 {C_OLD} 1", f"rrsp 2025-02-12 {C_OLD} 1 mult=10")):
            with self.subTest(book=book.strip().splitlines()[-1]):
                (w,) = _said(_run(book)[1])
                self.assertNotIn("RENAME", w)
                self.assertNotIn("no line books", " ".join(w.split()))
                self.assertIn(KEPT if "moved from" not in w else "No line is offered for the second figure;",
                              " ".join(w.split()))

    @rule(R.CA_SL_08)
    def test_its_own_split_row_restates_it(self):
        r, err = _run(KEPT_FEWER)
        self.assertEqual(_figures(r), (200.0, 1600.0, 0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[:3], [
            "200 units denied (1,600.00) as booked, 100 (800.00) read the other way: ZZQ.TO loss of 2025-03-05 "
            "(margin).",
            f"{C_OLD} (cash, tfsa) was open on 2025-03-13, when ZZQ.TO became ZZR.TO at 1, and its own SPLIT",
            "row there restates it."])
        self.assertNotIn("Restated contracts", w[0])
        self.assertTrue(all(len(ln) <= 110 for ln in w[0].splitlines()[1:]), w[0])

    @rule(R.CA_SL_08)
    def test_a_later_loss_of_the_series_gets_its_first_lines(self):
        # Two losses of the series through two events: the explanation and the
        # settle lines once; the later loss its first line and the first event.
        book = (NOROW.replace("ZZR.TO -200 px=5", "ZZR.TO -200 px=2")
                + "margin 2025-02-07 ZZR.TO 2 act=SPLIT new=ZZR.TO\nmargin 2025-02-11 ZZR.TO -100 px=2\n")
        r, err = _run(book)
        self.assertEqual(_figures(r), _figures(_run(book, across_accounts=False)[0]))
        w = _said(err)
        self.assertEqual(len(w), 2, err)
        self.assertIn("when ZZR.TO split 2", w[0])
        self.assertEqual(w[1].splitlines()[1:], w[0].splitlines()[1:3])
        self.assertNotIn("Settle it", w[1])

    @rule(R.CA_SL_08, R.CA_SL_05)
    def test_a_split_the_series_was_open_through(self):
        # Booked: the call bought after the split at its own size, 100 units;
        # read as one series, 200 a contract, as its first one.
        r, err = _run(SPLIT2)
        self.assertEqual(_figures(r), (100.0, 300.0, 300.0))
        w = _said(err)
        self.assertEqual(w[0].splitlines()[:2], [
            "100 units denied (300.00) as booked, 200 (600.00) read the other way: ZZQ.TO loss of 2025-02-10 (margin).",
            f"{C_OLD} (rrsp) was open on 2025-02-04, when ZZQ.TO split 2, and no row restates it."])
        # No line to write, for restated contracts either (TJ-6327).
        self.assertEqual(w[0].splitlines()[-3:], ["Settle it from the option's adjustment notice for 2025-02-04.", KEPT,
                                                  "`tjs wash-sales --explain` shows the booked units."])

    @rule(R.CA_SL_08)
    def test_a_written_contract_covered_under_the_new_text(self):
        # Cash's buy-back under the new text covers its write over the series:
        # it opens nothing read so (margin's older call holds at day 30).
        r, err = _run(KEPT_COVER)
        self.assertEqual(_figures(r), (200.0, 1600.0, 0))
        self.assertEqual(_said(err)[0].splitlines()[0], "200 units denied (1,600.00) as booked, 100 (800.00) read "
                                                        "the other way: ZZQ.TO loss of 2025-03-05 (margin).")

    @rule(R.CA_SL_08)
    def test_a_call_under_the_old_text_after_the_change_is_not_kept(self):
        # Read the other way, the TFSA's calls bought under the old ticker after
        # the change are no call on the renamed shares; the "up to" they would
        # add is the booked units, so it is not said.
        r, err = _run(OLD_AFTER)
        self.assertEqual(_figures(r), (300.0, 2400.0, 2400.0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[0], "300 units denied (2,400.00) as booked, 196.154 (1,569.23) read the "
                                               "other way: ZZQ.TO loss of 2025-03-03 (margin).")
        self.assertNotIn("names ZZQ.TO", w[0])
        self.assertIn(KEPT, w[0])

    @rule(R.CA_SL_08)
    def test_a_sale_of_two_fills(self):
        # One sale (a day's fills, CA-SL-08): its loss over both.
        r, err = _run(NOROW.replace("margin 2025-02-10 ZZR.TO -200 px=5",
                                    "margin 2025-02-10 ZZR.TO -120 px=5\nmargin 2025-02-10 ZZR.TO -80 px=5"))
        self.assertEqual(_figures(r), (0, 0, 0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[0], "0 units denied as booked, 100 (500.00) read the other way: ZZR.TO "
                                               "loss of 2025-02-10 (margin).")


class TestTheLossAllowedReadTheOtherWay(unittest.TestCase):
    """Shape A0: the other reading denies nothing. Said as shape A is, each
    reading's figure and what settles it; no line is offered (provisional:
    owner question, TJ-6332: reading the notice cannot tell which is
    right). A filing position on the sale settles it: nothing said."""

    @rule(R.CA_SL_08)
    def test_no_line_is_offered(self):
        r, err = _run(KEPT_ALLOWED)
        self.assertEqual(_figures(r), (100.0, 800.0, 0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[0], "100 units denied (800.00) as booked, 0 (0.00) read the other way: "
                                               "ZZQ.TO loss of 2025-03-05 (margin).")
        self.assertEqual(w[0].splitlines()[-3:], [
            "Settle it from the option's adjustment notice for 2025-03-13.",
            KEPT,
            "`tjs wash-sales --explain` shows the booked units."])
        self.assertNotIn("ALLOWLOSS", err)

    @rule(R.CA_SL_08, R.CA_SL_18)
    def test_a_filing_position_on_the_sale(self):
        # An ALLOWLOSS line on the sale books no denial whichever way the calls
        # are read: nothing said, the books as the line makes them (TJ-6246).
        ov = {"account": "margin", "date": "2025-03-05", "symbol": "ZZQ.TO", "qty": None, "settled": None,
              "reason": "r", "where": "inputs/margin/x.tt:1", "line": "ALLOWLOSS 2025-03-05 ZZQ.TO"}
        for book in (KEPT_ALLOWED, KEPT_FEWER):
            with self.subTest(book=book.splitlines()[-1]):
                r, err = _run(book, loss_overrides=(ov,))
                self.assertEqual(_figures(r), (0, 0, 0))
                self.assertEqual(_said(err), [])
                r1, e1 = _run(book, loss_overrides=(ov,), across_accounts=False)
                self.assertEqual((_doc(r), _rest(err)), (_doc(r1), e1.splitlines()))


class TestAnotherPartLostForGood(unittest.TestCase):
    """Shape B: the same units denied, another part of them lost for good."""

    @rule(R.CA_SL_08, R.CA_SL_09)
    def test_the_first_line(self):
        r, err = _run(LOST)
        self.assertEqual(_figures(r), (400.0, 3200.0, 0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[0], "400 units denied (3,200.00) either way, lost for good 0.00 as "
                                               "booked, 1,600.00 read the other way: ZZQ.TO loss of 2025-03-03 "
                                               "(margin).")


class TestAnotherReplacement(unittest.TestCase):
    """Shape B: the same units denied; a call only the other reading counts
    backs them too, but no figure differs: the units, the part lost for good
    and each replacement's part are the same both ways, so nothing is said
    (TJ-6325)."""

    @rule(R.CA_SL_08, R.CA_SL_10)
    def test_a_call_only_read_so(self):
        r, err = _run(EXTRA)
        self.assertEqual((_figures(r), _said(err)), ((200.0, 1000.0, 0), []))


class TestACallUnderARootRenamedAway(unittest.TestCase):
    """Shape C (provisional: owner question, TJ-6332): calls bought under a root
    the books renamed away, read as the same contracts: "up to"."""

    @rule(R.CA_SL_08)
    def test_nothing_booked(self):
        r, err = _run(RENAMED)
        self.assertEqual(_figures(r), (0, 0, 0))
        self.assertEqual(_said(err), [
            "0 units denied as booked, up to 100 (500.00) read the other way: ZZR.TO loss of 2025-02-10 (margin).\n"
            f"{C_OLD} (rrsp, bought 2025-02-12) names ZZQ.TO, which became ZZR.TO on 2025-02-04. Booked: no\n"
            "call on ZZR.TO. Other reading (CA-SL-08): the same contracts, still under the broker's old text.\n"
            "Settle it from the broker's statement for those purchases. A series of its own: nothing to add. The "
            "same\ncontracts: no line is offered for them.\n"
            "`tjs wash-sales --explain` shows the booked units."])

    @rule(R.CA_SL_08)
    def test_beside_a_series_kept_through_the_change(self):
        # NOROW and cash's call of another text under the old ticker on 02-12:
        # the series' 100 units read the other way, up to 100 more.
        r, err = _run(NOROW + "cash 2025-02-12 ZZQ250919C00010000.TO 1\n")
        self.assertEqual(_figures(r), (0, 0, 0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[0], "0 units denied as booked, up to 200 (1,000.00) read the other way: "
                                               "ZZR.TO loss of 2025-02-10 (margin).")
        text = " ".join(w[0].splitlines())
        self.assertIn(f"{C_OLD} (rrsp, tfsa) was open on 2025-02-04", text)
        self.assertIn("ZZQ250919C00010000.TO (cash, bought 2025-02-12) names ZZQ.TO, which became ZZR.TO", text)

    @rule(R.CA_SL_08)
    def test_not_where_the_other_reading_denies_every_unit_sold(self):
        r, err = _run(NOROW.replace("ZZR.TO -200 px=5", "ZZR.TO -100 px=5")
                      + "cash 2025-02-12 ZZQ250919C00010000.TO 1\n")
        w = _said(err)
        self.assertEqual(w[0].splitlines()[0], "0 units denied as booked, 100 (500.00) read the other way: ZZR.TO "
                                               "loss of 2025-02-10 (margin).")
        self.assertNotIn("ZZQ250919C00010000.TO", w[0])

    @rule(R.CA_SL_08)
    def test_not_a_booked_call_again(self):
        # Margin's call bought on the day of the change counts as booked; only
        # cash's purchase under the old text adds to the second figure.
        r, err = _run("""margin 2024-08-15 ZZQ.TO 1000 px=20
margin 2025-02-25 ZZQ.TO 0.8 act=SPLIT new=ZZR.TO
margin 2025-02-25 ZZQ250919C00010000.TO 1
margin 2025-03-03 ZZR.TO -320 px=15
cash 2025-03-14 ZZQ250919C00010000.TO 1
""")
        self.assertEqual(_figures(r), (100.0, 1000.0, 0))
        self.assertIn("The same contracts: no line is offered for them.", " ".join(_said(err)[0].split()))
        self.assertEqual(_said(err)[0].splitlines()[:2], [
            "100 units denied (1,000.00) as booked, up to 180 (1,800.00) read the other way: ZZR.TO loss of 2025-03-03 "
            "(margin).",
            "ZZQ250919C00010000.TO (cash, bought 2025-03-14) names ZZQ.TO, which became ZZR.TO on 2025-02-25. Booked: "
            "no"])

    @rule(R.CA_SL_08)
    def test_not_said_of_another_security(self):
        r, err = _run(RENAMED + "margin 2024-10-01 ZZA.TO 100 px=10\nmargin 2025-02-11 ZZA.TO -100 px=5\n")
        self.assertEqual([w.splitlines()[0].split(": ")[1].split(" loss of")[0] for w in _said(err)], ["ZZR.TO"])

    @rule(R.CA_SL_08)
    def test_not_said_where_the_units_sold_are_all_denied(self):
        r, err = _run(RENAMED_MORE.replace("ZZQ.TO -500 px=2", "ZZQ.TO -100 px=2"))
        self.assertEqual((_figures(r), _said(err)), ((100.0, 800.0, 0), []))

    @rule(R.CA_SL_08)
    def test_on_top_of_the_booked_units(self):
        r, err = _run(RENAMED_MORE)
        self.assertEqual(_figures(r), (100.0, 800.0, 0))
        w = _said(err)
        self.assertEqual(len(w), 1, err)
        self.assertEqual(w[0].splitlines()[0], "100 units denied (800.00) as booked, up to 200 (1,600.00) read the "
                                               "other way: ZZQ.TO loss of 2025-03-05 (margin).")


class TestACallMovedBetweenYourAccounts(unittest.TestCase):
    """Shape D (TJ-6298): a move of calls between your accounts carries its
    contracts in the other reading; no event needed."""

    @rule(R.CA_SL_08)
    def test_bought_in_the_window(self):
        r, err = _run(MOVED)
        self.assertEqual(_figures(r), (0, 0, 0))
        self.assertEqual(_said(err), [
            "0 units denied as booked, 100 (600.00) read the other way: ZZQ.TO loss of 2025-03-03 (margin).\n"
            f"{C_OLD} moved from tfsa to rrsp on 2025-03-27, inside the loss's window.\n"
            "Booked: each account's call rows where they are. Other reading (CA-SL-08): a move between your "
            "accounts\ncarries its contracts, as it carries shares, to the account that holds them at day 30.\n"
            "No line is offered for the second figure; `tjs wash-sales --explain` shows the booked units."])

    @rule(R.CA_SL_08)
    def test_bought_before_the_window(self):
        r, err = _run(MOVED_OLD)
        self.assertEqual((_figures(r), _said(err)), ((0, 0, 0), []))


class TestNotSaid(unittest.TestCase):
    """Nothing is said where the readings agree, nor by a pass that is not
    the one filed."""

    @rule(R.CA_SL_08)
    def test_no_event_and_no_move(self):
        r, err = _run(PLAIN)
        self.assertEqual((_figures(r), _said(err)), ((100.0, 600.0, 0), []))

    @rule(R.CA_SL_08)
    def test_the_readings_agree(self):
        # The RRSP in place of cash: nothing denied either way.
        r, err = _run(KEPT_ALLOWED.replace("cash", "rrsp"))
        self.assertEqual((_figures(r), _said(err)), ((0, 0, 0), []))

    @rule(R.CA_SL_08)
    def test_an_accounts_own_pass(self):
        # An account's own pass beside the pass across the accounts, one of
        # several pooled elsewhere, or a registered account's own book.
        for kw in ({"across_accounts": False}, {"pooled_elsewhere": True}, {"registered_book": True}):
            with self.subTest(**kw):
                self.assertEqual(_said(_run(NOROW, **kw)[1]), [])


class TestNettedUnderTheOldText(unittest.TestCase):
    """A write under the old ticker after the change nets the account's
    contracts of the series: both readings give the same, nothing said."""

    @rule(R.CA_SL_08)
    def test_a_write_nets_the_new_texts_purchase(self):
        r, err = _run(f"""margin 2024-10-01 ZZQ.TO 400 px=10
cash 2024-10-01 ZZQ.TO 100 px=10
cash 2025-01-26 ZZQ250919C00012000.TO 2 px=2
margin 2025-02-04 ZZQ.TO 1.05 act=SPLIT new=ZZR.TO
rrsp 2025-02-04 {C_OLD} -1 px=2
margin 2025-02-07 ZZR.TO -200 px=8.57143
rrsp 2025-02-09 {C_OLD} 1 act=SPLIT new={R_NEW}
cash 2025-02-10 ZZQ250919C00012000.TO -1 px=2
rrsp 2025-02-12 {R_NEW} 3 px=2
rrsp 2025-03-07 {R_NEW} -1 px=2
""")
        self.assertEqual((_figures(r), _said(err)), ((201.0, 238.09, 95.24), []))


class TestTheCheckCouldNotRun(unittest.TestCase):
    """Shape E: a fault in the check's own code changes nothing of the run;
    one Warning says it could not run."""

    E = (HEAD + "the check for another reading of your call series could not run (KeyError: \"'ZZQ'\").\n"
         "  The books are the same as without it. Please report it: docs/troubleshooting.md, \"Reporting a bug\".")

    @rule(R.CA_SL_08)
    def test_a_fault_while_it_reads(self):
        from taxjson.engine.ca import call_reading
        for book in (NOROW, LOST, MOVED, PLAIN):
            with self.subTest(book=book.splitlines()[-1]):
                r0, e0 = _run(book)
                with mock.patch.object(call_reading, "_collect", side_effect=KeyError("ZZQ")):
                    r1, e1 = _run(book + "margin 2025-03-11 ZZQ.TO 1 px=4\nmargin 2025-03-12 ZZQ.TO -1 px=3\n"
                                  if book is PLAIN else book)
                    r2, e2 = _run(book)
                self.assertEqual(_doc(r2), _doc(r0))
                self.assertEqual(_rest(e2), _rest(e0))
                self.assertEqual(e2.count(self.E), 1, e2)
                self.assertEqual(_said(e2), [self.E[len(HEAD):].replace("\n  ", "\n")])
                self.assertEqual(e1.count(self.E), 1, e1)        # two losses: said once

    @rule(R.CA_SL_08)
    def test_a_fault_while_it_words_them(self):
        from taxjson.engine.ca import call_reading
        r0, e0 = _run(NOROW)
        with mock.patch.object(call_reading, "_warning", side_effect=KeyError("ZZQ")):
            r1, e1 = _run(NOROW)
        self.assertEqual((_doc(r1), _rest(e1)), (_doc(r0), _rest(e0)))
        self.assertEqual(_said(e1), [self.E[len(HEAD):].replace("\n  ", "\n")])

    @rule(R.CA_SL_08)
    def test_the_fault_on_one_line(self):
        # A fault's message of several lines, one that starts like a marked
        # line, one that names a line to write, and a long one, while it
        # reads or words them: one line, its whitespace collapsed, quoted
        # with no backtick, at most 200 characters in all (TJ-6246).
        from taxjson.engine.ca import call_reading
        fault = ("_Own: \"first warning: ATTENTION: [end of run] call series: 9 units 'GLOBAL ZZQ.TO ZZR.TO' add to "
                 "ticker.map: GLOBAL ZZQ.TO ZZR.TO 'q' / " + "y" * 200)[:199] + '"'
        self.assertEqual(len(fault), 200)
        r0, e0 = _run(NOROW)
        for name in ("_collect", "_warning"):
            with self.subTest(name=name):
                with mock.patch.object(call_reading, name, side_effect=_Own(FAULT_MSG)):
                    r1, e1 = _run(NOROW)
                self.assertEqual((_doc(r1), _rest(e1)), (_doc(r0), _rest(e0)))
                self.assertEqual([ln for ln in e1.splitlines() if ln.startswith(HEAD)],
                                 [f"{HEAD}the check for another reading of your call series could not run ({fault})."])
                self.assertEqual(len(_said(e1)), 1)
                self.assertEqual(_said(e1)[0].splitlines()[1:], [
                    "The books are the same as without it. Please report it: docs/troubleshooting.md, \"Reporting a "
                    "bug\"."])

    @rule(R.CA_SL_08)
    def test_its_advisory_and_sum_line_count_no_loss(self):
        # Shape E's advisory has its own fix, and `tjs sum` says the check
        # could not run, never that a loss has another reading (TJ-6246).
        from taxjson.cli import other_readings as E
        from taxjson.engine.ca import call_reading
        from taxjson.lib import readiness as RD
        self.assertEqual(RD.CALL_SERIES_FAILED, call_reading.CALL_SERIES_FAILED)
        with mock.patch.object(call_reading, "_collect", side_effect=KeyError("ZZQ")):
            _r, err = _run(TWO_ACCOUNTS)
        d = _mirrored(err)
        files = {a: d / f"{a}_gains_wash.json" for a in ("margin", "cash")}
        first = self.E[len(HEAD):].splitlines()[0]
        self.assertEqual(RD.call_series_advisories(files.values()),
                         [(first, "the check could not run; the books are as computed: report it")])
        acts = []
        E._call_series_check(files, False, acts, "tjs sum")
        self.assertEqual(acts, ["! the check for another reading of a call series could not run — tjs sum --details"])
        out = io.StringIO()
        with redirect_stderr(out):
            E._call_series_check(files, True, [], "tjs sum")
        self.assertIn("tjs sum: warning: the check for another reading of a call series could not run",
                      out.getvalue())
        self.assertIn(first, " ".join(out.getvalue().split()))
        self.assertNotIn("superficial loss", out.getvalue())


class _Own(Exception):
    """An error class of the kind taxjson's own are: straight from Exception."""


# A fault's message of several lines, one that starts like a marked line and names lines to write.
FAULT_MSG = ("first\n  warning: ATTENTION: [end of run] call series: 9 units\n\t`GLOBAL ZZQ.TO ZZR.TO` add to "
             "ticker.map: GLOBAL ZZQ.TO ZZR.TO \"q\" \\ " + "y" * 400)


class TestAFaultPartWay(unittest.TestCase):
    """Shape E for a fault part-way through the check, of any class deriving
    from Exception: in its own code, or in the base code it calls (the booked
    allocation), after a first loss was read; and while it words the second
    of two Warnings. The run's figures and lines are the same as without the
    check; one Warning says it could not run (TJ-6246)."""

    TWO = (NOROW.replace("ZZR.TO -200 px=5", "ZZR.TO -100 px=5")
           + "margin 2025-02-11 ZZR.TO -100 px=5\n")

    def _nth(self, real, n):
        calls = []

        def side(*a, **k):
            calls.append(1)
            if len(calls) == n:
                raise _Own("part-way")
            return real(*a, **k)
        return side, calls

    def _check(self, target, name, n, book):
        r0, e0 = _run(book, across_accounts=False)
        side, calls = self._nth(getattr(target, name), n)
        with mock.patch.object(target, name, side_effect=side):
            r1, e1 = _run(book)
        self.assertGreaterEqual(len(calls), n, name)
        self.assertEqual((_doc(r1), _rest(e1)), (_doc(r0), e0.splitlines()))
        self.assertEqual(_said(e1), [
            "the check for another reading of your call series could not run (_Own: \"part-way\").\n"
            "The books are the same as without it. Please report it: docs/troubleshooting.md, \"Reporting a bug\"."])

    @rule(R.CA_SL_08)
    def test_in_its_own_code(self):
        from taxjson.engine.ca import call_reading
        self.assertEqual(len(_said(_run(self.TWO)[1])), 2)
        self._check(call_reading, "_renamed_calls", 2, self.TWO)
        self._check(call_reading, "_kept_reading", 2, self.TWO)

    @rule(R.CA_SL_08)
    def test_in_the_base_code_it_calls(self):
        from taxjson.engine.ca import call_reading
        for name, book in (("_sl_trigger_holder", KEPT_FEWER), ("_sl_trigger_holder", LOST),
                           ("_sl_class_balances", self.TWO)):
            with self.subTest(name=name, book=book.splitlines()[-1]):
                self._check(call_reading, name, 2, book)

    @rule(R.CA_SL_08)
    def test_while_it_words_the_second_warning(self):
        from taxjson.engine.ca import call_reading
        self._check(call_reading, "_loss_figures", 2, self.TWO)


class TestTheFiguresAreTheBase(unittest.TestCase):
    """Each book three ways in one process: as built, with the check doing
    nothing, and with it raising: the same result value for value, the same
    lines but its own, and the run's allocation memos alike on every key."""

    BOOKS = (NOROW, RENAMED, KEPT_ALLOWED, KEPT_FEWER, RENAMED_MORE, LOST, MOVED, MOVED_OLD, PLAIN, US1, U1, S1)

    def _three(self, book):
        from taxjson.engine.ca import call_reading, taxrules
        runs = []
        real = taxrules._ca_solve

        def keep(*, run):
            runs.append(run)
            return real(run=run)
        out = []
        for how in ("built", "noop", "raise"):
            patches = [mock.patch.object(taxrules, "_ca_solve", side_effect=keep)]
            if how == "noop":
                patches += [mock.patch.object(call_reading.OtherReading, "read", lambda self, **k: None),
                            mock.patch.object(call_reading.OtherReading, "emit", lambda self, run, gains: None)]
            elif how == "raise":
                patches.append(mock.patch.object(call_reading, "_collect", side_effect=ValueError("x")))
            for p in patches:
                p.start()
            try:
                r, err = _run(book)
            finally:
                for p in reversed(patches):
                    p.stop()
            out.append((r, err, runs[-1]))
        return out

    @rule(R.CA_SL_08)
    def test_three_ways(self):
        for book in self.BOOKS:
            with self.subTest(book=book.splitlines()[-1]):
                (r0, e0, run0), (r1, e1, run1), (r2, e2, run2) = self._three(book)
                self.assertEqual(_doc(r0), _doc(r1))
                self.assertEqual(_doc(r2), _doc(r1))
                self.assertEqual(_rest(e0), e1.splitlines())
                self.assertEqual(_rest(e2), e1.splitlines())
                self.assertEqual(_said(e1), [])
                for a, b in zip(self._memos(run0), self._memos(run1)):
                    for k, v in b.items():
                        self.assertEqual(a[k], v, k)

    @staticmethod
    def _memos(run):
        """The allocation's memos: each sale's triggers in order (keyed by the
        sale's fills' moments, its group's object id left out), whether a
        trigger is sold out by day 30."""
        return ({k[1:]: [t.id for t in v] for k, v in (run._sl_idx.ordered or {}).items()},
                dict(run._sl_idx.sold_out or {}))

    @rule(R.CA_SL_08)
    def test_against_the_pass_not_filed(self):
        # Without the keyword (an account's own pass) the engine is the base's.
        for book in self.BOOKS:
            with self.subTest(book=book.splitlines()[-1]):
                r0, e0 = _run(book)
                r1, e1 = _run(book, across_accounts=False)
                self.assertEqual((_doc(r0), _rest(e0)), (_doc(r1), e1.splitlines()))


class TestTheOtherAllocationIsTheBookedLoop(unittest.TestCase):
    """`call_reading._takes` is `denial._sl_sale_alloc`'s allocation loop: on
    the booked state it gives the booked takes."""

    # A rest at or under the pool's zero to the last one taken (TJ-5997).
    DUST = ("""margin 2024-10-01 ZZQ.TO 100 px=10
margin 2025-03-03 ZZQ.TO -100.0000004 px=4
margin 2025-03-10 ZZQ.TO 50 px=4
cash 2025-03-11 ZZQ.TO 50 px=4
""", """margin 2024-10-01 ZZQ.TO 100 px=10
margin 2025-03-03 ZZQ.TO -100 px=4
margin 2025-03-10 ZZQ.TO 50 px=4
rrsp 2025-03-11 ZZQ.TO 49.9999996 px=4
""", """margin 2024-08-15 ZZQ.TO 500 px=20
tfsa 2025-01-15 ZZQ250919C00010000.TO 1
tfsa 2025-01-29 ZZQ250919C00010000.TO -1
spouse 2025-01-30 ZZQ250919C00010000.TO 1
margin 2025-03-03 ZZQ.TO -500 px=12
margin 2025-03-04 ZZQ250919C00010000.TO -1
tfsa 2025-03-12 ZZQ250919C00010000.TO 1
margin 2025-03-13 ZZQ.TO 1.5 act=SPLIT
tfsa 2025-03-21 ZZQ250919C00010000.TO 3
spouse 2025-04-08 ZZQ250919C00010000.TO 1
""")

    @rule(R.CA_SL_08, R.CA_SL_10)
    def test_on_the_booked_state(self):
        from taxjson.engine.ca import call_reading as CR
        from taxjson.engine.ca import denial as D
        from taxjson.engine.ca.run_helpers import _sl_opening_qty, _sl_pkey
        from taxjson.lib.pool_eps import pool_qty_eps
        seen = []
        real = D._sl_allocate

        def check(*, held, pas, rec, run):
            last = pas._disp_last.get(pas._disp_of.get(id(rec.tx), id(rec.tx)), rec.tx)
            pkey = _sl_pkey(run, pas._pos, last)
            got = D._sl_sale_alloc(held=held, loss_pkey=pkey, pas=pas, rec=rec, run=run)
            ordered = run._sl_idx.ordered[(rec._gid, _sl_pkey(run, pas._pos, rec.tx)[0], pkey[0])]
            sold = pas._grp_units.get(rec._gid, rec.loss["qty"])

            def per(t):
                h, _hh, u = D._sl_trigger_holder(t, pas=pas, rec=rec, run=run)
                return u, h
            alt = CR._takes(ordered, sold, held._held_h, held.held_substituted, per,
                            lambda t: (D._sl_avail_native(t, pas=pas, rec=rec), _sl_opening_qty(pas, t)),
                            zero=pool_qty_eps(rec.tx.symbol, sold))
            seen.append(([(t.id, n) for t, n in got], [(t.id, n) for t, n in alt]))
            return real(held=held, pas=pas, rec=rec, run=run)
        with mock.patch.object(D, "_sl_allocate", side_effect=check):
            for book in (NOROW, KEPT_FEWER, LOST, PLAIN, RENAMED_MORE, EXTRA, SPLIT2) + self.DUST:
                _run(book)
        self.assertTrue(any(g for g, _a in seen))
        for got, alt in seen:
            self.assertEqual(alt, got)


class TestTheSizeIsTheBookedOne(unittest.TestCase):
    """The other reading's contract size (`call_reading._quiet_size`, found
    once a text in the run) is the booked count's (`lib/contract_size`)."""

    @rule(R.CA_SL_08)
    def test_the_same_size(self):
        from taxjson.engine.ca import call_reading as CR
        from taxjson.lib import contract_size, once
        from taxjson.model.transaction import TaxTransaction
        st = CR.OtherReading()
        for sym, mult, basis in ((C_OLD, 0.0, ""), (C_OLD, 10.0, ""), (C_OLD, 10.0, "assumed"),
                                 ("ZZQ1250620C00010000.TO", 50.0, ""), ("./ZZQZ5C100", 0.0, "")):
            t = TaxTransaction(action="BUYSELL", date="2025-01-03", symbol=sym, quantity=1.0, multiplier=mult,
                               **({"contract_size_basis": basis} if basis else {}))
            with self.subTest(sym=sym, mult=mult, basis=basis), once.own_process(), redirect_stderr(io.StringIO()):
                want = contract_size.option_contract_size(t)
                self.assertEqual((CR._quiet_size(t), CR._quiet_size(t, st), CR._quiet_size(t, st)), (want,) * 3)


class TestTheAdvisory(unittest.TestCase):
    """`--json`'s readiness: a `call-series-reading` advisory per loss, read
    from the pass across the accounts' mirror beside each wash file, its fix
    the Warning's settle lines; `complete` as it was."""

    @rule(R.CA_SL_08)
    def test_from_the_mirror(self):
        import os
        from _tmpfiles import private_dir
        from taxjson.lib import readiness as RD
        _r, err = _run(NOROW + "margin 2025-02-11 ZZR.TO -100 px=5\n")
        d = private_dir()
        for acct in ("margin", "cash"):
            with open(os.path.join(d, f"{acct}_blend.diag"), "w") as fh:
                fh.write("note: something else\n" + err)
            open(os.path.join(d, f"{acct}_gains_wash.json"), "w").close()
        found = RD.call_series_advisories([os.path.join(d, f"{a}_gains_wash.json") for a in ("margin", "cash")])
        fix = f"Settle it from the option's adjustment notice for 2025-02-04. {KEPT}"
        self.assertEqual(found, [
            ("0 units denied as booked, 100 (500.00) read the other way: ZZR.TO loss of 2025-02-10 (margin).", fix),
            ("0 units denied as booked, 100 (500.00) read the other way: ZZR.TO loss of 2025-02-11 (margin).", fix)])
        doc = RD.build(call_series=found)
        self.assertTrue(doc["complete"])
        self.assertEqual([a["kind"] for a in doc["advisories"]], ["call-series-reading"] * 2)
        self.assertEqual(RD.CALL_SERIES_LINE, HEAD)
        # A move's (shape D): its own settle line.
        _r, err = _run(MOVED)
        found = RD.call_series_advisories(_mirrored(err, ("margin",)).glob("*_gains_wash.json"))
        self.assertEqual([f for _d, f in found], ["No line is offered for the second figure"])

    @rule(R.CA_SL_08)
    def test_said_on_the_console_without_the_mark(self):
        import os
        from pathlib import Path
        from _tmpfiles import private_dir
        from taxjson.lib.out import END_OF_RUN_MARK
        from taxjson.pipeline import run_state
        from taxjson.pipeline.diagnostics import echo_attention_lines
        _r, err = _run(NOROW)
        p = Path(private_dir()) / ".blend_gains_wash.json"
        with open(str(p) + ".diag", "w") as fh:
            fh.write(err)
        out = io.StringIO()
        with mock.patch.object(run_state, "current", run_state.RunState()), \
                mock.patch("sys.stdout", out):
            echo_attention_lines(p, prefix=END_OF_RUN_MARK + "call series: ", once=True)
            echo_attention_lines(p, prefix=END_OF_RUN_MARK + "call series: ", once=True)
        shown = out.getvalue()
        self.assertEqual(shown.count("read the other way: ZZR.TO loss of 2025-02-10 (margin)."), 1, shown)
        self.assertNotIn(END_OF_RUN_MARK, shown)
        self.assertIn("`tjs wash-sales --explain` shows the booked units.", shown)
        self.assertFalse(os.path.exists(str(p)))


class TestNoLineToWrite(unittest.TestCase):
    """The base's own reader of the lines a .diag offers
    (lib/ticker_map_suggest `from_diag`: `tjs ticker-map --suggest`, the
    checklist's step) finds none in any shape's text, nor in a fault's
    message that names one (TJ-6327)."""

    @rule(R.CA_SL_08)
    def test_no_shape_offers_one(self):
        from pathlib import Path
        from _tmpfiles import private_dir
        from taxjson.engine.ca import call_reading
        from taxjson.lib import ticker_map_suggest as TS
        texts = []
        for book in (NOROW, KEPT_ALLOWED, LOST, RENAMED, MOVED, SPLIT2, KEPT_FEWER, OLD_AFTER, US1):
            texts.append(_run(book)[1])
            self.assertEqual(len(_said(texts[-1])), 1, book)
        for name in ("_collect", "_warning"):
            with mock.patch.object(call_reading, name, side_effect=_Own(FAULT_MSG)):
                texts.append(_run(NOROW)[1])
        self.assertEqual(sum(len(_said(t)) for t in texts), 11)
        root = Path(private_dir())
        (root / "work").mkdir()
        diag = root / "work" / ".blend_gains_wash.json.diag"
        diag.write_text("".join(texts))
        self.assertEqual(TS.from_diag(diag, "work/.blend_gains_wash.json.diag"), [])
        self.assertEqual(TS.gather(root), [])
        # (the reader reads this file: a base message's line is found)
        with open(diag, "a") as fh:
            fh.write("warning: ATTENTION: made-up: add to ticker.map: GLOBAL ZZQ.TO ZZR.TO\n")
        self.assertEqual([x.line for x in TS.from_diag(diag, "work/.blend_gains_wash.json.diag")],
                         ["GLOBAL ZZQ.TO ZZR.TO"])


class TestThePassFiled(unittest.TestCase):
    """`tjs run`'s pass across the accounts asks the engine for the check
    (pipeline/stages `_blend_gains_prepare`: `--pass-across-accounts`); the
    request carries it to Canada's engine alone (lib/pipeline)."""

    @rule(R.CA_SL_08)
    def test_the_run_passes_the_flag(self):
        from pathlib import Path
        from types import SimpleNamespace
        from taxjson.pipeline import stages
        from taxjson.pipeline import stage_table as ST
        ctx = SimpleNamespace(work=Path("/nonexistent/work"), tag="blend", sheltered=None, mh=None,
                              settings=SimpleNamespace(country="canada", year=2025),
                              own=SimpleNamespace(no_wash=False, spot_crypto=False))
        with mock.patch.object(stages, "_mh_prepare"), \
                mock.patch.object(stages, "_tax_date", return_value="2025-12-31"), \
                mock.patch.object(stages, "engine_flags", return_value=[]), \
                mock.patch.object(stages, "timeline_beside", return_value=Path("/nonexistent/t")), \
                mock.patch.object(ST, "output", return_value=Path("/nonexistent/work/.blend_gains_wash.json")), \
                mock.patch.object(ST, "Inst"):
            cmd = stages._blend_gains_prepare(SimpleNamespace(ctx=ctx))
        self.assertEqual(cmd.count("--pass-across-accounts"), 1)

    @rule(R.CA_SL_08)
    @rule_absent(R.CA_SL_08, country="usa")
    def test_the_request_carries_it(self):
        import contextlib
        import sys
        from taxjson.bin import taxjson_gains
        from taxjson.lib import pipeline as PL

        def req(*flags):
            with mock.patch.object(sys, "argv", ["prog", *flags, "book.json"]), \
                    contextlib.redirect_stderr(io.StringIO()):
                return PL.engine_request(taxjson_gains._parse_args())
        on = req("--country", "canada", "--taxable", "--pass-across-accounts")
        self.assertTrue(on.across_accounts)
        self.assertIs(PL.engine_options(on).get("across_accounts"), True)
        self.assertNotIn("across_accounts", PL.engine_options(req("--country", "canada", "--taxable")))
        self.assertNotIn("across_accounts", PL.engine_options(req("--country", "usa", "--taxable",
                                                                  "--pass-across-accounts")))


# Two losses of the series, one in each taxable account.
TWO_ACCOUNTS = NOROW + """cash 2024-10-01 ZZQ.TO 100 px=10
cash 2025-02-04 ZZQ.TO 1 act=SPLIT new=ZZR.TO
cash 2025-02-11 ZZR.TO -100 px=5
"""


def _mirrored(err, accounts=("margin", "cash")):
    """A work/ folder with the pass across the accounts' .diag mirrored beside
    each account (pipeline/stages) and an empty wash file each."""
    from pathlib import Path
    from _tmpfiles import private_dir
    d = Path(private_dir())
    for a in accounts:
        (d / f"{a}_blend.diag").write_text("note: something else\n" + err)
        (d / f"{a}_gains_wash.json").write_text("")
    return d


class TestTheClosingBlock(unittest.TestCase):
    """`tjs run`'s closing block (lib/first_run): the losses' call series
    lines filed under each loss's account; in the one-line list one line for
    them all, naming the command that lists them, which gives way when the
    block's other lines fill it; the full list keeps each (TJ-6328)."""

    def _ws(self):
        from taxjson.lib import first_run as FR
        _r, err = _run(TWO_ACCOUNTS)
        self.assertEqual(len(_said(err)), 2, err)
        return FR.parser_warnings(_mirrored(err), ["margin", "cash"])

    @rule(R.CA_SL_08)
    def test_each_under_its_losss_account(self):
        ws = self._ws()
        self.assertEqual([(w["account"], w["text"].split(": ")[-1]) for w in ws],
                         [("margin", "ZZR.TO loss of 2025-02-10 (margin)."),
                          ("cash", "ZZR.TO loss of 2025-02-11 (cash).")])

    @rule(R.CA_SL_08)
    def test_one_line_in_the_one_line_list(self):
        from taxjson.lib import first_run as FR
        doc = {"parser_warnings": self._ws()}
        self.assertEqual(FR._parser_items(doc, concise=True), [
            ("Warning", "[margin, cash] Call series: 2 superficial losses read another way — `tjs sum --details`")])
        full = FR._parser_items(doc)
        self.assertEqual([k for k, _t in full], ["Warning", "Warning"])
        self.assertTrue(full[0][1].startswith("[margin] Call series: 0 units denied as booked, "), full)
        self.assertTrue(full[1][1].startswith("[cash] Call series: 0 units denied as booked, "), full)

    @rule(R.CA_SL_08)
    def test_it_gives_way_to_the_blocks_own_lines(self):
        from taxjson.lib import first_run as FR
        ours = FR._call_series_concise(self._ws())
        for n in range(1, 8):
            with self.subTest(base_lines=n):
                base = [("Info", f"check {i} — `tjs sanity`") for i in range(n)]
                got = FR._fold(base[:1] + ours + base[1:])
                self.assertEqual([i for i in got if i not in ours], FR._fold(base))
                self.assertEqual(ours[0] in got, n < FR.CONCISE_BUDGET - 1)
                self.assertLessEqual(len(got), FR.CONCISE_BUDGET - 1)


class TestTheSumLine(unittest.TestCase):
    """`tjs sum`'s (and `tjs estimate`'s) one `! ` line for them, and with
    the detail each loss's first line (cli/other_readings `_call_series_check`)."""

    @rule(R.CA_SL_08)
    def test_the_line(self):
        from taxjson.cli import other_readings as E
        _r, err = _run(TWO_ACCOUNTS)
        d = _mirrored(err)
        files = {a: d / f"{a}_gains_wash.json" for a in ("margin", "cash")}
        acts = []
        found = E._call_series_check(files, False, acts, "tjs sum")
        self.assertEqual(len(found), 2)
        self.assertEqual(acts, ["! 2 superficial losses have another reading of a call series — tjs sum --details"])
        for prog in ("tjs sum", "tjs estimate"):     # (both build their model with `build_sum`)
            with self.subTest(prog=prog):
                out = io.StringIO()
                with redirect_stderr(out):
                    E._call_series_check(files, True, [], prog)
                self.assertIn(f"{prog}: warning: 2 superficial losses have another reading of a call series",
                              out.getvalue())
                for first, _fix in found:
                    self.assertIn(first, " ".join(out.getvalue().split()))


class TestTheConsoleLine(unittest.TestCase):
    """The run's console shows each Warning as one line (lib/stage_msg): at
    117 columns it keeps the figures, which come before the sale (TJ-6246)."""

    @rule(R.CA_SL_08)
    def test_at_117_columns(self):
        from taxjson.lib.stage_msg import console_lines
        for book, figures in ((NOROW, "0 units denied as booked, 100 (500.00) read the other way"),
                              (LOST, "400 units denied (3,200.00) either way, lost for good 0.00 as booked, 1,600.00"),
                              (RENAMED_MORE, "100 units denied (800.00) as booked, up to 200 (1,600.00)")):
            with self.subTest(book=book.splitlines()[-1]):
                _r, err = _run(book)
                first = next(ln for ln in err.splitlines() if ln.startswith(HEAD))
                (shown,) = console_lines(first, "", width_=117, source=False, concise=True)
                self.assertLessEqual(len(shown), 117)
                self.assertIn(f"Warning: Call series: {figures}", shown)


if __name__ == "__main__":
    unittest.main()
