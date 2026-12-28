"""A registered or affiliated holder's own row of a merger, dated after the
event's earliest row, dates its exchange where its own rows trade the old
ticker from the event's date and before its own row's day (CA-CORP-12's
exception for a book that still trades the old ticker, on the bounds the
taxable book's rows are read by, `renamed_later`: a row on the account's own
row's day is after the exchange, its late row; the owner's decision on
backlog TJ-6099). Margin sells 100 ZZR.TO on 2025-01-28 at a loss of 500.00
and exchanges 40 ZZQ.TO for 42 ZZR.TO on 02-03 (its row elects a rollover);
the RRSP holds 10 ZZQ.TO, buys 2 more on 02-04, and its own row converts
all 12 on 02-05. The RRSP's exchange was applied on 02-03, before its
purchase: 10 units received, 260.00 denied, 50.00 of it for good. Its 12
received (CA-SL-07, the units actually received): 270.00 and 60.00, as
with its purchase on 01-31. With no row electing an exchange, its purchase
between is old shares converted at its own ratio, whatever the ratio.
Nothing moves where no trade falls between, and a purchase on its own
row's day stays a late row, said. A trade executed between and settling
after its own row's day straddles its exchange: the run stops, as for the
same trade in a taxable book whose own later row stands.

Made-up tickers and accounts; amounts under 1,000.
"""
import io
import unittest
from contextlib import redirect_stderr

from tax_rules import rule
from taxjson.rules import ids as R


def _row(day, qty, price=0.0, *, account="margin", sym="ZZQ.TO", action="BUYSELL", settle=None,
         **kw):
    from taxjson.model.transaction import TaxTransaction
    return TaxTransaction(action=action, date=day, date_settle=settle or day, time="09:30:00",
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=abs(qty) * price, **kw)


def _merger(ratio, account, election, day):
    """The account's own row of the merger ZZQ.TO -> ZZR.TO."""
    return _row(day, ratio, account=account, action="SPLIT", symbol_new="ZZR.TO",
                corp_election=election, corp_event_id="m-" + account)


def _books(buy_day, *, ratio=1.0, elect=True):
    """(taxable, the holder's rows): the holder buys 2 ZZQ.TO on `buy_day`;
    its own row of the merger, at `ratio`, on 02-05."""
    taxable = [_row("2024-10-01", 40, 10), _row("2024-10-01", 100, 10, sym="ZZR.TO"),
               _row("2025-01-28", -100, 5, sym="ZZR.TO"),
               _merger(1.05, "margin", "rollover_s_85_1_5" if elect else "", "2025-02-03")]
    holder = [_row("2024-10-01", 10, 10, account="rrsp"), _row(buy_day, 2, 10, account="rrsp"),
              _merger(ratio, "rrsp", "sheltered_default" if elect else "", "2025-02-05")]
    return taxable, holder


def _gains(taxable, holder, scope="sheltered"):
    """The Canadian gains run, the holder's rows registered (`sheltered`) or
    affiliated: its result and the console."""
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.lib import once
    err = io.StringIO()
    with once.own_process(), redirect_stderr(err):
        r = CanadaTaxRules().compute_gains(taxable, **{f"{scope}_transactions": holder})
    return r, err.getvalue()


def _figures(r):
    """(units denied, total denied, the part lost for good)."""
    lost = sum(t["permanently_disallowed"] or 0 for t in r["transactions"])
    return (round(sum(w["disallowed_qty"] for w in r["wash_sales"]), 9),
            round(r["summary"]["total_disallowed"], 2), round(lost, 2))


