"""A trade rebate under a cash activity is a commission refunded on a trade
(the owner's ruling of 2026-12-05, backlog TJ-5689).

An RBC row of Activity `Deposits & Contributions` reading `ADJ - ACCOUNT
ADJUSTMENT CAF - TRADE REBATES` was a deposit: a cash move, no income, and
nothing asked which trade's commission it gave back. Questrade's rows under
Deposits, Withdrawals and Contributions read the same whatever their action
code. Such a row is a commission refund now, by a narrow rule each parser
keeps (RBC: the code `ADJ` and those words, in either case, under a cash
activity, no quantity; Questrade: an `ADJ` row under a cash Activity Type
whose Description starts with the words of a trade or commission rebate, no
Quantity, its cash the Net Amount alone):

- one that names its trade (a security with exactly one trade in the
  account's exports on or before the refund, whose commission is at least
  the refund and in the refund's currency) is netted into that trade's
  row, as an IB Commission Adjustments row is: the commission falls, a
  purchase costs less, a sale brings in more, and the row's
  `commission_refunds` holds the refund. A trade, for "exactly one", is
  every row of the security in that broker account that books shares or
  carries a commission (an assignment's leg, a reinvested dividend, a
  transfer too); only a purchase or a sale takes a refund;
- any other is UNBOOKED with its row key, to be booked by a `.tt` ADJUST
  line ending with `row=<key>`; its cash is a FLOW in the file's cash
  events (cash received at the day's rate), never a deposit to declare.
  The advice dates the line the day the country's books order the trade
  on (Canada: its settlement date under either `tax_date`; the US: its
  trade date), and the run refuses a line of another action, amount, sign
  or currency than the refund's;
- a row is counted as the books count it, by the listing it is booked on
  and its broker account, never by its cell's spelling or case: one trade
  that two overlapping downloads write two ways (SAMPLQ.TO and SAMPLQ; an
  export with the Account column and one without, where the exports name
  one account) is ONE trade, the refund in every copy of it, and the run
  books it once. Where the exports name several accounts, a trade in an
  export with no Account column is no one's for sure: it counts, and the
  refund stays UNBOOKED (taken, the purchase was booked twice);
- a row that only looks like one stays what it was;
- a `.tt` CASHMOVE line written for such a row when it was a deposit
  declares nothing now and would count the row's cash a second time: the
  run stops on it, whatever its amount, naming the line to delete. A line
  whose `row=` names the refund's row and does not fit it was written for
  another row: it is to correct, as before.

All data synthetic: the support modules' account (`_support.rbc_rows` ACCT)
and 99900099, made-up tickers SAMPLQ and SYN.
"""
import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _qa_project import flat, gains, project, tj
from _support import rbc_rows
from _support.parser_qt_rbc_rows import qt_parse
from _support.qt_parse import ACCT as QT_ACCT
from _support.qt_parse import QH, qrow
from _support.rbc_rows import ACCT, HDR, HDR_NOACCT, row
from tax_rules import rule
from taxjson.lib import booked_rows as BR
from taxjson.lib import cash_events as CE
from taxjson.lib import cash_lines as CL
from taxjson.lib import fx_cash_v2 as V2
from taxjson.parsers.toolbox.errors import BrokerageParseError
from taxjson.parsers.toolbox.money import (RefundPlanRow, fold_commission_refund,
                                           plan_refunds, refund_advice, refunded_trade)
from taxjson.rules import ids as R

OTHER = "99900099"
REB = "ADJ - ACCOUNT ADJUSTMENT CAF - TRADE REBATES"
REPORTED = "reported commission refund tied to no one trade (see warning)"
CASH = "non-event cash deposit/withdrawal/transfer"


def _keys(text):
    """The row keys the UNBOOKED lines of `text` name, in order."""
    return re.findall(r"^warning: UNBOOKED: \[row=([^\]]+)\]", text, re.M)


def _accounted(case, par):
    case.assertEqual(par._rows_seen, par._rows_consumed + sum(par._skip_counts.values()))


def _kinds(par):
    """The file's cash events: (kind, amount) of each."""
    return [(e["kind"], e["amount"]) for e in par.cash_events]


# ------------------------------------------------------------------ RBC

def _buy(day="March 1, 2024", acct=ACCT, cur="CAD", sym="SAMPLQ", cell=None, settle=None):
    """A purchase of `sym`, its Symbol cell written `cell`."""
    return row(day, "Buy", cell or sym, f"{sym} CORP", "10", "10", "-109.95", cur,
               f"{sym} CORP UNSOLICITED DA", acct=acct, settle=settle)


def _sell(day="June 3, 2024", acct=ACCT, cur="CAD", settle=None):
    return row(day, "Sell", "SAMPLQ", "SAMPLQ CORP", "-10", "12", "110.05", cur,
               "SAMPLQ CORP UNSOLICITED DA", acct=acct, settle=settle)


def _reb(day="March 15, 2024", sym="", value="6.95", cur="CAD",
         activity="Deposits & Contributions", desc=REB, qty="", acct=ACCT):
    return row(day, activity, sym, "SAMPLQ CORP" if sym else "", qty, "", value, cur,
               desc, acct=acct)


def _rbc(body, header=HDR, **more):
    """One account's RBC exports parsed: (rows, stderr, parsers)."""
    return rbc_rows.parse_files({"rbc_a.csv": body, **more}, header=header)


def _trade(txs, qty=10.0):
    [t] = [t for t in txs if t["action"] == "BUYSELL" and t["quantity"] == qty]
    return t


@rule(R.CA_ACB_COMMREFUND)
@rule(R.US_BASIS_COMMREFUND)
class TestRbcRefundBookedAgainstItsTrade(unittest.TestCase):
    """A rebate row that names its trade is netted into that trade's row."""

    def test_a_purchase_costs_less(self):
        txs, err, [par] = _rbc(_reb(sym="SAMPLQ") + _buy())
        t = _trade(txs)
        self.assertEqual((t["fee"], t["net_amount"]), (3.0, 103.0))
        self.assertEqual(t["commission_refunds"], "2024-03-15 6.95")
        self.assertEqual(len(txs), 1)                 # the refund is no row of its own
        self.assertNotIn("UNBOOKED", err)
        self.assertIn("note: rbc_a.csv: line 2: a commission refund of 6.95 CAD dated "
                      "2024-03-15 is booked against the trade its row names, rbc_a.csv line 3 "
                      "(2024-03-01 Buy SAMPLQ 10)", err)
        # Its cash rides the trade's row: the file's event for it moves
        # none (PARKED), and marks the row for a .tt line written for it.
        [mark] = par.cash_events
        self.assertEqual((mark["kind"], mark["refund"], mark["amount"], mark["line_where"]),
                         ("PARKED", "booked", 6.95, "rbc_a.csv:2"))
        self.assertNotIn("decl", mark)                # nothing to declare
        self.assertEqual(par._skip_counts, {})
        _accounted(self, par)

    def test_a_sale_brings_in_more(self):
        # The sale is the one trade of the security in the exports.
        txs, err, [par] = _rbc(_reb(day="June 10, 2024", sym="SAMPLQ") + _sell())
        t = _trade(txs, -10.0)
        self.assertEqual((t["fee"], t["net_amount"]), (3.0, 117.0))
        self.assertEqual(t["commission_refunds"], "2024-06-10 6.95")
        self.assertNotIn("UNBOOKED", err)

    def test_the_trade_in_another_export_of_the_account(self):
        # A December trade refunded in January, each in its own download.
        txs, err, pars = _rbc(_buy(day="December 20, 2023"),
                              **{"rbc_b.csv": _reb(day="January 8, 2024", sym="SAMPLQ")})
        t = _trade(txs)
        self.assertEqual((t["fee"], t["net_amount"], t["commission_refunds"]),
                         (3.0, 103.0, "2024-01-08 6.95"))
        self.assertIn("rbc_b.csv: line 2: a commission refund of 6.95 CAD dated 2024-01-08 "
                      "is booked against the trade its row names, rbc_a.csv line 2", err)
        self.assertEqual([_kinds(p) for p in pars], [[], [("PARKED", 6.95)]])

    def test_a_trade_in_two_overlapping_downloads_is_one_trade(self):
        # With the Account column the second copy is dropped: one row, the
        # refund in it once.
        both = _buy() + _reb(sym="SAMPLQ")
        txs, err, pars = _rbc(both, **{"rbc_b.csv": both})
        [t] = txs
        self.assertEqual((t["fee"], t["net_amount"], t["commission_refunds"]),
                         (3.0, 103.0, "2024-03-15 6.95"))
        self.assertNotIn("UNBOOKED", err)
        # The dropped copy's event is the booked one too, never a credit:
        # the ledger keeps one of the two, and neither moves cash.
        self.assertEqual([_kinds(p) for p in pars], [[("PARKED", 6.95)]] * 2)
        # Without it both copies are built, alike: the run's cross-file
        # de-duplication still sees one row.
        txs, err, _ = _rbc(_buy(acct=None) + _reb(sym="SAMPLQ", acct=None), header=HDR_NOACCT,
                           **{"rbc_b.csv": _buy(acct=None) + _reb(sym="SAMPLQ", acct=None)})
        self.assertEqual([(t["fee"], t["net_amount"], t["commission_refunds"]) for t in txs],
                         [(3.0, 103.0, "2024-03-15 6.95")] * 2)
        self.assertNotIn("UNBOOKED", err)

    def test_two_refunds_of_one_trade(self):
        txs, err, [par] = _rbc(_buy() + _reb(sym="SAMPLQ")
                               + _reb(day="March 20, 2024", sym="SAMPLQ", value="3.00")
                               + _reb(day="March 25, 2024", sym="SAMPLQ", value="1.00"))
        t = _trade(txs)
        self.assertEqual((t["fee"], t["net_amount"]), (0.0, 100.0))
        self.assertEqual(t["commission_refunds"], "2024-03-15 6.95; 2024-03-20 3.0")
        # The third is more than what the commission has left.
        [key] = _keys(err)
        self.assertTrue(key.startswith("rbc_a.csv:5:"), key)
        self.assertIn("it is more than the commission the one trade of SAMPLQ.TO it could refund "
                      "has left (0.00) — NOT booked.", err)
        self.assertEqual(_kinds(par), [("PARKED", 6.95), ("PARKED", 3.0), ("FLOW", 1.0)])
        self.assertEqual([e["refund"] for e in par.cash_events],
                         ["booked", "booked", "unbooked"])


