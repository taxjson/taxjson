"""A move of your own between two taxable accounts of shares the sender
bought that settle after the move (backlog TJ-6152): the books walk a trade
on its settlement date, so the move would take them from the sender's
position before its purchase is walked. The move's out leg waits while the
next row was traded by the move's date, so the sender's trades made by then
are walked first; the units it still takes past the sender's long are the
move's own, and the sender's purchase traded by the move's date pays them
when it settles. Each account's position is then the one it holds,
whatever the settlement dates: the broker's close marks are read against
it (CA-DISP-04) and the merger's delivery check reads it (CA-CORP-13). A
move past what the files show bought keeps those units apart: a later
purchase is the account's own (backlog TJ-1180).

Made-up tickers, accounts and amounts.
"""
import contextlib
import copy
import io
import unittest
from dataclasses import replace

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R

DAY, NEXT = "2024-11-11", "2024-11-12"


def _row(day, qty, price=0.0, *, account, sym="ZZQ.TO", action="BUYSELL", settle="",
         time="09:30:00", **kw):
    return TaxTransaction(action=action, date=day, date_settle=settle or day, time=time,
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=-qty * price, **kw)


def _move(day, units, src, dst, n=1):
    """A move of your own: its two legs, one description, at noon."""
    desc = f"own-account move #{n}: {src} -> {dst}"
    return [_row(day, q, account=a, action="TRANSFER", type="lot_move", description=desc,
                 time="12:00:00") for a, q in ((src, -units), (dst, units))]


def _split(day, ratio, account, new="", election=""):
    return _row(day, ratio, account=account, action="SPLIT", symbol_new=new,
                corp_event_id=f"zzq-{new or 'split'}-{account}", corp_election=election)


def _gains(taxable, **kw):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        r = CanadaTaxRules().compute_gains(taxable, **kw)
    return r, err.getvalue()


def _figures(r):
    """(the gain, what is left, how many rows are reported by hand)."""
    return (round(r["summary"]["total_gain"], 2),
            [(i["symbol"], round(i["qty"], 6)) for i in r["inventory"]],
            len(r.get("unbacked_close_openings") or []))


def _between(day):
    """Another account's trade dated after the move and settling before the
    sender's purchase: the move's out leg leaves before it, so the purchase
    pays what the move took (`owed`) when it settles."""
    return [_row(day, 1, 10, account="ccc", sym="ZZF.TO")]


def _first_book(settle):
    """Aaa holds 100 ZZQ.TO, buys 12 at 10:15 settling `settle` and moves
    112 to bbb at noon; it then sells 12 coded C;O (it holds none: a short
    opens) and covers them coded C; bbb sells its 112 with the close mark."""
    return ([_row("2024-09-11", 100, 10, account="aaa"),
             _row(DAY, 12, 10, account="aaa", time="10:15:00", settle=settle)]
            + _move(DAY, 112, "aaa", "bbb")
            + [_row("2024-12-02", -12, 12, account="aaa", open_close="C;O"),
               _row("2024-12-10", 12, 11, account="aaa", open_close="C"),
               _row("2025-05-01", -112, 12, account="bbb", open_close="C")])