class TestTheHoldersOwnRowDatesItsExchange(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_SL_07, R.CA_CORP_13)
    def test_a_purchase_between_the_two_rows(self):
        # 42 + 12 received (it was 42 + 10: 260.00 and 50.00)
        for scope in ("sheltered", "affiliated"):
            with self.subTest(scope=scope):
                r, console = _gains(*_books("2025-02-04"), scope=scope)
                self.assertEqual(_figures(r), (54.0, 270.0, 60.0))
                # its own row of the old ticker before its own exchange is no
                # late row of a renamed ticker
                self.assertNotIn("after its rename", console)

    @rule(R.CA_CORP_12, R.CA_SL_07)
    def test_nothing_moves_with_no_trade_between(self):
        r, _ = _gains(*_books("2025-01-31"))
        self.assertEqual(_figures(r), (54.0, 270.0, 60.0))

    @rule(R.CA_CORP_12, R.CA_SL_07)
    def test_one_ratio_for_every_account(self):
        # The holder's row at the pool's 1.05: the two rows are one event
        # (CA-CORP-12, no fold), its 12 becoming 12.6 (it was 10.5: 262.50
        # and 52.50).
        r, _ = _gains(*_books("2025-02-04", ratio=1.05))
        self.assertEqual(_figures(r), (54.6, 273.0, 63.0))

    @rule(R.CA_CORP_12, R.CA_SL_07, R.CA_ACB_04)
    def test_a_ticker_change(self):
        # No row elects an exchange: the RRSP's 2 bought on 02-04 are old
        # shares it still held, identical property (it read them as a late
        # row of a renamed ticker, another security: none denied), as with
        # its purchase on 01-31.
        for day in ("2025-02-04", "2025-01-31"):
            with self.subTest(day=day):
                r, _ = _gains(*_books(day, elect=False))
                self.assertEqual(_figures(r), (2.0, 10.0, 10.0))


def _old_share_loss(buy_day, ratio, buy=2):
    """(taxable, the RRSP's rows): margin's loss of 250.00 selling 50 of its
    100 ZZQ.TO on 01-28, before the event; every row of the ticker change
    ZZQ.TO -> ZZR.TO at `ratio`, margin's on 02-03, the RRSP's on 02-05; the
    RRSP holds 10 and buys `buy` on `buy_day`."""
    taxable = [_row("2024-10-01", 100, 10), _row("2025-01-28", -50, 5),
               _merger(ratio, "margin", "", "2025-02-03")]
    holder = [_row("2024-10-01", 10, 10, account="rrsp"), _row(buy_day, buy, 10, account="rrsp"),
              _merger(ratio, "rrsp", "", "2025-02-05")]
    return taxable, holder


class TestAtAnyRatio(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_SL_07, R.CA_ACB_04)
    def test_a_loss_on_the_old_shares(self):
        # The purchase between is old shares, as on 01-31: x2 gave 1 unit
        # (5.00), x0.5 4 (20.00), x3 2 of the 6 bought (10.00).
        for ratio, buy, want in ((2.0, 2, (2.0, 10.0, 10.0)), (0.5, 2, (2.0, 10.0, 10.0)),
                                 (3.0, 6, (6.0, 30.0, 30.0))):
            for day in ("2025-02-04", "2025-01-31"):
                with self.subTest(ratio=ratio, day=day):
                    r, _ = _gains(*_old_share_loss(day, ratio, buy))
                    self.assertEqual(_figures(r), want)

    @rule(R.CA_CORP_12, R.CA_SL_07, R.CA_ACB_04)
    def test_a_loss_on_the_new_shares(self):
        # The RRSP's own row at 2, 0.5 or 3 beside margin's 1.05: its 2 old
        # shares bought between are 4, 1 or 6 new ones, as on 01-31 (at 2
        # they counted as 1, 5.00).
        for ratio, want in ((2.0, (4.0, 20.0, 20.0)), (0.5, (1.0, 5.0, 5.0)),
                            (3.0, (6.0, 30.0, 30.0))):
            for day in ("2025-02-04", "2025-01-31"):
                with self.subTest(ratio=ratio, day=day):
                    r, _ = _gains(*_books(day, ratio=ratio, elect=False))
                    self.assertEqual(_figures(r), want)