@rule(R.CA_ACB_COMMREFUND)
@rule(R.US_BASIS_COMMREFUND)
class TestRbcRefundNoOneTradeTakes(unittest.TestCase):
    """A rebate row that names no one trade is UNBOOKED with its key: no
    income, no deposit, nothing booked by its amount alone."""

    CASES = (
        # (what, the rows, why)
        ("no security named (RBC's own shape)", _buy() + _reb(),
         "its row names no security, and an amount alone does not say which trade it refunds"),
        ("two trades of the security", _buy() + _sell() + _reb(day="June 10, 2024", sym="SAMPLQ"),
         "2 trades of SAMPLQ.TO on or before its date could be the one it refunds"),
        ("the trade is after the refund", _reb(day="February 1, 2024", sym="SAMPLQ") + _buy(),
         "the account's exports hold no trade of SAMPLQ.TO in its broker account on or before its date"),
        ("the trade is in another currency", _buy(cur="USD") + _reb(sym="SAMPLQ"),
         "the account's exports hold no trade of SAMPLQ.TO in its broker account on or before its date"),
        ("the trade is another broker account's", _buy(acct=OTHER) + _reb(sym="SAMPLQ"),
         "the account's exports hold no trade of SAMPLQ.TO in its broker account on or before its date"),
        ("more than the commission", _buy() + _reb(sym="SAMPLQ", value="12.00"),
         "it is more than the commission the one trade of SAMPLQ.TO it could refund has left (9.95)"),
        ("a refund taken back", _buy() + _reb(sym="SAMPLQ", value="-6.95"),
         "it takes money back (a refund is cash received)"),
    )

    def test_each_shape_is_unbooked_with_its_key(self):
        for what, body, why in self.CASES:
            with self.subTest(what):
                txs, err, [par] = _rbc(body)
                # Every trade as the export has it; no row of the refund.
                self.assertEqual({(t["action"], t["fee"], t.get("commission_refunds"))
                                  for t in txs}, {("BUYSELL", 9.95, None)})
                [key] = _keys(err)
                self.assertRegex(key, r"^rbc_a\.csv:\d+:[0-9a-f]{16}$")
                self.assertIn(f"a commission refund (a trade rebate) tied to no one trade: "
                              f"{why} — NOT booked.", err)
                self.assertEqual(par._skip_counts, {REPORTED: 1})
                _accounted(self, par)
                # Said to --lint too, as every UNBOOKED row of the parser.
                self.assertEqual(len(par.lint_findings), 1)

    def test_a_row_that_books_shares_counts_as_a_trade_and_takes_no_refund(self):
        # An assignment's stock leg under Activity Other (its commission in
        # its Value): the refund could be of it, and it was not counted.
        leg = row("March 8, 2024", "Other", "SAMPLQ", "SAMPLQ CORP", "-10", "12", "95.05",
                  "CAD", "ASN - SAMPLQ CORP ASSIGNMENT OF OPTION")
        txs, err, [par] = _rbc(_buy() + leg + _reb(sym="SAMPLQ"))
        self.assertEqual([(t["fee"], t.get("commission_refunds")) for t in txs],
                         [(9.95, None), (24.95, None)])
        self.assertIn("tied to no one trade: 2 rows of SAMPLQ.TO on or before its date book "
                      "shares or a commission, and any could be the one it refunds (1 of them "
                      "no purchase or sale: rbc_a.csv line 3, activity Other) — NOT booked.", err)
        self.assertEqual(_kinds(par), [("FLOW", 6.95)])
        # Alone, it is the one row and takes none: only a purchase or a sale does.
        txs, err, _ = _rbc(leg + _reb(sym="SAMPLQ"))
        self.assertEqual([(t["fee"], t.get("commission_refunds")) for t in txs], [(24.95, None)])
        self.assertIn("tied to no one trade: the one row of SAMPLQ.TO on or before its date "
                      "that books shares or a commission is no purchase or sale (rbc_a.csv line "
                      "2, activity Other): no refund is netted into such a row — NOT booked.", err)
        # One dated after the refund is no trade it could be of.
        txs, err, _ = _rbc(_buy() + _reb(sym="SAMPLQ") + leg.replace("March 8", "March 18"))
        self.assertEqual(_trade(txs)["commission_refunds"], "2024-03-15 6.95")
        self.assertNotIn("UNBOOKED", err)

    def test_the_advice_names_the_booking_and_the_row_key(self):
        _, err, _ = _rbc(_buy() + _reb())
        [advice] = [ln for ln in err.splitlines() if ln.startswith("note: book by hand (")]
        self.assertIn("book a commission refund the export ties to no one trade as a commission "
                      "adjustment on the trade it refunds: an ADJUST line of that trade's symbol "
                      "with the refund as a negative amount, in the refund's currency "
                      "(`ADJUST <date> <time> <SYMBOL> <CUR> -<refund>`).", advice)
        # A parse given no country names no day: each country's books
        # order a purchase on a day of their own (`refund_advice`, below).
        self.assertIn("For a purchase, date it the day the project's books order the purchase "
                      "on, at a time after the purchase's (never the rebate's day): `tjs run` "
                      "says here which day that is in the project's country.", advice)
        self.assertEqual(advice.count(refund_advice(None)), 1)
        self.assertIn("It is no income and no deposit; its cash is in the account's cash "
                      "events already, so add no CASHMOVE line for it. `tjs fees` still counts "
                      "that trade's commission in full: a refund booked by hand is in the "
                      "cost, not in that report.", advice)
        self.assertTrue(advice.endswith("End the .tt line that books a row with the row= key "
                                        "its line names first ([row=...])."), advice)

    def test_its_cash_is_a_flow_never_a_deposit(self):
        _, _, [par] = _rbc(_buy() + _reb(cur="USD")
                           + row("March 14, 2024", "Deposits & Contributions", "", "", "", "",
                                 "500", "USD", "DEP - DEPOSIT"))
        self.assertEqual(par.cash_problem, "")
        flow, move = par.cash_events
        self.assertEqual({k: flow[k] for k in ("kind", "date", "currency", "amount", "desc")},
                         {"kind": "FLOW", "date": "2024-03-15", "currency": "USD",
                          "amount": 6.95, "desc": "ADJ commission refund"})
        self.assertEqual((flow["line_where"], flow["refund"]), ("rbc_a.csv:3", "unbooked"))
        self.assertNotIn("decl", flow)                # nothing to declare
        self.assertNotIn("_row", move)                # a refund's alone
        self.assertEqual((move["kind"], move["amount"], move["decl"]), ("CASHMOVE", 500.0, None))

    def test_a_copy_in_an_overlapping_download_is_said_once(self):
        both = _buy() + _reb()
        txs, err, pars = _rbc(both, **{"rbc_b.csv": both})
        self.assertEqual(len(_keys(err)), 1)
        self.assertEqual(len(txs), 1)
        # Each file's events hold the credit; the ledger keeps one of the
        # two (lib/cash_events dedup_across_files), as with a deposit.
        self.assertEqual([[(e["kind"], e["amount"]) for e in p.cash_events] for p in pars],
                         [[("FLOW", 6.95)], [("FLOW", 6.95)]])

    def test_a_refund_of_no_amount_is_a_non_event(self):
        txs, err, [par] = _rbc(_buy() + _reb(value="0"))
        self.assertEqual(len(txs), 1)
        self.assertNotIn("UNBOOKED", err)
        self.assertEqual(par._skip_counts, {"non-event commission refund of no amount": 1})
        self.assertEqual(par.cash_events, [])


class TestRbcLookalikesStayAsTheyWere(unittest.TestCase):
    """The rule is the code and the words under a cash activity: a row with
    part of it is what it was before."""

    def test_cash_rows_stay_cash_moves(self):
        for what, line in (
                ("the code without the rebate words",
                 _reb(desc="ADJ - ACCOUNT ADJUSTMENT")),
                ("the words under another code",
                 _reb(desc="DEP - ACCOUNT ADJUSTMENT CAF - TRADE REBATES")),
                ("the words not at the start",
                 _reb(desc="WIR - TRANSFER FUNDS RE ADJ - ACCOUNT ADJUSTMENT CAF - TRADE "
                           "REBATES")),
                # No adjustment code: the rule is the row's codes (the
                # backlog's other-adjustments item names this spelling).
                ("the words without the adjustment's own code",
                 _reb(desc="ADJ - ACCOUNT ADJUSTMENT - TRADE REBATES")),
                ("a rebate of another kind", _reb(desc="ADJ - ACCOUNT ADJUSTMENT CAF - TRADE "
                                                       "REBATESX"))):
            with self.subTest(what):
                txs, err, [par] = _rbc(_buy() + line)
                self.assertEqual(_trade(txs)["fee"], 9.95)
                self.assertNotIn("UNBOOKED", err)
                self.assertEqual(par._skip_counts, {CASH: 1})
                [ev] = par.cash_events
                self.assertEqual((ev["kind"], ev["amount"], ev["decl"]), ("CASHMOVE", 6.95, None))

    def test_the_code_and_the_words_in_lower_case_are_the_refund(self):
        # The code is read as case-blind as the words (the review of
        # TJ-5689: the row was a deposit, its code tested in capitals).
        txs, err, [par] = _rbc(_buy() + _reb(sym="SAMPLQ", desc=REB.lower()))
        t = _trade(txs)
        self.assertEqual((t["fee"], t["commission_refunds"]), (3.0, "2024-03-15 6.95"))
        [mark] = par.cash_events
        self.assertEqual((mark["kind"], mark["refund"], mark["desc"]),
                         ("PARKED", "booked", "ADJ commission refund"))
        _, err, [par] = _rbc(_buy() + _reb(desc=REB.lower()))
        self.assertEqual(len(_keys(err)), 1)
        self.assertEqual(_kinds(par), [("FLOW", 6.95)])

    def test_the_words_under_an_activity_that_is_not_cash(self):
        # A fee row keeps its builder; an activity the parser does not know
        # stays unclassified.
        txs, err, [par] = _rbc(_buy() + _reb(activity="Fees"))
        self.assertEqual([t["action"] for t in txs], ["BUYSELL", "FEE"])
        self.assertEqual(_trade(txs)["fee"], 9.95)
        self.assertNotIn("commission refund", err)
        _, err, [par] = _rbc(_buy() + _reb(activity="Fancy New Thing"))
        self.assertIn("an UNCLASSIFIED row that moves cash — NOT booked.", err)
        self.assertNotIn("commission refund", err)
        self.assertEqual(par.cash_events, [])

    def test_a_row_that_moves_shares(self):
        txs, err, [par] = _rbc(_buy() + _reb(sym="SAMPLQ", qty="5"))
        self.assertEqual(_trade(txs)["fee"], 9.95)
        self.assertIn("an UNCLASSIFIED row that moves shares — NOT booked.", err)
        self.assertNotIn("commission refund", err)


# ------------------------------------------------------------ Questrade

def _qbuy(td="2025-02-03", acct=QT_ACCT, cur="CAD", sym="SYN"):
    return qrow(td=td, action="Buy", sym=sym, desc="SYN CORP", qty="10", price="10",
                gross="-100", comm="-4.95", net="-104.95", cur=cur, acct=acct)


def _qsell(td="2025-06-03", sym="SYN"):
    return qrow(td=td, action="Sell", sym=sym, desc="SYN CORP", qty="-10", price="12",
                gross="120", comm="-4.95", net="115.05", cur="CAD")


def _qreb(td="2025-02-20", sym="", net="2.00", action="ADJ", act="Deposits",
          desc="COMMISSION REBATE", qty="0", gross="0", comm="0", cur="CAD", acct=QT_ACCT):
    return qrow(td=td, action=action, sym=sym, desc=desc, qty=qty, price="0", gross=gross,
                comm=comm, net=net, cur=cur, acct=acct, act=act)


_QDEP = qrow(td="2025-02-01", action="DEP", sym="", desc="DEPOSIT", qty="0", price="0",
             gross="0", comm="0", net="500", cur="CAD", act="Deposits")


def _qtrade(txs, qty=10.0):
    [t] = [t for t in txs if t["action"] == "BUYSELL" and t["quantity"] == qty]
    return t


@rule(R.CA_ACB_COMMREFUND)
@rule(R.US_BASIS_COMMREFUND)
class TestQuestradeRefundBookedAgainstItsTrade(unittest.TestCase):

    def test_a_purchase_costs_less(self):
        txs, err, [par] = qt_parse(_qbuy() + _qreb(sym="SYN") + _QDEP)
        t = _qtrade(txs)
        self.assertEqual((t["commission"], t["net_amount"]), (2.95, 102.95))
        self.assertEqual(t["commission_refunds"], "2025-02-20 2.0")
        self.assertEqual(len(txs), 1)
        self.assertNotIn("UNBOOKED", err)
        self.assertIn("note: questrade_2025.csv: line 3: a commission refund of 2.00 CAD dated "
                      "2025-02-20 is booked against the trade its row names, questrade_2025.csv "
                      "line 2 (2025-02-03 Buy 10 SYN)", err)
        # The deposit is the file's one cash move: the refund rides the
        # trade, its own event one that moves none (PARKED).
        self.assertEqual(_kinds(par), [("PARKED", 2.0), ("CASHMOVE", 500.0)])
        mark = par.cash_events[0]
        self.assertEqual((mark["refund"], mark["line_where"]),
                         ("booked", "questrade_2025.csv:3"))
        _accounted(self, par)

    def test_a_sale_brings_in_more(self):
        txs, err, _ = qt_parse(_qsell() + _qreb(td="2025-06-10", sym="SYN"))
        t = _qtrade(txs, -10.0)
        self.assertEqual((t["commission"], t["net_amount"]), (2.95, 117.05))
        self.assertEqual(t["commission_refunds"], "2025-06-10 2.0")
        self.assertNotIn("UNBOOKED", err)

    def test_the_whole_commission_and_the_withdrawals_type(self):
        txs, err, _ = qt_parse(_qbuy() + _qreb(sym="SYN", net="4.95", act="Withdrawals",
                                               desc="TRADE REBATES 02/03"))
        t = _qtrade(txs)
        self.assertEqual((t["commission"], t["net_amount"]), (0.0, 100.0))
        self.assertNotIn("UNBOOKED", err)

    def test_the_trade_in_another_export_and_in_two_downloads(self):
        # The trade in last year's download, and again in an overlapping
        # one beside the refund: every copy of the trade carries the
        # refund, once, so the run's cross-file de-duplication sees one row.
        txs, err, pars = qt_parse(_qbuy(td="2024-12-20"),
                                  _qbuy(td="2024-12-20") + _qreb(td="2025-01-08", sym="SYN"))
        self.assertEqual([(t["commission"], t["net_amount"], t["commission_refunds"])
                          for t in txs], [(2.95, 102.95, "2025-01-08 2.0")] * 2)
        self.assertNotIn("UNBOOKED", err)
        self.assertEqual([_kinds(p) for p in pars], [[], [("PARKED", 2.0)]])
        # The refund in both downloads: each file's event is the booked one.
        _, _, pars = qt_parse(_qbuy() + _qreb(sym="SYN"), _qbuy() + _qreb(sym="SYN"))
        self.assertEqual([_kinds(p) for p in pars], [[("PARKED", 2.0)]] * 2)

    def test_a_trade_row_cut_before_its_account_cells(self):
        # TJ-5903: a Buy row whose trailing Account #, Activity Type and
        # Account Type cells are cut is booked from its Action code (said
        # once), and the plan reads it as the trade it is, its Activity
        # Type no cell: the refund is netted into it.
        cut = ",".join(_qbuy().rstrip("\n").split(",")[:11]) + "\n"
        txs, err, _ = qt_parse(cut + _qreb(sym="SYN"))
        t = _qtrade(txs)
        self.assertEqual((t["commission"], t["net_amount"]), (2.95, 102.95))
        self.assertEqual(t["commission_refunds"], "2025-02-20 2.0")
        self.assertIn("booked from its Action code", err)
        self.assertNotIn("UNBOOKED", err)