class TestTheSendersPositionAfterTheMove(unittest.TestCase):
    """The positions the close marks are read against."""

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_close_reads_the_position_whatever_the_settlement(self):
        # It said 92.00 with 12 short left where the purchase settles the
        # next day: aaa's position counted the 12 again as they settled.
        # The same book with the 112 bought in bbb and no move: 236.00.
        control = ([_row("2024-09-11", 100, 10, account="bbb"),
                    _row(DAY, 12, 10, account="bbb", time="10:15:00", settle=NEXT)]
                   + _first_book(DAY)[4:])
        for name, book in (("settles the next day", _first_book(NEXT)), ("settles that day", _first_book(DAY)),
                           ("no move", control)):
            with self.subTest(name):
                self.assertEqual(_figures(_gains(book)[0]), (236.0, [], 2))
        with self.subTest("settles two days later, another trade between"):
            self.assertEqual(_figures(_gains(_first_book("2024-11-13") + _between(NEXT))[0]),
                             (236.0, [("ZZF.TO", 1.0)], 2))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_purchase_pays_only_a_move_on_or_after_its_trade_date(self):
        # Aaa moves 10 the files never show bought on 11-01, buys 10 on
        # 11-05 settling 11-07 and moves 3 on 11-06: its purchase can only
        # be among the 3. It sells its 7 with the close mark, bbb its 63:
        # 120.00, the 10 short, nothing by hand (one sum for both moves
        # paid the first: 204.00 and aaa's sale by hand).
        def book(settle, between=()):
            return ([_row("2024-09-11", 50, 10, account="bbb")] + _move("2024-11-01", 10, "aaa", "bbb")
                    + [_row("2024-11-05", 10, 10, account="aaa", settle=settle)]
                    + _move("2024-11-06", 3, "aaa", "bbb", n=2) + list(between)
                    + [_row("2024-12-02", -7, 12, account="aaa", open_close="C")])
        bbb = [_row("2025-05-01", -63, 12, account="bbb", open_close="C")]
        self.assertEqual(_figures(_gains(book("2024-11-07") + bbb)[0]), (120.0, [("ZZQ.TO", -10.0)], 0))
        # The purchase settling after another trade: it pays the 3 (the
        # first move's 10 are still short), and aaa, holding none, opens a
        # short of 3 with its sale coded C;O: 123.00.
        more = [_row("2024-12-05", -3, 12, account="aaa", open_close="C;O"),
                _row("2024-12-10", 3, 11, account="aaa", open_close="C")]
        self.assertEqual(_figures(_gains(book("2024-11-08", _between("2024-11-07")) + more + bbb)[0]),
                         (123.0, [("ZZQ.TO", -10.0), ("ZZF.TO", 1.0)], 2))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_the_earliest_move_a_purchase_can_pay_first(self):
        # Aaa buys 5 on 11-01 and 5 on 11-05, both settling 11-08, and
        # moves 5 on 11-04 and 5 on 11-06: each move is of a purchase
        # traded by its date, so aaa holds none, and its sale coded C;O
        # opens a short. As both settling on their own days: 125.00
        # (it said 65.00 and 5 short).
        for settle, between in (("2024-11-08", ()), ("", ()), ("2024-11-08", _between("2024-11-07"))):
            with self.subTest(settle=settle, between=bool(between)):
                book = ([_row("2024-09-11", 50, 10, account="bbb"),
                         _row("2024-11-01", 5, 10, account="aaa", settle=settle),
                         _row("2024-11-05", 5, 10, account="aaa", settle=settle)]
                        + _move("2024-11-04", 5, "aaa", "bbb") + _move("2024-11-06", 5, "aaa", "bbb", n=2)
                        + list(between)
                        + [_row("2024-12-02", -5, 12, account="aaa", open_close="C;O"),
                           _row("2024-12-10", 5, 11, account="aaa", open_close="C"),
                           _row("2025-05-01", -60, 12, account="bbb", open_close="C")])
                self.assertEqual(_figures(_gains(book)[0]),
                                 (125.0, [("ZZF.TO", 1.0)] if between else [], 2))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_sale_past_the_long_before_the_move(self):
        # Aaa holds 100 and sells 112 unmarked (12 past its long), buys
        # 112 settling the next day and moves 100: it holds none, as with
        # the purchase settling that day: 424.00 (it said 280.00 and 12
        # short).
        for settle, between in ((NEXT, ()), (DAY, ()), ("2024-11-13", _between(NEXT))):
            with self.subTest(settle=settle, between=bool(between)):
                book = ([_row("2024-09-11", 50, 10, account="bbb"),
                         _row("2024-09-11", 100, 10, account="aaa"),
                         _row("2024-11-01", -112, 11, account="aaa"),
                         _row(DAY, 112, 10, account="aaa", time="10:15:00", settle=settle)]
                        + _move(DAY, 100, "aaa", "bbb") + list(between)
                        + [_row("2024-12-02", -12, 12, account="aaa", open_close="C;O"),
                           _row("2024-12-10", 12, 11, account="aaa", open_close="C"),
                           _row("2025-05-01", -150, 12, account="bbb", open_close="C")])
                self.assertEqual(_figures(_gains(book)[0]),
                                 (424.0, [("ZZF.TO", 1.0)] if between else [], 2))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_purchase_after_the_move_is_the_accounts_own(self):
        # Aaa moves 112 holding 100 in the files and buys 12 the next day:
        # its own long, which its marked sale of 12 closes (TJ-1180); the
        # 12 moved past the files are short at the end.
        book = ([_row("2024-09-11", 100, 10, account="aaa")] + _move(DAY, 112, "aaa", "bbb")
                + [_row(NEXT, 12, 10, account="aaa"),
                   _row("2024-12-02", -12, 12, account="aaa", open_close="C"),
                   _row("2025-05-01", -112, 12, account="bbb", open_close="C")])
        self.assertEqual(_figures(_gains(book)[0]), (224.0, [("ZZQ.TO", -12.0)], 0))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_purchase_traded_by_the_move_settling_after_it(self):
        # As the same purchase settling before the move: one bought on the
        # move's day after it, settling the next (it said 224.00 and 12
        # short); one bought the day before, settling the day after, with
        # none of the 100 moved in the files (it said 24.00 and 100 short).
        later = ([_row("2024-09-11", 100, 10, account="aaa")] + _move(DAY, 112, "aaa", "bbb")
                 + [_row("2024-12-02", -12, 12, account="aaa", open_close="C"),
                    _row("2025-05-01", -112, 12, account="bbb", open_close="C")])
        before = (_move(DAY, 100, "aaa", "bbb")
                  + [_row("2024-12-02", -12, 12, account="aaa", open_close="C"),
                     _row("2025-05-01", -100, 12, account="bbb", open_close="C")])
        for settle in (NEXT, DAY):
            with self.subTest(settle=settle):
                buy = _row(DAY, 12, 10, account="aaa", time="15:59:00", settle=settle)
                self.assertEqual(_figures(_gains(later + [buy])[0]), (368.0, [], 1))
        for settle in (NEXT, "2024-11-10"):
            with self.subTest(settle=settle):
                buy = _row("2024-11-10", 12, 10, account="aaa", settle=settle)
                self.assertEqual(_figures(_gains([buy] + before)[0]),
                                 (168.0, [("ZZQ.TO", -88.0)], 1))

    @rule(R.CA_CORP_02, R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_rename_ends_what_the_move_took(self):
        # Aaa moves 100 ZZQ.TO the files never show bought, buys 12 ZZR.TO
        # settling after ZZQ.TO becomes ZZR.TO, and sells its 12 ZZR.TO
        # with the close mark: the 12 are its own, as settling that day:
        # 64.00 and the 100 short (the renamed move took them: 208.00).
        for settle in ("2024-11-13", DAY):
            with self.subTest(settle=settle):
                book = ([_row("2024-09-11", 20, 10, account="bbb"),
                         _row(DAY, 12, 10, account="aaa", sym="ZZR.TO", settle=settle)]
                        + _move(DAY, 100, "aaa", "bbb")
                        + [_split(NEXT, 1, "bbb", "ZZR.TO", "rollover_s_85_1_5"),
                           _row("2024-12-02", -12, 12, account="aaa", sym="ZZR.TO", open_close="C"),
                           _row("2025-05-01", -120, 12, account="bbb", sym="ZZR.TO", open_close="C")])
                self.assertEqual(_figures(_gains(book)[0]), (64.0, [("ZZR.TO", -100.0)], 0))

    @rule(R.CA_ACB_OWN_MOVE)
    def test_the_refold_reads_what_the_move_took(self):
        # A superficial loss in another security walks the book again from
        # a checkpoint taken between the move and the purchase's
        # settlement: aaa (holding none) then sells 5 short with the open
        # mark and buys 5 unmarked, a cover. 214.00 (a checkpoint without
        # what the move took: 199.21, 5 long and 5 short).
        for settle in ("2024-11-14", DAY):
            with self.subTest(settle=settle):
                book = ([_row("2024-09-11", 100, 10, account="aaa"),
                         _row(DAY, 12, 10, account="aaa", time="10:15:00", settle=settle)]
                        + _move(DAY, 112, "aaa", "bbb")
                        + [_row(NEXT if i < 10 else "2024-11-13", 1, 10, account="ccc", sym="ZZF.TO",
                                time=f"10:{i:02d}:00") for i in range(20)]
                        + [_row("2024-11-20", -20, 8, account="ccc", sym="ZZF.TO"),
                           _row("2024-11-25", 10, 8, account="ccc", sym="ZZF.TO"),
                           _row("2024-12-02", -5, 13, account="aaa", open_close="O"),
                           _row("2024-12-10", 5, 11, account="aaa"),
                           _row("2025-05-01", -112, 12, account="bbb", open_close="C")])
                r = _gains(book)[0]
                self.assertEqual((_figures(r), round(r["summary"]["total_disallowed"], 2)),
                                 ((214.0, [("ZZF.TO", 10.0)], 0), 20.0))

    @rule(R.CA_ACB_OWN_MOVE)
    def test_the_refold_checkpoint_keeps_what_the_move_took(self):
        from taxjson.engine.ca.router import _MarkedShortRouter
        router = _MarkedShortRouter()
        router.walk(_row("2024-09-11", 100, 10, account="aaa"))
        router.walk(_move(DAY, 112, "aaa", "bbb")[0])
        state = copy.deepcopy(router.fold_state())
        router.walk(_row(DAY, 12, 10, account="aaa", settle=NEXT))
        self.assertEqual((router.long[("ZZQ.TO", "aaa")], router.owed), (0.0, {}))
        router.restore(state)
        self.assertEqual(router.owed, {("ZZQ.TO", "aaa"): [(12.0, DAY)]})


class TestTheSendersTradesByTheMovesDate(unittest.TestCase):
    """A trade the sender made by the move's date that settles after it is
    walked before the move's out leg: a sale, a purchase beside a marked
    short, an assignment's shares (lagged = settling that day)."""

    def _both(self, book, expected, **kw):
        for lag in (True, False):
            with self.subTest(lag=lag):
                rows = [r if lag else replace(r, date_settle=r.date) for r in book]
                self.assertEqual(_figures(_gains(rows, **kw)[0]), expected)

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_sale_with_the_close_mark(self):
        # Aaa sells 30 coded C and buys 12, both settling the next day, and
        # moves its 82: 224.00 (it said 330.64 with 12 left).
        self._both([_row("2024-09-11", 100, 10, account="aaa"),
                    _row(DAY, -30, 12, account="aaa", open_close="C", settle=NEXT),
                    _row(DAY, 12, 10, account="aaa", time="10:15:00", settle=NEXT)]
                   + _move(DAY, 82, "aaa", "bbb")
                   + [_row("2025-05-01", -82, 12, account="bbb", open_close="C")], (224.0, [], 0))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_sale_between_two_moves(self):
        # 100 bought settling after the first move of 50; a sale of 25
        # coded C and a purchase of 10, both settling after the second
        # move of 35: 180.00, nothing left (one rule for the purchase
        # alone: 274.79 with 10 left).
        self._both([_row(DAY, 100, 10, account="aaa", settle="2024-11-13")]
                   + _move(DAY, 50, "aaa", "bbb")
                   + [_row("2024-11-14", -25, 12, account="aaa", open_close="C", settle="2024-11-16"),
                      _row("2024-11-14", 10, 14, account="aaa", time="10:15:00", settle="2024-11-16")]
                   + _move("2024-11-15", 35, "aaa", "bbb", n=2)
                   + [_row("2025-05-01", -85, 12, account="bbb", open_close="C")], (180.0, [], 0))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_an_unmarked_purchase_beside_a_marked_short(self):
        # Aaa, short 5 with the open mark, buys 12 unmarked while it holds
        # 100 (a long purchase) and moves 112; it covers the 5 coded C:
        # 234.00 (the purchase read as a cover: 174.00 with 5 short).
        self._both([_row("2024-09-11", 100, 10, account="aaa"),
                    _row("2024-10-01", -5, 13, account="aaa", open_close="O"),
                    _row(DAY, 12, 10, account="aaa", settle=NEXT)]
                   + _move(DAY, 112, "aaa", "bbb")
                   + [_row("2024-12-10", 5, 11, account="aaa", open_close="C"),
                      _row("2025-05-01", -112, 12, account="bbb", open_close="C")], (234.0, [], 0))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_shares_by_an_assignment(self):
        # 12 shares by an option's assignment settling the next day, 112
        # moved: as the first book, 236.00 (it said 92.00 with 12 short).
        self._both([_row("2024-09-11", 100, 10, account="aaa"),
                    _row(DAY, 12, 10, account="aaa", action="ASSIGN", settle=NEXT)]
                   + _move(DAY, 112, "aaa", "bbb")
                   + [_row("2024-12-02", -12, 12, account="aaa", open_close="C;O"),
                      _row("2024-12-10", 12, 11, account="aaa", open_close="C"),
                      _row("2025-05-01", -112, 12, account="bbb", open_close="C")], (236.0, [], 2))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_move_back_into_the_sender_while_its_out_leg_waits(self):
        # Aaa moves 112 holding 100 in the files while another account's
        # trade settles later; bbb moves 30 back the next day. The move out
        # leaves first, as the moves are dated: aaa holds 30, which its
        # sale coded C closes, and the 12 moved past the files are short:
        # 200.00 (the 30 arriving first: 344.00 with a sale by hand).
        self._both([_row("2024-09-11", 100, 10, account="aaa"),
                    _row(DAY, 5, 10, account="ccc", sym="ZZF.TO", settle="2024-11-13")]
                   + _move(DAY, 112, "aaa", "bbb") + _move(NEXT, 30, "bbb", "aaa", n=2)
                   + [_row("2024-12-02", -30, 12, account="aaa", open_close="C"),
                      _row("2025-05-01", -82, 12, account="bbb", open_close="C")],
                   (200.0, [("ZZQ.TO", -12.0), ("ZZF.TO", 5.0)], 0))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_another_accounts_move_while_the_out_leg_waits(self):
        # As the sale with the close mark settling two days later, with bbb
        # moving 10 on to ccc the next day: aaa's out leg still waits for
        # its own trades: 224.00 (330.64 with 12 left).
        self._both([_row("2024-09-11", 100, 10, account="aaa"),
                    _row(DAY, -30, 12, account="aaa", open_close="C", settle="2024-11-13"),
                    _row(DAY, 12, 10, account="aaa", time="10:15:00", settle="2024-11-13")]
                   + _move(DAY, 82, "aaa", "bbb") + _move(NEXT, 10, "bbb", "ccc", n=2)
                   + [_row("2025-05-01", -72, 12, account="bbb", open_close="C"),
                      _row("2025-05-02", -10, 12, account="ccc", open_close="C")], (224.0, [], 0))

    @rule(R.CA_DISP_04, R.CA_ACB_OWN_MOVE)
    def test_a_move_on_the_years_last_day(self):
        # As the last test, on 2024-12-31 with the purchase settling in the
        # new year, the walk's year end at that day.
        self._both([_row("2024-09-11", 100, 10, account="aaa"),
                    _row("2024-10-01", -5, 13, account="aaa", open_close="O"),
                    _row("2024-12-31", 12, 10, account="aaa", settle="2025-01-02")]
                   + _move("2024-12-31", 112, "aaa", "bbb")
                   + [_row("2025-02-10", 5, 11, account="aaa", open_close="C"),
                      _row("2025-05-01", -112, 12, account="bbb", open_close="C")], (234.0, [], 0),
                   year_end="2024-12-31")


def _merger_book(settle, *, split=False):
    """Margin holds 100 ZZQ.TO, buys 12 at 10:15 settling `settle` and moves
    112 to bbb at noon; aaa holds 40; a merger on 2025-02-03 delivers 1 to
    margin and bbb, 1.05 to aaa; all sold at 12. `split`: a x2 split on
    11-12, the purchase settling 11-13 (after it), all sold at 6."""
    book = ([_row("2024-09-11", 100, 10, account="margin"),
             _row("2024-09-13", 40, 10, account="aaa"),
             _row(DAY, 12, 10, account="margin", time="10:15:00", settle=settle)]
            + _move(DAY, 112, "margin", "bbb"))
    k = 2 if split else 1
    if split:
        book += [_split(NEXT, 2, a) for a in ("bbb", "aaa", "margin")]
    else:
        book.append(_row("2024-12-27", 20, 10, account="margin"))
    el = "rollover_s_85_1_5"
    book += [_split("2025-02-03", 1, "margin", "ZZR.TO", el), _split("2025-02-03", 1, "bbb", "ZZR.TO", el),
             _split("2025-02-03", 1.05, "aaa", "ZZR.TO", el)]
    px = 12 / k
    sales = ((("bbb", 112 * k), ("aaa", 84)) if split
             else (("margin", 20), ("bbb", 112), ("aaa", 42)))
    return book + [_row("2025-05-01", -q, px, account=a, sym="ZZR.TO") for a, q in sales]


class TestTheMergersDeliveryCheck(unittest.TestCase):
    """The check reads each account's position (backlog TJ-6087): after such
    a move it counted the 12 twice and said the books were off."""

    @rule(R.CA_CORP_13, R.CA_ACB_OWN_MOVE)
    def test_not_said_after_a_move_of_shares_not_yet_settled(self):
        # The engine and the pipeline's blended book (its own-move legs
        # walked beside the rows) alike.
        from taxjson.lib.pipeline import GainsRequest, run_gains
        r, err = _gains(_merger_book(NEXT))
        self.assertIn("holdings-weighted ratio 1.01163", err)
        self.assertNotIn("ATTENTION: merger", err)
        self.assertEqual(_figures(r), (368.0, [], 0))
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            r = run_gains(_merger_book(NEXT), req=GainsRequest(
                country="canada", year=2025, taxable=True, phantom_hint=False), unconverged="caller")
        self.assertNotIn("ATTENTION: merger", out.getvalue())
        self.assertEqual((round(sum(t["gain"] for t in r["transactions"]), 2), r["inventory"]),
                         (368.0, []))

    @rule(R.CA_CORP_01, R.CA_CORP_13, R.CA_ACB_OWN_MOVE)
    def test_not_said_through_a_split_inside_the_settle_lag(self):
        # The 12 the move took are 24 after the split, as the purchase is
        # booked (it said "off by 24").
        r, err = _gains(_merger_book("2024-11-13", split=True))
        self.assertNotIn("ATTENTION: merger", err)
        self.assertEqual(_figures(r), (328.0, [], 0))


if __name__ == "__main__":
    unittest.main()