class TestTheOldSharesLeaveAtItsOwnRow(unittest.TestCase):
    """Margin sells 5 of its 10 ZZQ.TO at a loss of 20.00 on 01-28 and elects a
    rollover on 02-03; the RRSP's own row, on `own`, exchanges its ZZQ.TO.
    Elected, the shares received are other property (CA-SL-07): the RRSP backs
    the loss only while it holds ZZQ.TO at day 30 (02-27; backlog TJ-6375)."""

    @staticmethod
    def _books(between, *, own="2025-02-05", bought="2025-01-31", election="sheltered_default"):
        taxable = [_row("2024-10-01", 10, 8), _row("2025-01-28", -5, 4),
                   _merger(1.0, "margin", "rollover_s_85_1_5", "2025-02-03")]
        holder = [_row("2024-10-01", 20, 8, account="rrsp"), _row(bought, 12, 8, account="rrsp"),
                  *between, _merger(1.0, "rrsp", election, own)]
        return taxable, holder

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_12)
    def test_gone_by_day_30_denies_nothing(self):
        # (each denied 20.00 for good but the first: the departure was read as
        # a row of a reused ticker, the 32 still held)
        dividend = _row("2025-02-04", 32, account="rrsp", action="DIVIDEND")
        sale = _row("2025-02-04", -2, 4, account="rrsp")
        for name, between, kw in (
                ("no row between", [], {}),
                ("a dividend", [dividend], {}),
                ("a sale", [sale], {}),
                ("the purchase", [], {"bought": "2025-02-04"}),
                ("the purchase on the event's day", [], {"bought": "2025-02-03"}),
                ("its row names no election", [dividend], {"election": ""})):
            for scope in ("sheltered", "affiliated"):
                with self.subTest(name, scope=scope):
                    r, _ = _gains(*self._books(between, **kw), scope=scope)
                    self.assertEqual(_figures(r), (0.0, 0.0, 0.0))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_12)
    def test_still_held_at_day_30_denies(self):
        # Its own row on 03-03, after day 30: it held 32 ZZQ.TO, 12 of them
        # bought in the window, so the 5 sold are denied.
        r, _ = _gains(*self._books([], bought="2025-02-04", own="2025-03-03"))
        self.assertEqual(_figures(r), (5.0, 20.0, 20.0))