@rule(R.CA_ACB_COMMREFUND)
@rule(R.US_BASIS_COMMREFUND)
class TestQuestradeRefundNoOneTradeTakes(unittest.TestCase):

    CASES = (
        ("no security named", _qbuy() + _qreb(),
         "its row names no security, and an amount alone does not say which trade it refunds"),
        ("two trades of the security", _qbuy() + _qsell() + _qreb(td="2025-06-10", sym="SYN"),
         "2 trades of SYN.TO on or before its date could be the one it refunds"),
        ("the trade is after the refund", _qreb(td="2025-01-10", sym="SYN") + _qbuy(),
         "the account's exports hold no trade of SYN.TO in its broker account on or before its date"),
        ("the trade is another broker account's", _qbuy(acct=OTHER) + _qreb(sym="SYN"),
         "the account's exports hold no trade of SYN.TO in its broker account on or before its date"),
        ("more than the commission", _qbuy() + _qreb(sym="SYN", net="6.00"),
         "it is more than the commission the one trade of SYN.TO it could refund has left (4.95)"),
        ("a refund taken back", _qbuy() + _qreb(sym="SYN", net="-2.00"),
         "it takes money back (a refund is cash received)"),
    )

    def test_each_shape_is_unbooked_with_its_key(self):
        for what, body, why in self.CASES:
            with self.subTest(what):
                txs, err, [par] = qt_parse(body)
                self.assertEqual({(t["action"], t["commission"], t.get("commission_refunds"))
                                  for t in txs}, {("BUYSELL", 4.95, None)})
                [key] = _keys(err)
                self.assertRegex(key, r"^questrade_2025\.csv:\d+:[0-9a-f]{16}$")
                self.assertIn(f"a commission refund (a trade rebate) tied to no one trade: "
                              f"{why} — NOT booked.", err)
                self.assertEqual(par._skip_counts, {REPORTED: 1})
                _accounted(self, par)

    def test_a_buy_under_a_cash_activity_type_takes_no_refund(self):
        # TJ-5903's #537: the plan reads a row's Activity Type when the row
        # has one, and a Buy under Deposits files no trade (no Questrade
        # shape known; the parse still books it as a purchase): no trade a
        # refund is netted into. The refund stays UNBOOKED; read without the
        # cell, it was netted. TJ-5944: the reason said the trade's
        # commission was 0.00 (the plan held the row as a trade of no
        # commission); it names the row and its Activity Type.
        for act in ("Deposits", "Withdrawals", "Contributions"):
            with self.subTest(act):
                buy = _qbuy().replace(",Trades,", f",{act},")
                self.assertIn(f",{act},", buy)
                txs, err, [par] = qt_parse(buy + _qreb(sym="SYN"))
                self.assertEqual([(t["action"], t["commission"], t.get("commission_refunds"))
                                  for t in txs], [("BUYSELL", 4.95, None)])
                [key] = _keys(err)
                self.assertRegex(key, r"^questrade_2025\.csv:3:[0-9a-f]{16}$")
                self.assertIn("a commission refund (a trade rebate) tied to no one trade: the "
                              "one trade of SYN.TO on or before its date is a Buy under the "
                              f"cash Activity Type {act} (questrade_2025.csv line 2): no refund "
                              "is netted into such a trade — NOT booked.", err)
                self.assertNotIn("has left", err)
                self.assertEqual(par._skip_counts, {REPORTED: 1})
        # Beside a Buy under Trades, the two are two trades it could be of.
        dep = _qbuy(td="2025-02-04").replace(",Trades,", ",Deposits,")
        txs, err, _ = qt_parse(_qbuy() + dep + _qreb(sym="SYN"))
        self.assertEqual({t.get("commission_refunds") for t in txs}, {None})
        self.assertIn("tied to no one trade: 2 trades of SYN.TO on or before its date could "
                      "be the one it refunds — NOT booked.", err)

    def test_a_buy_row_booked_as_no_trade_takes_no_refund(self):
        # A Buy row classify books as a transfer or a fee (its Activity
        # Type), or leaves UNBOOKED, books no purchase or sale: the reason
        # said its commission was 0.00 (TJ-5944).
        for act, booked in (("Transfers", ["TRANSFER"]), ("Fees and rebates", ["FEE"]),
                            ("FX conversion", [])):
            with self.subTest(act):
                txs, err, _ = qt_parse(_qbuy().replace(",Trades,", f",{act},")
                                       + _qreb(sym="SYN"))
                self.assertEqual([t["action"] for t in txs], booked)
                self.assertIn("tied to no one trade: the one row of SYN.TO on or before its "
                              "date that books shares or a commission is no purchase or sale "
                              f"(questrade_2025.csv line 2, action Buy under Activity Type "
                              f"{act}): no refund is netted into such a row — NOT booked.", err)
                self.assertNotIn("has left", err)

    def test_a_trade_under_a_cash_type_spelled_another_way_counts_on_its_listing(self):
        # The review of TJ-5944 (P1-1): a Buy of SYN.TO under Trades, a Buy of bare SYN in
        # USD under Trades (so bare SYN reads as SYN.US), a Buy of bare SYN in CAD under
        # Deposits (booked as a purchase of SYN.TO) and a rebate naming SYN.TO. The plan
        # keyed the Deposits row by its cell's reading (SYN.US), so the refund was netted
        # into the first Buy; it is a trade of SYN.TO as booked, as it would be under
        # Trades: two trades it could be of, UNBOOKED with its row key. The purchase's
        # cost keeps its whole commission until the `.tt` line books the refund.
        txs, err, [par] = qt_parse(
            _qbuy(td="2025-01-18", sym="SYN.TO") + _qbuy(td="2025-01-20", cur="USD")
            + _qbuy(td="2025-01-23").replace(",Trades,", ",Deposits,")
            + _qreb(td="2025-03-19", sym="SYN.TO"))
        self.assertEqual(sorted((t["date"], t["symbol"], t["commission"],
                                 t.get("commission_refunds")) for t in txs),
                         [("2025-01-18", "SYN.TO", 4.95, None),
                          ("2025-01-20", "SYN.US", 4.95, None),
                          ("2025-01-23", "SYN.TO", 4.95, None)])
        [key] = _keys(err)
        self.assertRegex(key, r"^questrade_2025\.csv:5:[0-9a-f]{16}$")
        self.assertIn("a commission refund (a trade rebate) tied to no one trade: 2 trades "
                      "of SYN.TO on or before its date could be the one it refunds — NOT "
                      "booked.", err)
        self.assertEqual(par._skip_counts, {REPORTED: 1})

    def test_a_refund_paid_in_another_currency_than_the_commission(self):
        # The listing a row names is resolved from the account's rows, so a
        # CAD rebate naming SYN found the USD trade of SYN and was netted
        # into its USD commission, amount for amount.
        for what, body, cur, paid in (
                ("a CAD trade, a USD refund",
                 _qbuy(sym="SYN.TO") + _qreb(sym="SYN.TO", cur="USD"), "USD", "CAD"),
                ("a USD trade, a CAD refund", _qbuy(cur="USD") + _qreb(sym="SYN"), "CAD", "USD"),
                ("a Canadian listing bought in USD, a CAD refund",
                 _qbuy(sym="SYN.TO", cur="USD") + _qreb(sym="SYN.TO"), "CAD", "USD")):
            with self.subTest(what):
                [t], err, [par] = qt_parse(body)
                self.assertEqual((t["commission"], t.get("commission_refunds")), (4.95, None))
                self.assertIn(f"tied to no one trade: it is paid in {cur} and the one trade of "
                              f"{t['symbol']} it could refund was charged its commission in "
                              f"{paid} — NOT booked.", err)
                self.assertEqual(_kinds(par), [("FLOW", 2.0)])
        # In the commission's currency it is netted, whatever the listing.
        [t], err, _ = qt_parse(_qbuy(sym="SYN.TO", cur="USD") + _qreb(sym="SYN.TO", cur="USD"))
        self.assertEqual((t["commission"], t["commission_refunds"]), (2.95, "2025-02-20 2.0"))
        self.assertNotIn("UNBOOKED", err)

    def test_a_row_that_books_shares_counts_as_a_trade_and_takes_no_refund(self):
        # An assignment's stock leg with a commission of its own.
        leg = qrow(td="2025-03-21", action="ASN", sym="SYN", desc="SYN CORP ASSIGNMENT OF CALL",
                   qty="-10", price="12", gross="120", comm="-24.95", net="95.05")
        reb = _qreb(td="2025-03-25", sym="SYN")
        txs, err, [par] = qt_parse(_qbuy() + leg + reb)
        self.assertEqual([t.get("commission_refunds") for t in txs], [None, None])
        self.assertEqual(_qtrade(txs)["commission"], 4.95)
        self.assertIn("tied to no one trade: 2 rows of SYN.TO on or before its date book shares "
                      "or a commission, and any could be the one it refunds (1 of them no "
                      "purchase or sale: questrade_2025.csv line 3, action ASN) — NOT booked.",
                      err)
        self.assertEqual(_kinds(par), [("FLOW", 2.0)])
        _, err, _ = qt_parse(leg + reb)
        self.assertIn("tied to no one trade: the one row of SYN.TO on or before its date that "
                      "books shares or a commission is no purchase or sale (questrade_2025.csv "
                      "line 2, action ASN): no refund is netted into such a row — NOT booked.",
                      err)
        # One dated after the refund is no trade it could be of.
        txs, err, _ = qt_parse(_qbuy() + _qreb(sym="SYN") + leg)
        self.assertEqual(_qtrade(txs)["commission_refunds"], "2025-02-20 2.0")
        self.assertNotIn("UNBOOKED", err)

    def test_the_advice_and_the_cash(self):
        _, err, [par] = qt_parse(_qbuy(cur="USD") + _qreb(cur="USD") + _QDEP)
        [advice] = [ln for ln in err.splitlines() if ln.startswith("note: book by hand (")]
        self.assertIn("as a commission adjustment on the trade it refunds: an ADJUST line",
                      advice)
        self.assertEqual(advice.count(refund_advice(None)), 1)
        self.assertIn("so add no CASHMOVE line for it.", advice)
        self.assertTrue(advice.endswith("([row=...])."), advice)
        self.assertEqual(par.cash_problem, "")
        flow, move = par.cash_events
        self.assertEqual({k: flow[k] for k in ("kind", "date", "currency", "amount", "desc")},
                         {"kind": "FLOW", "date": "2025-02-20", "currency": "USD",
                          "amount": 2.0, "desc": "ADJ commission refund"})
        self.assertEqual((flow["line_where"], flow["refund"]),
                         ("questrade_2025.csv:3", "unbooked"))
        self.assertEqual([flow["_row"]], _keys(err))  # its UNBOOKED line's key
        self.assertNotIn("decl", flow)
        self.assertEqual((move["kind"], move["amount"]), ("CASHMOVE", 500.0))

    def test_a_refund_naming_a_security_no_trade_takes_has_its_cash_too(self):
        # Under the old reading a cash row with a Symbol was UNBOOKED and
        # in no cash event: the ledger did not see its cash.
        _, _, [par] = qt_parse(_qbuy() + _qsell() + _qreb(td="2025-06-10", sym="SYN"))
        self.assertEqual([(e["kind"], e["amount"]) for e in par.cash_events], [("FLOW", 2.0)])


class TestQuestradeLookalikesStayAsTheyWere(unittest.TestCase):

    def test_cash_rows_stay_cash_moves(self):
        for what, line, label in (
                ("a deposit's code with the words", _qreb(action="DEP"), "DEP"),
                ("the code without the words", _qreb(desc="ACCOUNT ADJUSTMENT"), "ADJ"),
                ("the words inside another", _qreb(desc="TRADEREBATE PROGRAM"), "ADJ"),
                # The words are the Description's first (the review of
                # TJ-5689): a rebate of another kind is no trade's.
                ("a rebate that is no trade's", _qreb(desc="NON-TRADE REBATE"), "ADJ"),
                ("the words after others", _qreb(desc="NON TRADE REBATE"), "ADJ"),
                ("a fee's rebate", _qreb(desc="TRANSFER FEE REBATE"), "ADJ")):
            with self.subTest(what):
                txs, err, [par] = qt_parse(_qbuy() + line)
                self.assertEqual(_qtrade(txs)["commission"], 4.95)
                self.assertNotIn("UNBOOKED", err)
                self.assertEqual(par._skip_counts,
                                 {f"non-event cash deposit/withdrawal ({label})": 1})
                [ev] = par.cash_events
                self.assertEqual((ev["kind"], ev["amount"], ev["decl"]), ("CASHMOVE", 2.0, None))

    def test_the_words_first_with_more_after_them(self):
        for desc in ("TRADE REBATES FEB 2025", "  commission rebate"):
            with self.subTest(desc):
                txs, err, _ = qt_parse(_qbuy() + _qreb(sym="SYN", desc=desc))
                self.assertEqual(_qtrade(txs)["commission_refunds"], "2025-02-20 2.0")

    def test_a_fees_and_rebates_row_stays_a_fee_row(self):
        # (The owner's call, in the backlog: under this Activity Type the
        # row is a FEE row of its own, as it was.)
        txs, err, [par] = qt_parse(_qbuy() + _qreb(sym="SYN", act="Fees and rebates"))
        self.assertEqual([(t["action"], t["net_amount"]) for t in txs],
                         [("BUYSELL", 104.95), ("FEE", -2.0)])
        self.assertNotIn("commission refund", err)
        self.assertEqual(par.cash_events, [])

    def test_a_row_with_a_commission_or_a_quantity(self):
        # Cash the Net Amount does not account for, or shares: not this
        # shape, and never a quiet row.
        for what, line, said in (
                ("a Commission cell", _qreb(comm="1.00"),
                 "carries 2.00 (Net Amount), carries 1.00 (Commission): the parser took the "
                 "row for a recognized non-event (cash deposit/withdrawal (ADJ))"),
                ("a Quantity", _qreb(sym="SYN", qty="5"), "action 'ADJ' moves 5 SYN")):
            with self.subTest(what):
                txs, err, _ = qt_parse(_qbuy() + line)
                self.assertEqual(_qtrade(txs)["commission"], 4.95)
                self.assertEqual(len(_keys(err)), 1)
                self.assertNotIn("commission refund", err)
                self.assertIn(said, err)

    def test_the_code_naming_a_security_without_the_words(self):
        txs, err, [par] = qt_parse(_qbuy() + _qreb(sym="SYN", desc="ACCOUNT ADJUSTMENT"))
        self.assertEqual(_qtrade(txs)["commission"], 4.95)
        self.assertIn("action 'ADJ' for SYN carries 2.00 CAD (Net Amount) and no quantity "
                      "('ACCOUNT ADJUSTMENT'): not an action the parser knows — NOT booked.", err)
        self.assertEqual(par.cash_events, [])


# -------------------------------------------------- the shared rule and booking

@rule(R.CA_ACB_COMMREFUND)
@rule(R.US_BASIS_COMMREFUND)
class TestRefundedTradeAndTheFold(unittest.TestCase):
    """parsers/toolbox/money: the one rule and the one booking."""

    def test_refunded_trade(self):
        self.assertEqual(refunded_trade(6.95, "SYN", [("t", 9.95)]), ("t", ""))
        self.assertEqual(refunded_trade(9.95, "SYN", [("t", 9.95)]), ("t", ""))
        # A half cent of slack, no more.
        self.assertEqual(refunded_trade(9.954, "SYN", [("t", 9.95)])[0], "t")
        self.assertIsNone(refunded_trade(9.96, "SYN", [("t", 9.95)])[0])
        for amount, sym, trades in ((6.95, "", [("t", 9.95)]), (6.95, "SYN", []),
                                    (6.95, "SYN", [("t", 9.95), ("u", 9.95)]),
                                    (-6.95, "SYN", [("t", 9.95)]), (0.0, "SYN", [("t", 9.95)]),
                                    # a trade that was itself paid a rebate has none to refund
                                    (1.0, "SYN", [("t", -1.5)])):
            with self.subTest(amount=amount, sym=sym, trades=trades):
                key, why = refunded_trade(amount, sym, trades)
                self.assertIsNone(key)
                self.assertTrue(why)

    def test_a_doubt_is_no_trade(self):
        # A security and exactly one trade with enough commission left, and
        # a doubt about the candidates: no trade, the doubt its reason.
        self.assertEqual(refunded_trade(2.0, "SYN.TO", [("t", 4.95)], "whose it is"),
                         (None, "whose it is"))
        # What the row itself rules out is said first.
        self.assertEqual(refunded_trade(-2.0, "SYN.TO", [("t", 4.95)], "whose it is"),
                         (None, "it takes money back (a refund is cash received)"))
        self.assertIn("hold no trade of SYN.TO", refunded_trade(2.0, "SYN.TO", [], "x")[1])

    def test_the_fold(self):
        buy = {"quantity": 10.0, "fee": 9.95, "net_amount": 109.95}
        fold_commission_refund(buy, 6.95, "2024-03-15")
        self.assertEqual(buy, {"quantity": 10.0, "fee": 3.0, "net_amount": 103.0,
                               "commission_refunds": "2024-03-15 6.95"})
        sale = {"quantity": -10.0, "commission": 4.95, "net_amount": 115.05}
        fold_commission_refund(sale, 4.95, "2024-06-10", field="commission")
        self.assertEqual(sale, {"quantity": -10.0, "commission": 0.0, "net_amount": 120.0,
                                "commission_refunds": "2024-06-10 4.95"})

    def test_a_refund_over_the_commission_is_refused(self):
        # The plan holds a refund against the commission it expects the
        # builder to book; a difference is refused, never a negative
        # commission booked quietly.
        buy = {"quantity": 10.0, "fee": 3.0, "net_amount": 103.0}
        with self.assertRaises(BrokerageParseError) as cm:
            fold_commission_refund(buy, 6.95, "2024-03-15", where="rbc.csv:4")
        self.assertIn("rbc.csv:4: a commission refund of 6.95 dated 2024-03-15 was planned "
                      "against this trade, whose commission is 3.00", str(cm.exception))
        self.assertEqual(buy, {"quantity": 10.0, "fee": 3.0, "net_amount": 103.0})
        with self.assertRaises(BrokerageParseError):
            fold_commission_refund({}, 6.95, "2024-03-15")     # a trade that built no row


# ------------------------------------------------------------- `tjs run`

_SECOND = '[accounts.second]\ntype = "taxable"\n'


def _rows(rbc_refund, qt_refund):
    """The two accounts' exports of 2024: RBC's buy, refund and sale of
    SAMPLQ, Questrade's of SYN."""
    return {
        "margin/rbc_2024.csv": HDR + _buy(day="February 1, 2024") + rbc_refund
        + _sell(day="June 3, 2024"),
        "second/questrade_2024.csv": QH + _qbuy(td="2024-02-01") + qt_refund
        + _qsell(td="2024-06-03"),
    }


def _sale(root, account):
    [t] = [t for t in gains(root, account) if t.get("gain") is not None]
    return t["proceeds"], t["cost"], t["gain"]


def _diag(root, name):
    return (root / "work" / name).read_text(encoding="utf-8")


def _flows(root, name):
    doc = json.loads((root / "work" / name).read_text(encoding="utf-8"))
    return [(e["kind"], e["amount"]) for f in doc["files"] for e in f["events"]]