class TestASecondEventBetweenTheTwoRows(unittest.TestCase):
    """Another event of either ticker near the merger: which came first is each
    broker's booking order, so the RRSP's exchange stays on the event's date, its
    trades between said as late rows (backlog TJ-6375)."""
    DIVIDEND = ("2025-02-04", 32)

    @staticmethod
    def _split(day, ratio, account, sym="ZZQ.TO", new=""):
        return _row(day, ratio, account=account, action="SPLIT", sym=sym, symbol_new=new)

    def _dividend(self):
        return _row(*self.DIVIDEND, account="rrsp", action="DIVIDEND")

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_12)
    def test_a_split_of_the_old_ticker(self):
        # Margin's loss of 20.00 on 5 ZZQ.TO sold 01-28; the RRSP exchanges all
        # its ZZQ.TO on 02-05, before day 30: none denied. (At 0.5 only half
        # of them left: 20.00 for good.)
        for ratio in (0.5, 2.0):
            for day in ("2025-02-03", "2025-02-04"):
                with self.subTest(ratio=ratio, day=day):
                    taxable = [_row("2024-10-01", 10, 8), _row("2025-01-28", -5, 4),
                               self._split(day, ratio, "margin"),
                               _merger(1.0, "margin", "rollover_s_85_1_5", "2025-02-03")]
                    if day != "2025-02-03":
                        taxable.pop(2)      # its own shares were exchanged the day before
                    holder = [_row("2024-10-01", 20, 8, account="rrsp"),
                              _row("2025-01-31", 12, 8, account="rrsp"), self._dividend(),
                              self._split(day, ratio, "rrsp"),
                              _merger(1.0, "rrsp", "sheltered_default", "2025-02-05")]
                    self.assertEqual(_figures(_gains(taxable, holder)[0]), (0.0, 0.0, 0.0))

    @rule(R.CA_CORP_12, R.CA_ACB_04, R.CA_DATE_14)
    def test_a_purchase_after_a_split_of_the_old_ticker_is_said(self):
        # Day 30 (02-04) before the RRSP's own row; it bought 12 on 02-04, after
        # the split: a late row of the renamed ticker, not counted, and said.
        for ratio in (0.5, 2.0):
            with self.subTest(ratio=ratio):
                taxable = [_row("2024-10-01", 40, 8), _row("2025-01-05", -30, 4),
                           self._split("2025-02-03", ratio, "margin"),
                           _merger(1.0, "margin", "rollover_s_85_1_5", "2025-02-03")]
                holder = [_row("2024-10-01", 20, 8, account="rrsp"),
                          self._split("2025-02-03", ratio, "rrsp"),
                          _row("2025-02-04", 12, 8, account="rrsp"),
                          _merger(1.0, "rrsp", "sheltered_default", "2025-02-05")]
                r, console = _gains(taxable, holder)
                self.assertEqual(_figures(r), (0.0, 0.0, 0.0))
                self.assertIn("ZZQ.TO trades on 2025-02-04, after its rename to ZZR.TO on "
                              "2025-02-03", console)

    def test_three_events_booked_out_of_order(self):
        # ZZQ.TO to ZZR.TO on 02-03, to ZZS.TO on 02-04, to ZZT.TO on 02-06, the
        # RRSP's rows of the first two swapped, a ZZR.TO row between: the 32 it
        # received are ZZT.TO, sold by day 30, and margin's loss is not denied.
        def event(account, day, old, new, election):
            return _row(day, 1.0, account=account, action="SPLIT", sym=old, symbol_new=new,
                        corp_election=election, corp_event_id=f"{old}-{account}")
        roll, own = "rollover_s_85_1_5", "sheltered_default"
        taxable = [_row("2024-10-01", 30, 10),
                   event("margin", "2025-02-03", "ZZQ.TO", "ZZR.TO", roll),
                   event("margin", "2025-02-04", "ZZR.TO", "ZZS.TO", roll),
                   event("margin", "2025-02-06", "ZZS.TO", "ZZT.TO", roll),
                   _row("2025-02-20", -30, 5, sym="ZZT.TO")]
        holder = [_row("2024-10-01", 32, 8, account="rrsp"), self._dividend(),
                  event("rrsp", "2025-02-05", "ZZR.TO", "ZZS.TO", own),
                  event("rrsp", "2025-02-06", "ZZQ.TO", "ZZR.TO", own),
                  event("rrsp", "2025-02-06", "ZZS.TO", "ZZT.TO", own),
                  _row("2025-02-25", -32, 5, account="rrsp", sym="ZZT.TO")]
        self.assertEqual(_figures(_gains(taxable, holder)[0]), (0.0, 0.0, 0.0))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_12)
    def test_the_new_ticker_renamed_merged_or_split(self):
        # Margin receives 40 ZZR.TO on 02-03, the RRSP 32 on 02-05; ZZR.TO is
        # ZZS.TO from 02-04 (or the event's day), renamed or by a second elected
        # merger, at 1 or 2. Margin's loss of 150.00 on 30 ZZS.TO on 02-20: it
        # still holds 10 (50) and the RRSP 32 (64) at day 30, every unit sold
        # denied. (The RRSP's were read as a reused ticker's: 10 units.) Sold by
        # day 30, the RRSP's back nothing.
        for elect in ("", "rollover_s_85_1_5"):
            for ratio in (1.0, 2.0):
                # (at 2 on the event's day the taxable receipt misses it: TJ-6380)
                for day in ("2025-02-03", "2025-02-04")[ratio != 1.0:]:
                    for sold in (False, True):
                        with self.subTest(elect=elect, ratio=ratio, day=day, sold=sold):
                            def second(account, on, election):
                                return _row(on, ratio, account=account, action="SPLIT",
                                            sym="ZZR.TO", symbol_new="ZZS.TO",
                                            corp_election=election,
                                            corp_event_id="n-" + account)
                            taxable = [_row("2024-10-01", 40, 10),
                                       _merger(1.0, "margin", "rollover_s_85_1_5", "2025-02-03"),
                                       second("margin", day, elect),
                                       _row("2025-02-20", -30, 5 / ratio, sym="ZZS.TO")]
                            holder = [_row("2024-10-01", 32, 8, account="rrsp"), self._dividend(),
                                      _merger(1.0, "rrsp", "sheltered_default", "2025-02-05"),
                                      second("rrsp", "2025-02-05",
                                             "sheltered_default" if elect else "")]
                            if sold:
                                holder.append(_row("2025-02-25", -32 * ratio, 5, account="rrsp",
                                                   sym="ZZS.TO"))
                            r, _ = _gains(taxable, holder)
                            left = 40 * ratio - 30
                            self.assertEqual(_figures(r)[0], min(30.0, left) if sold else 30.0)