@rule(R.CA_ACB_COMMREFUND)
class TestRunBooksTheRefund(unittest.TestCase):
    """`tjs run` on a project of an RBC and a Questrade account."""

    def test_unbooked_until_a_tt_line_with_its_key_books_it(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", _rows(_reb(day="February 20, 2024"),
                                          _qreb(td="2024-02-20", net="4.95")),
                           extra_accounts=_SECOND)
            r = tj(root, "run", "--no-input", "--strict", check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("UNBOOKED: [row=rbc_2024.csv:3:", r.stdout + r.stderr)
            tj(root, "run", "--no-input")
            [rbc] = _keys(_diag(root, "margin_rbc_direct.json.diag"))
            [qt] = _keys(_diag(root, "second_questrade.json.diag"))
            self.assertTrue(rbc.startswith("rbc_2024.csv:3:") and qt.startswith(
                "questrade_2024.csv:3:"), (rbc, qt))
            # Nothing booked of them: each sale at the cost its export gives.
            self.assertEqual(_sale(root, "margin"), (110.05, 109.95, 0.1))
            self.assertEqual(_sale(root, "second"), (115.05, 104.95, 10.1))
            # The line the advice asks for: a cost adjustment on the trade's
            # security, ending with the row's key.
            (root / "inputs" / "margin" / "manual.tt").write_text(
                f"ADJUST 2024-02-20 12:00:00 SAMPLQ.TO CAD -6.95 row={rbc}\n", encoding="utf-8")
            (root / "inputs" / "second" / "manual.tt").write_text(
                f"ADJUST 2024-02-20 12:00:00 SYN.TO CAD -4.95 row={qt}\n", encoding="utf-8")
            r = tj(root, "run", "--no-input", "--strict", check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("UNBOOKED", r.stdout + r.stderr)
            self.assertEqual(_sale(root, "margin"), (110.05, 103.0, 7.05))
            self.assertEqual(_sale(root, "second"), (115.05, 100.0, 15.05))
            diags = "".join(p.read_text() for p in sorted((root / "work").glob("*.diag")))
            for key, acct in ((rbc, "margin"), (qt, "second")):
                self.assertIn(f"note: booked by hand (row={key} at inputs/{acct}/manual.tt:1): ",
                              diags)
            self.assertNotIn("note: book by hand (", diags)
            # The cash is the broker's credit, once: the ADJUST line moves none.
            self.assertEqual(_flows(root, "margin_rbc_direct.cash"), [("FLOW", 6.95)])
            self.assertEqual(_flows(root, "second_questrade.cash"), [("FLOW", 4.95)])

    def test_a_refund_naming_its_trade_is_in_the_sale_s_cost(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", _rows(_reb(day="February 20, 2024", sym="SAMPLQ"),
                                          _qreb(td="2024-02-20", net="4.95", sym="SYN")),
                           extra_accounts=_SECOND)
            r = tj(root, "run", "--no-input", "--strict", check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("UNBOOKED", r.stdout + r.stderr)
            self.assertEqual(_sale(root, "margin"), (110.05, 103.0, 7.05))
            self.assertEqual(_sale(root, "second"), (115.05, 100.0, 15.05))
            # No cash move of its own: the trade's row carries the cash.
            self.assertEqual(_flows(root, "margin_rbc_direct.cash"), [("PARKED", 6.95)])
            self.assertEqual(_flows(root, "second_questrade.cash"), [("PARKED", 4.95)])


# -------------------- one trade that two downloads write two ways (P1)

_THIRD = _SECOND + '[accounts.third]\ntype = "taxable"\n'


def _book(root, account):
    """The account's books after the run's cross-file de-duplication."""
    doc = json.loads((root / "work" / f"{account}_base.json").read_text(encoding="utf-8"))
    return doc["transactions"]


def _id_content(t):
    """What a booked row's id is made of (model/transaction `compute_id`):
    two rows alike in it are one row to the run's de-duplication."""
    return tuple(t.get(k) for k in (
        "action", "date", "time", "symbol", "quantity", "currency", "price", "net_amount",
        "gross_amount", "account", "type", "date_settle", "description"))


def _plan_row(key, file="a.csv", account="A", named="SYN.TO", day="2025-02-03",
              ident=("Buy", 10.0), listing="SYN.TO", built=(), amount=0.0, currency="CAD",
              where="", other=""):
    return RefundPlanRow(key, file, account, named, day, ident, listing, built, amount,
                         currency, where or f"{file} line 2", other)


def _plan_refund(key, file="a.csv", account="A", named="SYN.TO", day="2025-02-20",
                 amount=2.0, currency="CAD"):
    return RefundPlanRow(key, file, account, named, day, ("ADJ",), amount=amount,
                         currency=currency)


@rule(R.CA_ACB_COMMREFUND)
@rule(R.US_BASIS_COMMREFUND)
class TestOneTradeTwoDownloadsWriteTwoWays(unittest.TestCase):
    """The plan keys a row on what the books key it on: the listing it is
    booked on and its broker account. Keyed on the cells, a refund went
    into one copy of a trade that two overlapping downloads wrote two
    ways; the copies then differed and the run booked the purchase twice,
    without a word (the review of TJ-5689)."""

    def test_the_run_books_the_trade_once_at_the_cost_net_of_the_refund(self):
        day = "February 1, 2024"
        reb = _reb(day="February 20, 2024", sym="SAMPLQ")
        files = {
            # RBC: the older download writes the Symbol cell SAMPLQ.TO.
            "margin/rbc_2023_2024.csv": HDR + _buy(day=day, cell="SAMPLQ.TO"),
            "margin/rbc_2024.csv": HDR + _buy(day=day) + reb + _sell(),
            # Questrade: SYN.TO, then SYN.
            "second/questrade_2023_2024.csv": QH + _qbuy(td="2024-02-01", sym="SYN.TO"),
            "second/questrade_2024.csv": QH + _qbuy(td="2024-02-01") + _qreb(
                td="2024-02-20", sym="SYN") + _qsell(td="2024-06-03"),
            # RBC's two layouts: the older download has no Account column.
            "third/rbc_2023_2024.csv": HDR_NOACCT + _buy(day=day, acct=None),
            "third/rbc_2024.csv": HDR + _buy(day=day) + reb + _sell(),
        }
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", files, extra_accounts=_THIRD)
            r = tj(root, "run", "--no-input")
            said = r.stdout + r.stderr
            self.assertNotIn("UNBOOKED", said)
            self.assertNotIn("with open positions", said)   # no purchase left over
            for account, field, bought, sale in (
                    ("margin", "fee", (3.0, 103.0, "2024-02-20 6.95"), (110.05, 103.0, 7.05)),
                    ("second", "commission", (2.95, 102.95, "2024-02-20 2.0"),
                     (115.05, 102.95, 12.1)),
                    ("third", "fee", (3.0, 103.0, "2024-02-20 6.95"), (110.05, 103.0, 7.05))):
                with self.subTest(account):
                    # One purchase in the books, the refund in it once.
                    [buy] = [t for t in _book(root, account) if t["quantity"] > 0]
                    self.assertEqual((buy[field], buy["net_amount"], buy["commission_refunds"]),
                                     bought)
                    self.assertEqual(_sale(root, account), sale)
            self.assertEqual(_flows(root, "margin_rbc_direct.cash"), [("PARKED", 6.95)])
            self.assertEqual(_flows(root, "second_questrade.cash"), [("PARKED", 2.0)])
            self.assertEqual(_flows(root, "third_rbc_direct.cash"), [("PARKED", 6.95)])

    def test_every_copy_carries_the_refund(self):
        # RBC, two spellings and the two layouts; each file its own header.
        for what, older in (("two spellings", HDR + _buy(cell="SAMPLQ.TO")),
                            ("two layouts", HDR_NOACCT + _buy(acct=None))):
            with self.subTest(what):
                txs, err, _ = rbc_rows.parse_files(
                    {"rbc_a.csv": older, "rbc_b.csv": HDR + _buy() + _reb(sym="SAMPLQ")},
                    header="")
                self.assertEqual([(t["symbol"], t["fee"], t["net_amount"],
                                   t["commission_refunds"]) for t in txs],
                                 [("SAMPLQ.TO", 3.0, 103.0, "2024-03-15 6.95")] * 2)
                self.assertEqual(len({_id_content(t) for t in txs}), 1)   # one row to the run
                self.assertNotIn("UNBOOKED", err)
        txs, err, _ = qt_parse(_qbuy(td="2024-12-20", sym="SYN.TO"),
                               _qbuy(td="2024-12-20") + _qreb(td="2025-01-08", sym="SYN"))
        self.assertEqual([(t["symbol"], t["commission"], t["net_amount"],
                           t["commission_refunds"]) for t in txs],
                         [("SYN.TO", 2.95, 102.95, "2025-01-08 2.0")] * 2)
        self.assertEqual(len({_id_content(t) for t in txs}), 1)
        self.assertNotIn("UNBOOKED", err)

    def test_two_trades_written_two_ways_are_two_trades(self):
        # "Exactly one trade" is of the security, not of a spelling of it.
        cases = (
            ("RBC: one purchase in each layout", lambda: rbc_rows.parse_files(
                {"rbc_a.csv": HDR_NOACCT + _buy(day="December 4, 2023", acct=None),
                 "rbc_b.csv": HDR + _buy() + _reb(sym="SAMPLQ")}, header=""),
             "fee", "2 trades of SAMPLQ.TO"),
            ("RBC: SAMPLQ.TO, then SAMPLQ", lambda: _rbc(
                _buy(day="February 1, 2024", cell="SAMPLQ.TO") + _buy() + _reb(sym="SAMPLQ")),
             "fee", "2 trades of SAMPLQ.TO"),
            ("Questrade: SYN.TO, then SYN", lambda: qt_parse(
                _qbuy(sym="SYN.TO") + _qbuy(td="2025-02-10") + _qreb(sym="SYN")),
             "commission", "2 trades of SYN.TO"),
            ("Questrade: bought as SYN.TO, sold as SYN, the refund names SYN.TO",
             lambda: qt_parse(_qbuy(td="2024-12-03", sym="SYN.TO"),
                              _qsell() + _qreb(td="2025-06-20", sym="SYN.TO")),
             "commission", "2 trades of SYN.TO"),
        )
        for what, parse, field, why in cases:
            with self.subTest(what):
                txs, err, _ = parse()
                self.assertEqual([t.get("commission_refunds") for t in txs], [None, None])
                self.assertEqual(len({t[field] for t in txs}), 1)    # none netted
                self.assertIn(f"tied to no one trade: {why} on or before its date could be "
                              f"the one it refunds — NOT booked.", err)

    def test_a_refund_that_spells_its_one_trade_another_way(self):
        # The reverse: the refund's cell SYN.TO, the trade's SYN ("no trade
        # of SYN.TO" was the reason given, of a row whose trade was there).
        for parse, field in (
                (lambda: qt_parse(_qbuy() + _qreb(sym="SYN.TO")), "commission"),
                (lambda: qt_parse(_qbuy() + _qreb(sym="syn")), "commission"),
                (lambda: _rbc(_buy() + _reb(sym="SAMPLQ.TO")), "fee"),
                (lambda: _rbc(_buy() + _reb(sym="samplq")), "fee")):
            txs, err, _ = parse()
            [t] = txs
            self.assertLess(t[field], 4.0, err)
            self.assertTrue(t["commission_refunds"])
            self.assertNotIn("UNBOOKED", err)

    def test_the_plan_counts_rows_as_the_books_do(self):
        paid = {"t": 4.95, "u": 4.95, "v": 4.95}.get
        # A copy in each download, keyed on the booked listing: one trade,
        # the refund on both copies.
        folds, booked, unmatched = plan_refunds(
            [_plan_refund("r", file="b.csv", named="SYN.TO")],
            [_plan_row("t", named="SYN.TO"), _plan_row("u", file="b.csv", named="SYN.TO")], paid)
        self.assertEqual((folds, booked, unmatched),
                         ({"t": [("2025-02-20", 2.0)], "u": [("2025-02-20", 2.0)]},
                          {"r": "t"}, {}))
        # A row that states no account is the one account's the exports name.
        folds, _, unmatched = plan_refunds(
            [_plan_refund("r", file="b.csv")],
            [_plan_row("t", account=""), _plan_row("u", file="b.csv")], paid)
        self.assertEqual((sorted(folds), unmatched), (["t", "u"], {}))
        # Copies whose booked rows have two ids (another time in the day)
        # are two rows in the books: two trades.
        _, booked, unmatched = plan_refunds(
            [_plan_refund("r")],
            [_plan_row("t", built=("09:30:00",)), _plan_row("u", file="b.csv",
                                                           built=("09:30:01",))], paid)
        self.assertEqual((booked, unmatched), ({}, {"r": "2 trades of SYN.TO on or before its "
                                                    "date could be the one it refunds"}))
        # A copy the parser drops is its kept row's, whatever its place in the day.
        folds, _, unmatched = plan_refunds(
            [_plan_refund("r")],
            [_plan_row("t", built=("09:30:00",)), _plan_row("u", file="b.csv", built=None)],
            paid)
        self.assertEqual((sorted(folds), unmatched), (["t", "u"], {}))
        # Two of a row in one download and one in the other are two rows.
        _, booked, _ = plan_refunds(
            [_plan_refund("r")],
            [_plan_row("t"), _plan_row("u"), _plan_row("v", file="b.csv")], paid)
        self.assertEqual(booked, {})
        # The trades of the security are every listing a trade naming it
        # is booked on (a contract's code): each of them counts.
        _, booked, _ = plan_refunds(
            [_plan_refund("r", named="C1.TO")],
            [_plan_row("t", named="C1.TO", listing="SYN 250321C10"),
             _plan_row("u", named="OTHER.TO", listing="SYN 250321C10", day="2025-02-10")], paid)
        self.assertEqual(booked, {})

    def test_broker_accounts(self):
        paid = {"t": 4.95, "u": 4.95, "v": 4.95}.get
        # With two accounts named, a trade that states none may be either
        # account's, or another copy of a row an account's export holds: it
        # counts for each account and is never the one taken (taken, its
        # copy that states an account kept the commission in full, the two
        # were two rows to the run, and the purchase was booked twice).
        stray = _plan_row("t", file="old.csv", account="")
        why = ("a trade of SYN.TO on or before its date is in an export with no Account "
               "column (old.csv line 2) and the account's other exports name 2 broker "
               "accounts: nothing says whose trade that is")
        elsewhere = [_plan_row(k, account=a, named="X.TO", listing="X.TO")
                     for k, a in (("u", "A"), ("v", "B"))]
        for account in ("A", "B"):
            with self.subTest(account):
                self.assertEqual(plan_refunds([_plan_refund("r", account=account)],
                                              [stray, *elsewhere], paid), ({}, {}, {"r": why}))
        # Beside the account's own copy of it too.
        self.assertEqual(plan_refunds([_plan_refund("r")],
                                      [stray, _plan_row("u"), elsewhere[1]], paid),
                         ({}, {}, {"r": why}))
        # Dated after the refund it is no trade the refund could be of.
        folds, _, unmatched = plan_refunds(
            [_plan_refund("r")],
            [stray._replace(day="2025-03-01"), _plan_row("u"), elsewhere[1]], paid)
        self.assertEqual((sorted(folds), unmatched), (["u"], {}))
        # And a refund that states none is no one's.
        _, booked, unmatched = plan_refunds(
            [_plan_refund("r", account="")],
            [_plan_row("t"), _plan_row("u", account="B", named="X.TO", listing="X.TO")], paid)
        self.assertEqual(booked, {})
        self.assertEqual(unmatched["r"], "its export has no Account column and the account's "
                         "other exports name 2 broker accounts: the row does not say whose "
                         "trade it refunds")

    def test_a_trade_in_doubt_takes_no_refund(self):
        paid = {"t": 4.95, "u": 24.95}.get
        # A row that books shares or a commission and is no purchase or
        # sale counts as a trade of its listing, and is never the one taken.
        leg = _plan_row("u", day="2025-02-10", other="action ASN", where="a.csv line 3")
        self.assertEqual(plan_refunds([_plan_refund("r")], [leg], paid), ({}, {}, {
            "r": "the one row of SYN.TO on or before its date that books shares or a "
                 "commission is no purchase or sale (a.csv line 3, action ASN): no refund is "
                 "netted into such a row"}))
        self.assertEqual(plan_refunds([_plan_refund("r")], [_plan_row("t"), leg], paid), (
            {}, {}, {"r": "2 rows of SYN.TO on or before its date book shares or a commission, "
                          "and any could be the one it refunds (1 of them no purchase or sale: "
                          "a.csv line 3, action ASN)"}))
        folds, _, unmatched = plan_refunds(
            [_plan_refund("r")], [_plan_row("t"), leg._replace(day="2025-03-01")], paid)
        self.assertEqual((sorted(folds), unmatched), (["t"], {}))
        # A refund paid in another currency than the one trade's commission.
        self.assertEqual(plan_refunds([_plan_refund("r", currency="USD")], [_plan_row("t")],
                                      paid), ({}, {}, {
                                          "r": "it is paid in USD and the one trade of SYN.TO "
                                               "it could refund was charged its commission in "
                                               "CAD"}))
        folds, _, unmatched = plan_refunds([_plan_refund("r", currency="usd")],
                                           [_plan_row("t", currency="USD")], paid)
        self.assertEqual((sorted(folds), unmatched), (["t"], {}))
        # Two trades are two trades, whatever their currencies.
        _, booked, unmatched = plan_refunds(
            [_plan_refund("r", currency="USD")],
            [_plan_row("t"), _plan_row("u", day="2025-02-10", currency="USD")], paid)
        self.assertEqual((booked, unmatched), ({}, {"r": "2 trades of SYN.TO on or before its "
                                                    "date could be the one it refunds"}))

    def test_copies_spelled_in_two_cases_are_one_row(self):
        # The books spell a listing in capitals and RBC's overlap plan
        # matches SAMPLQ and samplq: keyed on the case, the refund's two
        # copies were two refunds, each netted into the trade.
        folds, booked, unmatched = plan_refunds(
            [_plan_refund("r"), _plan_refund("s", file="b.csv", named="syn.to")],
            [_plan_row("t"), _plan_row("u", file="b.csv", named="syn.to", listing="syn.to",
                                       built=None)], {"t": 4.95, "u": 4.95}.get)
        self.assertEqual((folds, booked, unmatched),
                         ({"t": [("2025-02-20", 2.0)], "u": [("2025-02-20", 2.0)]},
                          {"r": "t", "s": "t"}, {}))
        dear = row("March 1, 2024", "Buy", "SAMPLQ", "SAMPLQ CORP", "10", "10", "-119.95",
                   "CAD", "SAMPLQ CORP UNSOLICITED DA")
        [t], err, _ = _rbc(dear + _reb(sym="SAMPLQ"),
                           **{"rbc_b.csv": dear + _reb(sym="samplq")})
        self.assertEqual((t["fee"], t["commission_refunds"]), (13.0, "2024-03-15 6.95"))
        self.assertNotIn("UNBOOKED", err)
        # Three downloads, the trade's cell in three spellings.
        txs, err, _ = _rbc(_buy(cell="SAMPLQ.TO"), **{
            "rbc_b.csv": _buy(), "rbc_c.csv": _buy(cell="samplq") + _reb(sym="SAMPLQ")})
        self.assertEqual([(t["fee"], t["commission_refunds"]) for t in txs],
                         [(3.0, "2024-03-15 6.95")] * 2)
        self.assertNotIn("UNBOOKED", err)

    def test_a_trade_with_no_account_beside_two_accounts_exports(self):
        # The older download has no Account column; the rebate is in
        # another broker account's export and names the older one's trade.
        old = HDR_NOACCT + _buy(acct=None)
        other = HDR + _buy(sym="SYNQ", acct=OTHER, day="March 4, 2024") + _reb(
            sym="SAMPLQ", acct=OTHER)
        for what, mine in (("the account's export holds the purchase too", HDR + _buy()),
                           ("no export of an account holds it", HDR + _buy(sym="SYNQ"))):
            with self.subTest(what):
                txs, err, pars = rbc_rows.parse_files(
                    {"rbc_a.csv": old, "rbc_b.csv": mine, "rbc_c.csv": other}, header="")
                # Every copy as its export has it: one row to the run.
                self.assertEqual({(t["fee"], t.get("commission_refunds")) for t in txs},
                                 {(9.95, None)})
                [key] = _keys(err)
                self.assertTrue(key.startswith("rbc_c.csv:3:"), key)
                self.assertIn("tied to no one trade: a trade of SAMPLQ.TO on or before its "
                              "date is in an export with no Account column (rbc_a.csv line 2) "
                              "and the account's other exports name 2 broker accounts: nothing "
                              "says whose trade that is — NOT booked.", err)
                self.assertEqual(_kinds(pars[2]), [("FLOW", 6.95)])

    def test_the_run_books_that_purchase_once(self):
        files = {"margin/rbc_a_2023_2024.csv": HDR_NOACCT + _buy(acct=None),
                 "margin/rbc_b_2024.csv": HDR + _buy() + _sell(),
                 "margin/rbc_c_2024.csv": HDR + _buy(sym="SYNQ", acct=OTHER, day="March 4, 2024")
                 + _reb(sym="SAMPLQ", acct=OTHER)}
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", files)
            tj(root, "run", "--no-input")
            self.assertIn("is in an export with no Account column (rbc_a_2023_2024.csv line 2)",
                          _diag(root, "margin_rbc_direct.json.diag"))
            [buy] = [t for t in _book(root, "margin")
                     if t["quantity"] > 0 and t["symbol"] == "SAMPLQ.TO"]
            self.assertEqual((buy["fee"], buy["net_amount"], buy.get("commission_refunds")),
                             (9.95, 109.95, None))
            self.assertEqual(_sale(root, "margin"), (110.05, 109.95, 0.1))
            self.assertEqual(_flows(root, "margin_rbc_direct.cash"), [("FLOW", 6.95)])

    def test_a_refunds_copies_written_two_ways_are_netted_once(self):
        # Two downloads of one purchase and one rebate. The rebate's text
        # spaced or cased another way is one refund, netted once; keyed on
        # the raw cells, each copy was a refund of its own, each netted
        # (TJ-5689).
        buy, reb = _qbuy(), _qreb(sym="SYN")
        for what, other in (("two spaces", _qreb(sym="SYN", desc="COMMISSION  REBATE")),
                            ("a trailing space", _qreb(sym="SYN", desc="COMMISSION REBATE ")),
                            ("another case", _qreb(sym="SYN", desc="Commission Rebate"))):
            with self.subTest(what):
                txs, err, _ = qt_parse(buy + reb, buy + other)
                self.assertEqual({(t["commission"], t["commission_refunds"]) for t in txs},
                                 {(2.95, "2025-02-20 2.0")})
                self.assertNotIn("UNBOOKED", err)
        # A copy that differs in more than its text (a blank Settlement
        # Date) may be one refund or two: neither is netted.
        dt = "2025-02-20 12:00:00 AM"
        blank = reb.replace(f"{dt},{dt},", f"{dt},,", 1)
        self.assertNotEqual(blank, reb)
        txs, err, _ = qt_parse(buy + reb, buy + blank)
        self.assertEqual({(t["commission"], t.get("commission_refunds")) for t in txs},
                         {(4.95, None)})
        self.assertEqual(len(_keys(err)), 2)
        self.assertEqual(err.count("2 refund rows of its day, amount, currency and security are "
                                   "in exports none of which holds them all"), 2)

    def test_refund_rows_alike_in_one_export_are_two_refunds(self):
        paid = {"t": 4.95}.get
        # One download holding two rebates of one day and amount: two
        # refunds, each netted.
        folds, booked, unmatched = plan_refunds(
            [_plan_refund("r"), _plan_refund("s")], [_plan_row("t")], paid)
        self.assertEqual((folds, booked, unmatched),
                         ({"t": [("2025-02-20", 2.0), ("2025-02-20", 2.0)]},
                          {"r": "t", "s": "t"}, {}))
        # The same two rows in two exports, neither holding both: none.
        _, booked, unmatched = plan_refunds(
            [_plan_refund("r")._replace(where="a.csv line 3"),
             _plan_refund("s", file="b.csv")._replace(ident=("ADJ", "x"), where="b.csv line 3")],
            [_plan_row("t")], paid)
        self.assertEqual((booked, sorted(unmatched)), ({}, ["r", "s"]))
        self.assertIn("in exports none of which holds them all (a.csv line 3, b.csv line 3)",
                      unmatched["r"])

    def test_every_row_names_its_broker_account(self):
        paid = {"t": 4.95, "u": 4.95}.get
        # A second broker account that only a deposit or a dividend names
        # is a broker account all the same: a trade in an export with no
        # Account column is no one's for sure, and is never taken.
        stray = _plan_row("t", file="old.csv", account="")
        self.assertEqual(plan_refunds([_plan_refund("r")], [stray], paid)[1], {"r": "t"})
        _, booked, unmatched = plan_refunds([_plan_refund("r")], [stray], paid, {"A", "B"})
        self.assertEqual(booked, {})
        self.assertIn("is in an export with no Account column (old.csv line 2) and the "
                      "account's other exports name 2 broker accounts", unmatched["r"])
        # Questrade: the other account is named by a deposit row only.
        dep = qrow(action="DEP", sym="", desc="DEPOSIT", qty="0", price="0", gross="0",
                   comm="0", net="500", acct=OTHER, act="Deposits")
        txs, err, _ = qt_parse(_qbuy(acct=""), _qbuy(sym="SYR") + _qreb(sym="SYN"), dep)
        self.assertEqual({t.get("commission_refunds") for t in txs}, {None})
        self.assertIn("is in an export with no Account column (questrade_2025.csv line 2)", err)

    def test_an_rbc_exercise_or_assignment_leg_takes_no_refund(self):
        # A lone stock leg under Activity Exercise or Assignment is no
        # purchase or sale, as an Other / ASN leg is not and a Questrade
        # EX or ASN leg is not: the refund stays UNBOOKED.
        for activity in ("Exercise", "Assignment"):
            with self.subTest(activity):
                leg = row("March 8, 2024", activity, "SAMPLQ", "SAMPLQ CORP", "-10", "12",
                          "95.05", "CAD", f"SAMPLQ CORP {activity.upper()} OF OPTION")
                [t], err, _ = _rbc(leg + _reb(sym="SAMPLQ"))
                self.assertEqual((t["fee"], t.get("commission_refunds")), (24.95, None))
                self.assertIn("is no purchase or sale (rbc_a.csv line 2, activity "
                              f"{activity}): no refund is netted into such a row", err)


# ------------------------- a .tt deposit line written for the refund's row

_NETTED = "netted into the trade it refunds, whose row carries its cash"
_LEFT = "left UNBOOKED with its own advice, its cash in the cash events already"


def _tt(text, n=1, label="margin", book="margin/rbc"):
    """The .tt cash line `text` as lib/cash_events reads it (line `n` of
    the account's cash.tt)."""
    ev = CL.parse_line(text, f"inputs/{label}/cash.tt:{n}")
    ev.update(label=label, file="cash.tt", book=book)
    return ev


def _evs(par, label="margin", book="margin/rbc"):
    """`par`'s cash events as lib/cash_events collects them."""
    return [dict(e, label=label, book=book) for e in par.cash_events]


def _refused(events, lines, base="CAD"):
    CE.apply_declarations(events, lines, base)
    return CE.refused_lines(lines, base)


def _said(text, how, row="rbc_a.csv:3", where="inputs/margin/cash.tt:1", what="deposit"):
    return (f"{where}: `{text}` declares a {what} for a row that is read as a commission "
            f"refund now (ADJ commission refund, {row}): the refund is {how}, so the line "
            f"counts its cash a second time \u2014 delete the line")


class TestADepositLineWrittenForTheRefundIsRefused(unittest.TestCase):
    """Until the ruling the rebate row was a deposit, and the cash ledger
    asked for a `.tt` CASHMOVE line that declares it. Such a line declares
    nothing now, and as a move of its own it would count the row's cash a
    second time: lib/cash_events marks it and refuses it by name."""

    def test_whatever_became_of_the_refund(self):
        for sym, how in (("", _LEFT), ("SAMPLQ", _NETTED)):
            with self.subTest(sym=sym):
                _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD", sym=sym))
                text = "CASHMOVE 2024-03-15 USD 6.95 spot"
                line = _tt(text)
                events = _evs(par)
                self.assertEqual(_refused(events, [line]),
                                 [("refund", [line], _said(text, how))])
                self.assertIs(line["refund"], events[0])
                self.assertNotIn("matched", line)     # it declares nothing

    def test_under_the_statement_balance_tolerance_and_in_the_base_currency(self):
        # 0.75: within the 1.00 a statement balance may differ by, so no
        # balance would show the line. The base currency's is refused too.
        for cur in ("USD", "CAD"):
            with self.subTest(cur=cur):
                _, _, [par] = _rbc(_buy(cur=cur) + _reb(cur=cur, value="0.75"))
                text = f"CASHMOVE 2024-03-15 {cur} 0.75 spot"
                line = _tt(text)
                self.assertEqual(_refused(_evs(par), [line]),
                                 [("refund", [line], _said(text, _LEFT))])

    def test_a_line_that_names_the_row(self):
        _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD"))
        text = "CASHMOVE 2024-03-15 USD 6.95 spot row=rbc_a.csv:3"
        line = _tt(text)
        self.assertEqual(_refused(_evs(par), [line]), [("refund", [line], _said(text, _LEFT))])
        self.assertNotIn("row_unknown", line)
        # A row that is no refund and no move: refused as it was.
        other = _tt("CASHMOVE 2024-03-15 USD 6.95 spot row=rbc_a.csv:9")
        [(kind, _lines, _text)] = _refused(_evs(par), [other])
        self.assertEqual(kind, "row")

    def test_a_line_that_names_the_row_and_does_not_fit_it_is_another_row_s(self):
        # (The review of TJ-5689.) A deposit's line whose row= is one line
        # off, or another account's line that names a row of its own
        # export of the same file name: written for another row. It is to
        # correct, as before the ruling, never to delete.
        dep = row("March 15, 2024", "Deposits & Contributions", "", "", "", "", "500", "USD",
                  "DEP - DEPOSIT")
        _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD") + dep)
        for what, line in (
                ("a deposit one line further down",
                 _tt("CASHMOVE 2024-03-15 USD 500 cost=680.00 row=rbc_a.csv:3")),
                ("another amount and day",
                 _tt("CASHMOVE 2024-04-01 USD 99.00 spot row=rbc_a.csv:3")),
                ("another currency", _tt("CASHMOVE 2024-03-15 CAD 6.95 spot row=rbc_a.csv:3")),
                ("another account's export of one file name",
                 _tt("CASHMOVE 2024-03-15 USD 6.95 own row=rbc_a.csv:3", label="second",
                     book="second/rbc"))):
            with self.subTest(what):
                events = _evs(par)
                [(kind, _lines, text)] = _refused(events, [line])
                self.assertEqual(kind, "row")
                self.assertIn("names a row (row=rbc_a.csv:3) that is no undeclared cash move "
                              f"of {line['label']} on that day", text)
                self.assertIn("correct the row, or remove row=", text)
                self.assertNotIn("refund", line)
                self.assertNotIn("delete", text)

    def test_a_line_for_a_rebate_taken_back_declares_a_withdrawal(self):
        _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD", value="-6.95",
                                                  activity="Withdrawals & De-registrations"))
        text = "CASHMOVE 2024-03-15 USD -6.95 proceeds=9.30"
        line = _tt(text)
        self.assertEqual(_refused(_evs(par), [line]),
                         [("refund", [line], _said(text, _LEFT, what="withdrawal"))])

    def test_a_deposit_alike_takes_its_line_first(self):
        # A deposit and a rebate of one day and amount: one line declares
        # the deposit; a second one was written for the rebate.
        dep = row("March 15, 2024", "Deposits & Contributions", "", "", "", "", "6.95", "USD",
                  "DEP - DEPOSIT")
        _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD") + dep)
        text = "CASHMOVE 2024-03-15 USD 6.95 spot"
        events, one = _evs(par), _tt(text)
        self.assertEqual(_refused(events, [one]), [])
        [move] = [e for e in events if e["kind"] == "CASHMOVE"]
        self.assertEqual((move["decl"]["how"], one["matched"]), ("spot", True))
        events, lines = _evs(par), [_tt(text), _tt(text, n=2)]
        self.assertEqual(_refused(events, lines), [("refund", [lines[1]], _said(
            text, _LEFT, where="inputs/margin/cash.tt:2"))])

    def test_a_line_of_another_day_amount_or_account_is_a_move_of_its_own(self):
        _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD"))
        lines = [_tt("CASHMOVE 2024-03-18 USD 6.95 spot"),
                 _tt("CASHMOVE 2024-03-15 USD 7.95 spot", n=2),
                 _tt("CASHMOVE 2024-03-15 CAD 6.95 spot", n=3),
                 _tt("CASHMOVE 2024-03-15 USD 6.95 spot", label="second", book="second/rbc")]
        self.assertEqual(_refused(_evs(par), lines), [])
        self.assertFalse([ln for ln in lines if ln.get("refund") or ln.get("matched")])

    def test_questrade_s_rows(self):
        for sym, how in (("", _LEFT), ("SYN", _NETTED)):
            with self.subTest(sym=sym):
                _, _, [par] = qt_parse(_qbuy(cur="USD") + _qreb(cur="USD", sym=sym))
                text = "CASHMOVE 2025-02-20 USD 2.00 spot"
                line = _tt(text, label="second", book="second/questrade")
                self.assertEqual(
                    _refused(_evs(par, "second", "second/questrade"), [line]),
                    [("refund", [line], _said(text, how, row="questrade_2025.csv:3",
                                              where="inputs/second/cash.tt:1"))])

    def test_the_ledger_gives_no_figure_with_the_line_in_its_year(self):
        _, _, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD", sym="SAMPLQ"))
        text = "CASHMOVE 2024-03-15 USD 6.95 spot"
        line, problems = _tt(text), []
        self.assertEqual(V2._declarations(_evs(par), [line], "CAD", 2024, problems), [])
        [problem] = problems
        self.assertEqual({k: problem[k] for k in ("kind", "text", "date", "book", "currency")},
                         {"kind": "declared", "text": _said(text, _NETTED), "date": "2024-03-15",
                          "book": "margin/rbc", "currency": "USD"})
        self.assertTrue(line["matched"])              # refused: not walked as a move
        # A later year's ledger does not walk the line; it says what
        # removing it changes.
        line, problems = _tt(text), []
        [warning] = V2._declarations(_evs(par), [line], "CAD", 2025, problems)
        self.assertEqual(problems, [])
        self.assertTrue(warning.startswith(_said(text, _NETTED) + ". The line is of 2024, "
                                           "which is not walked here"), warning)
        self.assertIn("2024's own ledger refuses the line; removing it changes 2024", warning)


def _stale(td, files, lines, extra_accounts=""):
    """A project of `files` whose accounts' cash.tt hold `lines`."""
    root = project(td, "p", files, extra_accounts=extra_accounts)
    for account, text in lines.items():
        (root / "inputs" / account / "cash.tt").write_text(text + "\n", encoding="utf-8")
    return root


class TestTheRunStopsOnADepositLineWrittenForTheRefund(unittest.TestCase):
    """`tjs run` stops on such a line, whatever its amount: an `Error:`
    naming the .tt file and line, and saying to delete it."""

    HEAD = ("Error: {} .tt CASHMOVE line(s) declare a deposit or a withdrawal for a row that "
            "is a commission refund")

    def test_over_the_statement_balance_tolerance_and_under_it(self):
        for value in ("6.95", "0.75"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as td:
                text = f"CASHMOVE 2024-02-20 USD {value} spot"
                root = _stale(td, {"margin/rbc_2024.csv": HDR + _buy(
                    day="February 1, 2024", cur="USD") + _reb(
                        day="February 20, 2024", cur="USD", value=value)}, {"margin": text})
                r = tj(root, "run", "--no-input", check=False)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(self.HEAD.format(1), r.stderr)
                self.assertIn(_said(text, _LEFT, row="rbc_2024.csv:3"), r.stderr)
                self.assertIn("Delete each such line and run `tjs run` again.", r.stderr)
                # Without the line the run goes through.
                (root / "inputs" / "margin" / "cash.tt").unlink()
                r = tj(root, "run", "--no-input", check=False)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertNotIn("declare a deposit", r.stdout + r.stderr)

    def test_a_deposit_line_one_line_off_in_another_account_does_not_stop_the_run(self):
        # Two accounts whose exports share a file name: the second's line
        # names its own deposit's row, one line off since a longer export
        # replaced the first. Line 3 of the first account's file is a
        # rebate; the line is not that row's (the review of TJ-5689).
        dep = row("March 15, 2024", "Deposits & Contributions", "", "", "", "", "500", "CAD",
                  "DEP - DEPOSIT", acct=OTHER)
        with tempfile.TemporaryDirectory() as td:
            root = _stale(td, {
                "margin/rbc_2024.csv": HDR + _buy(day="February 1, 2024") + _reb(
                    day="March 15, 2024"),
                "second/rbc_2024.csv": HDR + _buy(day="February 1, 2024", acct=OTHER) + _buy(
                    day="February 2, 2024", acct=OTHER, sym="SYNQ") + dep},
                {"second": "CASHMOVE 2024-03-15 CAD 500 own row=rbc_2024.csv:3"},
                extra_accounts=_SECOND)
            r = tj(root, "run", "--no-input", check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("is a commission refund", r.stdout + r.stderr)

    def test_a_refund_netted_into_its_trade_and_a_line_that_names_its_row(self):
        with tempfile.TemporaryDirectory() as td:
            rbc = "CASHMOVE 2024-02-20 CAD 6.95 spot"
            qt = "CASHMOVE 2024-02-20 CAD 4.95 spot row=questrade_2024.csv:3"
            root = _stale(td, _rows(_reb(day="February 20, 2024", sym="SAMPLQ"),
                                    _qreb(td="2024-02-20", net="4.95", sym="SYN")),
                          {"margin": rbc, "second": qt}, extra_accounts=_SECOND)
            r = tj(root, "run", "--no-input", check=False)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(self.HEAD.format(2), r.stderr)
            self.assertIn(_said(rbc, _NETTED, row="rbc_2024.csv:3"), r.stderr)
            self.assertIn(_said(qt, _NETTED, row="questrade_2024.csv:3",
                                where="inputs/second/cash.tt:1"), r.stderr)


# ------------- the day a hand-booked refund's line takes (TJ-5689)

def _dated(td, name, sym, country="canada", tax_date=None, cur="CAD"):
    """A project of one RBC account: a purchase of February 14 that settles
    on the 16th, a rebate of the 20th naming `sym`, the sale of June."""
    root = project(td, name, {"margin/rbc_2024.csv": HDR + _buy(
        day="February 14, 2024", settle="February 16, 2024", cur=cur) + _reb(
            day="February 20, 2024", sym=sym, cur=cur) + _sell(
                day="June 3, 2024", settle="June 5, 2024", cur=cur)}, country=country)
    if tax_date:
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            "[settings]\n", f'[settings]\ntax_date = "{tax_date}"\n', 1), encoding="utf-8")
    return root