class TestWhichOtherEventsCount(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_CORP_13)
    def test_the_moment_is_kept_or_not(self):
        # The RRSP's own moment (its purchase on 02-04, its row on 02-05) stands
        # beside a split before the event and an event outside the 61 days; not
        # beside a split from the event's day on, another rename within them, in
        # any book, nor for another account whose own two rows hold no other event.
        from taxjson.lib.corporate_timeline import holder_moments
        def event(day, sym, new="", account="margin"):
            return _row(day, 2.0, account=account, action="SPLIT", sym=sym, symbol_new=new)
        taxable, holder = _books("2025-02-04")
        spouse = [_row("2025-02-03", 1, 8, account="spouse"),
                  _merger(1.0, "spouse", "sheltered_default", "2025-02-04")]
        kept = {"rrsp": ("2025-02-05", "09:30:00"), "spouse": ("2025-02-04", "09:30:00")}
        for other, want in (
                ([], kept),
                ([event("2025-02-02", "ZZQ.TO")], kept),
                ([event("2025-02-02", "ZZR.TO")], kept),
                ([event("2025-02-04", "SAMPL.TO", "SAMPR.TO")], kept),
                ([event("2025-04-08", "ZZR.TO")], kept),
                ([event("2025-04-07", "ZZR.TO")], {}),
                ([event("2025-02-03", "ZZQ.TO")], {}),
                ([event("2025-02-05", "ZZR.TO", account="rrsp")], {}),
                ([event("2025-01-20", "SAMPL.TO", "ZZQ.TO")], {}),
                ([event("2025-02-20", "ZZR.TO", "ZZS.TO")], {})):
            with self.subTest(other=[(t.date, t.symbol, t.symbol_new) for t in other]):
                books = (taxable + other, holder, spouse)
                rows = [(i, t) for i, b in enumerate(books) for t in b
                        if t.action == "SPLIT" and t not in other]
                self.assertEqual(holder_moments(rows, taxable[3], books), want)


class TestAnElectionOnTheHoldersRowOnly(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_SL_08)
    def test_the_shares_it_received_and_sold_back_nothing(self):
        # Margin's row names no election, the RRSP's elects: margin's loss of
        # 114.00 on 19 ZZR.TO on 02-20; the RRSP received 12 on 02-03 and sells
        # `sold` on 02-25. (Its old shares, exchanged, were kept as older units
        # the sale drew first: 12 denied whatever it sold; backlog TJ-6379.)
        for scope in ("sheltered", "affiliated"):
            for sold, want in ((12, 0.0), (6, 6.0), (0, 12.0)):
                with self.subTest(scope=scope, sold=sold):
                    taxable = [_row("2024-10-01", 20, 10), _merger(1.0, "margin", "", "2025-02-03"),
                               _row("2025-02-20", -19, 4, sym="ZZR.TO")]
                    holder = [_row("2025-01-10", 12, 8, account="rrsp"),
                              _merger(1.0, "rrsp", "sheltered_default", "2025-02-03")]
                    if sold:
                        holder.append(_row("2025-02-25", -sold, 4, account="rrsp", sym="ZZR.TO"))
                    r, _ = _gains(taxable, holder, scope=scope)
                    self.assertEqual(_figures(r), (want, want * 6, want * 6))


class TestATradeOnItsOwnRowsDay(unittest.TestCase):
    @rule(R.CA_CORP_12, R.CA_SL_07, R.CA_ACB_04, R.CA_DATE_14)
    def test_after_its_exchange_and_said(self):
        # The RRSP buys 2 ZZQ.TO at 09:30 on 02-05, its own row's day,
        # stamped 00:00 or 20:25: the event takes effect at the open
        # (CA-DATE-14), so the purchase is a late row of the old ticker,
        # with or without an election, and the run says so (an election
        # left it out and none counted it, 2 units, 10.00, both unsaid).
        from dataclasses import replace
        for elect, want in ((True, (52.0, 260.0, 50.0)), (False, (0.0, 0.0, 0.0))):
            for stamp in ("00:00:00", "20:25:00"):
                with self.subTest(elect=elect, stamp=stamp):
                    taxable, holder = _books("2025-02-05", elect=elect)
                    holder[-1] = replace(holder[-1], time=stamp)
                    r, console = _gains(taxable, holder)
                    self.assertEqual(_figures(r), want)
                    self.assertIn("ZZQ.TO trades on 2025-02-05, after its rename to ZZR.TO on "
                                  "2025-02-03", console)