def _hand(root, line):
    """The run of `root` with `line` (ending with the refund's row key)
    as its one hand booking: (the run, the gain rows)."""
    [key] = _keys(_diag(root, "margin_rbc_direct.json.diag"))
    (root / "inputs" / "margin" / "manual.tt").write_text(f"{line} row={key}\n",
                                                          encoding="utf-8")
    r = tj(root, "run", "--no-input", "--strict", check=False)
    return r, [t for t in gains(root) if t.get("gain") is not None]


@rule(R.CA_ACB_COMMREFUND)
class TestAHandBookedRefundIsDatedAsCanadaOrdersThePurchase(unittest.TestCase):
    """Canada's walk orders a purchase on its settlement date under either
    `tax_date`. The advice named the trade date under `tax_date = "trade"`:
    that line came before the purchase, met no holding and was a gain of
    its own, and `--strict` passed (the review of TJ-5689)."""

    def test_the_words(self):
        said = refund_advice("canada")
        self.assertIn("For a purchase, date it the purchase's settlement date (not its trade "
                      "date, not the rebate's day), at a time after the purchase's: the books "
                      "order and convert a purchase on its settlement date, whatever tax_date "
                      "is, so the purchase then costs less by the refund at its own day's "
                      "rate, the figure a refund netted into its trade gives.", said)
        self.assertIn("For a sale, date it before the sale's settlement date", said)
        self.assertNotIn("trade date where", said)

    def test_the_settlement_date_gives_the_netted_figure_under_either_tax_date(self):
        for tax_date in ("trade", "settle"):
            with self.subTest(tax_date), tempfile.TemporaryDirectory() as td:
                netted = _dated(td, "n", "SAMPLQ", tax_date=tax_date)
                tj(netted, "run", "--no-input", "--strict")
                self.assertEqual(_sale(netted, "margin"), (110.05, 103.0, 7.05))
                root = _dated(td, "h", "", tax_date=tax_date)
                tj(root, "run", "--no-input")
                # The run says Canada's day, by the project's country.
                self.assertIn(refund_advice("canada"), _diag(root, "margin_rbc_direct.json.diag"))
                r, rows = _hand(root, "ADJUST 2024-02-16 12:00:00 SAMPLQ.TO CAD -6.95")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(_sale(root, "margin"), (110.05, 103.0, 7.05))
                self.assertEqual(len(rows), 1)        # the sale's, and no gain of the line's

    def test_the_trade_date_is_before_the_books_hold_the_purchase(self):
        # What the advice warns of ("not its trade date"): were the walk
        # to order a purchase on its trade date, this and the advice change
        # together.
        with tempfile.TemporaryDirectory() as td:
            root = _dated(td, "h", "", tax_date="trade")
            tj(root, "run", "--no-input")
            r, rows = _hand(root, "ADJUST 2024-02-14 12:00:00 SAMPLQ.TO CAD -6.95")
            self.assertEqual(len(rows), 2, rows)      # a gain of the line's own
            self.assertNotEqual(_sale_of(rows), (110.05, 103.0, 7.05))