class TestATradeSettlingAcrossItsOwnRow(unittest.TestCase):
    """The RRSP's own row on 02-06; it buys 2 ZZQ.TO (or sells 4) at 09:30 on
    02-04, between the two rows."""

    @staticmethod
    def _books(settle, qty=2, elect=True):
        taxable, holder = _books("2025-01-31", elect=elect)
        holder[1] = _row("2025-02-04", qty, 10, account="rrsp", settle=settle)
        holder[2] = _merger(1.0, "rrsp", "sheltered_default" if elect else "", "2025-02-06")
        return taxable, holder

    @rule(R.CA_CORP_12, R.CA_SL_07, R.CA_DATE_14)
    def test_settling_before_or_on_its_own_rows_day(self):
        # Settling 02-05 or 02-06: old shares at its exchange, as when it
        # settles the day it trades.
        for elect, buy, sale in ((True, (54.0, 270.0, 60.0), (48.0, 240.0, 30.0)),
                                 (False, (2.0, 10.0, 10.0), (0.0, 0.0, 0.0))):
            for settle in ("2025-02-04", "2025-02-05", "2025-02-06"):
                with self.subTest(elect=elect, settle=settle):
                    self.assertEqual(_figures(_gains(*self._books(settle, elect=elect))[0]), buy)
                    self.assertEqual(_figures(_gains(*self._books(settle, -4, elect))[0]), sale)

    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_settling_after_it_stops_the_run(self):
        # Settling 02-07: its own exchange of 02-06 falls inside the
        # trade's settle lag; the run stops naming the trade and the row,
        # as a taxable book does (it booked the trade after the exchange,
        # under the old ticker, with nothing said).
        from taxjson.engine.ca.taxrules import SplitStraddlesSettlementError
        for elect in (True, False):
            for scope in ("sheltered", "affiliated"):
                for qty in (2, -4):
                    with self.subTest(elect=elect, scope=scope, qty=qty):
                        with self.assertRaises(SplitStraddlesSettlementError) as cm:
                            _gains(*self._books("2025-02-07", qty, elect), scope=scope)
                        self.assertEqual(
                            str(cm.exception),
                            f"ZZQ.TO: the RENAME-split dated 2025-02-06 09:30:00 (ZZQ.TO -> "
                            f"ZZR.TO) falls between the 2025-02-04 09:30:00 execution and "
                            f"2025-02-07 settlement of a {qty}-share trade (account rrsp) — the "
                            f"trade would need re-symboling mid-flight. Set that row's "
                            f"date_settle equal to its trade date, or re-date the SPLIT off the "
                            f"lag.")


class TestTheFoldedRowKeepsTheMoment(unittest.TestCase):
    def test_only_where_a_trade_falls_between(self):
        # The folded row keeps the RRSP's own moment beside its ratio where
        # its rows trade the old ticker from the event's day and before its
        # own row's day; none without such a trade (one on its own row's
        # day is after the exchange).
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        from taxjson.lib import once
        from taxjson.lib.corporate_timeline import delivered_moment
        for day, moment in (("2025-02-04", ("2025-02-05", "09:30:00")), ("2025-01-31", None),
                            ("2025-02-03", ("2025-02-05", "09:30:00")), ("2025-02-05", None)):
            with self.subTest(day=day):
                taxable, holder = _books(day)
                with once.own_process(), redirect_stderr(io.StringIO()):
                    tax, shl, _aff, _legs, _ = CanadaTaxRules()._books_preamble(
                        taxable, holder, [])
                (row,) = [t for t in tax + shl if t.action == "SPLIT"]
                self.assertEqual(delivered_moment(row, "rrsp"), moment)


if __name__ == "__main__":
    unittest.main()