def _sale_of(rows):
    [t] = [t for t in rows if t.get("date") == "2024-06-03"]
    return t["proceeds"], t["cost"], t["gain"]


@rule(R.US_BASIS_COMMREFUND)
class TestAHandBookedRefundIsDatedAsTheUsBooksOrderThePurchase(unittest.TestCase):
    """The US walk orders a purchase on its trade date under either
    `tax_date`, and spreads an ADJUST over the lots open then."""

    def test_the_words(self):
        said = refund_advice("usa")
        self.assertIn("For a purchase, date it the purchase's trade date (not the rebate's "
                      "day), at a time after the purchase's: the books order a purchase on its "
                      "trade date, whatever tax_date is. The refund then lowers the basis of "
                      "every lot of the security open at that time, by its shares: the figure "
                      "a refund netted into its trade gives only where that purchase's is the "
                      "one lot open.", said)
        self.assertIn("For a sale, date it before the sale's trade date", said)
        self.assertNotIn("settlement date", said)

    def test_the_trade_date_gives_the_netted_basis(self):
        with tempfile.TemporaryDirectory() as td:
            netted = _dated(td, "n", "SAMPLQ", country="usa", cur="USD")
            tj(netted, "run", "--no-input", "--strict")
            self.assertEqual(_sale(netted, "margin"), (110.05, 103.0, 7.05))
            root = _dated(td, "h", "", country="usa", cur="USD")
            tj(root, "run", "--no-input")
            self.assertIn(refund_advice("usa"), _diag(root, "margin_rbc_direct.json.diag"))
            r, rows = _hand(root, "ADJUST 2024-02-14 12:00:00 SAMPLQ.US USD -6.95")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(_sale(root, "margin"), (110.05, 103.0, 7.05))
            self.assertNotIn("unapplied basis adjustment", r.stdout + r.stderr)


# ------- an ADJUST line that books the refund as another amount (TJ-5689)

def _refunds(*pars):
    """lib/cash_events `unbooked_refunds` of a sidecar that holds the
    parses' cash events, a file each."""
    with tempfile.TemporaryDirectory() as td:
        parsed = Path(td) / "margin_rbc_direct.json"
        CE.sidecar_path(parsed).write_text(json.dumps(
            {"files": [{"events": p.cash_events} for p in pars]}), encoding="utf-8")
        return CE.unbooked_refunds(parsed)


def _booking(key, line):
    name, n, digest = key.rsplit(":", 2)
    return BR.Booking(key, name, int(n), digest, "inputs/margin/manual.tt:1", line)


class TestAnAdjustLineThatMisbooksTheRefundIsRefused(unittest.TestCase):
    """The line that books an UNBOOKED refund is an ADJUST of minus the
    refund in its currency. One of another sign, amount or currency was
    taken as written and moved the cost the wrong way, and a line of
    another action made the refund an expense or income: the run stops on
    it, naming the line, the refund and the line that books it."""

    SAID = ("inputs/margin/manual.tt:1: `{line}` books the commission refund of 6.95 USD "
            "(row={key}) as {what}: the line that books it is an "
            "ADJUST of -6.95 USD, minus the row's cash in its currency (a refund lowers the "
            "cost of the trade it refunds; one taken back raises it)")

    def test_each_wrong_line_is_named_with_the_line_that_books_the_refund(self):
        _, diag, [par] = _rbc(_buy(cur="USD") + _reb(cur="USD"))
        [key] = _keys(diag)
        self.assertEqual([e["_row"] for e in par.cash_events], [key])
        refunds = _refunds(par)
        self.assertEqual(refunds, {(key.rsplit(":", 2)[0], key.rsplit(":", 1)[1]): (6.95, "USD")})

        def said(line):
            return BR.misbooked_refunds([_booking(key, line)], refunds)
        for what, amount, cur in (("the sign", "6.95", "USD"), ("the amount", "-69.50", "USD"),
                                  ("the currency", "-6.95", "CAD")):
            with self.subTest(what):
                line = f"ADJUST 2024-03-05 12:00:00 SAMPLQ.US {cur} {amount} row={key}"
                self.assertEqual(said(line), [self.SAID.format(
                    line=line, key=key, what=f"an adjustment of {amount} {cur}")])
        # The line that books it (a comment after it, its currency in
        # lower case).
        self.assertEqual(said(f"ADJUST 2024-03-05 12:00:00 SAMPLQ.US usd -6.95 row={key}  # x"),
                         [])
        # A line of another action was taken as written: the refund an
        # expense (FEE) or income (INTEREST), and nothing said so.
        for action, what in (("FEE", "a FEE line"), ("INTEREST", "an INTEREST line")):
            with self.subTest(action):
                line = f"{action} 2024-03-15 12:00:00 CASH USD 6.95 row={key}"
                self.assertEqual(said(line), [self.SAID.format(line=line, key=key, what=what)])
        # An ADJUST with no amount is the .tt stage's to refuse.
        self.assertEqual(said(f"ADJUST 2024-03-05 12:00:00 SAMPLQ.US USD row={key}"), [])
        # A key of a row that is no refund: nothing to hold the line against.
        self.assertEqual(BR.misbooked_refunds([_booking(
            key, f"ADJUST 2024-03-05 12:00:00 SAMPLQ.US USD 6.95 row={key}")], {}), [])

    def test_two_exports_whose_shown_names_are_one(self):
        # Two broker accounts' exports named by their numbers: diagnostics
        # mask both names alike, and each holds a rebate on line 3. Looked
        # up by the shown FILE:LINE, the line that books one was held
        # against the other's amount.
        twin = OTHER[::-1]
        _, diag, pars = rbc_rows.parse_files({
            f"rbc_{OTHER}.csv": _buy(acct=OTHER) + _reb(acct=OTHER),
            f"rbc_{twin}.csv": _buy(acct=twin, sym="SYNQ", day="March 4, 2024") + _reb(
                acct=twin, value="9.95")})
        keys = _keys(diag)
        self.assertEqual(len(keys), 2)
        self.assertEqual(len({k.rsplit(":", 1)[0] for k in keys}), 1, keys)   # one FILE:LINE
        refunds = _refunds(*pars)
        self.assertEqual(sorted(refunds.values()), [(6.95, "CAD"), (9.95, "CAD")])
        for key in keys:
            cash = refunds[(key.rsplit(":", 2)[0], key.rsplit(":", 1)[1])][0]
            for amount, said in ((cash, 0), (16.90 - cash, 1)):
                with self.subTest(key=key, amount=amount):
                    line = f"ADJUST 2024-03-04 16:30:00 SYNQ.TO CAD {-amount:.2f} row={key}"
                    self.assertEqual(len(BR.misbooked_refunds([_booking(key, line)], refunds)),
                                     said)

    def test_the_run_stops_on_it(self):
        with tempfile.TemporaryDirectory() as td:
            root = _dated(td, "h", "")
            tj(root, "run", "--no-input")
            r, _rows = _hand(root, "ADJUST 2024-02-16 12:00:00 SAMPLQ.TO CAD 6.95")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("Error: 1 .tt line(s) book a commission refund with another action, "
                          "amount, sign or currency — aborting", r.stderr)
            self.assertIn("books the commission refund of 6.95 CAD", r.stderr)
            self.assertIn("the line that books it is an ADJUST of -6.95 CAD", r.stderr)
            self.assertIn("Correct each line (`ADJUST <date> <time> <SYMBOL> <CUR> <minus the "
                          "refund> row=<key>`) and run `tjs run` again.", r.stderr)
            # The way out for a rebate over several trades is named here.
            self.assertIn("A rebate that refunds several trades: keep one line with the row's "
                          "key and the whole amount, on one of the trades, and add lines "
                          "without `row=` that move the other trades' shares of it: `ADJUST "
                          "<date> <time> <THAT SYMBOL> <CUR> <share>` (a plus) and `ADJUST "
                          "<date> <time> <OTHER SYMBOL> <CUR> -<share>` for each other trade.",
                          r.stderr)
            # A line of another action stops the run the same way.
            r, _rows = _hand(root, "FEE 2024-02-20 12:00:00 CASH CAD 6.95")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("books the commission refund of 6.95 CAD", r.stderr)
            self.assertIn(") as a FEE line: the line that books it is an ADJUST of -6.95 CAD",
                          r.stderr)
            # The line corrected, the run goes through at the netted figure.
            r, _rows = _hand(root, "ADJUST 2024-02-16 12:00:00 SAMPLQ.TO CAD -6.95")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(_sale(root, "margin"), (110.05, 103.0, 7.05))

    def test_a_rebate_over_two_trades_is_one_keyed_line_and_lines_that_split_it(self):
        # One rebate row of 13.90 for two purchases, 6.95 each.
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", {"margin/rbc_2024.csv": HDR + _buy() + _buy(
                sym="SYNQ", day="March 4, 2024") + _reb(value="13.90") + _sell()})
            tj(root, "run", "--no-input")
            # Its share alone under the key is refused: the keyed line is the row's.
            r, _rows = _hand(root, "ADJUST 2024-03-01 16:30:00 SAMPLQ.TO CAD -6.95")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("as an adjustment of -6.95 CAD: the line that books it is an ADJUST "
                          "of -13.90 CAD", r.stderr)
            # The way the Error names: the whole amount under the key, and
            # lines without one that move the other trade's share.
            r, _rows = _hand(root, "ADJUST 2024-03-01 16:30:01 SAMPLQ.TO CAD 6.95\n"
                                   "ADJUST 2024-03-04 16:30:00 SYNQ.TO CAD -6.95\n"
                                   "ADJUST 2024-03-01 16:30:00 SAMPLQ.TO CAD -13.90")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(sorted((t["symbol"], t["net_amount"])
                                    for t in _book(root, "margin") if t["action"] == "ADJUST"),
                             [("SAMPLQ.TO", -13.9), ("SAMPLQ.TO", 6.95), ("SYNQ.TO", -6.95)])
            self.assertEqual(_sale(root, "margin"), (110.05, 103.0, 7.05))


class TestTheRunSaysWhenItCouldNotCheckTheCashLines(unittest.TestCase):
    """The run's check of the .tt CASHMOVE lines against the refunds
    returned without a word where the cash events could not be read: a
    Warning names why it did not run (the review of TJ-5689)."""

    def test_a_warning_names_why(self):
        from taxjson.pipeline import run as RUN
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "p", {"margin/rbc_2024.csv": HDR + _buy() + _reb()})
            cfg, err = RUN.load_config(root), io.StringIO()
            why = ValueError("work/margin_rbc_direct.cash cannot be read (made up)")
            with mock.patch.object(CE, "refund_declarations", side_effect=why), \
                    contextlib.redirect_stderr(err):
                RUN._check_refund_lines(root, cfg, root / "work")
            said = flat(err.getvalue())
            self.assertIn("warning: the run could not check the .tt CASHMOVE lines against the "
                          "commission refunds of the exports: work/margin_rbc_direct.cash "
                          "cannot be read (made up)", said)
            self.assertIn("`tjs cash` and `tjs fx-cash` refuse such a line.", said)


if __name__ == "__main__":
    unittest.main()
